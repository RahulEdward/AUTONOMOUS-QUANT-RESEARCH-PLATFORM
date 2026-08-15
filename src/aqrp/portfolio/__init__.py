"""Module 015 - Portfolio accounting and risk.

The book of record for a simulation, and the gate in front of it::

    from datetime import UTC, datetime

    from aqrp.engine import BacktestRequest, RiskControls, run_backtest
    from aqrp.engine.specs import TradingSpec
    from aqrp.portfolio import (
        InstrumentRegistry,
        PortfolioConfig,
        PortfolioRiskControl,
        RiskLimits,
    )

    control = PortfolioRiskControl(
        PortfolioConfig(
            initial_capital=100_000.0,
            instruments=InstrumentRegistry.from_specs(specs, groups={"ES": "index"}),
            limits=RiskLimits(max_gross_exposure=2.0, max_daily_loss=0.03, max_drawdown=0.2),
        ),
        started_at=datetime(2026, 1, 1, tzinfo=UTC),
    )

    result = run_backtest(
        BacktestRequest(
            data=bars,
            strategy=rule,
            specs=specs,
            risk=RiskControls.of(control),
            observers=(control,),
        )
    )

    control.portfolio.snapshot().exposure.by_group
    control.portfolio.audit.rejection_reasons()

Seven properties hold everywhere in the package.

**It evaluates portfolio state; it does not decide what to trade.** No strategy
generation, mutation, ranking or selection; no signals; no forecasts; no
parameter search; no machine learning; no research orchestration. It is handed
an order and a configuration and answers one question about them. Enforced by a
boundary in ``architecture.yaml`` rather than requested.

**Only a fill moves the portfolio.** An order that was approved and never
executed changes nothing. A portfolio updated from submissions reports exposure
it does not have, and every limit checked against it is checked against a
position that never existed.

**Risk is decided on the projected portfolio.** Current state plus proposed
order equals projected state, and the limits are applied to the third of those.
A rule reading only the current state permits its own limit to be exceeded
exactly once, which is once per limit per run.

**A refusal is auditable.** Every decision carries the order, the snapshot it
was evaluated against, the projection, one result per rule with its unit,
current value, projected value and limit, and - when refused - which rule
refused it and by how much. There is no code path that returns "risk failed".

**A halt stops new risk, never a protective exit.** Orders are classified as
increasing, neutral or reducing, a reversal counts as increasing because it ends
with exposure the other way, and every limit applies to increases only. A halt
that trapped its own positions would be worse than no halt.

**Nothing is fabricated and nothing is repaired.** No correlation without data,
no exchange rate without a source, no sector inferred from a ticker, no stop
invented for an order that declared none, no invalid limit clamped into range,
no duplicate fill absorbed, no ``nan`` corrected. Each of those is reported as
what it is: unavailable, unknown, unmeasurable, or an error.

**No losses are chased.** Every sizing rule is a pure function of its
configuration and its request. There is no martingale, no recovery multiplier
and no hook to add one; the request carries no history, so a sizer that wanted
to grow after a loss could not find out that there had been one.

Boundary
    Layer: **application**. It imports the kernel, the utilities, the domain
    and - within its own layer - :mod:`aqrp.engine`, whose accounting and
    position arithmetic it reuses and whose protocols it satisfies. That is the
    whole list.

    It may **not** import ``strategies``, ``optimization``, ``validation``,
    ``ml``, ``experiments``, ``research``, ``knowledge``, ``memory`` or
    ``agents``, nor any package owned by a roadmap module numbered after 015.
    Declared in ``architecture.yaml`` and machine-checked.

Submodules:
    config: The policies and the limits, typed and validated once.
    correlation: How the positions move together, when there is data to say.
    daily: Where one trading day ends, and what was lost inside it.
    decision: Why an order was allowed, recorded so it can be checked.
    drawdown: How far below its best the portfolio has been, and for how long.
    engine: The book of record, and the gate in front of it.
    enums: The module's closed choices, and their conservative defaults.
    errors: Typed failures, distinct from a refused order.
    events: What moves the portfolio, and the order it moves in.
    exposure: What the portfolio is exposed to, at every level.
    integration: Attaching to a Module 013 run, and rebuilding one afterwards.
    margin: What a position ties up, and what is left.
    metadata: What the portfolio knows about the instruments it holds.
    orders: An order the portfolio has been asked to allow.
    positions: Netting and hedging, as two explicit models.
    projection: What the portfolio would look like if the order filled.
    rules: The limits themselves - one object, one question, one number each.
    sizing: Turning an explicit instruction into a quantity, and nothing more.
    snapshot: What the portfolio was, at one instant, frozen.
    state: What the portfolio permits right now.
    valuation: Expressing a multi-currency book in one currency, or admitting
        it cannot.

See ``docs/PORTFOLIO_RISK.md`` for the module's charter, semantics and
limitations.
"""

from __future__ import annotations

from aqrp.portfolio.config import PortfolioConfig, RiskLimits
from aqrp.portfolio.correlation import (
    CorrelationEstimate,
    CorrelationSource,
    PortfolioRiskReport,
    ReturnWindow,
    RiskContribution,
    StaticCorrelation,
    portfolio_risk,
)
from aqrp.portfolio.daily import DailyRiskReport, DailyRiskTracker, TradingDay
from aqrp.portfolio.decision import RiskAuditTrail, RiskDecision, RuleResult
from aqrp.portfolio.drawdown import DrawdownReport, DrawdownTracker
from aqrp.portfolio.engine import PORTFOLIO_VERSION, PortfolioEngine
from aqrp.portfolio.enums import (
    DayBoundary,
    MissingRatePolicy,
    OrderDirection,
    PositionModel,
    RiskState,
    RuleSeverity,
)
from aqrp.portfolio.errors import (
    PortfolioError,
    PortfolioIntegrityError,
    RiskConfigurationError,
    ValuationUnavailableError,
)
from aqrp.portfolio.events import CashEvent, EventStream, FillEvent, MarkEvent, PortfolioEvent
from aqrp.portfolio.exposure import ExposureReport, compute_exposure, safe_ratio
from aqrp.portfolio.integration import (
    PortfolioRiskControl,
    portfolio_from_result,
    registry_from_result,
)
from aqrp.portfolio.margin import (
    MarginModel,
    MarginReport,
    NotionalMargin,
    SpecLeverageMargin,
    compute_margin,
)
from aqrp.portfolio.metadata import UNKNOWN, InstrumentMetadata, InstrumentRegistry
from aqrp.portfolio.orders import ProposedOrder, classify_direction
from aqrp.portfolio.positions import (
    HedgingBook,
    NettingBook,
    PositionLedger,
    PositionView,
    build_book,
)
from aqrp.portfolio.projection import Commitments, Projection, project
from aqrp.portfolio.rules import (
    CompleteValuationRule,
    MarginRule,
    MaxCapitalAllocationRule,
    MaxConcentrationRule,
    MaxDailyLossRule,
    MaxDrawdownRule,
    MaxGrossExposureRule,
    MaxGroupExposureRule,
    MaxInstrumentExposureRule,
    MaxLeverageRule,
    MaxNetExposureRule,
    MaxOpenPositionsRule,
    MaxOrderRiskRule,
    MaxPortfolioRiskRule,
    MaxPositionNotionalRule,
    MaxPositionQuantityRule,
    RiskRule,
    build_rules,
)
from aqrp.portfolio.sizing import (
    FixedNotionalSizing,
    FixedQuantitySizing,
    PercentEquitySizing,
    PortfolioSizer,
    RiskPerTradeSizing,
    SizingRequest,
    SizingResult,
)
from aqrp.portfolio.snapshot import PortfolioSnapshot
from aqrp.portfolio.state import StateAssessment, assess
from aqrp.portfolio.valuation import (
    Conversion,
    HistoricalRates,
    RateSource,
    StaticRates,
    Valuation,
)

__all__ = [
    "PORTFOLIO_VERSION",
    "UNKNOWN",
    "CashEvent",
    "Commitments",
    "CompleteValuationRule",
    "Conversion",
    "CorrelationEstimate",
    "CorrelationSource",
    "DailyRiskReport",
    "DailyRiskTracker",
    "DayBoundary",
    "DrawdownReport",
    "DrawdownTracker",
    "EventStream",
    "ExposureReport",
    "FillEvent",
    "FixedNotionalSizing",
    "FixedQuantitySizing",
    "HedgingBook",
    "HistoricalRates",
    "InstrumentMetadata",
    "InstrumentRegistry",
    "MarginModel",
    "MarginReport",
    "MarginRule",
    "MarkEvent",
    "MaxCapitalAllocationRule",
    "MaxConcentrationRule",
    "MaxDailyLossRule",
    "MaxDrawdownRule",
    "MaxGrossExposureRule",
    "MaxGroupExposureRule",
    "MaxInstrumentExposureRule",
    "MaxLeverageRule",
    "MaxNetExposureRule",
    "MaxOpenPositionsRule",
    "MaxOrderRiskRule",
    "MaxPortfolioRiskRule",
    "MaxPositionNotionalRule",
    "MaxPositionQuantityRule",
    "MissingRatePolicy",
    "NettingBook",
    "NotionalMargin",
    "OrderDirection",
    "PercentEquitySizing",
    "PortfolioConfig",
    "PortfolioEngine",
    "PortfolioError",
    "PortfolioEvent",
    "PortfolioIntegrityError",
    "PortfolioRiskControl",
    "PortfolioRiskReport",
    "PortfolioSizer",
    "PortfolioSnapshot",
    "PositionLedger",
    "PositionModel",
    "PositionView",
    "Projection",
    "ProposedOrder",
    "RateSource",
    "ReturnWindow",
    "RiskAuditTrail",
    "RiskConfigurationError",
    "RiskContribution",
    "RiskDecision",
    "RiskLimits",
    "RiskPerTradeSizing",
    "RiskRule",
    "RiskState",
    "RuleResult",
    "RuleSeverity",
    "SizingRequest",
    "SizingResult",
    "SpecLeverageMargin",
    "StateAssessment",
    "StaticCorrelation",
    "StaticRates",
    "TradingDay",
    "Valuation",
    "ValuationUnavailableError",
    "assess",
    "build_book",
    "build_rules",
    "classify_direction",
    "compute_exposure",
    "compute_margin",
    "portfolio_from_result",
    "portfolio_risk",
    "project",
    "registry_from_result",
    "safe_ratio",
]
