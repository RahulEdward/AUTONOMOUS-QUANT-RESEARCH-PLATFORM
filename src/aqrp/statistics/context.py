"""Everything a metric is given, with every derived series computed once.

A hundred metrics read a dozen derived things: the return series, the log returns,
the drawdown path, the trade partition, the exposure reconstruction, the cost
totals, the effective periods per year, the risk-free vector, the benchmark
comparison. Computing each inside the metric that needs it would mean the return
series is derived forty times and the drawdown path twelve, and - worse - that two
metrics could derive them differently.

So a metric is handed a :class:`MetricContext` and reads from it. Each derived
value is computed on first request and cached for the rest of the run, exactly as
Module 018's :class:`~aqrp.validation.rules.RuleContext` caches a session
labelling.

**A metric never sees the raw result.** It sees the context, which exposes the
normalised observations and the derived series and nothing else. There is no path
from a metric back to a backtest request, a strategy, or anything that could be
re-run - which is what makes it structurally impossible for a metric to influence
the result it is measuring.

**The context is where "not applicable" is decided.** :meth:`MetricContext.missing`
returns the first declared input the source does not hold, so a metric that needs
trades over a result with none is answered without running. The reasons are
written once, here, rather than in a hundred metrics that would each phrase it
differently.

**Nothing in the context is ordered by anything but time.** No sorting by return,
no ranking, no selection of a window. The derived series are the source's own
series, cut only where a stated policy says to cut them.

Complexity. Building a context is ``O(1)``; each derived value costs its own
family's complexity once, and every subsequent read is a dictionary lookup.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.statistics.benchmark import BenchmarkComparison, compare
from aqrp.statistics.config import StatisticsConfig
from aqrp.statistics.costs import analyse as analyse_costs
from aqrp.statistics.distribution import DistributionSummary, summarise
from aqrp.statistics.drawdown import analyse as analyse_drawdown
from aqrp.statistics.enums import MetricInput, TradeSide
from aqrp.statistics.exposure import analyse as analyse_exposure
from aqrp.statistics.series import derive as derive_returns
from aqrp.statistics.trades import select_side, summarise as summarise_trades

if TYPE_CHECKING:
    from datetime import datetime

    import numpy as np
    from numpy.typing import NDArray

    from aqrp.statistics.benchmark import BenchmarkSeries
    from aqrp.statistics.costs import CostSummary
    from aqrp.statistics.drawdown import DrawdownAnalysis
    from aqrp.statistics.exposure import ExposureSummary
    from aqrp.statistics.observations import Observations
    from aqrp.statistics.series import ReturnSeries
    from aqrp.statistics.trades import TradeSummary

__all__ = ["MetricContext"]

#: Why each declared input can be missing, phrased once so that a hundred metrics
#: do not each phrase it differently.
_REASONS: dict[MetricInput, str] = {
    MetricInput.TIMESTAMPS: "the source holds no observation",
    MetricInput.EQUITY: "the source holds no equity curve",
    MetricInput.RETURNS: "the equity curve supports no return series",
    MetricInput.TRADES: "the source holds no trade records",
    MetricInput.COSTS: "the source recorded no execution costs",
    MetricInput.EXPOSURE: "the source recorded no exposure column",
    MetricInput.BENCHMARK: "no benchmark was supplied",
    MetricInput.ANNUALISATION: "no annualisation convention was declared",
    MetricInput.RISK_FREE: "the risk-free rate could not be resolved",
}


@dataclass(slots=True)
class MetricContext:
    """The observations, the conventions, and every derived series.

    Attributes:
        observations: The normalised result under measurement.
        config: The conventions the run was asked for.
        benchmark: The benchmark the caller supplied, or ``None``.

    Example:
        >>> import numpy as np
        >>> from aqrp.statistics.observations import Observations
        >>> series = Observations.of(
        ...     timestamps=np.array(
        ...         ["2026-01-01", "2026-01-02", "2026-01-03"], dtype="datetime64[ns]"
        ...     ),
        ...     equity=[100.0, 110.0, 121.0],
        ... )
        >>> context = MetricContext(observations=series, config=StatisticsConfig())
        >>> len(context.returns())
        2
        >>> context.periods_per_year() is None
        True
        >>> context.missing((MetricInput.TRADES,))
        'the source holds no trade records'
    """

    observations: Observations
    config: StatisticsConfig = field(default_factory=StatisticsConfig)
    benchmark: BenchmarkSeries | None = None
    _cache: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def count(self) -> int:
        """Return how many observations the source held."""
        return len(self.observations)

    def series(self) -> ReturnSeries:
        """Return the derived return series.

        Returns:
            The series, computed once under the configuration's non-finite and
            equity policies and cached.
        """
        if "series" not in self._cache:
            self._cache["series"] = derive_returns(
                self.observations.equity,
                non_finite=self.config.non_finite,
                equity_policy=self.config.equity,
            )
        found: ReturnSeries = self._cache["series"]
        return found

    def returns(self) -> NDArray[np.float64]:
        """Return the per-observation simple returns.

        Returns:
            The array, empty when the curve supports none.
        """
        return self.series().simple

    def log_returns(self) -> NDArray[np.float64]:
        """Return the per-observation log returns.

        Returns:
            The array, empty when an endpoint was not positive.
        """
        return self.series().logarithmic

    def drawdown(self) -> DrawdownAnalysis:
        """Return the complete drawdown path of the equity curve.

        Returns:
            The analysis, computed once and cached. Over the *whole* curve rather
            than the return series' usable window: a drawdown is a property of the
            equity, and truncating it at the first non-positive observation would
            hide the fall that produced it.
        """
        if "drawdown" not in self._cache:
            self._cache["drawdown"] = analyse_drawdown(
                self.observations.equity, instants=self.instants()
            )
        found: DrawdownAnalysis = self._cache["drawdown"]
        return found

    def instants(self) -> tuple[datetime | None, ...]:
        """Return one UTC instant per observation.

        Returns:
            The instants, computed once. Materialised as Python datetimes because
            the drawdown episodes carry them and a report renders them; the
            numeric work is all done on the ``datetime64`` column.
        """
        if "instants" not in self._cache:
            stamps = self.observations.timestamps.astype("datetime64[us]").astype(object)
            from datetime import UTC  # noqa: PLC0415 - one import per context

            self._cache["instants"] = tuple(
                moment.replace(tzinfo=UTC) if moment is not None else None for moment in stamps
            )
        found: tuple[datetime | None, ...] = self._cache["instants"]
        return found

    def trades(self, side: TradeSide = TradeSide.ALL) -> TradeSummary:
        """Return the trade statistics for one side of the book.

        Args:
            side: Which side.

        Returns:
            The summary, computed once per side and cached.
        """
        key = f"trades:{side.value}"
        if key not in self._cache:
            selected = select_side(self.observations.trades, side)
            self._cache[key] = summarise_trades(
                selected,
                label=side.value,
                levels=self.config.quantiles,
                sample=self.config.sample_variance,
                excess=self.config.excess_kurtosis,
            )
        found: TradeSummary = self._cache[key]
        return found

    def exposure(self) -> ExposureSummary:
        """Return the exposure statistics the source supports.

        Returns:
            The summary, computed once and cached.
        """
        if "exposure" not in self._cache:
            self._cache["exposure"] = analyse_exposure(self.observations)
        found: ExposureSummary = self._cache["exposure"]
        return found

    def costs(self) -> CostSummary:
        """Return the cost statistics the source recorded.

        Returns:
            The summary, computed once and cached. Built from the trade summary as
            well as the ledger, so the cost report and the trade report cannot
            disagree about how many trades there were.
        """
        if "costs" not in self._cache:
            self._cache["costs"] = analyse_costs(
                self.observations.costs, self.trades(TradeSide.ALL)
            )
        found: CostSummary = self._cache["costs"]
        return found

    def distribution(self) -> DistributionSummary:
        """Return the shape of the return series.

        Returns:
            The summary, computed once under the configuration's divisor, kurtosis
            convention and quantile levels.
        """
        if "distribution" not in self._cache:
            self._cache["distribution"] = summarise(
                self.returns(),
                levels=self.config.quantiles,
                sample=self.config.sample_variance,
                excess=self.config.excess_kurtosis,
            )
        found: DistributionSummary = self._cache["distribution"]
        return found

    def periods_per_year(self) -> float | None:
        """Return how many observations the declared convention treats as a year.

        Returns:
            The count, or ``None`` when no convention was declared or the elapsed
            span cannot support one. ``None`` is what every annualised metric turns
            into an ``UNDEFINED`` status with a reason.
        """
        if "periods_per_year" not in self._cache:
            self._cache["periods_per_year"] = self.config.annualisation.effective_periods_per_year(
                observations=len(self.returns()),
                elapsed_seconds=self.observations.elapsed_seconds(),
            )
        found: float | None = self._cache["periods_per_year"]
        return found

    def years(self) -> float | None:
        """Return the horizon in years under the declared convention.

        Returns:
            The elapsed span in years for a calendar-time convention, and the
            return count over the period count for a fixed-period one; ``None``
            when no convention was declared. The two agree by construction for a
            regularly sampled series and differ for an irregular one, which is
            precisely why the basis is recorded.
        """
        if "years" not in self._cache:
            self._cache["years"] = self._derive_years()
        found: float | None = self._cache["years"]
        return found

    def _derive_years(self) -> float | None:
        """Return the horizon in years, or ``None`` when it cannot be derived.

        Returns:
            The horizon.
        """
        policy = self.config.annualisation
        if not policy.is_declared:
            return None
        count = len(self.returns())
        if count == 0:
            return None
        periods = self.periods_per_year()
        if periods is None or periods <= 0:
            return None
        return count / periods

    def risk_free(self) -> NDArray[np.float64] | None:
        """Return the per-observation risk-free rate, aligned to the returns.

        Returns:
            The array, or ``None`` when the rate cannot be resolved - an annually
            quoted rate with no convention to de-annualise it, or a supplied series
            of the wrong length. ``None`` makes every excess-return metric
            ``UNDEFINED`` with a reason.
        """
        if "risk_free" not in self._cache:
            self._cache["risk_free"] = self.config.risk_free.per_period(
                periods_per_year=self.periods_per_year(),
                observations=len(self.returns()),
            )
        found: NDArray[np.float64] | None = self._cache["risk_free"]
        return found

    def excess_returns(self) -> NDArray[np.float64] | None:
        """Return the return series net of the risk-free rate.

        Returns:
            The array, or ``None`` when the rate could not be resolved.
        """
        rates = self.risk_free()
        if rates is None:
            return None
        return self.returns() - rates

    def comparison(self) -> BenchmarkComparison | None:
        """Return the benchmark comparison, when a benchmark was supplied.

        Returns:
            The comparison, or ``None`` when no benchmark was supplied or it does
            not align one-to-one with the return series. Nothing is resampled to
            make them meet: that is a modelling decision belonging to the caller
            who knows what the benchmark is.
        """
        if "comparison" not in self._cache:
            self._cache["comparison"] = self._derive_comparison()
        found: BenchmarkComparison | None = self._cache["comparison"]
        return found

    def _derive_comparison(self) -> BenchmarkComparison | None:
        """Return the benchmark comparison, or ``None`` when one cannot be made.

        Returns:
            The comparison.
        """
        if self.benchmark is None:
            return None
        returns = self.returns()
        if not self.benchmark.aligns_with(returns):
            return None
        return compare(
            returns,
            self.benchmark,
            risk_free=self.risk_free(),
            sample=self.config.sample_variance,
        )

    def has(self, requirement: MetricInput) -> bool:
        """Return whether the source holds one declared input.

        Args:
            requirement: The input.

        Returns:
            ``True`` when a metric declaring it can run.
        """
        return {
            MetricInput.TIMESTAMPS: self.count > 0,
            MetricInput.EQUITY: self.count > 0,
            MetricInput.RETURNS: self.series().is_usable,
            MetricInput.TRADES: self.observations.has_trades,
            MetricInput.COSTS: self.observations.has_costs,
            MetricInput.EXPOSURE: self.observations.has_exposure,
            MetricInput.BENCHMARK: self.comparison() is not None,
            MetricInput.ANNUALISATION: self.periods_per_year() is not None,
            MetricInput.RISK_FREE: self.risk_free() is not None,
        }[requirement]

    def missing(self, requirements: tuple[MetricInput, ...]) -> str:
        """Return why a metric cannot run, or the empty string when it can.

        Args:
            requirements: The inputs the metric declared.

        Returns:
            The reason for the first input the source does not hold, in the order
            the metric declared them - so a metric needing trades *and* an
            annualisation over a result with neither reports the more fundamental
            absence. Empty when every input is present.
        """
        for requirement in requirements:
            if not self.has(requirement):
                if requirement is MetricInput.RETURNS and self.series().reason:
                    return self.series().reason
                return _REASONS[requirement]
        return ""

    def warnings(self) -> tuple[str, ...]:
        """Return everything the source and the derivations had to note.

        Returns:
            The source's own warnings followed by the return series', in a fixed
            order and de-duplicated - so two runs over one result produce the same
            list.
        """
        seen: dict[str, None] = {}
        for warning in (*self.observations.warnings, *self.series().warnings):
            seen.setdefault(warning, None)
        return tuple(seen)
