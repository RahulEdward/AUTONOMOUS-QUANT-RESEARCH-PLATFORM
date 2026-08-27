"""Bars and ticks: what was asked for, what came back, and where it came from.

This module holds the platform's answer to guarantees 7 through 9 and 15, and
the data requirements that go with them. It is built around four separations that
a careless connector collapses:

**Raw value against resolved instant.** Every bar and every tick carries the
broker's own integer *and* the instant it was resolved to, plus the
:class:`~aqrp.mt5.serialization.MT5TimeBase` that resolved it. A reader who
disagrees with a declared server offset can recompute; a reader handed only a
``datetime`` cannot. Guarantee 8.

**Requested range against returned range.** A request declares a window; a batch
records what actually came back, and an
:class:`~aqrp.mt5.enums.MT5RangeCoverage` saying how the two relate. "The broker
has nothing before 2019" and "the broker truncated the answer" are invisible in
the bars themselves and are the difference between a fact about the market and an
artefact of the call.

**Delivered order against sorted order.** Batches are never sorted. Duplicates
are never dropped, gaps are never filled, and nothing is resampled unless a
caller explicitly asks a resampler to do it - which is Module 009's job, not
this one's. Defects are *reported*, as
:class:`~aqrp.mt5.enums.MT5SeriesDefect` members, and repairing them is a
decision left to whoever can be asked why they made it.

**A failed call against an empty market.** A response that failed carries no rows
and declares ``NOT_RETURNED``; a call that succeeded against a holiday carries no
rows and declares ``EMPTY``. Guarantee 15 rests on this pair never merging, and
:func:`~aqrp.mt5.guard.check_data_is_not_fabricated` enforces it at construction.

**On the ``MT5`` prefix.** :class:`MT5Bar` and :class:`MT5Tick` carry it because
:class:`aqrp.domain.market_data.Bar` and :class:`aqrp.domain.market_data.Tick`
already exist and are the platform's own. These are not those: a domain ``Bar``
is a validated OHLC interval in UTC with no broker in it, and one of these is
what a particular terminal delivered, including the parts that are not valid.
Converting one into the other is a deliberate step -
:meth:`MT5Bar.to_domain_bar` - and it is the caller's, because it is the moment
the broker's clock is reinterpreted as the platform's.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from aqrp.domain.market_data import Bar as DomainBar
from aqrp.mt5.enums import (
    MT5DataOrigin,
    MT5RangeCoverage,
    MT5ResponseStatus,
    MT5SeriesDefect,
)
from aqrp.mt5.errors import MT5DataError, MT5SpecError
from aqrp.mt5.guard import check_data_is_not_fabricated
from aqrp.mt5.identity import batch_identity, data_source_identity
from aqrp.mt5.serialization import (
    MT5TimeBase,
    field_documents,
    field_int,
    field_mapping,
    field_number,
    field_str,
    read_schema_version,
    require_text,
    sorted_mapping,
    stamp,
    timestamp_from_text,
    timestamp_to_text,
)

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

    from aqrp.domain.timeframe import Timeframe

__all__ = [
    "DataSourceIdentity",
    "HistoricalDataRequest",
    "MT5Bar",
    "MT5BarBatch",
    "MT5DataSource",
    "MT5Tick",
    "MT5TickBatch",
    "MarketDataRequest",
    "MarketDataResponse",
]


@dataclass(frozen=True, slots=True, kw_only=True)
class DataSourceIdentity:
    """Where a batch of market data actually came from.

    Provenance, carried on every response. Two batches of identical numbers from
    two origins are not the same evidence: bars assembled by polling a live
    terminal have a revision history that stored history does not, and a study
    mixing them without saying so cannot be replicated.

    Attributes:
        connection_id: The session the data came through.
        origin: Which kind of read produced it.
        time_base: The declared conversion from the broker's raw values.
        broker_label: The caller's name for the broker or feed.
        transport_label: The caller's name for the transport - which is what
            distinguishes a live terminal read from a replayed capture.
        server: The broker's trade server name.
        note: Anything else worth recording about where this came from.

    Raises:
        MT5SpecError: If the connection identity is blank.

    Example:
        >>> source = DataSourceIdentity(connection_id="mc-1", broker_label="demo")
        >>> source.source_id.startswith("ms-")
        True
    """

    connection_id: str
    origin: MT5DataOrigin = MT5DataOrigin.HISTORICAL_BARS
    time_base: MT5TimeBase = field(default_factory=MT5TimeBase)
    broker_label: str = ""
    transport_label: str = ""
    server: str = ""
    note: str = ""

    def __post_init__(self) -> None:
        """Normalise the labels and refuse a source with no connection.

        Raises:
            MT5SpecError: If the connection identity is blank. A batch whose
                provenance names no session is a batch nobody can attribute.
        """
        object.__setattr__(
            self,
            "connection_id",
            require_text(
                self.connection_id, field="connection_id", subject="a data source identity"
            ),
        )
        object.__setattr__(self, "broker_label", self.broker_label.strip())
        object.__setattr__(self, "transport_label", self.transport_label.strip())
        object.__setattr__(self, "server", self.server.strip())
        object.__setattr__(self, "note", self.note.strip())

    @property
    def source_id(self) -> str:
        """Return this source's ``ms-`` identity.

        Returns:
            The identifier, derived from the connection, the origin and the
            declared time base. The time base is inside it on purpose: two
            batches of otherwise identical bars read under two different declared
            server offsets are different evidence.

        Raises:
            MT5SpecError: If the payload cannot be canonically serialised.
        """
        return data_source_identity(
            connection_id=self.connection_id,
            origin=str(self.origin),
            time_base=self.time_base.to_dict(),
            broker_label=self.broker_label,
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this provenance record.

        Returns:
            The record, schema-stamped, with its identity included.
        """
        return stamp(
            {
                "connection_id": self.connection_id,
                "origin": str(self.origin),
                "time_base": self.time_base.to_dict(),
                "broker_label": self.broker_label,
                "transport_label": self.transport_label,
                "server": self.server,
                "note": self.note,
                "source_id": self.source_id,
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> DataSourceIdentity:
        """Rebuild a provenance record from its canonical mapping.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The record.

        Raises:
            MT5SpecError: If the schema version is unsupported or the origin is
                not one this build knows.
        """
        read_schema_version(payload, record="mt5 data source identity")
        origin_text = field_str(payload, "origin")
        try:
            origin = MT5DataOrigin(origin_text)
        except ValueError as exc:
            message = "a stored MT5 data origin is not known to this build"
            raise MT5SpecError(message, context={"found": origin_text}) from exc
        return cls(
            connection_id=field_str(payload, "connection_id"),
            origin=origin,
            time_base=MT5TimeBase.from_dict(field_mapping(payload, "time_base")),
            broker_label=field_str(payload, "broker_label"),
            transport_label=field_str(payload, "transport_label"),
            server=field_str(payload, "server"),
            note=field_str(payload, "note"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class MT5Bar:
    """One bar exactly as a MetaTrader terminal delivered it.

    Not a :class:`aqrp.domain.market_data.Bar`. That type is a validated OHLC
    interval in UTC; this one is a record of what arrived, including the parts
    that may not be valid. A terminal that delivers a bar whose close sits outside
    its range has delivered something the platform must be able to *store and
    report*, and a type that refused to hold it would force the connector to
    either discard the evidence or crash on it.

    Attributes:
        time_raw: The broker's own integer, exactly as delivered. Never
            recomputed and never dropped.
        server_time: ``time_raw`` resolved under the batch's declared time base.
            Carries the declared offset - it is *not* converted to UTC here.
        open: The opening price.
        high: The highest price.
        low: The lowest price.
        close: The closing price.
        tick_volume: The number of price changes in the interval. Present on
            essentially every feed.
        real_volume: Exchange volume. ``None`` where the feed does not carry it,
            which is most retail forex - and ``None`` rather than ``0``, because
            zero volume is a claim about the market.
        spread: The spread in points at the bar, if reported.

    Raises:
        MT5SpecError: If any price is not a number.

    Example:
        >>> base = MT5TimeBase(server_utc_offset_minutes=0)
        >>> bar = MT5Bar.from_terminal(
        ...     {"time": 1754179200, "open": 1.0, "high": 1.2, "low": 0.9, "close": 1.1},
        ...     time_base=base,
        ... )
        >>> bar.time_raw
        1754179200
        >>> bar.server_time.isoformat()
        '2025-08-03T00:00:00+00:00'
        >>> bar.is_ohlc_consistent
        True
    """

    time_raw: int
    server_time: datetime
    open: float
    high: float
    low: float
    close: float
    tick_volume: int | None = None
    real_volume: int | None = None
    spread: int | None = None

    @property
    def is_ohlc_consistent(self) -> bool:
        """Return whether the four prices satisfy the OHLC relationships.

        Returns:
            ``True`` when high is the highest and low is the lowest. A bar that
            fails this is still a bar this record holds - the check reports, and
            :meth:`to_domain_bar` is where the platform refuses.
        """
        return self.low <= min(self.open, self.close) and self.high >= max(self.open, self.close)

    def to_domain_bar(self) -> DomainBar:
        """Convert to the platform's own bar, in UTC.

        The one place the broker's clock becomes the platform's, and a deliberate
        step rather than an implicit one. Everything upstream of this call speaks
        in server time and can say so; everything downstream speaks in UTC. A
        connector that returned domain bars directly would have made this
        conversion silently, for every bar, with the offset it happened to have.

        Returns:
            The domain bar, its timestamp converted to UTC from whatever offset
            :attr:`server_time` carries.

        Raises:
            DataIntegrityError: If the OHLC relationships do not hold. Raised by
                the domain model, not caught here: a bar the platform cannot
                represent must not become one that looks like it could.
            ValidationError: If the resolved instant is naive, which happens only
                for a record built by hand.
        """
        return DomainBar(
            timestamp=self.server_time,
            open=self.open,
            high=self.high,
            low=self.low,
            close=self.close,
            volume=float(self.real_volume if self.real_volume is not None else 0.0),
        )

    @classmethod
    def from_terminal(cls, payload: Mapping[str, Any], *, time_base: MT5TimeBase) -> MT5Bar:
        """Normalise one terminal rate record into a bar.

        Args:
            payload: The terminal's fields - ``time``, ``open``, ``high``,
                ``low``, ``close``, ``tick_volume``, ``real_volume``, ``spread``.
            time_base: The declared conversion. Applied and recorded; never
                guessed.

        Returns:
            The bar, carrying both the raw integer and the resolved instant.

        Raises:
            MT5SpecError: If a required price is absent, or the raw time is not
                an integer.
        """
        raw = payload.get("time")
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            message = "an MT5 rate record carries no usable raw time"
            raise MT5SpecError(message, context={"found": repr(raw)})
        raw_int = int(raw)
        return cls(
            time_raw=raw_int,
            server_time=time_base.resolve(raw_int),
            open=_price(payload, "open"),
            high=_price(payload, "high"),
            low=_price(payload, "low"),
            close=_price(payload, "close"),
            tick_volume=field_int(payload, "tick_volume"),
            real_volume=field_int(payload, "real_volume"),
            spread=field_int(payload, "spread"),
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this bar.

        Returns:
            The bar. The raw integer and the resolved instant are both present,
            and the instant is rendered with the offset it carries rather than
            converted to UTC.
        """
        return {
            "time_raw": self.time_raw,
            "server_time": timestamp_to_text(self.server_time),
            "open": self.open,
            "high": self.high,
            "low": self.low,
            "close": self.close,
            "tick_volume": self.tick_volume,
            "real_volume": self.real_volume,
            "spread": self.spread,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MT5Bar:
        """Rebuild a bar from its canonical mapping.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The bar.

        Raises:
            MT5SpecError: If a field is absent or malformed.
        """
        raw = field_int(payload, "time_raw")
        if raw is None:
            message = "a stored MT5 bar carries no raw time"
            raise MT5SpecError(message, context={"keys": sorted(payload)})
        return cls(
            time_raw=raw,
            server_time=timestamp_from_text(field_str(payload, "server_time"), field="server_time"),
            open=_price(payload, "open"),
            high=_price(payload, "high"),
            low=_price(payload, "low"),
            close=_price(payload, "close"),
            tick_volume=field_int(payload, "tick_volume"),
            real_volume=field_int(payload, "real_volume"),
            spread=field_int(payload, "spread"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class MT5Tick:
    """One tick exactly as a MetaTrader terminal delivered it.

    Attributes:
        time_raw: The broker's own integer, exactly as delivered.
        server_time: ``time_raw`` resolved under the declared time base.
        bid: The bid price. ``None`` where the tick carried none.
        ask: The ask price. ``None`` where the tick carried none.
        last: The last traded price, where the feed reports one.
        volume: The volume attached to the tick, where the feed reports one.
        flags: MetaTrader's own tick flags integer, preserved verbatim. It says
            which of bid, ask and last actually changed, and a tick record
            without it cannot distinguish a repeated quote from a new one.

    Example:
        >>> base = MT5TimeBase(server_utc_offset_minutes=0)
        >>> tick = MT5Tick.from_terminal({"time": 1754179200, "bid": 1.0, "ask": 1.1}, base)
        >>> tick.spread
        0.10000000000000009
        >>> MT5Tick.from_terminal({"time": 1754179200, "bid": 1.0}, base).spread is None
        True
    """

    time_raw: int
    server_time: datetime
    bid: float | None = None
    ask: float | None = None
    last: float | None = None
    volume: float | None = None
    flags: int | None = None

    @property
    def spread(self) -> float | None:
        """Return the bid-ask spread, when both sides are present.

        Returns:
            ``ask - bid``, or ``None`` when either side is absent. ``None``
            rather than zero: a one-sided quote is not a zero spread, and a
            cost model reading zero would price a trade as free.
        """
        if self.bid is None or self.ask is None:
            return None
        return self.ask - self.bid

    @classmethod
    def from_terminal(cls, payload: Mapping[str, Any], time_base: MT5TimeBase) -> MT5Tick:
        """Normalise one terminal tick record into a tick.

        Args:
            payload: The terminal's fields.
            time_base: The declared conversion.

        Returns:
            The tick, carrying both the raw integer and the resolved instant.

        Raises:
            MT5SpecError: If the raw time is absent or is not a number.
        """
        raw = payload.get("time_msc", payload.get("time"))
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            message = "an MT5 tick record carries no usable raw time"
            raise MT5SpecError(message, context={"found": repr(raw)})
        raw_int = int(raw)
        return cls(
            time_raw=raw_int,
            server_time=time_base.resolve(raw_int),
            bid=field_number(payload, "bid"),
            ask=field_number(payload, "ask"),
            last=field_number(payload, "last"),
            volume=field_number(payload, "volume"),
            flags=field_int(payload, "flags"),
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this tick.

        Returns:
            The tick, with the raw integer and the resolved instant both present.
        """
        return {
            "time_raw": self.time_raw,
            "server_time": timestamp_to_text(self.server_time),
            "bid": self.bid,
            "ask": self.ask,
            "last": self.last,
            "volume": self.volume,
            "flags": self.flags,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MT5Tick:
        """Rebuild a tick from its canonical mapping.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The tick.

        Raises:
            MT5SpecError: If a field is absent or malformed.
        """
        raw = field_int(payload, "time_raw")
        if raw is None:
            message = "a stored MT5 tick carries no raw time"
            raise MT5SpecError(message, context={"keys": sorted(payload)})
        return cls(
            time_raw=raw,
            server_time=timestamp_from_text(field_str(payload, "server_time"), field="server_time"),
            bid=field_number(payload, "bid"),
            ask=field_number(payload, "ask"),
            last=field_number(payload, "last"),
            volume=field_number(payload, "volume"),
            flags=field_int(payload, "flags"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class MarketDataRequest:
    """What a caller asked a terminal for, stated explicitly and in full.

    The base request: a symbol, an origin, and the context that makes the answer
    attributable. :class:`HistoricalDataRequest` adds the window.

    Attributes:
        symbol: The broker's spelling. Required.
        origin: Which kind of read is being asked for. Declared by the caller
            rather than inferred, so a replayed capture can never be recorded as
            a live read.
        time_base: How the broker's raw values are to be interpreted. Part of the
            request, because it is a decision the caller makes and must own.
        count: How many rows to return, for the origins that are addressed by
            count rather than by range.
        parameters: Anything else the transport needs, canonically sorted.

    Raises:
        MT5SpecError: If the symbol is blank or the count is not positive.

    Example:
        >>> request = MarketDataRequest(symbol="EURUSD", count=100)
        >>> request.symbol
        'EURUSD'
    """

    symbol: str
    origin: MT5DataOrigin = MT5DataOrigin.HISTORICAL_BARS
    time_base: MT5TimeBase = field(default_factory=MT5TimeBase)
    count: int | None = None
    parameters: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Normalise the symbol and refuse an impossible count.

        Raises:
            MT5SpecError: If the symbol is blank or the count is not positive.
        """
        object.__setattr__(
            self,
            "symbol",
            require_text(self.symbol, field="symbol", subject="a market data request"),
        )
        if self.count is not None and self.count <= 0:
            message = "a market data request's count must be positive"
            raise MT5SpecError(message, context={"symbol": self.symbol, "count": self.count})
        object.__setattr__(self, "parameters", sorted_mapping(dict(self.parameters)))

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this request.

        Returns:
            The request, schema-stamped.
        """
        return stamp(
            {
                "symbol": self.symbol,
                "origin": str(self.origin),
                "time_base": self.time_base.to_dict(),
                "count": self.count,
                "parameters": dict(self.parameters),
            }
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class HistoricalDataRequest(MarketDataRequest):
    """A request for a window of history, with the window stated explicitly.

    Attributes:
        timeframe: The bar interval. ``None`` for a tick request, which has no
            timeframe - and ``None`` rather than a default, because a defaulted
            timeframe is a study silently run at a resolution nobody chose.
        start: The inclusive lower bound of the requested window.
        end: The exclusive upper bound. Half-open, matching
            :class:`aqrp.ports.market_data.BarRepository`, so consecutive
            requests tile a period exactly once.
        require_data: Whether an empty answer from a working broker is an error.
            Default ``False``, because a market holiday is not a failure; set by
            a caller who knows the window should contain something.

    Raises:
        MT5SpecError: If either bound is naive, or the window is inverted or
            empty.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.domain.timeframe import Timeframe
        >>> request = HistoricalDataRequest(
        ...     symbol="EURUSD",
        ...     timeframe=Timeframe.parse("M15"),
        ...     start=datetime(2026, 1, 1, tzinfo=UTC),
        ...     end=datetime(2026, 1, 2, tzinfo=UTC),
        ... )
        >>> request.timeframe_text
        '15m'
    """

    timeframe: Timeframe | None = None
    start: datetime | None = None
    end: datetime | None = None
    require_data: bool = False

    def __post_init__(self) -> None:
        """Validate the window as well as the base request.

        Raises:
            MT5SpecError: If a bound is naive, or the window is inverted or
                empty. Naive bounds are refused rather than assumed UTC: a naive
                bound against a broker running at UTC+3 silently shifts the whole
                window, which is the failure guarantee 8 is about.
        """
        MarketDataRequest.__post_init__(self)
        for name, bound in (("start", self.start), ("end", self.end)):
            if bound is not None and bound.tzinfo is None:
                message = "a historical data request's bounds must be timezone-aware"
                raise MT5SpecError(message, context={"symbol": self.symbol, "field": name})
        if self.start is not None and self.end is not None and self.start >= self.end:
            message = "a historical data request's window is empty or inverted"
            raise MT5SpecError(
                message,
                context={
                    "symbol": self.symbol,
                    "start": self.start.isoformat(),
                    "end": self.end.isoformat(),
                },
            )

    @property
    def timeframe_text(self) -> str:
        """Return the timeframe's canonical text, or ``""`` for a tick request.

        Returns:
            The canonical spelling, which is what reaches every identity, so a
            request written ``H4`` and one written ``4h`` fingerprint alike.
        """
        return "" if self.timeframe is None else str(self.timeframe)

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this request.

        Returns:
            The request, schema-stamped, with the window rendered in the offsets
            the caller supplied.
        """
        return stamp(
            {
                **MarketDataRequest.to_dict(self),
                "timeframe": self.timeframe_text,
                "start": None if self.start is None else timestamp_to_text(self.start),
                "end": None if self.end is None else timestamp_to_text(self.end),
                "require_data": self.require_data,
            }
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class MT5BarBatch:
    """One delivery of bars, with everything needed to judge it.

    Attributes:
        source: Where the bars came from.
        request: What was asked for.
        request_id: The transport request that produced them.
        status: How the underlying round trip ended.
        coverage: How the returned range relates to the requested one.
        bars: The bars, **in the order they were delivered**. Never sorted, never
            de-duplicated, never gap-filled.
        defects: What was observed about the series. Reported, never repaired.

    Raises:
        MT5DataError: If the delivery is one a failed call could not have
            produced, or if it declares a coverage its contents contradict.

    Example:
        >>> from datetime import UTC, datetime
        >>> base = MT5TimeBase(server_utc_offset_minutes=0)
        >>> bar = MT5Bar.from_terminal(
        ...     {"time": 1754179200, "open": 1.0, "high": 1.2, "low": 0.9, "close": 1.1},
        ...     time_base=base,
        ... )
        >>> batch = MT5BarBatch(
        ...     source=DataSourceIdentity(connection_id="mc-1"),
        ...     request=MarketDataRequest(symbol="EURUSD"),
        ...     request_id="mq-1",
        ...     coverage=MT5RangeCoverage.COMPLETE,
        ...     bars=(bar,),
        ... )
        >>> batch.count
        1
        >>> batch.batch_id.startswith("mb-")
        True
    """

    source: DataSourceIdentity
    request: MarketDataRequest
    request_id: str = ""
    status: MT5ResponseStatus = MT5ResponseStatus.OK
    coverage: MT5RangeCoverage = MT5RangeCoverage.COMPLETE
    bars: tuple[MT5Bar, ...] = ()
    defects: tuple[MT5SeriesDefect, ...] = ()

    def __post_init__(self) -> None:
        """Refuse a delivery that a failed call could not have produced.

        Raises:
            MT5DataError: If a failed call carries bars, if a successful call
                declares ``NOT_RETURNED``, or if the declared coverage
                contradicts the contents.
        """
        object.__setattr__(self, "bars", tuple(self.bars))
        object.__setattr__(self, "defects", tuple(self.defects))
        check_data_is_not_fabricated(
            status=self.status,
            coverage=self.coverage,
            row_count=len(self.bars),
            subject="an MT5 bar batch",
        )

    @property
    def count(self) -> int:
        """Return how many bars were delivered."""
        return len(self.bars)

    @property
    def returned_start(self) -> datetime | None:
        """Return the first delivered bar's server time.

        Returns:
            The first bar's instant, or ``None`` for an empty delivery. The
            *first delivered*, not the earliest: a feed that delivered bars out
            of order delivered them out of order, and this record says so.
        """
        return self.bars[0].server_time if self.bars else None

    @property
    def returned_end(self) -> datetime | None:
        """Return the last delivered bar's server time.

        Returns:
            The last bar's instant, or ``None`` for an empty delivery.
        """
        return self.bars[-1].server_time if self.bars else None

    @property
    def batch_id(self) -> str:
        """Return this delivery's ``mb-`` identity.

        Returns:
            The identifier, derived from the source, the symbol, the timeframe,
            the request and every bar **in delivery order**. Guarantee 7: the
            same explicit request against the same broker state fingerprints the
            same, and a delivery whose order differed fingerprints differently.

        Raises:
            MT5SpecError: If the rows cannot be canonically serialised.
        """
        timeframe = getattr(self.request, "timeframe_text", "")
        return batch_identity(
            source_id=self.source.source_id,
            symbol=self.request.symbol,
            timeframe=str(timeframe),
            request_id=self.request_id,
            rows=[bar.to_dict() for bar in self.bars],
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this delivery.

        Returns:
            The batch, schema-stamped, with the requested and returned ranges as
            separate fields so a reader never has to infer one from the other.
        """
        return stamp(
            {
                "source": self.source.to_dict(),
                "request": self.request.to_dict(),
                "request_id": self.request_id,
                "status": str(self.status),
                "coverage": str(self.coverage),
                "count": self.count,
                "returned_start": (
                    None if self.returned_start is None else timestamp_to_text(self.returned_start)
                ),
                "returned_end": (
                    None if self.returned_end is None else timestamp_to_text(self.returned_end)
                ),
                "defects": [str(defect) for defect in self.defects],
                "bars": [bar.to_dict() for bar in self.bars],
                "batch_id": self.batch_id,
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MT5BarBatch:
        """Rebuild a delivery from its canonical mapping.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The batch.

        Raises:
            MT5SpecError: If the schema version is unsupported or a field is
                malformed.
            MT5DataError: If the stored batch contradicts itself.
        """
        read_schema_version(payload, record="mt5 bar batch")
        stored_request = field_mapping(payload, "request")
        return cls(
            source=DataSourceIdentity.from_dict(field_mapping(payload, "source")),
            request=MarketDataRequest(
                symbol=field_str(stored_request, "symbol"),
                time_base=MT5TimeBase.from_dict(field_mapping(stored_request, "time_base")),
                count=field_int(stored_request, "count"),
                parameters=field_mapping(stored_request, "parameters"),
            ),
            request_id=field_str(payload, "request_id"),
            status=_status(field_str(payload, "status")),
            coverage=_coverage(field_str(payload, "coverage")),
            bars=tuple(MT5Bar.from_dict(row) for row in field_documents(payload, "bars")),
            defects=tuple(_defect(name) for name in payload.get("defects", [])),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class MT5TickBatch:
    """One delivery of ticks, with the same guarantees as a bar batch.

    Attributes:
        source: Where the ticks came from.
        request: What was asked for.
        request_id: The transport request that produced them.
        status: How the underlying round trip ended.
        coverage: How the returned range relates to the requested one.
        ticks: The ticks, in the order they were delivered.
        defects: What was observed about the series.

    Raises:
        MT5DataError: If the delivery is one a failed call could not have
            produced.
    """

    source: DataSourceIdentity
    request: MarketDataRequest
    request_id: str = ""
    status: MT5ResponseStatus = MT5ResponseStatus.OK
    coverage: MT5RangeCoverage = MT5RangeCoverage.COMPLETE
    ticks: tuple[MT5Tick, ...] = ()
    defects: tuple[MT5SeriesDefect, ...] = ()

    def __post_init__(self) -> None:
        """Refuse a delivery that a failed call could not have produced.

        Raises:
            MT5DataError: If a failed call carries ticks, or the declared
                coverage contradicts the contents.
        """
        object.__setattr__(self, "ticks", tuple(self.ticks))
        object.__setattr__(self, "defects", tuple(self.defects))
        check_data_is_not_fabricated(
            status=self.status,
            coverage=self.coverage,
            row_count=len(self.ticks),
            subject="an MT5 tick batch",
        )

    @property
    def count(self) -> int:
        """Return how many ticks were delivered."""
        return len(self.ticks)

    @property
    def batch_id(self) -> str:
        """Return this delivery's ``mb-`` identity.

        Returns:
            The identifier, derived from the source, the symbol, the request and
            every tick in delivery order. The timeframe component is empty: a
            tick has no timeframe, and defaulting one would make two different
            requests fingerprint alike.

        Raises:
            MT5SpecError: If the rows cannot be canonically serialised.
        """
        return batch_identity(
            source_id=self.source.source_id,
            symbol=self.request.symbol,
            timeframe="",
            request_id=self.request_id,
            rows=[tick.to_dict() for tick in self.ticks],
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this delivery.

        Returns:
            The batch, schema-stamped.
        """
        return stamp(
            {
                "source": self.source.to_dict(),
                "request": self.request.to_dict(),
                "request_id": self.request_id,
                "status": str(self.status),
                "coverage": str(self.coverage),
                "count": self.count,
                "defects": [str(defect) for defect in self.defects],
                "ticks": [tick.to_dict() for tick in self.ticks],
                "batch_id": self.batch_id,
            }
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class MarketDataResponse:
    """A batch, its provenance, and what the caller asked for - in one record.

    The value a caller receives. It holds the request and the delivery together
    on purpose: guarantee 7 is about a *pair*, and a batch handed over without
    the request that produced it cannot be replayed, compared or audited.

    Attributes:
        request: What was asked for.
        source: Where the answer came from.
        request_id: The transport request identity.
        response_id: The transport response identity.
        status: How the round trip ended.
        bars: The bar delivery, when one was asked for.
        ticks: The tick delivery, when one was asked for.
        error: What the terminal said, when it failed. Present exactly when the
            status is not ``OK``.

    Raises:
        MT5DataError: If the response holds neither delivery, or holds both, or
            if a failed response carries data.

    Example:
        >>> response = MarketDataResponse(
        ...     request=MarketDataRequest(symbol="EURUSD"),
        ...     source=DataSourceIdentity(connection_id="mc-1"),
        ...     status=MT5ResponseStatus.TIMEOUT,
        ...     error="the terminal did not answer",
        ... )
        >>> response.is_ok
        False
        >>> response.row_count
        0
    """

    request: MarketDataRequest
    source: DataSourceIdentity
    request_id: str = ""
    response_id: str = ""
    status: MT5ResponseStatus = MT5ResponseStatus.OK
    bars: MT5BarBatch | None = None
    ticks: MT5TickBatch | None = None
    error: str = ""

    def __post_init__(self) -> None:
        """Refuse a response that carries the wrong thing for its status.

        Raises:
            MT5DataError: If a successful response carries no delivery, if it
                carries both, or if a failed one carries data at all. The last is
                guarantee 15 at the response level: a connection failure must
                never leave the module carrying rows.
        """
        object.__setattr__(self, "error", self.error.strip())
        if self.bars is not None and self.ticks is not None:
            message = "a market data response carries both a bar batch and a tick batch"
            raise MT5DataError(message, context={"symbol": self.request.symbol})
        if self.status is MT5ResponseStatus.OK:
            if self.bars is None and self.ticks is None:
                message = "a successful market data response carries no delivery"
                raise MT5DataError(message, context={"symbol": self.request.symbol})
            return
        if self.bars is not None or self.ticks is not None:
            message = "a failed market data response carries a delivery"
            raise MT5DataError(
                message,
                context={"symbol": self.request.symbol, "status": str(self.status)},
            )
        if not self.error:
            message = "a failed market data response states no reason"
            raise MT5DataError(
                message,
                context={"symbol": self.request.symbol, "status": str(self.status)},
            )

    @property
    def is_ok(self) -> bool:
        """Return whether the round trip succeeded.

        Returns:
            ``True`` only for ``OK``. A ``TIMEOUT`` is not a failure and is not a
            success; callers read :attr:`status` to tell them apart.
        """
        return self.status is MT5ResponseStatus.OK

    @property
    def row_count(self) -> int:
        """Return how many rows came back.

        Returns:
            The count from whichever delivery is present, and ``0`` when the call
            failed - which is a count of a delivery that does not exist, not a
            claim that the market was quiet. :attr:`status` is what distinguishes
            them.
        """
        if self.bars is not None:
            return self.bars.count
        if self.ticks is not None:
            return self.ticks.count
        return 0

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this response.

        Returns:
            The response, schema-stamped.
        """
        return stamp(
            {
                "request": self.request.to_dict(),
                "source": self.source.to_dict(),
                "request_id": self.request_id,
                "response_id": self.response_id,
                "status": str(self.status),
                "bars": None if self.bars is None else self.bars.to_dict(),
                "ticks": None if self.ticks is None else self.ticks.to_dict(),
                "error": self.error,
            }
        )


@runtime_checkable
class MT5DataSource(Protocol):
    """The market-data seam, stated as a protocol rather than a class.

    The rest of AQRP depends on this and never on
    :class:`~aqrp.mt5.adapter.MT5Adapter`, which is what keeps a MetaTrader
    dependency out of the application layer.

    **An implementation never fabricates.** An empty answer is empty; a failed
    call comes back with a non-``OK`` status and no rows; a gap stays a gap.
    Filling, resampling and reordering are all decisions, and none of them is
    this seam's to make.
    """

    def bars(self, request: HistoricalDataRequest) -> MarketDataResponse:
        """Return bars for an explicit window.

        Args:
            request: The symbol, timeframe, window and declared time base.

        Returns:
            The response, carrying the request beside the delivery so the pair
            can be replayed and compared.

        Raises:
            MT5CapabilityError: If the source does not declare historical bars.
            MT5DataError: If the caller declared data required and none came.
        """
        ...

    def ticks(self, request: HistoricalDataRequest) -> MarketDataResponse:
        """Return ticks for an explicit window.

        Args:
            request: The symbol, window and declared time base.

        Returns:
            The response.

        Raises:
            MT5CapabilityError: If the source does not declare tick history -
                which a great many retail feeds do not, and which is refused
                rather than answered with an empty array that looks like a quiet
                market.
        """
        ...

    def last_tick(self, request: MarketDataRequest) -> MarketDataResponse:
        """Return the most recent tick for a symbol.

        Args:
            request: The symbol and declared time base.

        Returns:
            The response, holding at most one tick.

        Raises:
            MT5CapabilityError: If the source does not declare live ticks.
        """
        ...


def _price(payload: Mapping[str, Any], key: str) -> float:
    """Read a required price out of a payload.

    Args:
        payload: The record.
        key: The field name.

    Returns:
        The price.

    Raises:
        MT5SpecError: If the price is absent or is not a number. Absent is
            refused rather than defaulted: a bar with a close of zero is a bar
            that will be charted, backtested and believed.
    """
    value = field_number(payload, key)
    if value is None:
        message = "an MT5 price record is missing a required price"
        raise MT5SpecError(message, context={"field": key, "keys": sorted(payload)})
    return value


def _status(text: str) -> MT5ResponseStatus:
    """Parse a stored response status, refusing one this build does not know.

    Args:
        text: The stored value.

    Returns:
        The status.

    Raises:
        MT5SpecError: If the value is unknown to this build.
    """
    try:
        return MT5ResponseStatus(text)
    except ValueError as exc:
        message = "a stored MT5 response status is not known to this build"
        raise MT5SpecError(message, context={"found": text}) from exc


def _coverage(text: str) -> MT5RangeCoverage:
    """Parse a stored coverage, refusing one this build does not know.

    Args:
        text: The stored value.

    Returns:
        The coverage.

    Raises:
        MT5SpecError: If the value is unknown to this build.
    """
    try:
        return MT5RangeCoverage(text)
    except ValueError as exc:
        message = "a stored MT5 range coverage is not known to this build"
        raise MT5SpecError(message, context={"found": text}) from exc


def _defect(name: object) -> MT5SeriesDefect:
    """Parse a stored defect, refusing one this build does not know.

    Args:
        name: The stored value.

    Returns:
        The defect.

    Raises:
        MT5SpecError: If the value is unknown to this build. Refused rather than
            dropped: a defect this build cannot name is still a defect, and
            discarding it turns a flagged series into a clean-looking one.
    """
    try:
        return MT5SeriesDefect(str(name))
    except ValueError as exc:
        message = "a stored MT5 series defect is not known to this build"
        raise MT5SpecError(message, context={"found": str(name)}) from exc
