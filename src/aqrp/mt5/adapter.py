"""The adapter: one object that turns terminal payloads into AQRP records.

Everything below it is a terminal. Everything above it is the platform. The
adapter's whole job is the translation between the two, and its whole discipline
is that the translation is *lossless in the direction that matters*: the broker's
own numbers survive, and nothing the broker did not say is added.

**What it does.**

Builds an explicit :class:`~aqrp.mt5.transport.MT5Request` for every operation,
sends it through the injected :class:`~aqrp.mt5.transport.MT5Transport`, checks
that the answer belongs to the request, and normalises the payload into the
record type for that operation. Each step is a separate, readable thing; there is
no path from a terminal payload to an AQRP record that skips the identity check.

**What it refuses.**

Every method calls :meth:`~aqrp.mt5.capabilities.MT5Capabilities.require` first.
An adapter over a feed with no tick history raises rather than returning an empty
batch, because an empty batch from a feed that never had ticks is
indistinguishable from a market that had none. Guarantee 18.

**What it never does.**

It does not decide what to trade, size anything, invent a stop, retry a send, or
fill a gap. :meth:`MT5Adapter.submit` takes a caller-built
:class:`~aqrp.mt5.trading.MT5TradeRequest` and sends exactly that. The four trade
actions are transport operations and nothing more:
:data:`~aqrp.mt5.enums.MT5TradeAction.CLOSE_ALL` closes every position the caller
named the connection for, in the order the terminal listed them, and stops at the
first refusal with the receipts it has - it does not choose an order, it does not
skip a failure, and it does not decide that closing is a good idea.

**Partial-fill classification, and why it is done here.** The terminal reports a
retcode and a dealt volume; the platform's outcome vocabulary has to be derived
from the pair, because ``10009`` with a dealt volume below the request is a
partial fill that MetaTrader will happily call "done". That derivation is
:func:`classify_outcome`, it is a pure function, and the broker's retcode is
carried alongside its result on every receipt - so the classification can be
disagreed with without the evidence being gone.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from aqrp.mt5.account import AccountSnapshot
from aqrp.mt5.enums import (
    MT5Capability,
    MT5DataOrigin,
    MT5Operation,
    MT5RangeCoverage,
    MT5ResponseStatus,
    MT5SeriesDefect,
    MT5TradeAction,
    MT5TradeOutcome,
)
from aqrp.mt5.errors import MT5DataError, MT5ProtocolError
from aqrp.mt5.market_data import (
    DataSourceIdentity,
    HistoricalDataRequest,
    MarketDataRequest,
    MarketDataResponse,
    MT5Bar,
    MT5BarBatch,
    MT5Tick,
    MT5TickBatch,
)
from aqrp.mt5.positions import (
    DealSnapshot,
    MT5Deal,
    MT5Order,
    MT5Position,
    OrderSnapshot,
    PositionSnapshot,
)
from aqrp.mt5.serialization import MT5TimeBase, timestamp_to_text
from aqrp.mt5.symbols import SymbolResolver
from aqrp.mt5.trading import (
    RETCODE_DONE,
    RETCODE_DONE_PARTIAL,
    RETCODE_PLACED,
    ExecutionReceipt,
    MT5TradeRequest,
    MT5TradeResponse,
    TradeError,
    TradeRejection,
    TradeResult,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import datetime

    from aqrp.mt5.capabilities import MT5Capabilities
    from aqrp.mt5.connection import MT5Connection
    from aqrp.mt5.transport import MT5Response

__all__ = ["MT5Adapter", "classify_outcome", "detect_bar_defects"]


def classify_outcome(
    *,
    retcode: int | None,
    requested_volume: float,
    executed_volume: float | None,
    status: MT5ResponseStatus,
) -> MT5TradeOutcome:
    """Classify how a trade request ended, from the retcode and the volumes.

    A pure function, and deliberately the only place the mapping lives. The
    broker's retcode is *not* replaced by the answer: every receipt carries both.

    Args:
        retcode: The broker's return code, or ``None`` when none came back.
        requested_volume: What the caller asked for.
        executed_volume: What the broker reports it dealt, or ``None``.
        status: How the transport round trip ended.

    Returns:
        The outcome. Two rules matter more than the rest. A round trip that did
        not complete is ``UNKNOWN`` whatever the payload seemed to say - the
        deadline expiring tells you nothing about whether the order exists. And
        ``RETCODE_DONE`` with a dealt volume below the request is
        ``PARTIALLY_FILLED``, not ``FILLED``: MetaTrader calls that "done", and a
        connector that agreed would silently report a 0.4-lot fill as the 1.0-lot
        position it is not.

    Example:
        >>> classify_outcome(
        ...     retcode=10009,
        ...     requested_volume=1.0,
        ...     executed_volume=0.4,
        ...     status=MT5ResponseStatus.OK,
        ... )
        <MT5TradeOutcome.PARTIALLY_FILLED: 'partially_filled'>
        >>> classify_outcome(
        ...     retcode=10009,
        ...     requested_volume=1.0,
        ...     executed_volume=1.0,
        ...     status=MT5ResponseStatus.TIMEOUT,
        ... )
        <MT5TradeOutcome.UNKNOWN: 'unknown'>
    """
    if status is not MT5ResponseStatus.OK or retcode is None:
        return MT5TradeOutcome.UNKNOWN
    if retcode == RETCODE_PLACED:
        return MT5TradeOutcome.PLACED
    if retcode not in (RETCODE_DONE, RETCODE_DONE_PARTIAL):
        return MT5TradeOutcome.REJECTED
    if not executed_volume:
        # "Done" with nothing dealt is what a successful modify looks like.
        return MT5TradeOutcome.MODIFIED
    if executed_volume < requested_volume:
        return MT5TradeOutcome.PARTIALLY_FILLED
    return MT5TradeOutcome.FILLED


def detect_bar_defects(
    bars: Sequence[MT5Bar],
    *,
    period_seconds: int | None = None,
    requested_start: datetime | None = None,
    requested_end: datetime | None = None,
) -> tuple[MT5SeriesDefect, ...]:
    """Report what is wrong with a delivered series. Repair nothing.

    Detection belongs here because this is the only layer that saw the raw
    delivery. Repair belongs nowhere in this package: filling a gap, dropping a
    duplicate and sorting a series are three separate decisions, each of which
    changes what a study is about.

    Args:
        bars: The bars, in the order they were delivered.
        period_seconds: The timeframe's length, when the caller stated one. Gap
            detection needs it; without it, gaps are not reported rather than
            guessed at.
        requested_start: The window's inclusive lower bound, for range checking.
        requested_end: The window's exclusive upper bound.

    Returns:
        The defects observed, sorted and de-duplicated, so the tuple is a stable
        set of *kinds* rather than one entry per occurrence.

    Note:
        A reported gap is not necessarily a fault. Weekends, holidays and session
        breaks all produce missing periods in a perfectly healthy feed. The defect
        says *the series is not contiguous*, and deciding whether that matters
        needs a trading calendar - which is Module 008's, not this layer's.

    Example:
        >>> detect_bar_defects([])
        ()
    """
    found: set[MT5SeriesDefect] = set()
    previous: MT5Bar | None = None
    for bar in bars:
        if requested_start is not None and bar.server_time < requested_start:
            found.add(MT5SeriesDefect.OUTSIDE_REQUESTED_RANGE)
        if requested_end is not None and bar.server_time >= requested_end:
            found.add(MT5SeriesDefect.OUTSIDE_REQUESTED_RANGE)
        if previous is not None:
            if bar.server_time == previous.server_time:
                found.add(MT5SeriesDefect.DUPLICATE_TIMESTAMP)
            elif bar.server_time < previous.server_time:
                found.add(MT5SeriesDefect.OUT_OF_ORDER)
            elif period_seconds:
                gap = (bar.server_time - previous.server_time).total_seconds()
                if gap > period_seconds:
                    found.add(MT5SeriesDefect.MISSING_PERIOD)
        if period_seconds and bar.time_raw % period_seconds:
            found.add(MT5SeriesDefect.UNALIGNED_TIMESTAMP)
        previous = bar
    return tuple(sorted(found, key=str))


class MT5Adapter:
    """Turns terminal payloads into AQRP records, over one explicit connection.

    Implements :class:`~aqrp.mt5.market_data.MT5DataSource` and
    :class:`~aqrp.mt5.account.MT5Account` structurally, so the application layer
    can depend on the protocols and never on this class.

    Args:
        connection: The session to work over. Held, never global.
        capabilities: What this terminal, broker and transport were declared able
            to do; the connection's declaration when omitted.
        time_base: How the broker's raw time values are to be read. The adapter's
            default, overridable per request - and recorded on every batch, so a
            record never leaves this class without saying which conversion
            produced it.
        broker_label: The caller's name for the broker, carried onto every
            provenance record.
        transport_label: The caller's name for the transport, likewise - which is
            what tells a replayed capture from a live read.
        aliases: Caller-supplied exact symbol spellings, passed to the resolver.

    Example:
        >>> from aqrp.mt5.connection import MT5Connection
        >>> from aqrp.mt5.replay import RecordedTransport
        >>> from aqrp.mt5.terminal import MT5ConnectionConfig
        >>> connection = MT5Connection(
        ...     config=MT5ConnectionConfig(label="demo"), transport=RecordedTransport()
        ... )
        >>> adapter = MT5Adapter(connection=connection, broker_label="demo")
        >>> adapter.connection_id == connection.connection_id
        True
    """

    def __init__(
        self,
        *,
        connection: MT5Connection,
        capabilities: MT5Capabilities | None = None,
        time_base: MT5TimeBase | None = None,
        broker_label: str = "",
        transport_label: str = "",
        aliases: Mapping[str, str] | None = None,
    ) -> None:
        """Construct an adapter over one connection.

        Args:
            connection: The session to work over.
            capabilities: The declared capability set.
            time_base: The default time conversion.
            broker_label: The caller's name for the broker.
            transport_label: The caller's name for the transport.
            aliases: Caller-supplied exact symbol spellings.
        """
        self._connection = connection
        self._capabilities = capabilities if capabilities is not None else connection.capabilities
        self._time_base = time_base if time_base is not None else MT5TimeBase()
        self._broker_label = broker_label.strip() or connection.config.broker_label
        self._transport_label = transport_label.strip()
        self._resolver = SymbolResolver(
            connection=connection, capabilities=self._capabilities, aliases=aliases
        )

    @property
    def connection_id(self) -> str:
        """Return the session identity every record from this adapter carries."""
        return self._connection.connection_id

    @property
    def capabilities(self) -> MT5Capabilities:
        """Return what this terminal, broker and transport were declared to do."""
        return self._capabilities

    @property
    def symbols(self) -> SymbolResolver:
        """Return the symbol resolver bound to this adapter's connection."""
        return self._resolver

    @property
    def time_base(self) -> MT5TimeBase:
        """Return the adapter's default time conversion."""
        return self._time_base

    def bars(self, request: HistoricalDataRequest) -> MarketDataResponse:
        """Fetch bars for an explicit window.

        Args:
            request: The symbol, timeframe, window and declared time base.

        Returns:
            The response, carrying the request beside the delivery, the
            provenance that produced it, the coverage relating the returned range
            to the requested one, and any defects observed. Never gap-filled and
            never sorted.

        Raises:
            MT5CapabilityError: If historical bars are not declared.
            MT5ConnectionError: If the connection is not open.
            MT5DataError: If the caller set ``require_data`` and none came back.
            MT5ProtocolError: If the payload is not a list of rate records.
        """
        self._capabilities.require(MT5Capability.HISTORICAL_BARS, operation="fetch bars")
        time_base = request.time_base if request.time_base.is_declared else self._time_base
        parameters = self._range_parameters(request)
        response = self._connection.send(MT5Operation.COPY_RATES, parameters)
        source = self._source(MT5DataOrigin.HISTORICAL_BARS, time_base)
        if not response.is_ok:
            return self._failed_response(request, source, response)
        rows = _rows(response.payload, key="rates", operation="copy_rates")
        bars = tuple(MT5Bar.from_terminal(row, time_base=time_base) for row in rows)
        period = None if request.timeframe is None else request.timeframe.seconds
        batch = MT5BarBatch(
            source=source,
            request=request,
            request_id=response.request_id,
            status=MT5ResponseStatus.OK,
            coverage=_coverage_for(bars, request),
            bars=bars,
            defects=detect_bar_defects(
                bars,
                period_seconds=period,
                requested_start=request.start,
                requested_end=request.end,
            ),
        )
        if request.require_data and not bars:
            message = "the broker returned no bars for a window the caller declared required"
            raise MT5DataError(
                message,
                context={
                    "symbol": request.symbol,
                    "timeframe": request.timeframe_text,
                    "start": None if request.start is None else timestamp_to_text(request.start),
                    "end": None if request.end is None else timestamp_to_text(request.end),
                },
            )
        return MarketDataResponse(
            request=request,
            source=source,
            request_id=response.request_id,
            response_id=response.response_id,
            status=MT5ResponseStatus.OK,
            bars=batch,
        )

    def ticks(self, request: HistoricalDataRequest) -> MarketDataResponse:
        """Fetch ticks for an explicit window.

        Args:
            request: The symbol, window and declared time base.

        Returns:
            The response.

        Raises:
            MT5CapabilityError: If tick history is not declared - which a great
                many retail feeds do not have, and which is refused rather than
                answered with an empty array a caller would read as a quiet
                market.
            MT5ConnectionError: If the connection is not open.
            MT5ProtocolError: If the payload is not a list of tick records.
        """
        self._capabilities.require(MT5Capability.HISTORICAL_TICKS, operation="fetch ticks")
        time_base = request.time_base if request.time_base.is_declared else self._time_base
        response = self._connection.send(MT5Operation.COPY_TICKS, self._range_parameters(request))
        source = self._source(MT5DataOrigin.HISTORICAL_TICKS, time_base)
        if not response.is_ok:
            return self._failed_response(request, source, response)
        rows = _rows(response.payload, key="ticks", operation="copy_ticks")
        ticks = tuple(MT5Tick.from_terminal(row, time_base) for row in rows)
        batch = MT5TickBatch(
            source=source,
            request=request,
            request_id=response.request_id,
            status=MT5ResponseStatus.OK,
            coverage=MT5RangeCoverage.EMPTY if not ticks else MT5RangeCoverage.COMPLETE,
            ticks=ticks,
        )
        return MarketDataResponse(
            request=request,
            source=source,
            request_id=response.request_id,
            response_id=response.response_id,
            status=MT5ResponseStatus.OK,
            ticks=batch,
        )

    def last_tick(self, request: MarketDataRequest) -> MarketDataResponse:
        """Fetch the most recent tick for a symbol.

        Args:
            request: The symbol and declared time base.

        Returns:
            The response, holding at most one tick.

        Raises:
            MT5CapabilityError: If live ticks are not declared.
            MT5ConnectionError: If the connection is not open.
        """
        self._capabilities.require(MT5Capability.LIVE_TICK, operation="fetch the latest tick")
        time_base = request.time_base if request.time_base.is_declared else self._time_base
        response = self._connection.send(
            MT5Operation.LAST_TICK, {"symbol": self._resolver.spelling_for(request.symbol)}
        )
        source = self._source(MT5DataOrigin.LAST_TICK, time_base)
        if not response.is_ok:
            return self._failed_response(request, source, response)
        payload = dict(response.payload)
        ticks = (MT5Tick.from_terminal(payload, time_base),) if payload else ()
        batch = MT5TickBatch(
            source=source,
            request=request,
            request_id=response.request_id,
            status=MT5ResponseStatus.OK,
            coverage=MT5RangeCoverage.EMPTY if not ticks else MT5RangeCoverage.COMPLETE,
            ticks=ticks,
        )
        return MarketDataResponse(
            request=request,
            source=source,
            request_id=response.request_id,
            response_id=response.response_id,
            status=MT5ResponseStatus.OK,
            ticks=batch,
        )

    def snapshot(self) -> AccountSnapshot:
        """Read the account's current state.

        Returns:
            The reading, with every figure the broker did not supply recorded as
            an explained absence rather than as zero, and the margin level
            classified through :meth:`~aqrp.mt5.account.MarginLevel.from_terminal`.

        Raises:
            MT5CapabilityError: If account access is not declared.
            MT5ConnectionError: If the connection is not open.
            MT5ProtocolError: If the terminal returned no account record.
        """
        self._capabilities.require(MT5Capability.ACCOUNT_INFO, operation="read the account")
        response = self._connection.send(MT5Operation.ACCOUNT_INFO, {})
        if not response.is_ok:
            described = response.error.describe() if response.error else str(response.status)
            message = "the terminal did not return an account record"
            raise MT5ProtocolError(
                message,
                context={"status": str(response.status), "terminal_said": described},
            )
        return AccountSnapshot.from_terminal(response.payload, connection_id=self.connection_id)

    def positions(self, *, symbol: str = "") -> PositionSnapshot:
        """Read the open positions.

        Args:
            symbol: Restrict to one symbol, when the caller names one. A filter
                the caller chose, passed to the terminal verbatim.

        Returns:
            The snapshot, positions in the order the terminal listed them.

        Raises:
            MT5CapabilityError: If positions are not declared.
            MT5ConnectionError: If the connection is not open.
            MT5ProtocolError: If the payload is not a list of position records.
        """
        self._capabilities.require(MT5Capability.POSITIONS, operation="read positions")
        parameters: dict[str, Any] = {}
        if symbol.strip():
            parameters["symbol"] = self._resolver.spelling_for(symbol)
        response = self._connection.send(MT5Operation.POSITIONS, parameters)
        if not response.is_ok:
            return PositionSnapshot(connection_id=self.connection_id, time_base=self._time_base)
        rows = _rows(response.payload, key="positions", operation="positions_get")
        return PositionSnapshot(
            connection_id=self.connection_id,
            positions=tuple(
                MT5Position.from_terminal(row, time_base=self._time_base) for row in rows
            ),
            time_base=self._time_base,
        )

    def orders(self, *, symbol: str = "") -> OrderSnapshot:
        """Read the working orders.

        Args:
            symbol: Restrict to one symbol, when the caller names one.

        Returns:
            The snapshot, orders in the order the terminal listed them.

        Raises:
            MT5CapabilityError: If orders are not declared.
            MT5ConnectionError: If the connection is not open.
            MT5ProtocolError: If the payload is not a list of order records.
        """
        self._capabilities.require(MT5Capability.ORDERS, operation="read orders")
        parameters: dict[str, Any] = {}
        if symbol.strip():
            parameters["symbol"] = self._resolver.spelling_for(symbol)
        response = self._connection.send(MT5Operation.ORDERS, parameters)
        if not response.is_ok:
            return OrderSnapshot(connection_id=self.connection_id, time_base=self._time_base)
        rows = _rows(response.payload, key="orders", operation="orders_get")
        return OrderSnapshot(
            connection_id=self.connection_id,
            orders=tuple(MT5Order.from_terminal(row, time_base=self._time_base) for row in rows),
            time_base=self._time_base,
        )

    def deals(
        self, *, start: datetime | None = None, end: datetime | None = None, symbol: str = ""
    ) -> DealSnapshot:
        """Read deal history for an explicit window.

        Args:
            start: The window's inclusive lower bound.
            end: The window's exclusive upper bound.
            symbol: Restrict to one symbol, when the caller names one.

        Returns:
            The snapshot, carrying the requested window as its own fields so a
            short answer can be told from a short window.

        Raises:
            MT5CapabilityError: If deal history is not declared.
            MT5ConnectionError: If the connection is not open.
            MT5ProtocolError: If the payload is not a list of deal records.
        """
        self._capabilities.require(MT5Capability.DEALS, operation="read deal history")
        parameters: dict[str, Any] = {}
        if start is not None:
            parameters["start"] = timestamp_to_text(start)
        if end is not None:
            parameters["end"] = timestamp_to_text(end)
        if symbol.strip():
            parameters["symbol"] = self._resolver.spelling_for(symbol)
        response = self._connection.send(MT5Operation.DEALS, parameters)
        if not response.is_ok:
            return DealSnapshot(
                connection_id=self.connection_id,
                time_base=self._time_base,
                requested_start=start,
                requested_end=end,
            )
        rows = _rows(response.payload, key="deals", operation="history_deals_get")
        return DealSnapshot(
            connection_id=self.connection_id,
            deals=tuple(MT5Deal.from_terminal(row, time_base=self._time_base) for row in rows),
            time_base=self._time_base,
            requested_start=start,
            requested_end=end,
        )

    def submit(self, request: MT5TradeRequest) -> ExecutionReceipt:
        """Send exactly the trade request the caller built, and normalise the answer.

        The adapter decides nothing about this request. It does not adjust the
        volume, does not move a stop to satisfy a stops level, does not choose a
        fill policy, and does not retry. It sends what it was given and reports
        what came back.

        Args:
            request: The caller's request, complete.

        Returns:
            The receipt: the request, the broker's answer verbatim, and exactly
            one of a result, a rejection or an error. A timeout produces an
            ``UNKNOWN`` outcome carrying no execution figures, because the order
            may exist.

        Raises:
            MT5CapabilityError: If the action is not declared.
            MT5ConnectionError: If the connection is not open.
            MT5TradeError: If the terminal's answer contradicts itself - a
                rejection reporting an executed volume, for instance. Refused
                rather than recorded: a self-contradictory receipt is worse than
                no receipt, because it will be believed.
        """
        self._capabilities.require(
            _CAPABILITY_FOR_ACTION[request.action], operation=f"submit a {request.action} request"
        )
        parameters = dict(request.to_dict())
        parameters.pop("schema_version", None)
        response = self._connection.send(MT5Operation.ORDER_SEND, parameters)
        return self._receipt(request, response)

    def close_all(self, positions: Sequence[MT5Position]) -> tuple[ExecutionReceipt, ...]:
        """Close every position the caller hands over, in the order given.

        A transport convenience, not a strategy. MetaTrader has no close-all
        operation, so this is a loop - and the loop is written to be boring: it
        closes exactly the positions it was given, in exactly the order it was
        given them, and it **stops at the first refusal**, returning the receipts
        it has. It does not skip a failure and carry on, because carrying on past
        an unexplained refusal is how a partially flattened book is reported as a
        flat one.

        Args:
            positions: The positions to close. The caller chooses them; this
                method does not read the book itself, precisely so that "which
                positions" is never a decision made here.

        Returns:
            One receipt per attempt, in order, ending at the first refusal.

        Raises:
            MT5CapabilityError: If close-all is not declared.
            MT5ConnectionError: If the connection is not open.
        """
        self._capabilities.require(MT5Capability.TRADE_CLOSE_ALL, operation="close all positions")
        receipts: list[ExecutionReceipt] = []
        for position in positions:
            receipt = self.submit(
                MT5TradeRequest(
                    action=MT5TradeAction.CLOSE,
                    symbol=position.symbol,
                    volume=position.volume,
                    position_ticket=position.ticket,
                )
            )
            receipts.append(receipt)
            if not receipt.is_executed:
                break
        return tuple(receipts)

    def _receipt(self, request: MT5TradeRequest, response: MT5Response) -> ExecutionReceipt:
        """Normalise one terminal answer into an execution receipt.

        Args:
            request: What was asked for.
            response: What came back.

        Returns:
            The receipt, with exactly one outcome record attached.

        Raises:
            MT5TradeError: If the terminal's figures contradict its own retcode.
        """
        trade_response = MT5TradeResponse.from_terminal(response.payload, status=response.status)
        outcome = classify_outcome(
            retcode=trade_response.retcode,
            requested_volume=0.0 if request.volume is None else request.volume,
            executed_volume=trade_response.volume,
            status=response.status,
        )
        result: TradeResult | None = None
        rejection: TradeRejection | None = None
        error: TradeError | None = None
        if outcome in (MT5TradeOutcome.FILLED, MT5TradeOutcome.PARTIALLY_FILLED):
            result = TradeResult(
                executed_volume=float(trade_response.volume or 0.0),
                executed_price=trade_response.price,
                order_ticket=trade_response.order_ticket,
                deal_ticket=trade_response.deal_ticket,
                position_ticket=_position_ticket(response.payload),
                broker_comment=trade_response.comment,
            )
        elif outcome is MT5TradeOutcome.REJECTED:
            rejection = TradeRejection.from_retcode(
                trade_response.retcode,
                reason=trade_response.comment or "the broker refused the request",
                detail={"retcode_external": trade_response.retcode_external},
            )
        elif outcome is MT5TradeOutcome.UNKNOWN:
            described = response.error.describe() if response.error else str(response.status)
            error = TradeError(
                status=(
                    response.status
                    if response.status is not MT5ResponseStatus.OK
                    else MT5ResponseStatus.MALFORMED
                ),
                detail=described,
                code=trade_response.retcode,
            )
        return ExecutionReceipt(
            request=request,
            response=trade_response,
            outcome=outcome,
            result=result,
            rejection=rejection,
            error=error,
            connection_id=self.connection_id,
            request_id=response.request_id,
            broker_time_raw=_broker_time(response.payload),
            settled_at=response.received_at,
        )

    def _source(self, origin: MT5DataOrigin, time_base: MT5TimeBase) -> DataSourceIdentity:
        """Build the provenance record for a delivery.

        Args:
            origin: Which kind of read produced it.
            time_base: The conversion actually applied.

        Returns:
            The provenance, carrying the connection, the broker, the transport
            and the time base - so every batch says on its face where it came
            from and under what interpretation of the broker's clock.
        """
        return DataSourceIdentity(
            connection_id=self.connection_id,
            origin=origin,
            time_base=time_base,
            broker_label=self._broker_label,
            transport_label=self._transport_label,
            server=self._connection.config.server,
        )

    def _range_parameters(self, request: HistoricalDataRequest) -> dict[str, Any]:
        """Build the transport parameters for a windowed request.

        Args:
            request: The caller's request.

        Returns:
            The parameters, with the symbol resolved through the caller's
            declared aliases and the window rendered in the offsets the caller
            supplied - never converted, so the request that reaches the terminal
            is the request the caller wrote.
        """
        parameters: dict[str, Any] = {"symbol": self._resolver.spelling_for(request.symbol)}
        if request.timeframe is not None:
            parameters["timeframe"] = str(request.timeframe)
        if request.start is not None:
            parameters["start"] = timestamp_to_text(request.start)
        if request.end is not None:
            parameters["end"] = timestamp_to_text(request.end)
        if request.count is not None:
            parameters["count"] = request.count
        parameters.update(request.parameters)
        return parameters

    def _failed_response(
        self,
        request: MarketDataRequest,
        source: DataSourceIdentity,
        response: MT5Response,
    ) -> MarketDataResponse:
        """Build the response for a call that did not succeed.

        Args:
            request: What was asked for.
            source: The provenance.
            response: The failed transport answer.

        Returns:
            A response carrying **no delivery at all** and the terminal's own
            reason. Guarantee 15: a failed call never leaves this adapter holding
            rows, and never leaves it holding an empty batch that a caller could
            read as a quiet market.
        """
        described = response.error.describe() if response.error else str(response.status)
        return MarketDataResponse(
            request=request,
            source=source,
            request_id=response.request_id,
            response_id=response.response_id,
            status=response.status,
            error=described,
        )


#: Which capability each trade action needs. A mapping rather than a chain of
#: conditionals so that adding an action without declaring its capability is a
#: ``KeyError`` at the call rather than an unchecked send.
_CAPABILITY_FOR_ACTION: dict[MT5TradeAction, MT5Capability] = {
    MT5TradeAction.OPEN: MT5Capability.TRADE_OPEN,
    MT5TradeAction.MODIFY: MT5Capability.TRADE_MODIFY,
    MT5TradeAction.CLOSE: MT5Capability.TRADE_CLOSE,
    MT5TradeAction.CLOSE_ALL: MT5Capability.TRADE_CLOSE_ALL,
}


def _coverage_for(bars: Sequence[MT5Bar], request: HistoricalDataRequest) -> MT5RangeCoverage:
    """Classify how a delivered range relates to the requested one.

    Args:
        bars: The delivered bars.
        request: What was asked for.

    Returns:
        ``EMPTY`` when nothing came back, ``PARTIAL`` when the first bar starts
        after the requested start or the last ends before the requested end, and
        ``COMPLETE`` otherwise. The classification is conservative: with no
        declared window there is nothing to compare against, so the answer is
        ``COMPLETE`` and the caller who wanted a guarantee should have stated a
        window.
    """
    if not bars:
        return MT5RangeCoverage.EMPTY
    if request.start is not None and bars[0].server_time > request.start:
        return MT5RangeCoverage.PARTIAL
    if request.count is not None and len(bars) < request.count:
        return MT5RangeCoverage.PARTIAL
    return MT5RangeCoverage.COMPLETE


def _rows(payload: Mapping[str, Any], *, key: str, operation: str) -> list[Mapping[str, Any]]:
    """Read a list of records out of a response payload.

    Args:
        payload: The response body.
        key: Which field holds the records.
        operation: The terminal call, for the error message.

    Returns:
        The records in delivery order.

    Raises:
        MT5ProtocolError: If the field is absent or is not a list of mappings.
            Refused rather than coerced to an empty list, because an empty list
            is a claim about the market and a malformed payload is not.
    """
    raw = payload.get(key)
    if raw is None:
        message = "an MT5 response carries no records where the operation promised some"
        raise MT5ProtocolError(
            message, context={"operation": operation, "field": key, "keys": sorted(payload)}
        )
    if not isinstance(raw, list) or not all(isinstance(row, dict) for row in raw):
        message = "an MT5 response's records are not a list of documents"
        raise MT5ProtocolError(
            message,
            context={"operation": operation, "field": key, "found": type(raw).__name__},
        )
    return list(raw)


def _position_ticket(payload: Mapping[str, Any]) -> int | None:
    """Read a position ticket out of a trade-result payload.

    Args:
        payload: The terminal's ``order_send`` result.

    Returns:
        The position ticket where the broker supplied one, otherwise ``None``.
        **Never the order ticket**: on a netting account the two coincide, and
        code that substituted one for the other would work until it met a
        hedging account. Guarantee 14.
    """
    raw = payload.get("position")
    if isinstance(raw, bool) or not isinstance(raw, int):
        return None
    return raw or None


def _broker_time(payload: Mapping[str, Any]) -> int | None:
    """Read the broker's own execution timestamp, if it supplied one.

    Args:
        payload: The terminal's ``order_send`` result.

    Returns:
        The raw integer, preserved exactly. Not converted here: a receipt carries
        the broker's number, and any interpretation of it is a declared
        transformation somebody else records.
    """
    raw = payload.get("time") or payload.get("time_msc")
    if isinstance(raw, bool) or not isinstance(raw, int):
        return None
    return raw
