"""Module 014 - Execution and transaction-cost models.

Models the distance between deciding to trade and having traded::

    from aqrp.engine import BacktestRequest, run_backtest
    from aqrp.execution import (
        ExecutionProfile,
        ParticipationLimit,
        ReferenceExecutionModel,
        TransactionCostModel,
        order_stream_from_result,
        recost,
    )

    profile = ExecutionProfile(
        execution=ReferenceExecutionModel(liquidity=ParticipationLimit(maximum_participation=0.05)),
        costs=TransactionCostModel(spread=FixedSpread(points=0.0002)),
    )
    result = run_backtest(profile.apply(request))

    # and then, without replaying a single bar:
    stream = order_stream_from_result(result, specs=specs)
    dearer = recost(stream, TransactionCostModel(spread=FixedSpread(points=0.0006)))

Five properties hold everywhere in the package.

**A cost is never favourable.** Every spread, slippage, impact, commission and
fee model returns a non-negative magnitude, and the engine applies it against
the direction of the trade. Composites check their components rather than
trusting them, so a third-party model that returned a credit is refused instead
of quietly improving every fill. There is no configuration under which trading
pays.

**Nothing is repaired.** A negative commission, a participation rate above one,
a stochastic model with no seed, a cost that drives a fill price to zero - each
raises :class:`~aqrp.execution.errors.ExecutionConfigurationError` at the point
the mistake is visible. A refused *order*, by contrast, is data: it carries a
:class:`~aqrp.engine.enums.RejectionReason` into the order ledger, where a
researcher can count it.

**The decisions and their costs are separable.** Module 013 records a reference
price beside every executed price; this module turns that into a first-class
operation. A recorded stream re-costed under a different model produces different
economics from identical decisions, and the stream's digest proves the decisions
did not move.

**Every component has one responsibility.** Spread, slippage, impact,
commission, fees, liquidity, latency and time-in-force rules are separate objects
that compose. There is no monolithic execution class, and swapping one leaves the
others provably unchanged.

**What cannot be modelled is named, not approximated.** Sub-bar latency, a
liquidity budget shared across orders on one bar, overnight financing, and a
market-impact coefficient nobody measured - each is stated as a limitation in
``docs/EXECUTION.md`` and, where it belongs to a fee schedule, in
:data:`~aqrp.execution.fees.UNAVAILABLE`. A model that quietly invented any of
them would be indistinguishable from one that measured it.

Boundary
    Layer: **application**. It imports the kernel, the utilities, the domain and
    - within its own layer - :mod:`aqrp.engine`, whose protocols it satisfies
    and whose gap rule it reuses. That is the whole list. It imports no
    configuration and no observability, for the reason Module 013 does not:
    everything that can change a number is on the request.

    It holds **no portfolio state**. Every model is a pure function of order,
    bar and instrument, which is what makes a recorded stream re-costable and is
    the module's completion criterion.

    It may **not** import ``portfolio``, ``strategies``, ``optimization``,
    ``validation``, ``ml``, ``experiments``, ``research``, ``knowledge``,
    ``memory`` or ``agents``, nor any package owned by a roadmap module numbered
    after 014. Declared in ``architecture.yaml`` and machine-checked: this module
    models execution and does not decide what to trade.

Submodules:
    checks: Validation shared by every model; nothing repairs a value.
    commission: What the broker charges - per symbol, tiered, floored.
    costing: The full breakdown of one fill, and the bundle that computes it.
    identity: How a model says what it is, so two runs can be told apart.
    enums: The module's closed choices, and their conservative defaults.
    errors: Typed failures, distinct from a refused order.
    fees: Charges that are not the broker's, named and categorised.
    impact: What an order's own size does to the price.
    latency: Order-to-market delay, in the only unit bar data has.
    liquidity: How much of an order one bar can absorb.
    models: Matching an order against a bar, with everything composed.
    protocols: The four contracts this module adds, and the four it reuses.
    recosting: Re-pricing a recorded stream without re-running the strategy.
    slippage: How much worse than the tradeable price a fill is.
    spread: What the tradeable price costs relative to the reference.
    timeinforce: What happens to the part of an order a bar could not fill.

See ``docs/EXECUTION.md`` for the module's charter, semantics and limitations.
"""

from __future__ import annotations

from aqrp.execution.checks import (
    require_finite,
    require_fraction,
    require_non_negative,
    require_positive,
    require_whole,
)
from aqrp.execution.commission import (
    CommissionTier,
    MinimumCommission,
    SymbolCommission,
    TieredCommission,
)
from aqrp.execution.costing import (
    ChargeSchedule,
    CostBreakdown,
    ExecutionProfile,
    TransactionCostModel,
)
from aqrp.execution.enums import (
    ExecutionReason,
    FeeKind,
    GapPolicy,
    LiquidityFallback,
    RemainderPolicy,
)
from aqrp.execution.errors import ExecutionConfigurationError, RecostingError
from aqrp.execution.fees import (
    UNAVAILABLE,
    FeeCharge,
    FeeSchedule,
    FixedFee,
    NotionalFee,
    PerUnitFee,
)
from aqrp.execution.identity import digest_of, fingerprint_of
from aqrp.execution.impact import LinearImpact, NoImpact, SquareRootImpact
from aqrp.execution.latency import DurationLatency, FixedBarLatency, ZeroLatency
from aqrp.execution.liquidity import (
    UNLIMITED,
    CompositeLiquidity,
    LiquidityDecision,
    MaxOrderSize,
    MaxQuantityPerBar,
    MinimumVolume,
    ParticipationLimit,
    UnlimitedLiquidity,
)
from aqrp.execution.models import ReferenceExecutionModel
from aqrp.execution.protocols import (
    CommissionModel,
    ExecutionModel,
    FeeModel,
    LatencyModel,
    LiquidityModel,
    MarketImpactModel,
    SlippageModel,
    SpreadModel,
)
from aqrp.execution.recosting import (
    CostedFill,
    OrderStream,
    RecordedFill,
    RecostReport,
    order_stream_from_result,
    recost,
)
from aqrp.execution.slippage import (
    CompositeSlippage,
    ParticipationSlippage,
    StochasticSlippage,
    VolatilitySlippage,
)
from aqrp.execution.spread import QuotedSpread, SessionSpread, SpreadWindow, SymbolSpread
from aqrp.execution.timeinforce import DEFAULT_REMAINDER_POLICIES, TimeInForceRules

__all__ = [
    "DEFAULT_REMAINDER_POLICIES",
    "UNAVAILABLE",
    "UNLIMITED",
    "ChargeSchedule",
    "CommissionModel",
    "CommissionTier",
    "CompositeLiquidity",
    "CompositeSlippage",
    "CostBreakdown",
    "CostedFill",
    "DurationLatency",
    "ExecutionConfigurationError",
    "ExecutionModel",
    "ExecutionProfile",
    "ExecutionReason",
    "FeeCharge",
    "FeeKind",
    "FeeModel",
    "FeeSchedule",
    "FixedBarLatency",
    "FixedFee",
    "GapPolicy",
    "LatencyModel",
    "LinearImpact",
    "LiquidityDecision",
    "LiquidityFallback",
    "LiquidityModel",
    "MarketImpactModel",
    "MaxOrderSize",
    "MaxQuantityPerBar",
    "MinimumCommission",
    "MinimumVolume",
    "NoImpact",
    "NotionalFee",
    "OrderStream",
    "ParticipationLimit",
    "ParticipationSlippage",
    "PerUnitFee",
    "QuotedSpread",
    "RecordedFill",
    "RecostReport",
    "RecostingError",
    "ReferenceExecutionModel",
    "RemainderPolicy",
    "SessionSpread",
    "SlippageModel",
    "SpreadModel",
    "SpreadWindow",
    "SquareRootImpact",
    "StochasticSlippage",
    "SymbolCommission",
    "SymbolSpread",
    "TieredCommission",
    "TimeInForceRules",
    "TransactionCostModel",
    "UnlimitedLiquidity",
    "VolatilitySlippage",
    "ZeroLatency",
    "digest_of",
    "fingerprint_of",
    "order_stream_from_result",
    "recost",
    "require_finite",
    "require_fraction",
    "require_non_negative",
    "require_positive",
    "require_whole",
]
