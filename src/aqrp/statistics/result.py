"""The performance result: every value, every absence, and how it was produced.

This is the artefact that travels into an experiment record and out of a report.
Four properties matter more than what it contains.

**An absent number is never a zero.** The values are held by identifier, each
carrying its own status, and the result breaks the three statuses into their own
views: :attr:`PerformanceResult.defined`, :attr:`PerformanceResult.undefined` and
:attr:`PerformanceResult.not_applicable`. A consumer that wants "everything that
could be measured" gets exactly that, and a consumer that wants to know what could
not is told which and why.

**The conventions travel with the numbers.** The configuration is on the result -
the annualisation, the risk-free rate, the divisors, the thresholds, the policies -
because a Sharpe ratio of 1.8 without them is a claim nobody can reproduce.

**The warnings are not decoration.** They are where the run says what it had to
assume or could not do: that impact was never recorded, that the equity curve was
truncated where it reached zero, that the benchmark did not align. A headline
number read without them is a number without its units.

**It is reproducible.** The identity, the ordering and the contents of two results
over one source under one configuration with one metric set are identical. The
creation timestamp and the elapsed time are recorded as execution metadata,
excluded from every fingerprint, and are the only fields that differ between two
such runs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from aqrp.statistics.enums import MetricStatus
from aqrp.utils.hashing import hash_value
from aqrp.utils.serialization import dump_json

if TYPE_CHECKING:
    from aqrp.statistics.benchmark import BenchmarkComparison
    from aqrp.statistics.config import StatisticsConfig
    from aqrp.statistics.costs import CostSummary
    from aqrp.statistics.drawdown import DrawdownAnalysis
    from aqrp.statistics.enums import MetricCategory, PeriodGrain, TradeGroupBy, TradeSide
    from aqrp.statistics.exposure import ExposureSummary
    from aqrp.statistics.identity import PerformanceIdentity
    from aqrp.statistics.periods import PeriodBreakdown
    from aqrp.statistics.spec import MetricSpec
    from aqrp.statistics.trades import TradeSummary
    from aqrp.statistics.values import MetricValue

__all__ = ["ExecutionMetadata", "PerformanceResult"]


@dataclass(frozen=True, slots=True, kw_only=True)
class ExecutionMetadata:
    """When and how the run happened, and nothing the numbers depend on.

    Held separately from the result's substance and excluded from every
    fingerprint. A reader wants to know that a result is four months old; a cache
    and a comparison must not.

    Attributes:
        created_at: When the run finished, UTC.
        duration_ms: How long it took, in milliseconds.
        observations: How many points were measured.
        trades: How many trades were measured.
        metrics_computed: How many metrics ran.
        engine_version: The statistics engine's version.
        platform_version: The platform's version.

    Example:
        >>> ExecutionMetadata(observations=252).observations
        252
    """

    created_at: datetime = field(default_factory=lambda: datetime.now(tz=UTC))
    duration_ms: float = 0.0
    observations: int = 0
    trades: int = 0
    metrics_computed: int = 0
    engine_version: str = ""
    platform_version: str = ""

    def describe(self) -> dict[str, Any]:
        """Return the metadata as a JSON-ready mapping.

        Returns:
            Every field, with the instant as an ISO string.
        """
        return {
            "created_at": self.created_at.isoformat(),
            "duration_ms": round(self.duration_ms, 3),
            "observations": self.observations,
            "trades": self.trades,
            "metrics_computed": self.metrics_computed,
            "engine_version": self.engine_version,
            "platform_version": self.platform_version,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class PerformanceResult:
    """Everything one statistics run measured, and everything it could not.

    Attributes:
        identity: Which measurement this was.
        config: The conventions the numbers were produced under.
        values: Metric identifier to value, in identifier order.
        specs: The specification of every metric that ran, in identifier order.
        drawdown: The complete drawdown path and its aggregates.
        trades: Trade statistics per side - ``all`` always, and ``long`` and
            ``short`` only where the result traded them.
        groups: Grouping to group key to trade statistics, in sorted key order and
            never ranked.
        periods: Calendar grain to its breakdown.
        exposure: What was held, and which tier of the source each figure came
            from.
        costs: What trading cost, as recorded.
        comparison: The benchmark comparison, when one was supplied and aligned.
        warnings: What the run had to assume or could not do.
        source: A description of what was measured.
        execution: When and how the run happened. Excluded from every fingerprint.

    Example:
        >>> from aqrp.statistics.config import StatisticsConfig
        >>> from aqrp.statistics.drawdown import DrawdownAnalysis
        >>> from aqrp.statistics.identity import PerformanceIdentity
        >>> import numpy as np
        >>> result = PerformanceResult(
        ...     identity=PerformanceIdentity(
        ...         result_id="ps-1",
        ...         config_id="sc-1",
        ...         metric_set_id="ms-1",
        ...         source_id="run-1",
        ...     ),
        ...     config=StatisticsConfig(),
        ...     drawdown=DrawdownAnalysis(path=np.zeros(0)),
        ... )
        >>> result.count
        0
        >>> result.get("risk.sharpe") is None
        True
    """

    identity: PerformanceIdentity
    config: StatisticsConfig
    values: dict[str, MetricValue] = field(default_factory=dict)
    specs: tuple[MetricSpec, ...] = ()
    drawdown: DrawdownAnalysis
    trades: dict[TradeSide, TradeSummary] = field(default_factory=dict)
    groups: dict[TradeGroupBy, dict[str, TradeSummary]] = field(default_factory=dict)
    periods: dict[PeriodGrain, PeriodBreakdown] = field(default_factory=dict)
    exposure: ExposureSummary | None = None
    costs: CostSummary | None = None
    comparison: BenchmarkComparison | None = None
    warnings: tuple[str, ...] = ()
    source: dict[str, Any] = field(default_factory=dict)
    execution: ExecutionMetadata = field(default_factory=ExecutionMetadata)

    @property
    def result_id(self) -> str:
        """Return the deterministic identifier of this measurement."""
        return self.identity.result_id

    @property
    def count(self) -> int:
        """Return how many metric values the result holds."""
        return len(self.values)

    def get(self, metric_id: str) -> MetricValue | None:
        """Return one metric's value.

        Args:
            metric_id: The identifier.

        Returns:
            The value, or ``None`` when the metric was not computed. ``None``
            rather than a zero, and distinct from an ``UNDEFINED`` value: "not
            asked for" and "asked for and has no answer" are different facts.
        """
        return self.values.get(metric_id)

    def value_of(self, metric_id: str) -> float | None:
        """Return one metric's number, when it has one.

        Args:
            metric_id: The identifier.

        Returns:
            The number, or ``None`` when the metric was not computed or has no
            value. A caller that needs to tell those apart reads :meth:`get`.
        """
        found = self.values.get(metric_id)
        if found is None or not found.is_defined:
            return None
        return found.value

    def of_status(self, status: MetricStatus) -> tuple[MetricValue, ...]:
        """Return every value with one status, in identifier order.

        Args:
            status: The status.

        Returns:
            The values.
        """
        return tuple(value for value in self.values.values() if value.status is status)

    @property
    def defined(self) -> tuple[MetricValue, ...]:
        """Return every metric that produced a number."""
        return self.of_status(MetricStatus.DEFINED)

    @property
    def undefined(self) -> tuple[MetricValue, ...]:
        """Return every metric whose mathematics had no answer."""
        return self.of_status(MetricStatus.UNDEFINED)

    @property
    def not_applicable(self) -> tuple[MetricValue, ...]:
        """Return every metric whose input the source never held."""
        return self.of_status(MetricStatus.NOT_APPLICABLE)

    def of_category(self, category: MetricCategory) -> tuple[MetricValue, ...]:
        """Return every value in one category, in identifier order.

        Args:
            category: The category.

        Returns:
            The values.
        """
        wanted = {spec.metric_id for spec in self.specs if spec.category is category}
        return tuple(value for key, value in self.values.items() if key in wanted)

    def in_namespace(self, namespace: str) -> tuple[MetricValue, ...]:
        """Return every value in one identifier namespace, in identifier order.

        Args:
            namespace: The namespace, without the dot.

        Returns:
            The values.
        """
        return tuple(value for key, value in self.values.items() if key.startswith(f"{namespace}."))

    def spec_of(self, metric_id: str) -> MetricSpec | None:
        """Return one metric's specification.

        Args:
            metric_id: The identifier.

        Returns:
            The specification, or ``None`` when the metric did not run.
        """
        for spec in self.specs:
            if spec.metric_id == metric_id:
                return spec
        return None

    def counts(self) -> dict[str, int]:
        """Return how many values fell into each status.

        Returns:
            A mapping with every status present, so a reader never has to infer a
            zero from an absent key.
        """
        tally = {status.value: 0 for status in MetricStatus}
        for value in self.values.values():
            tally[value.status.value] += 1
        return tally

    def fingerprint(self) -> str:
        """Return a content digest over everything the result says.

        Returns:
            A hex digest over the identity, the configuration, every value and
            every warning. The execution metadata is excluded, so two runs over one
            source under one configuration produce the same digest however long
            apart they ran.
        """
        return hash_value(
            {
                "identity": self.identity.describe(),
                "config": self.config.describe(),
                "values": [value.describe() for value in self.values.values()],
                "warnings": list(self.warnings),
            }
        )

    def describe(self, *, periods: int = 24) -> dict[str, Any]:
        """Return the result as a JSON-ready mapping.

        Args:
            periods: How many buckets of each period breakdown to include. Bounded
                because a decade of hourly bars has eighty thousand of them.

        Returns:
            The identity, the conventions, every value, the breakdowns and the
            warnings.
        """
        return {
            "identity": self.identity.describe(),
            "fingerprint": self.fingerprint(),
            "source": self.source,
            "config": self.config.describe(),
            "counts": self.counts(),
            "values": {key: value.describe() for key, value in self.values.items()},
            "drawdown": self.drawdown.describe(),
            "trades": {side.value: summary.describe() for side, summary in self.trades.items()},
            "groups": {
                grouping.value: {key: summary.describe() for key, summary in sorted(rows.items())}
                for grouping, rows in self.groups.items()
            },
            "periods": {
                grain.value: found.describe(limit=periods) for grain, found in self.periods.items()
            },
            "exposure": self.exposure.describe() if self.exposure else None,
            "costs": self.costs.describe() if self.costs else None,
            "benchmark": self.comparison.describe() if self.comparison else None,
            "warnings": list(self.warnings),
            "execution": self.execution.describe(),
        }

    def to_json(self) -> str:
        """Return the result as indented JSON.

        Returns:
            The document. Bounded by :meth:`describe`, so the drawdown path and the
            per-observation columns are not in it - those belong in a columnar
            artefact, not a JSON record.
        """
        return dump_json(self.describe(), indent=2)

    def lines(self, *, limit: int = 40) -> tuple[str, ...]:
        """Return the result as human-readable lines.

        Args:
            limit: How many metric values to render.

        Returns:
            The identity, the conventions, the defined values and every warning.
            The warnings are always included: a rendering that dropped them would
            be the one people quote.
        """
        tally = self.counts()
        headline = (
            f"  {tally['defined']} defined, {tally['undefined']} undefined, "
            f"{tally['not_applicable']} not applicable"
        )
        rendered = [f"{self.identity}", headline]
        rendered.extend(f"  {line}" for line in self.config.lines())
        rendered.extend(
            f"  {value.metric_id:<40} {_render(value.value)}"
            for value in list(self.defined)[:limit]
        )
        rendered.extend(f"  warning        {warning}" for warning in self.warnings)
        return tuple(rendered)

    def __str__(self) -> str:
        """Return a compact human rendering."""
        tally = self.counts()
        return (
            f"{self.identity.result_id}: {tally['defined']} defined, "
            f"{tally['undefined']} undefined, {tally['not_applicable']} n/a"
        )

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return (
            f"PerformanceResult(result_id={self.identity.result_id!r}, "
            f"metrics={self.count}, warnings={len(self.warnings)})"
        )


#: Above this magnitude, and below its reciprocal-ish counterpart, a value is
#: rendered in significant figures rather than in fixed decimals.
_LARGE = 1000.0
_SMALL = 0.0001


def _render(value: float | None) -> str:
    """Return one number formatted for a terminal.

    Args:
        value: The number, or ``None``.

    Returns:
        A fixed-precision rendering, or a dash when there is no number.
    """
    if value is None:
        return "-"
    if abs(value) >= _LARGE or (value != 0 and abs(value) < _SMALL):
        return f"{value:,.4g}"
    return f"{value:,.6f}".rstrip("0").rstrip(".")
