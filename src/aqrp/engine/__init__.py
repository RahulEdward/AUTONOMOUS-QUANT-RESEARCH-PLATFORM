"""Module 013 - Backtest engine core.

Executes exactly the one strategy and the one configuration it is given, and
returns a deterministic, auditable result::

    from aqrp.engine import BacktestRequest, CostModel, FixedSpread, run_backtest


    class Crossover:
        strategy_id = "sma_crossover"
        version = "1.0.0"

        def on_bar(self, context):
            fast = context.indicators()["indicator_sma_10"]
            slow = context.indicators()["indicator_sma_30"]
            if not fast.is_finite or not slow.is_finite:
                return
            if fast.value > slow.value and not context.is_long():
                context.buy()
            elif fast.value < slow.value and context.is_long():
                context.close()


    result = run_backtest(
        BacktestRequest(
            data={"EURUSD": bars},
            strategy=Crossover(),
            indicators=(("sma", {"period": 10}), ("sma", {"period": 30})),
            costs=CostModel.retail_forex(),
        )
    )

    result.summary()  # what happened
    result.manifest.fingerprint()  # and what produced it

Six properties hold everywhere in the package.

**It evaluates; it does not search.** No strategy generation, mutation, ranking,
selection or optimisation; no parameter exploration; no silent change to a rule,
a cost or a trade. N strategies are N calls made by the caller. This is enforced
by a boundary in ``architecture.yaml`` rather than requested, and recorded in
`ADR-0017 <../../../docs/adr/0017-the-backtest-engine-evaluates-and-does-not-search.md>`_.

**Look-ahead is structurally impossible, not discouraged.** A strategy is handed
:class:`~aqrp.engine.view.MarketView` objects that read through one
:class:`~aqrp.engine.view.ReplayCursor` and refuse any offset past it. There is
no spelling for "the next bar"; asking for one raises
:class:`~aqrp.engine.errors.LookaheadError` rather than returning a plausible
number. The truncation invariant - that a run over the whole series and a run
over a prefix agree everywhere they overlap - is asserted for the engine itself,
against a deliberately future-reading control that must fail it.

**A signal from a bar's close cannot execute at that bar's close.** The strategy
is called after the bar completes, so its orders become live on the next bar and
a market order fills at that bar's open. The alternative is available, and a run
that uses it says so in its result.

**An ambiguous bar is resolved by a stated policy, conservatively by default.**
When a bar's range contains both the stop and the target, the data does not say
which came first. :class:`~aqrp.engine.enums.IntrabarPolicy` says what the engine
assumed, the default assumes the stop, and one member refuses to guess at all.

**The accounting identities are checked on every bar.** Equity is balance plus
unrealised; free margin is equity less used margin; balance is the initial
balance plus realised profit less commission. A drift raises
:class:`~aqrp.engine.errors.AccountingError` at the event that first exhibits it,
and the fills' cost totals are reconciled against the account's before a result
is returned.

**Everything that could change a number is hashed into the manifest.** The
dataset by its bytes, the strategy by identity and version, every policy, every
model, the seed and the engine version. Two runs whose manifests match must
produce identical results; two whose manifests differ are not comparable.

Boundary
    Layer: **application**. It imports the kernel, the utilities and the domain,
    and - within its own layer - :mod:`aqrp.features` and :mod:`aqrp.indicators`
    for the columns a strategy reads. That is the whole list.

    In particular it imports **no configuration and no observability**, which is
    deliberate rather than incidental: everything that can change a number is on
    the :class:`~aqrp.engine.request.BacktestRequest`, so a result's parameters
    can be read off its own record rather than off the environment it ran in. It
    reads no file either - bars arrive as :class:`~aqrp.domain.chunks.BarChunk`
    values, so a backtest and a live loop differ in their adapter, not in their
    engine.

    It may **not** import ``strategies``, ``optimization``, ``validation``,
    ``ml``, ``experiments``, ``research``, ``knowledge``, ``memory`` or
    ``agents``, nor any package owned by a roadmap module numbered after 013.
    The strategy and execution-model protocols it consumes are declared *here*
    for that reason
    (`ADR-0018 <../../../docs/adr/0018-the-engine-declares-the-protocols-it-consumes.md>`_).

Submodules:
    accounting: Cash, equity, margin and the identities between them.
    columns: Where indicator and feature values come from during a replay.
    context: What a strategy is given, and the only thing it can do.
    costs: Spread, slippage and commission - the reference implementations.
    engine: The replay loop.
    enums: The engine's closed choices, and their conservative defaults.
    errors: Typed failures.
    execution: Matching an order against a bar; the gap and intrabar rules.
    ledger: The audit trail - orders, fills, trades, equity.
    metrics: Core performance figures, as the domain's models.
    orders: Working orders and the deterministic book that holds them.
    positions: Open exposure, and turning it into completed trades.
    protocols: The contracts Modules 014 and 016 will satisfy.
    reproducibility: What a run records about itself.
    request: One backtest, fully specified.
    result: What a backtest returns.
    risk: Limits an order passes before it reaches the book.
    sizing: Turning a decision to trade into a quantity.
    specs: Trading terms, and the values the protocols exchange.
    view: Cursor-bounded market state - the look-ahead defence.

See ``docs/BACKTEST.md`` for the module's charter and completion criteria.
"""

from __future__ import annotations

from aqrp.engine.accounting import Account, AccountState
from aqrp.engine.context import OrderIntent, StrategyContext
from aqrp.engine.costs import (
    CostModel,
    FixedCommission,
    FixedSlippage,
    FixedSpread,
    NoCommission,
    NoSlippage,
    NoSpread,
    PercentageCommission,
    PercentageSlippage,
    PerUnitCommission,
    RandomSlippage,
    RelativeSpread,
    TickSlippage,
)
from aqrp.engine.engine import BacktestEngine, run_backtest
from aqrp.engine.enums import (
    EndOfDataPolicy,
    FillTiming,
    IndicatorMode,
    IntrabarPolicy,
    RejectionReason,
)
from aqrp.engine.errors import (
    AccountingError,
    BacktestError,
    EngineConfigurationError,
    IntrabarAmbiguityError,
    LookaheadError,
    MarketDataError,
    StrategyContractError,
    StrategyExecutionError,
)
from aqrp.engine.execution import ImmediateExecutionModel
from aqrp.engine.ledger import EquitySeries, FillLedger, OrderLedger, OrderRecord, TradeLedger
from aqrp.engine.orders import Fill, OrderBook, OrderPurpose, WorkingOrder
from aqrp.engine.positions import EnginePosition, PositionBook, TrailingStop
from aqrp.engine.protocols import (
    CommissionModel,
    ExecutionModel,
    PortfolioObserver,
    PositionSizer,
    RiskControl,
    SlippageModel,
    SpreadModel,
    Strategy,
    StrategyLifecycle,
    describe_observer,
    validate_strategy,
)
from aqrp.engine.reproducibility import ENGINE_VERSION, RunManifest, hash_chunk, hash_dataset
from aqrp.engine.request import AlignedDataset, BacktestRequest, align_dataset
from aqrp.engine.result import BacktestResult
from aqrp.engine.risk import (
    MarginCheck,
    MaxDrawdownLimit,
    MaxLeverageLimit,
    MaxOpenPositions,
    MaxPositionSize,
    RiskControls,
)
from aqrp.engine.sizing import (
    FixedFractionSizer,
    FixedQuantitySizer,
    RiskPerTradeSizer,
    SuggestedSizer,
)
from aqrp.engine.specs import (
    BarSnapshot,
    ExecutionContext,
    MatchResult,
    RiskContext,
    SizingContext,
    TradingSpec,
)
from aqrp.engine.view import ColumnViews, MarketView, ReplayCursor, SeriesView

__all__ = [
    "ENGINE_VERSION",
    "Account",
    "AccountState",
    "AccountingError",
    "AlignedDataset",
    "BacktestEngine",
    "BacktestError",
    "BacktestRequest",
    "BacktestResult",
    "BarSnapshot",
    "ColumnViews",
    "CommissionModel",
    "CostModel",
    "EndOfDataPolicy",
    "EngineConfigurationError",
    "EnginePosition",
    "EquitySeries",
    "ExecutionContext",
    "ExecutionModel",
    "Fill",
    "FillLedger",
    "FillTiming",
    "FixedCommission",
    "FixedFractionSizer",
    "FixedQuantitySizer",
    "FixedSlippage",
    "FixedSpread",
    "ImmediateExecutionModel",
    "IndicatorMode",
    "IntrabarAmbiguityError",
    "IntrabarPolicy",
    "LookaheadError",
    "MarginCheck",
    "MarketDataError",
    "MarketView",
    "MatchResult",
    "MaxDrawdownLimit",
    "MaxLeverageLimit",
    "MaxOpenPositions",
    "MaxPositionSize",
    "NoCommission",
    "NoSlippage",
    "NoSpread",
    "OrderBook",
    "OrderIntent",
    "OrderLedger",
    "OrderPurpose",
    "OrderRecord",
    "PerUnitCommission",
    "PercentageCommission",
    "PercentageSlippage",
    "PortfolioObserver",
    "PositionBook",
    "PositionSizer",
    "RandomSlippage",
    "RejectionReason",
    "RelativeSpread",
    "ReplayCursor",
    "RiskContext",
    "RiskControl",
    "RiskControls",
    "RiskPerTradeSizer",
    "RunManifest",
    "SeriesView",
    "SizingContext",
    "SlippageModel",
    "SpreadModel",
    "Strategy",
    "StrategyContext",
    "StrategyContractError",
    "StrategyExecutionError",
    "StrategyLifecycle",
    "SuggestedSizer",
    "TickSlippage",
    "TradeLedger",
    "TradingSpec",
    "TrailingStop",
    "WorkingOrder",
    "align_dataset",
    "describe_observer",
    "hash_chunk",
    "hash_dataset",
    "run_backtest",
    "validate_strategy",
]
