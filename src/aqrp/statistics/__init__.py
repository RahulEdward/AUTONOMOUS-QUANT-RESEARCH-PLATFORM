"""Module 019 - Performance statistics.

The measurement layer. It turns a completed result into deterministic,
mathematically defensible statistics, and it refuses everything else::

    from aqrp.statistics import (
        AnnualisationPolicy,
        PerformanceAnalyzer,
        PerformanceRequest,
        StatisticsConfig,
    )

    config = StatisticsConfig().with_annualisation(AnnualisationPolicy.trading_days())
    report = PerformanceAnalyzer(config).analyze(result)

    report.value_of("risk.sharpe")  # a number, or None
    report.get("trade.profit_factor")  # the value, with its status and reason
    report.undefined  # what the mathematics could not answer
    report.not_applicable  # what the source never recorded

**What did this result do?** That is the whole scope. This package does not
generate, mutate, rank, score, select or optimise a strategy; does not search a
parameter space; does not choose a benchmark, a period or a subset; and does not
alter the result it is handed. It measures completed work, and it sits below every
module that draws a conclusion from the measurement.

Seven properties hold everywhere in the package.

**A missing number is never a zero.** Every value carries a status. ``UNDEFINED``
means every input was present and the mathematics has no answer - a zero
denominator, a variance of zero, too few observations. ``NOT_APPLICABLE`` means an
input the metric needs was never in the source - no trades, no benchmark, no
recorded impact. A report that rendered both as ``0.00`` would say that a strategy
which never lost, a strategy with no trades and a strategy nobody measured are the
same row.

**No convention is ever assumed.** The annualisation basis starts *undeclared*, and
while it is, every annualised metric is undefined with that as its reason. There is
no default of 252, 365 or 24/7 anywhere: the same hourly series annualised at 252
reports a Sharpe ratio nearly five times too large, and nothing in the number says
so. The risk-free rate starts at zero and *records* that it did.

**A ratio is not silently infinite.** A zero denominator produces a status and a
reason. The infinite form exists, is reached only when a caller sets it by name,
and is never the platform's own choice - an infinite profit factor sorts above
every finite one in every table ever built from it, and the strategy that produced
it merely never lost.

**Trade statistics come from trade records.** Never from the sign of bar returns,
which counts bars rather than decisions and produces a plausible win rate for a
strategy that never closed a position. Where a source holds no trades, the whole
family is ``NOT_APPLICABLE``.

**Recorded economics are analysed, never re-modelled.** Costs are sums of lines the
source already recorded. A component it did not record - market impact and venue
fees, which a backtest result nets into its fill prices - is absent rather than
zero, and becomes measurable only when the caller supplies Module 014's
:class:`~aqrp.execution.costing.CostBreakdown` records.

**The drawdown path is kept whole.** Every peak-to-peak episode is reconstructed
with its trough, its recovery and whether it recovered at all, and the aggregates
read that path. A strategy that fell 20% and recovered in a week and one that fell
20% and stayed down three years share a maximum drawdown and nothing else.

**A run is reproducible and reads no clock.** The same source, the same
configuration and the same metric definitions produce the same result identifier,
the same values in the same order and the same fingerprint. The creation time is
metadata and reaches neither.

Boundary
    Layer: **application**. Depends on the kernel, utilities, the domain,
    configuration, observability, and - inside its own layer - on
    :mod:`aqrp.engine` and :mod:`aqrp.execution` for the result and cost records it
    reads. It may not import any research module above it:
    ``robustness``, ``optimization``, ``ml``, ``experiments``, ``research``,
    ``knowledge``, ``memory`` or ``agents``, nor any package owned by a roadmap
    module numbered after 019. Declared in ``architecture.yaml`` under
    ``boundaries:`` and recorded in
    `ADR-0027 <../../../docs/adr/0027-performance-statistics-measure-and-do-not-rank.md>`_.

Submodules:
    analyzer: Select, run, assemble - and the public entry point.
    benchmark: Comparison against a benchmark the caller supplied.
    cache: Results, keyed so one run's numbers never serve another.
    catalogue: The metric families, declared as data.
    config: Every convention, as one recordable value.
    context: What a metric is given, with each derived series computed once.
    costs: Recorded economics summed; never a second cost model.
    distribution: The shape of any sample, computed one way.
    drawdown: The whole peak-to-trough path, not the deepest point on it.
    enums: The closed vocabularies a statistic is described with.
    errors: The typed failures.
    exposure: What was held, and which tier of the source said so.
    identity: Which measurement this was, derived from its inputs alone.
    numerics: Numerically stable primitives every family is built from.
    observations: The normalised view of a completed result.
    periods: The same statistics, cut by a calendar bucket.
    policies: Annualisation and the risk-free rate, both explicit.
    registry: The metric contract and the set a run may draw on.
    request: What a caller asked to have measured.
    result: Every value, every absence, and how it was produced.
    series: The return series, derived once under a stated policy.
    spec: What a metric is, as a value a report can carry.
    trades: Trade statistics, read from trade records and nothing else.
    values: What one metric produced, and how sure it is.

See ``docs/STATISTICS.md`` for the metric definitions, the conventions, the
edge-case policy and the limitations.
"""

from __future__ import annotations

from aqrp.statistics.analyzer import PerformanceAnalyzer, Source, analyse_backtest
from aqrp.statistics.benchmark import BenchmarkComparison, BenchmarkSeries, compare
from aqrp.statistics.cache import (
    DEFAULT_CACHE_ENTRIES,
    CacheStatistics,
    PerformanceCache,
    cache_key,
)
from aqrp.statistics.catalogue import all_metrics, default_registry
from aqrp.statistics.config import DEFAULT_QUANTILES, StatisticsConfig
from aqrp.statistics.context import MetricContext
from aqrp.statistics.costs import CostSummary
from aqrp.statistics.distribution import DistributionSummary, summarise
from aqrp.statistics.drawdown import DrawdownAnalysis, DrawdownEpisode
from aqrp.statistics.enums import (
    AnnualisationBasis,
    Compounding,
    CostComponent,
    EquityPolicy,
    MetricCategory,
    MetricInput,
    MetricStatus,
    MetricUnit,
    NonFinitePolicy,
    PeriodGrain,
    RateQuote,
    RiskFreeBasis,
    TradeGroupBy,
    TradeSide,
    UndefinedPolicy,
)
from aqrp.statistics.errors import (
    MetricComputationError,
    MetricNotFoundError,
    MetricRegistrationError,
    PerformanceStatisticsError,
    SourceUnusableError,
    StatisticsConfigError,
)
from aqrp.statistics.exposure import ExposureSummary
from aqrp.statistics.identity import (
    STATISTICS_ENGINE_VERSION,
    PerformanceIdentity,
    derive_identity,
    metric_set_id,
)
from aqrp.statistics.observations import (
    CostLedger,
    Observations,
    SourceRef,
    costs_from_breakdowns,
    observations_from_backtest,
)
from aqrp.statistics.periods import PeriodBreakdown, PeriodStatistics
from aqrp.statistics.policies import AnnualisationPolicy, RiskFreePolicy
from aqrp.statistics.registry import METRIC_CONTRACT_VERSION, Metric, MetricRegistry
from aqrp.statistics.request import PerformanceRequest
from aqrp.statistics.result import ExecutionMetadata, PerformanceResult
from aqrp.statistics.series import ReturnSeries
from aqrp.statistics.spec import METRIC_NAMESPACES, Direction, MetricSpec
from aqrp.statistics.trades import TradeSummary
from aqrp.statistics.values import ConfidenceInterval, MetricValue

__all__ = [
    "DEFAULT_CACHE_ENTRIES",
    "DEFAULT_QUANTILES",
    "METRIC_CONTRACT_VERSION",
    "METRIC_NAMESPACES",
    "STATISTICS_ENGINE_VERSION",
    "AnnualisationBasis",
    "AnnualisationPolicy",
    "BenchmarkComparison",
    "BenchmarkSeries",
    "CacheStatistics",
    "Compounding",
    "ConfidenceInterval",
    "CostComponent",
    "CostLedger",
    "CostSummary",
    "Direction",
    "DistributionSummary",
    "DrawdownAnalysis",
    "DrawdownEpisode",
    "EquityPolicy",
    "ExecutionMetadata",
    "ExposureSummary",
    "Metric",
    "MetricCategory",
    "MetricComputationError",
    "MetricContext",
    "MetricInput",
    "MetricNotFoundError",
    "MetricRegistrationError",
    "MetricRegistry",
    "MetricSpec",
    "MetricStatus",
    "MetricUnit",
    "MetricValue",
    "NonFinitePolicy",
    "Observations",
    "PerformanceAnalyzer",
    "PerformanceCache",
    "PerformanceIdentity",
    "PerformanceRequest",
    "PerformanceResult",
    "PerformanceStatisticsError",
    "PeriodBreakdown",
    "PeriodGrain",
    "PeriodStatistics",
    "RateQuote",
    "ReturnSeries",
    "RiskFreeBasis",
    "RiskFreePolicy",
    "Source",
    "SourceRef",
    "SourceUnusableError",
    "StatisticsConfig",
    "StatisticsConfigError",
    "TradeGroupBy",
    "TradeSide",
    "TradeSummary",
    "UndefinedPolicy",
    "all_metrics",
    "analyse_backtest",
    "cache_key",
    "compare",
    "costs_from_breakdowns",
    "default_registry",
    "derive_identity",
    "metric_set_id",
    "observations_from_backtest",
    "summarise",
]
