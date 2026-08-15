"""Layer 2 - the quantitative domain model.

Value objects and records that describe markets, trading and research,
independent of how the platform stores, transports or displays them. Everything
here would still be true if the platform were rewritten in another language
against another database.

Rules for this layer:

* **Immutability.** Every model is frozen. A bar that can be edited after
  validation is a bar whose invariants mean nothing.
* **Validation at construction.** An object either exists and is valid, or it
  was never built. No downstream code re-checks.
* **Serialisation is part of the contract.** Every model derives from
  :class:`~aqrp.domain.base.DomainModel`, which supplies dictionary and JSON
  round-tripping, a generated JSON Schema, a content fingerprint and a versioned
  envelope for durable storage.
* **No infrastructure.** Nothing here knows about files, databases, vendors or
  configuration. Enforced by ``architecture.yaml``.

Specifications, not implementations
-----------------------------------
:class:`Indicator`, :class:`Feature` and :class:`Strategy` are **descriptions**.
The executable protocols that compute an indicator or run a strategy live in
:mod:`aqrp.indicators` and :mod:`aqrp.strategies`, and arrive with Modules 006
and 011. Keeping the description separate is what lets a recorded experiment
state exactly which rule produced it and rebuild that rule years later without
the original code object.

Groups
------

=================  ===========================================================
Market             :class:`Exchange`, :class:`Market`, :class:`Session`,
                   :class:`SessionSchedule`, :class:`Instrument`,
                   :class:`Timeframe`
Market data        :class:`Bar` (alias :data:`Candle`), :class:`BarSeries`,
                   :class:`Tick`, :class:`Quote`, :class:`Spread`
Execution          :class:`OrderRequest`, :class:`Order`, :class:`OrderResult`,
                   :class:`Position`, :class:`Trade`
Research inputs    :class:`Signal`, :class:`EntrySignal`, :class:`ExitSignal`,
                   :class:`Indicator`, :class:`Feature`,
                   :class:`FeatureVector`, :class:`StrategyRule`,
                   :class:`Strategy`, :class:`StrategyTemplate`
Research outputs   :class:`Experiment`, :class:`ExperimentResult`,
                   :class:`OptimizationJob`, :class:`OptimizationResult`,
                   :class:`Checkpoint`, :class:`ValidationResult`,
                   :class:`WalkForwardResult`, :class:`MonteCarloResult`,
                   :class:`BootstrapResult`
Measurement        :class:`PerformanceMetrics`, :class:`RiskMetrics`,
                   :class:`TradeStatistics`, :class:`Portfolio`
Knowledge          :class:`ResearchSession`, :class:`KnowledgeRecord`,
                   :class:`FailureRecord`, :class:`Dataset`,
                   :class:`DataQuality`, :class:`Report`,
                   :class:`ReportSection`, :class:`Chart`
=================  ===========================================================

Module 001 delivered the primitives the ports layer needed. Module 002 delivered
the complete model above. Module 005 extends it with trading calendars, contract
rolls and corporate actions.
"""

from __future__ import annotations

from aqrp.domain.artifacts import Chart, Report, ReportSection
from aqrp.domain.base import DomainModel, SchemaVersionError
from aqrp.domain.chunks import (
    DEFAULT_CHUNK_ROWS,
    BarChunk,
    ChunkBuilder,
    concatenate,
    empty_chunk,
)
from aqrp.domain.dataset import DataQuality, Dataset
from aqrp.domain.enums import (
    AssetClass,
    ChartType,
    ExitReason,
    ExperimentStatus,
    MarketRegime,
    OptimizationMethod,
    OrderSide,
    OrderStatus,
    OrderType,
    PositionStatus,
    PriceField,
    ReportFormat,
    RiskLevel,
    SessionType,
    Side,
    SignalType,
    StrategyType,
    TimeInForce,
    TrendDirection,
    ValidationStatus,
)
from aqrp.domain.experiments import (
    Checkpoint,
    Experiment,
    ExperimentResult,
    OptimizationJob,
    OptimizationResult,
)
from aqrp.domain.features import Feature, FeatureVector, Indicator
from aqrp.domain.instrument import Instrument, Symbol, normalise_symbol
from aqrp.domain.market import Exchange, Market, Session, SessionSchedule
from aqrp.domain.market_data import Bar, BarSeries, Candle, Quote, Spread, Tick
from aqrp.domain.metrics import PerformanceMetrics, RiskMetrics, TradeStatistics
from aqrp.domain.orders import Order, OrderRequest, OrderResult
from aqrp.domain.portfolio import Portfolio
from aqrp.domain.positions import Position, Trade
from aqrp.domain.research import FailureRecord, KnowledgeRecord, ResearchSession
from aqrp.domain.signals import EntrySignal, ExitSignal, Signal
from aqrp.domain.strategy import Strategy, StrategyRule, StrategyTemplate
from aqrp.domain.timeframe import Timeframe, TimeframeUnit
from aqrp.domain.validation import (
    BootstrapResult,
    MonteCarloResult,
    ValidationResult,
    WalkForwardResult,
)

__all__ = [
    "DEFAULT_CHUNK_ROWS",
    "AssetClass",
    "Bar",
    "BarChunk",
    "BarSeries",
    "BootstrapResult",
    "Candle",
    "Chart",
    "ChartType",
    "Checkpoint",
    "ChunkBuilder",
    "DataQuality",
    "Dataset",
    "DomainModel",
    "EntrySignal",
    "Exchange",
    "ExitReason",
    "ExitSignal",
    "Experiment",
    "ExperimentResult",
    "ExperimentStatus",
    "FailureRecord",
    "Feature",
    "FeatureVector",
    "Indicator",
    "Instrument",
    "KnowledgeRecord",
    "Market",
    "MarketRegime",
    "MonteCarloResult",
    "OptimizationJob",
    "OptimizationMethod",
    "OptimizationResult",
    "Order",
    "OrderRequest",
    "OrderResult",
    "OrderSide",
    "OrderStatus",
    "OrderType",
    "PerformanceMetrics",
    "Portfolio",
    "Position",
    "PositionStatus",
    "PriceField",
    "Quote",
    "Report",
    "ReportFormat",
    "ReportSection",
    "ResearchSession",
    "RiskLevel",
    "RiskMetrics",
    "SchemaVersionError",
    "Session",
    "SessionSchedule",
    "SessionType",
    "Side",
    "Signal",
    "SignalType",
    "Spread",
    "Strategy",
    "StrategyRule",
    "StrategyTemplate",
    "StrategyType",
    "Symbol",
    "Tick",
    "TimeInForce",
    "Timeframe",
    "TimeframeUnit",
    "Trade",
    "TradeStatistics",
    "TrendDirection",
    "ValidationResult",
    "ValidationStatus",
    "WalkForwardResult",
    "concatenate",
    "empty_chunk",
    "normalise_symbol",
]
