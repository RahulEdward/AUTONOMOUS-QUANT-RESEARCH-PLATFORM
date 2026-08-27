"""Module 030 - MetaTrader 5 integration and market connectivity.

**Module 030 connects and transports; it does not decide what to trade.**

That sentence is the package. Everything below it is a consequence.

Scope
    A deterministic connectivity layer between AQRP and a MetaTrader 5 terminal:
    connection lifecycle, terminal identity, symbol resolution, historical bars
    and ticks, account state, positions, orders, deals, and the normalisation of
    a broker's trade answer into an AQRP execution receipt. Every external
    operation is an explicit request and an explicit response, and every record
    fingerprints from its content alone.

What it does
    Keeps the broker's own numbers. A raw timestamp integer stays on every bar
    beside the instant it resolved to, together with the declared
    :class:`~aqrp.mt5.serialization.MT5TimeBase` that resolved it, so a reader who
    disagrees with a server offset can recompute rather than take it on trust.
    Keeps requested and executed apart - price from price, volume from volume -
    so slippage and partial fills are readable rather than lost. Keeps a
    rejection a rejection, a timeout an *unknown*, and an empty market distinct
    from a failed call. Keeps order, deal and position tickets as three separate
    numbers, which they are, even on the accounts where two of them coincide.
    Declares what a broker can do rather than assuming it, so a feed with no tick
    history refuses instead of answering with an empty array.

What it does not do
    It creates no connection at import time and holds no global terminal handle.
    It never generates a signal, never sizes a trade, never invents a stop or a
    target, and never runs a martingale, a grid or a trailing stop. It never
    retries a trade request, because a re-sent order is a second order until the
    broker says otherwise. It never fills a gap, never resamples, never sorts a
    delivered series and never drops a duplicate - defects are reported, and
    repairing them is a decision that belongs to whoever can be asked why they
    made it. It never rewrites a broker timestamp silently.

    Those refusals are enforced by :mod:`aqrp.mt5.guard`, which checks every
    account reading against its own status, every execution receipt against the
    figures it carries, every delivery against the call that produced it, and
    walks this package's public surface for a name that claims a capability it
    must not have.

Where a trading decision belongs
    With the strategy framework (Module 016) for *what*, the portfolio and risk
    layer (Module 015) for *how much*, and the caller for *when*. Something does
    have to decide; the whole point is that it is not the layer whose only job is
    to carry the instruction accurately and report what came back.

Optional by construction
    The ``MetaTrader5`` package is not imported anywhere at module scope. This
    package imports, and every record type in it works, on a machine with no
    terminal and no wheel - see :mod:`aqrp.mt5.runtime`, which resolves the
    dependency at send time and raises
    :class:`~aqrp.mt5.errors.MT5PackageUnavailableError` when it is absent. Only
    :class:`~aqrp.mt5.terminal_transport.MetaTrader5Transport` ever needs it.

Boundary
    Layer: **infrastructure**.
    It imports :mod:`aqrp.core`, :mod:`aqrp.utils` and :mod:`aqrp.domain`, and
    nothing else from the platform - not the application layer above it, and in
    particular none of the strategy, optimisation, research or agent packages.
    See the ``mt5-connects-and-does-not-decide`` boundary in
    ``architecture.yaml`` and
    ``docs/adr/0042-the-connector-transports-and-does-not-decide.md``.

See ``docs/MT5.md`` for the full account, including the known limitations, and
``docs/ROADMAP.md`` for this module's dependencies, deliverables and completion
criteria.
"""

from __future__ import annotations

from aqrp.mt5.account import (
    AccountSnapshot,
    AccountValue,
    Balance,
    Equity,
    FreeMargin,
    Margin,
    MarginLevel,
    MT5Account,
)
from aqrp.mt5.adapter import MT5Adapter, classify_outcome, detect_bar_defects
from aqrp.mt5.capabilities import MT5Capabilities
from aqrp.mt5.connection import MT5Connection, MT5ConnectionStatus
from aqrp.mt5.enums import (
    MT5Capability,
    MT5ConnectionState,
    MT5DataOrigin,
    MT5DealDirection,
    MT5FillPolicy,
    MT5Operation,
    MT5OrderKind,
    MT5PositionDirection,
    MT5RangeCoverage,
    MT5RejectionKind,
    MT5ResponseStatus,
    MT5SeriesDefect,
    MT5SymbolAvailability,
    MT5TimeSourceKind,
    MT5TradeAction,
    MT5TradeOutcome,
    ValueStatus,
)
from aqrp.mt5.errors import (
    ForbiddenCapabilityError,
    MT5CapabilityError,
    MT5ConnectionError,
    MT5DataError,
    MT5Error,
    MT5IdentityMismatchError,
    MT5PackageUnavailableError,
    MT5ProtocolError,
    MT5SpecError,
    MT5SymbolError,
    MT5TimeoutError,
    MT5TradeError,
)
from aqrp.mt5.guard import (
    DECISION_LAYER,
    FORBIDDEN_CAPABILITIES,
    FORBIDDEN_NAME_FRAGMENTS,
    check_data_is_not_fabricated,
    check_execution_is_not_invented,
    check_identity_matches,
    check_value_is_not_invented,
    verify_no_decision_surface,
)
from aqrp.mt5.identity import (
    MT5_CONNECTOR_VERSION,
    batch_identity,
    connection_identity,
    content_digest,
    data_source_identity,
    receipt_identity,
    request_identity,
    response_identity,
    snapshot_identity,
)
from aqrp.mt5.market_data import (
    DataSourceIdentity,
    HistoricalDataRequest,
    MarketDataRequest,
    MarketDataResponse,
    MT5Bar,
    MT5BarBatch,
    MT5DataSource,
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
from aqrp.mt5.replay import RecordedTransport
from aqrp.mt5.runtime import MT5_PACKAGE_NAME, load_metatrader5, metatrader5_available
from aqrp.mt5.serialization import (
    MT5_SCHEMA_VERSION,
    SERVER_TIME_UNKNOWN,
    SUPPORTED_SCHEMA_VERSIONS,
    MT5TimeBase,
)
from aqrp.mt5.symbols import SymbolInfo, SymbolResolver
from aqrp.mt5.terminal import (
    DEFAULT_TIMEOUT_SECONDS,
    MT5ConnectionConfig,
    MT5Terminal,
    MT5TerminalIdentity,
    Secret,
)
from aqrp.mt5.terminal_transport import MetaTrader5Transport
from aqrp.mt5.trading import (
    ExecutionReceipt,
    MT5TradeRequest,
    MT5TradeResponse,
    TradeError,
    TradeRejection,
    TradeResult,
)
from aqrp.mt5.transport import (
    MT5ErrorRecord,
    MT5Request,
    MT5RequestContext,
    MT5Response,
    MT5Transport,
)

__all__ = [
    "DECISION_LAYER",
    "DEFAULT_TIMEOUT_SECONDS",
    "FORBIDDEN_CAPABILITIES",
    "FORBIDDEN_NAME_FRAGMENTS",
    "MT5_CONNECTOR_VERSION",
    "MT5_PACKAGE_NAME",
    "MT5_SCHEMA_VERSION",
    "SERVER_TIME_UNKNOWN",
    "SUPPORTED_SCHEMA_VERSIONS",
    "AccountSnapshot",
    "AccountValue",
    "Balance",
    "DataSourceIdentity",
    "DealSnapshot",
    "Equity",
    "ExecutionReceipt",
    "ForbiddenCapabilityError",
    "FreeMargin",
    "HistoricalDataRequest",
    "MT5Account",
    "MT5Adapter",
    "MT5Bar",
    "MT5BarBatch",
    "MT5Capabilities",
    "MT5Capability",
    "MT5CapabilityError",
    "MT5Connection",
    "MT5ConnectionConfig",
    "MT5ConnectionError",
    "MT5ConnectionState",
    "MT5ConnectionStatus",
    "MT5DataError",
    "MT5DataOrigin",
    "MT5DataSource",
    "MT5Deal",
    "MT5DealDirection",
    "MT5Error",
    "MT5ErrorRecord",
    "MT5FillPolicy",
    "MT5IdentityMismatchError",
    "MT5Operation",
    "MT5Order",
    "MT5OrderKind",
    "MT5PackageUnavailableError",
    "MT5Position",
    "MT5PositionDirection",
    "MT5ProtocolError",
    "MT5RangeCoverage",
    "MT5RejectionKind",
    "MT5Request",
    "MT5RequestContext",
    "MT5Response",
    "MT5ResponseStatus",
    "MT5SeriesDefect",
    "MT5SpecError",
    "MT5SymbolAvailability",
    "MT5SymbolError",
    "MT5Terminal",
    "MT5TerminalIdentity",
    "MT5Tick",
    "MT5TickBatch",
    "MT5TimeBase",
    "MT5TimeSourceKind",
    "MT5TimeoutError",
    "MT5TradeAction",
    "MT5TradeError",
    "MT5TradeOutcome",
    "MT5TradeRequest",
    "MT5TradeResponse",
    "MT5Transport",
    "Margin",
    "MarginLevel",
    "MarketDataRequest",
    "MarketDataResponse",
    "MetaTrader5Transport",
    "OrderSnapshot",
    "PositionSnapshot",
    "RecordedTransport",
    "Secret",
    "SymbolInfo",
    "SymbolResolver",
    "TradeError",
    "TradeRejection",
    "TradeResult",
    "ValueStatus",
    "batch_identity",
    "check_data_is_not_fabricated",
    "check_execution_is_not_invented",
    "check_identity_matches",
    "check_value_is_not_invented",
    "classify_outcome",
    "connection_identity",
    "content_digest",
    "data_source_identity",
    "detect_bar_defects",
    "load_metatrader5",
    "metatrader5_available",
    "receipt_identity",
    "request_identity",
    "response_identity",
    "snapshot_identity",
    "verify_no_decision_surface",
]
