"""The broker connection, and the twelve things the SDK will do with it.

Module 030's public face, and the only route from the SDK to a MetaTrader
terminal. Every operation here is **transport**: it carries a request the caller
built and returns what the broker said.

**The list of what this service will never decide** is worth stating in full,
because it is the reason the module is shaped this way:

    buy or sell · lot size · entry price · stop-loss · take-profit · which
    strategy · how much risk · what leverage · a martingale · a grid · when to
    trade

None of those is a parameter this service computes, defaults, adjusts or infers.
:meth:`MT5Service.submit_trade` takes a
:class:`~aqrp.mt5.trading.MT5TradeRequest` the caller assembled and sends exactly
that. If a field is absent, it stays absent — a stop-loss the SDK supplied would
be the single most consequential invention in the platform, made in the one layer
nobody audits.

**Two capabilities, and the difference matters.** :data:`~aqrp.sdk.capabilities.Capability.MT5`
means Module 030's record types are usable — always true, since the module is
optional by construction. :data:`~aqrp.sdk.capabilities.Capability.MT5_TERMINAL`
means the vendor ``MetaTrader5`` wheel is installed and a terminal can actually
be reached. :meth:`MT5Service.connect` requires the second; everything that only
builds or inspects records requires the first. Reporting one number for both
would tell somebody their integration works when it cannot connect.

**The connection is held by the service instance, not by the process.** There is
no module-level connection here, no ``get_connection`` and no reconnection. A
service that has not connected refuses; one whose connection closed refuses. That
mirrors Module 030's own lifecycle exactly, because weakening it at the SDK layer
would defeat the guarantee underneath.

**Rule 20 in practice.** Importing :mod:`aqrp.sdk` imports :mod:`aqrp.mt5`, which
imports nothing from the vendor. A deployment with no MetaTrader installed builds
a client, discovers capabilities, and uses every other service normally; only
:meth:`connect` fails, and it fails with a stated reason.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar

from aqrp.mt5 import (
    MT5_CONNECTOR_VERSION,
    MetaTrader5Transport,
    MT5Adapter,
    MT5Capabilities,
    MT5Connection,
    MT5ConnectionConfig,
    MT5TradeAction,
    Secret,
)
from aqrp.sdk.capabilities import Capability
from aqrp.sdk.errors import SDKConnectionError, SDKErrorCode, SDKRequestError
from aqrp.sdk.services.base import Service

if TYPE_CHECKING:
    from datetime import datetime

    from aqrp.mt5 import (
        AccountSnapshot,
        DealSnapshot,
        ExecutionReceipt,
        HistoricalDataRequest,
        MarketDataResponse,
        MT5ConnectionStatus,
        MT5TimeBase,
        MT5TradeRequest,
        MT5Transport,
        OrderSnapshot,
        PositionSnapshot,
        SymbolInfo,
    )
    from aqrp.sdk.config import ConnectionConfig
    from aqrp.sdk.results import Response

__all__ = ["MT5Service"]

#: The trade actions this service will transport. Exactly Module 030's four, and
#: no member for anything that would require an opinion - there is deliberately
#: no "close the losing ones".
_TRANSPORT_ACTIONS: tuple[MT5TradeAction, ...] = (
    MT5TradeAction.OPEN,
    MT5TradeAction.MODIFY,
    MT5TradeAction.CLOSE,
    MT5TradeAction.CLOSE_ALL,
)


class MT5Service(Service):
    """Connect to a MetaTrader 5 terminal and carry the caller's requests.

    Delegates to :mod:`aqrp.mt5` and holds one connection at a time on the
    instance. Constructing the service connects nothing — rule "no hidden
    connections", and Module 030's guarantee 1 preserved through the SDK layer.

    Args:
        capabilities: What this deployment permits.
        context: The default request context.
        transport: A transport to use instead of a real terminal — a
            :class:`~aqrp.mt5.replay.RecordedTransport`, say. Supplied by a
            caller replaying a capture; when omitted, :meth:`connect` builds a
            :class:`~aqrp.mt5.terminal_transport.MetaTrader5Transport` and
            therefore requires the vendor package.

    Example:
        >>> from aqrp.sdk.capabilities import CapabilitySet
        >>> service = MT5Service(capabilities=CapabilitySet.discover())
        >>> service.is_connected
        False
        >>> service.name
        'mt5'
    """

    NAME: ClassVar[str] = "mt5"
    CAPABILITY: ClassVar[Capability] = Capability.MT5
    DELEGATES_TO: ClassVar[tuple[str, ...]] = ("aqrp.mt5",)

    def __init__(self, *, transport: MT5Transport | None = None, **kwargs: Any) -> None:
        """Construct the service, connecting nothing.

        Args:
            transport: A caller-supplied transport, or ``None`` to build a real
                terminal transport at connect time.
            **kwargs: Passed to :class:`~aqrp.sdk.services.base.Service`.
        """
        super().__init__(**kwargs)
        self._transport = transport
        self._connection: MT5Connection | None = None
        self._adapter: MT5Adapter | None = None

    @property
    def is_connected(self) -> bool:
        """Return whether this service currently holds an open connection.

        Returns:
            ``True`` only when :meth:`connect` succeeded and :meth:`disconnect`
            has not run. Says nothing about whether the *terminal* is still
            there — only a request can establish that, and a service that
            claimed otherwise would be reporting a fact it last checked some
            time ago.
        """
        return self._connection is not None and self._connection.status().is_usable

    def connect(
        self,
        config: ConnectionConfig,
        *,
        password: Secret | None = None,
        capabilities: MT5Capabilities | None = None,
        time_base: MT5TimeBase | None = None,
    ) -> Response[MT5ConnectionStatus]:
        """Open a connection to the terminal the configuration names.

        Args:
            config: What to connect to. Credential-free by construction.
            password: The credential, as Module 030's
                :class:`~aqrp.mt5.terminal.Secret`. Passed at this moment and
                never stored on a configuration object — a ``Secret`` does not
                render in ``repr``, does not appear in ``to_dict`` and is not an
                input to any digest.
            capabilities: What this broker and terminal were declared able to
                do. **The caller's declaration**: this service probes nothing,
                because probing trading capabilities means sending real orders.
            time_base: How the broker's raw timestamps are to be read. Supplying
                none means instants resolve in UTC *by assumption*, and every
                record produced says so.

        Returns:
            The connection status, carrying Module 030's own connection
            identity.

        Raises:
            SDKCapabilityError: If MT5 is not available here, or a real terminal
                is needed and the vendor package is not installed.
            SDKConnectionError: If a connection is already open, or the terminal
                refused.
            SDKTimeoutError: If the terminal did not answer in time. **The
                outcome is unknown**, not failed.
        """
        self._require("connect")
        if self._connection is not None:
            message = "this MT5 service already holds a connection"
            raise SDKConnectionError(
                message,
                code=SDKErrorCode.CONNECTION,
                context={"label": config.label, "remedy": "disconnect() first"},
            )
        if self._transport is None:
            self._capabilities.require(Capability.MT5_TERMINAL, operation="mt5.connect")
        terminal_config = MT5ConnectionConfig(
            label=config.label,
            terminal_path=config.terminal_path,
            login=config.login,
            password=password if password is not None else Secret(),
            server=config.server,
            timeout_seconds=config.timeout_seconds,
            broker_label=config.broker_label,
        )
        transport = (
            self._transport
            if self._transport is not None
            else MetaTrader5Transport(config=terminal_config)
        )
        declared = capabilities if capabilities is not None else MT5Capabilities()
        connection = MT5Connection(
            config=terminal_config,
            transport=transport,
            capabilities=declared,
            caller=self._context.actor if self._context is not None else "",
        )
        response = self._delegate(
            "connect",
            lambda: _open(connection),
            arguments={"label": config.label, "server": config.server},
            source_version=MT5_CONNECTOR_VERSION,
        )
        self._connection = connection
        self._adapter = MT5Adapter(
            connection=connection,
            capabilities=declared,
            time_base=time_base,
            broker_label=config.broker_label,
            transport_label=getattr(transport, "label", ""),
            aliases=config.symbol_aliases,
        )
        return response

    def disconnect(self) -> Response[MT5ConnectionStatus]:
        """Close the connection this service holds.

        Idempotent for a service that never connected, so a caller unwinding
        from an error need not know which state they are in.

        Returns:
            The final connection status.

        Raises:
            SDKCapabilityError: If MT5 is not available here.
        """
        self._require("disconnect")
        connection = self._connection
        if connection is None:
            message = "this MT5 service holds no connection to close"
            raise SDKConnectionError(
                message, code=SDKErrorCode.CONNECTION, context={"service": self.NAME}
            )
        response = self._delegate(
            "disconnect", connection.close, arguments={}, source_version=MT5_CONNECTOR_VERSION
        )
        self._connection = None
        self._adapter = None
        return response

    def connection_status(self) -> Response[MT5ConnectionStatus]:
        """Return a snapshot of the connection's state.

        Returns:
            The status as of this call — a new value each time. There is no live
            view, because a shared, self-updating view of terminal state is
            exactly the shared mutable state Module 030 refuses to have.

        Raises:
            SDKCapabilityError: If MT5 is not available here.
            SDKConnectionError: If no connection has been opened.
        """
        connection = self._require_connection("connection_status")
        return self._delegate(
            "connection_status",
            connection.status,
            arguments={},
            source_version=MT5_CONNECTOR_VERSION,
        )

    def symbols(self, symbol: str) -> Response[SymbolInfo]:
        """Resolve one symbol and return the broker's contract specification.

        Args:
            symbol: The caller's name for the instrument. Caller-declared
                aliases are applied **exactly**; there is no fuzzy matching,
                because a resolver that guessed would eventually route an order
                to an instrument nobody named.

        Returns:
            The specification, carrying an availability that distinguishes
            *unknown* from *known but not selected* from *trade disabled* —
            three situations with three different remedies.

        Raises:
            SDKCapabilityError: If MT5 or symbol info is not available.
            SDKConnectionError: If no connection has been opened.
        """
        adapter = self._require_adapter("symbols")
        return self._delegate(
            "symbols",
            lambda: adapter.symbols.resolve(symbol),
            arguments={"symbol": symbol},
            source_version=MT5_CONNECTOR_VERSION,
        )

    def historical_data(self, request: HistoricalDataRequest) -> Response[MarketDataResponse]:
        """Fetch bars for the window the caller declared.

        Args:
            request: Module 030's own request — symbol, timeframe, window and
                declared time base. Passed through unchanged.

        Returns:
            The response, carrying the requested range and the returned range as
            **separate fields**, the defects observed, and the provenance. A
            failed call carries no rows and says ``NOT_RETURNED``; an empty
            market says ``EMPTY``. Nothing is gap-filled, sorted or resampled.

        Raises:
            SDKCapabilityError: If historical bars are not declared for this
                broker.
            SDKConnectionError: If no connection has been opened.
            SDKValidationError: If the caller declared data required and none
                came back.
        """
        adapter = self._require_adapter("historical_data")
        return self._delegate(
            "historical_data",
            lambda: adapter.bars(request),
            arguments={"symbol": request.symbol, "timeframe": request.timeframe_text},
            source_version=MT5_CONNECTOR_VERSION,
        )

    def account(self) -> Response[AccountSnapshot]:
        """Read the account's current state.

        Returns:
            The snapshot. Every figure the broker did not supply is an explained
            absence rather than a zero, and a flat account's margin level is
            ``UNDEFINED`` rather than ``0`` — which is the opposite condition.

        Raises:
            SDKCapabilityError: If account access is not declared.
            SDKConnectionError: If no connection has been opened.
        """
        adapter = self._require_adapter("account")
        return self._delegate(
            "account", adapter.snapshot, arguments={}, source_version=MT5_CONNECTOR_VERSION
        )

    def positions(self, *, symbol: str = "") -> Response[PositionSnapshot]:
        """Read the open positions.

        Args:
            symbol: Restrict to one symbol, when the caller names one. A filter
                the caller chose.

        Returns:
            The snapshot, positions in the order the terminal listed them.

        Raises:
            SDKCapabilityError: If positions are not declared.
            SDKConnectionError: If no connection has been opened.
        """
        adapter = self._require_adapter("positions")
        return self._delegate(
            "positions",
            lambda: adapter.positions(symbol=symbol),
            arguments={"symbol": symbol},
            source_version=MT5_CONNECTOR_VERSION,
        )

    def orders(self, *, symbol: str = "") -> Response[OrderSnapshot]:
        """Read the working orders.

        Args:
            symbol: Restrict to one symbol, when the caller names one.

        Returns:
            The snapshot, orders in the order the terminal listed them.

        Raises:
            SDKCapabilityError: If orders are not declared.
            SDKConnectionError: If no connection has been opened.
        """
        adapter = self._require_adapter("orders")
        return self._delegate(
            "orders",
            lambda: adapter.orders(symbol=symbol),
            arguments={"symbol": symbol},
            source_version=MT5_CONNECTOR_VERSION,
        )

    def deals(
        self, *, start: datetime | None = None, end: datetime | None = None, symbol: str = ""
    ) -> Response[DealSnapshot]:
        """Read deal history for an explicit window.

        Args:
            start: The window's inclusive lower bound.
            end: The window's exclusive upper bound.
            symbol: Restrict to one symbol, when the caller names one.

        Returns:
            The snapshot, carrying the requested window as its own fields so a
            short answer can be told from a short window.

        Raises:
            SDKCapabilityError: If deal history is not declared.
            SDKConnectionError: If no connection has been opened.
        """
        adapter = self._require_adapter("deals")
        return self._delegate(
            "deals",
            lambda: adapter.deals(start=start, end=end, symbol=symbol),
            arguments={
                "start": None if start is None else start.isoformat(),
                "end": None if end is None else end.isoformat(),
                "symbol": symbol,
            },
            source_version=MT5_CONNECTOR_VERSION,
        )

    def submit_trade(self, request: MT5TradeRequest) -> Response[ExecutionReceipt]:
        """Send exactly the trade request the caller built.

        **This method decides nothing.** The direction, the volume, the price,
        the stop-loss, the take-profit, the fill policy and the timing all
        arrive on ``request`` and travel to the broker unchanged. Nothing here
        sizes, rounds to a volume step, clamps a stop to the broker's stops
        level, or supplies a deviation the caller omitted.

        Args:
            request: The caller's complete request.

        Returns:
            The execution receipt: the request, the broker's answer verbatim,
            and exactly one of a result, a rejection or an error. A partial fill
            is `PARTIALLY_FILLED` with both volumes on separate fields; a
            timeout is `UNKNOWN` and carries no execution figures, because the
            order may exist.

        Raises:
            SDKCapabilityError: If the action is not declared for this broker.
            SDKConnectionError: If no connection has been opened.
            SDKRequestError: If the action is not one of the four transport
                actions.
            SDKValidationError: If the broker's answer contradicts itself.
        """
        adapter = self._require_adapter("submit_trade")
        self._check_action(request, operation="submit_trade")
        return self._delegate(
            "submit_trade",
            lambda: adapter.submit(request),
            arguments={
                "action": str(request.action),
                "symbol": request.symbol,
                "idempotency_key": request.idempotency_key,
            },
            source_version=MT5_CONNECTOR_VERSION,
        )

    def modify_trade(self, request: MT5TradeRequest) -> Response[ExecutionReceipt]:
        """Send a modification the caller built.

        Args:
            request: The caller's request, whose action must be
                :data:`~aqrp.mt5.enums.MT5TradeAction.MODIFY`. The new stop and
                target are the caller's; this service computes neither.

        Returns:
            The execution receipt.

        Raises:
            SDKRequestError: If the action is not ``MODIFY``. Refused rather
                than corrected — silently rewriting a caller's action is rule 10
                exactly.
            SDKCapabilityError: If modification is not declared for this broker.
            SDKConnectionError: If no connection has been opened.
        """
        adapter = self._require_adapter("modify_trade")
        self._check_action(request, operation="modify_trade", expected=MT5TradeAction.MODIFY)
        return self._delegate(
            "modify_trade",
            lambda: adapter.submit(request),
            arguments={
                "action": str(request.action),
                "symbol": request.symbol,
                "position_ticket": request.position_ticket,
            },
            source_version=MT5_CONNECTOR_VERSION,
        )

    def close_trade(self, request: MT5TradeRequest) -> Response[ExecutionReceipt]:
        """Send a close the caller built.

        Args:
            request: The caller's request, whose action must be
                :data:`~aqrp.mt5.enums.MT5TradeAction.CLOSE`. **Which** position
                to close is named on it; this service does not choose one, and
                in particular there is no method here that closes "the losing
                ones".

        Returns:
            The execution receipt.

        Raises:
            SDKRequestError: If the action is not ``CLOSE``.
            SDKCapabilityError: If closing is not declared for this broker.
            SDKConnectionError: If no connection has been opened.
        """
        adapter = self._require_adapter("close_trade")
        self._check_action(request, operation="close_trade", expected=MT5TradeAction.CLOSE)
        return self._delegate(
            "close_trade",
            lambda: adapter.submit(request),
            arguments={
                "action": str(request.action),
                "symbol": request.symbol,
                "position_ticket": request.position_ticket,
            },
            source_version=MT5_CONNECTOR_VERSION,
        )

    def _check_action(
        self,
        request: MT5TradeRequest,
        *,
        operation: str,
        expected: MT5TradeAction | None = None,
    ) -> None:
        """Refuse a trade request whose action does not match the method called.

        Args:
            request: The caller's request.
            operation: The method being called.
            expected: The action this method transports, when it transports
                exactly one.

        Raises:
            SDKRequestError: If the action is not a transport action, or is not
                the one this method sends. **The request is never rewritten** to
                match the method: a caller who called ``close_trade`` with an
                open request has made a mistake, and correcting it silently
                would open a position they did not ask for.
        """
        if request.action not in _TRANSPORT_ACTIONS:
            message = "this action is not one the SDK transports"
            raise SDKRequestError(
                message,
                code=SDKErrorCode.REQUEST,
                context={
                    "action": str(request.action),
                    "transported": [str(item) for item in _TRANSPORT_ACTIONS],
                },
            )
        if expected is not None and request.action is not expected:
            message = "the request's action does not match the method called"
            raise SDKRequestError(
                message,
                code=SDKErrorCode.REQUEST,
                context={
                    "operation": operation,
                    "action": str(request.action),
                    "expected": str(expected),
                    "note": "the SDK does not rewrite a caller's action to match the method",
                },
            )

    def _require_connection(self, operation: str) -> MT5Connection:
        """Return the open connection, refusing when there is none.

        Args:
            operation: What was attempted, for the error message.

        Returns:
            The connection.

        Raises:
            SDKCapabilityError: If MT5 is not available here.
            SDKConnectionError: If no connection has been opened.
        """
        self._require(operation)
        if self._connection is None:
            message = "this MT5 service has no open connection"
            raise SDKConnectionError(
                message,
                code=SDKErrorCode.CONNECTION,
                context={"operation": operation, "remedy": "call connect() first"},
            )
        return self._connection

    def _require_adapter(self, operation: str) -> MT5Adapter:
        """Return the adapter over the open connection.

        Args:
            operation: What was attempted, for the error message.

        Returns:
            The adapter.

        Raises:
            SDKCapabilityError: If MT5 is not available here.
            SDKConnectionError: If no connection has been opened.
        """
        self._require_connection(operation)
        if self._adapter is None:
            message = "this MT5 service has no adapter; the connection is not open"
            raise SDKConnectionError(
                message, code=SDKErrorCode.CONNECTION, context={"operation": operation}
            )
        return self._adapter


def _open(connection: MT5Connection) -> MT5ConnectionStatus:
    """Open a connection and return its status.

    Args:
        connection: The connection to open.

    Returns:
        The status after opening. A separate function so the whole of
        "open, then read the status" sits inside the delegation boundary and
        any failure is translated at one place.
    """
    connection.open()
    return connection.status()
