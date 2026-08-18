"""The analyser: select metrics, run them, and produce one reproducible result.

Everything difficult about this package is in the metric families and in the
policies. The analyser is deliberately small, and what it does is exactly five
things.

**Select.** The request's selection, or every registered metric. Selection is by
identifier order, so the set and the sequence are properties of the registry's
contents rather than of what a process happened to import.

**Answer what cannot be measured, once.** Before a metric runs, its declared inputs
are checked against the source. A metric needing trade records over a result with
none is answered ``NOT_APPLICABLE`` without running, with the reason written in one
place rather than in a hundred metrics that would each phrase it differently.

**Run, without trusting.** A metric that raises becomes an ``UNDEFINED`` value
naming the metric and the exception rather than aborting the run - because one
estimator meeting a shape it did not expect must not suppress the other hundred and
thirty-six, and the results where that happens are precisely the unusual ones. A
caller who would rather fail than under-report sets ``raise_on_metric_error``.

**Assemble the breakdowns the caller asked for.** The long/short split, the
groupings, the calendar grains. None of them is chosen here; each is on the
request.

**Produce an identity that does not depend on when it ran.** Two measurements of
one source under one configuration with one metric set produce the same identifier,
the same values in the same order and the same fingerprint. The creation time and
the elapsed milliseconds are execution metadata and reach neither.

There is nothing here that searches, ranks, selects or optimises. This package
measures completed results; it never decides which result to produce, never
compares two strategies, and never returns a best of anything. That boundary is
declared in ``architecture.yaml`` and enforced by the architecture checker.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from aqrp.__about__ import __version__
from aqrp.statistics.cache import cache_key
from aqrp.statistics.catalogue import default_registry
from aqrp.statistics.config import StatisticsConfig
from aqrp.statistics.context import MetricContext
from aqrp.statistics.enums import TradeSide
from aqrp.statistics.errors import MetricComputationError
from aqrp.statistics.identity import STATISTICS_ENGINE_VERSION, derive_identity
from aqrp.statistics.observations import Observations, observations_from_backtest
from aqrp.statistics.periods import breakdown as period_breakdown
from aqrp.statistics.request import PerformanceRequest
from aqrp.statistics.result import ExecutionMetadata, PerformanceResult
from aqrp.statistics.trades import (
    group_trades,
    sides as traded_sides,
    summarise as summarise_trades,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from aqrp.engine.result import BacktestResult
    from aqrp.statistics.cache import PerformanceCache
    from aqrp.statistics.enums import TradeGroupBy
    from aqrp.statistics.registry import Metric, MetricRegistry
    from aqrp.statistics.spec import MetricSpec
    from aqrp.statistics.trades import TradeSummary
    from aqrp.statistics.values import MetricValue

__all__ = ["PerformanceAnalyzer", "Source", "analyse_backtest"]

#: What a measurement may be asked for over: a fully specified request, an
#: already-normalised observation set, or a completed backtest the analyser adapts
#: with its own defaults.
type Source = PerformanceRequest | Observations | BacktestResult


class PerformanceAnalyzer:
    """Measures a completed result and produces one performance record.

    Example:
        >>> analyzer = PerformanceAnalyzer()
        >>> len(analyzer.available_metrics()) > 100
        True
        >>> analyzer.config.annualisation.is_declared
        False
    """

    def __init__(
        self,
        config: StatisticsConfig | None = None,
        *,
        registry: MetricRegistry | None = None,
        cache: PerformanceCache | None = None,
    ) -> None:
        """Build an analyser.

        Args:
            config: The conventions to measure under; the undeclared defaults when
                omitted, under which every annualised metric is undefined until a
                caller names a convention.
            registry: The metrics to draw on; every metric the catalogue declares
                when omitted. Passed in rather than discovered, so that a caller's
                own metric cannot change what another caller in the same process
                measures.
            cache: An optional result cache. Not global and not created by default:
                a cache a caller did not ask for is a cache whose contents depend
                on execution order.
        """
        self.config: StatisticsConfig = config if config is not None else StatisticsConfig()
        self.registry: MetricRegistry = registry if registry is not None else default_registry()
        self.cache = cache

    def available_metrics(self) -> tuple[MetricSpec, ...]:
        """Return the specification of every metric this analyser can compute.

        Returns:
            The specifications, in identifier order. What
            ``aqrp statistics list`` renders, and what a caller browses before
            choosing a selection.
        """
        return self.registry.specs()

    def analyze(self, source: Source) -> PerformanceResult:
        """Measure a completed result.

        Args:
            source: A request, a normalised observation set, or a completed
                backtest. A backtest is adapted with the analyser's own defaults;
                a caller who wants Module 014 cost breakdowns or session labels
                builds the request with
                :meth:`~aqrp.statistics.request.PerformanceRequest.of` and passes
                that.

        Returns:
            The result. Served from the cache when one was supplied and the source,
            the configuration, the metric set and the benchmark are all unchanged.

        Raises:
            MetricComputationError: If a metric raises and ``raise_on_metric_error``
                is set on the configuration.
        """
        request = self._as_request(source)
        metrics = self.registry.select(request.metrics)
        specs = tuple(metric.spec() for metric in metrics)
        key = cache_key(
            request.observations.identity,
            request.observations.content_digest(),
            request.config,
            specs,
            benchmark=request.benchmark,
        )
        if self.cache is not None:
            cached = self.cache.get(key)
            if cached is not None:
                return cached
        result = self._run(request, metrics, specs)
        if self.cache is not None:
            self.cache.put(key, result)
        return result

    def compute(self, metric_id: str, source: Source) -> MetricValue:
        """Measure one metric over a completed result.

        Args:
            metric_id: The metric's identifier.
            source: A request, a normalised observation set, or a completed
                backtest.

        Returns:
            The value.

        Raises:
            MetricNotFoundError: If nothing registers the identifier.
            MetricComputationError: If the metric raises and
                ``raise_on_metric_error`` is set.
        """
        request = self._as_request(source)
        context = self._context(request)
        return self._measure(self.registry.require(metric_id), context)

    def compute_many(
        self,
        metric_ids: Sequence[str],
        source: Source,
    ) -> tuple[MetricValue, ...]:
        """Measure several metrics over a completed result.

        Args:
            metric_ids: The identifiers, in any order.
            source: A request, a normalised observation set, or a completed
                backtest.

        Returns:
            The values, in identifier order. One context is built and its derived
            series computed once, so measuring forty metrics costs one return
            derivation rather than forty.

        Raises:
            MetricNotFoundError: If an identifier names nothing.
            MetricComputationError: If a metric raises and ``raise_on_metric_error``
                is set.
        """
        request = self._as_request(source)
        context = self._context(request)
        return tuple(self._measure(metric, context) for metric in self.registry.select(metric_ids))

    def _as_request(self, source: Source) -> PerformanceRequest:
        """Return the source as a fully specified request.

        Args:
            source: A request, observations, or a completed backtest.

        Returns:
            The request, carrying this analyser's configuration when the source did
            not bring one of its own.
        """
        if isinstance(source, PerformanceRequest):
            return source
        if isinstance(source, Observations):
            return PerformanceRequest(observations=source, config=self.config)
        return PerformanceRequest(
            observations=observations_from_backtest(source),
            config=self.config,
            name=source.name,
        )

    def _context(self, request: PerformanceRequest) -> MetricContext:
        """Build the shared context for one request.

        Args:
            request: What was asked for.

        Returns:
            The context, with every derived series computed lazily and once.
        """
        return MetricContext(
            observations=request.observations,
            config=request.config,
            benchmark=request.benchmark,
        )

    def _measure(self, metric: Metric, context: MetricContext) -> MetricValue:
        """Run one metric, converting a failure into an undefined value.

        Args:
            metric: The metric.
            context: The shared context.

        Returns:
            The value. A metric whose declared inputs are not all present is
            answered ``NOT_APPLICABLE`` without running.

        Raises:
            MetricComputationError: If the metric raises and the configuration asks
                for failures to be raised.
        """
        absent = context.missing(metric.requires)
        if absent:
            return metric.not_applicable(absent)
        try:
            return metric.measure(context)
        except Exception as error:
            if context.config.raise_on_metric_error:
                message = "a metric raised while measuring"
                raise MetricComputationError(
                    message,
                    context={"metric_id": metric.metric_id, "error": repr(error)},
                ) from error
            return metric.undefined(f"the metric raised {type(error).__name__}: {error}")

    def _run(
        self,
        request: PerformanceRequest,
        metrics: tuple[Metric, ...],
        specs: tuple[MetricSpec, ...],
    ) -> PerformanceResult:
        """Measure everything the request asked for.

        Args:
            request: What was asked for.
            metrics: The selected metrics, in identifier order.
            specs: Their specifications, in the same order.

        Returns:
            The result.
        """
        started = time.perf_counter()
        context = self._context(request)
        values = {metric.metric_id: self._measure(metric, context) for metric in metrics}
        identity = derive_identity(
            request.observations.identity,
            request.observations.content_digest(),
            request.config,
            specs,
            benchmark=request.benchmark,
        )
        return PerformanceResult(
            identity=identity,
            config=request.config,
            values=values,
            specs=specs,
            drawdown=context.drawdown(),
            trades=self._sides(request, context),
            groups=self._groups(request, context),
            periods={
                grain: period_breakdown(request.observations, grain) for grain in request.grains
            },
            exposure=context.exposure(),
            costs=context.costs(),
            comparison=context.comparison(),
            warnings=self._warnings(request, context),
            source=request.observations.describe(),
            execution=ExecutionMetadata(
                duration_ms=(time.perf_counter() - started) * 1000.0,
                observations=len(request.observations),
                trades=len(request.observations.trades),
                metrics_computed=len(values),
                engine_version=STATISTICS_ENGINE_VERSION,
                platform_version=__version__,
            ),
        )

    def _sides(
        self,
        request: PerformanceRequest,
        context: MetricContext,
    ) -> dict[TradeSide, TradeSummary]:
        """Return the trade statistics per side of the book.

        Args:
            request: What was asked for.
            context: The shared context.

        Returns:
            ``all`` always, and ``long`` and ``short`` only where the result
            actually traded them - a long-only rule has no short statistics rather
            than short statistics that are all zero.
        """
        if not request.sides:
            return {TradeSide.ALL: context.trades(TradeSide.ALL)}
        found = traded_sides(request.observations.trades)
        return {side: context.trades(side) for side in found}

    def _groups(
        self,
        request: PerformanceRequest,
        context: MetricContext,
    ) -> dict[TradeGroupBy, dict[str, TradeSummary]]:
        """Return the trade statistics for each grouping the caller asked for.

        Args:
            request: What was asked for.
            context: The shared context, for the distribution conventions.

        Returns:
            Grouping to group key to summary, each mapping in sorted key order and
            never in an order derived from what the groups earned.
        """
        found: dict[TradeGroupBy, dict[str, TradeSummary]] = {}
        for grouping in request.groupings:
            rows = group_trades(request.observations.trades, grouping)
            found[grouping] = {
                key: summarise_trades(
                    members,
                    label=key,
                    levels=context.config.quantiles,
                    sample=context.config.sample_variance,
                    excess=context.config.excess_kurtosis,
                )
                for key, members in rows
            }
        return found

    def _warnings(
        self,
        request: PerformanceRequest,
        context: MetricContext,
    ) -> tuple[str, ...]:
        """Return everything the run had to assume or could not do.

        Args:
            request: What was asked for.
            context: The shared context.

        Returns:
            The source's warnings, the return derivation's, and one more for a
            benchmark that was supplied but did not align - which is otherwise
            invisible, because the benchmark metrics would simply all be absent.
        """
        found = list(context.warnings())
        if request.benchmark is not None and context.comparison() is None:
            found.append(
                f"the benchmark {request.benchmark.name!r} holds "
                f"{len(request.benchmark)} return(s) against the result's "
                f"{len(context.returns())}; no comparison was made and nothing was resampled"
            )
        if not request.config.annualisation.is_declared:
            found.append(
                "no annualisation convention was declared, so every annualised metric is undefined"
            )
        return tuple(found)

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return (
            f"PerformanceAnalyzer(metrics={len(self.registry)}, config={self.config.config_id!r})"
        )


def analyse_backtest(
    result: BacktestResult,
    config: StatisticsConfig | None = None,
    **overrides: Any,
) -> PerformanceResult:
    """Measure a completed backtest with one call.

    Args:
        result: The completed run. Read, never modified.
        config: The conventions; the undeclared defaults when omitted.
        **overrides: Any other field of
            :class:`~aqrp.statistics.request.PerformanceRequest` - a benchmark,
            a metric selection, groupings, calendar grains.

    Returns:
        The performance result.
    """
    request = PerformanceRequest.of(result, config=config or StatisticsConfig(), **overrides)
    return PerformanceAnalyzer(request.config).analyze(request)
