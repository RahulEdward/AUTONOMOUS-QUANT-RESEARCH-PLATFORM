"""Comparing a run against a baseline, under a tolerance somebody declared.

Three records and one service. :class:`BenchmarkRegression` is what one metric
did; :class:`BenchmarkComparison` collects them for one run against one baseline;
:class:`ToleranceSet` is the declared thresholds; :class:`BenchmarkComparator`
performs the comparison.

**Every tolerance is declared by the caller.** Module 029's contract puts it as
*no automatic threshold tuning*, and there is nothing here that derives a
threshold from observed variance, widens one after a failure, or learns anything.
A tolerance learned from the data is a tolerance that grows every time the system
gets slower, and after a year of that a benchmark suite is an expensive way of
confirming that today resembles yesterday.

**The comparison compares medians, and says so.** Two distributions could be
compared many ways - means, minima, a test for a difference in location - and
each answers a slightly different question. This one compares medians because a
median is robust to the one outlier a shared machine produces, and it records
which statistic it used on every regression so a reader never has to guess. It
does **not** run a significance test: doing that properly needs assumptions about
the distribution of timings that this layer is in no position to make, and doing
it improperly produces a p-value that looks authoritative. The dispersion is on
the record beside the median, where a reader can see it.

**Four things stop a comparison from being made, and each is reported rather
than resolved.** A missing measurement on either side is ``INDETERMINATE``, never
"fine". Two different specifications are ``INCOMPARABLE``. An
environment-dependent metric measured in two different environments is
``INCOMPARABLE`` unless the caller explicitly allows it. And a metric whose
regression direction is ``NEITHER`` is reported as ``CHANGED``, because a larger
workload is not a worse one.

**Nothing here ranks.** A comparison is between one run and one baseline. There
is no method that takes several runs and orders them, none that picks the
fastest, and none that returns a winner.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

from aqrp.benchmarking.enums import (
    BenchmarkMetric,
    ComparisonOutcome,
    RegressionDirection,
)
from aqrp.benchmarking.errors import BenchmarkSpecError
from aqrp.benchmarking.identity import (
    canonical_payload,
    comparison_identity,
    content_digest,
)
from aqrp.benchmarking.serialization import (
    field_documents,
    field_mapping,
    field_number,
    field_str,
    sorted_mapping,
    stamp,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from aqrp.benchmarking.baseline import BenchmarkBaseline
    from aqrp.benchmarking.measurement import BenchmarkMeasurement
    from aqrp.benchmarking.run import BenchmarkRun

__all__ = [
    "DEFAULT_TOLERANCE",
    "BenchmarkComparator",
    "BenchmarkComparison",
    "BenchmarkRegression",
    "ToleranceSet",
]

#: The relative tolerance applied to a metric the caller named no tolerance for.
#: Ten per cent, and it is a **default rather than a derived value** - it was
#: chosen once, it is written here where anybody can read it, and nothing moves
#: it. A caller who knows their benchmark's noise floor states their own.
DEFAULT_TOLERANCE: Final[float] = 0.10


@dataclass(frozen=True, slots=True, kw_only=True)
class ToleranceSet:
    """How much movement the caller has declared to be uninteresting.

    Attributes:
        default: The relative tolerance for any metric not named below.
        per_metric: Relative tolerances by metric, overriding the default.
        allow_cross_environment: Whether to compare an environment-dependent
            metric across two different declared environments. **Off by
            default**: doing it silently is how a faster CI box gets reported as
            a code improvement.

    Raises:
        BenchmarkSpecError: If any tolerance is negative.

    Example:
        >>> tolerances = ToleranceSet(
        ...     default=0.05,
        ...     per_metric={BenchmarkMetric.PEAK_MEMORY_BYTES: 0.01},
        ... )
        >>> tolerances.for_metric(BenchmarkMetric.PEAK_MEMORY_BYTES)
        0.01
        >>> tolerances.for_metric(BenchmarkMetric.ELAPSED_SECONDS)
        0.05
    """

    default: float = DEFAULT_TOLERANCE
    per_metric: Mapping[BenchmarkMetric, float] = field(default_factory=dict)
    allow_cross_environment: bool = False

    def __post_init__(self) -> None:
        """Refuse a tolerance that cannot mean anything.

        Raises:
            BenchmarkSpecError: If the default or any per-metric tolerance is
                negative. A tolerance of zero is permitted and means "any
                movement at all counts", which is a legitimate and occasionally
                correct thing to ask for.
        """
        if self.default < 0:
            message = "a benchmark tolerance must not be negative"
            raise BenchmarkSpecError(message, context={"default": self.default})
        for metric, value in self.per_metric.items():
            if value < 0:
                message = "a benchmark tolerance must not be negative"
                raise BenchmarkSpecError(
                    message, context={"metric": metric.value, "tolerance": value}
                )

    def for_metric(self, metric: BenchmarkMetric) -> float:
        """Return the declared tolerance for one metric.

        Args:
            metric: The metric.

        Returns:
            The per-metric tolerance if one was declared, otherwise the default.
        """
        return self.per_metric.get(metric, self.default)

    @property
    def digest(self) -> str:
        """Return a fingerprint of the declared tolerances.

        Returns:
            A digest. Carried into a comparison's identity, because the same two
            runs compared under different tolerances are two comparisons - and
            one may say "regressed" while the other says "within tolerance".
        """
        return content_digest(
            {
                "default": self.default,
                "per_metric": {
                    metric.value: self.per_metric[metric]
                    for metric in sorted(self.per_metric, key=lambda m: m.value)
                },
                "allow_cross_environment": self.allow_cross_environment,
            },
            field="tolerances",
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the tolerances as a canonical JSON-ready mapping."""
        return stamp(
            {
                "default": self.default,
                "per_metric": {
                    metric.value: self.per_metric[metric]
                    for metric in sorted(self.per_metric, key=lambda m: m.value)
                },
                "allow_cross_environment": self.allow_cross_environment,
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ToleranceSet:
        """Rebuild a tolerance set from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The tolerances.

        Raises:
            BenchmarkSpecError: If a metric names no known member.
        """
        raw = field_mapping(payload, "per_metric")
        per_metric: dict[BenchmarkMetric, float] = {}
        for key, value in raw.items():
            try:
                per_metric[BenchmarkMetric(str(key))] = float(value)
            except ValueError as error:
                message = "a tolerance names a metric this build does not know"
                raise BenchmarkSpecError(
                    message,
                    context={"found": str(key), "known": [m.value for m in BenchmarkMetric]},
                ) from error
        return cls(
            default=float(payload.get("default", DEFAULT_TOLERANCE)),
            per_metric=per_metric,
            allow_cross_environment=bool(payload.get("allow_cross_environment", False)),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"tolerance {self.default:.1%} ({len(self.per_metric)} overrides)"


@dataclass(frozen=True, slots=True, kw_only=True)
class BenchmarkRegression:
    """What one metric did, relative to a baseline and a declared tolerance.

    Named for the case people care about; it reports improvements and
    non-events too.

    Attributes:
        metric: What was compared.
        outcome: What it did.
        baseline_value: The baseline's statistic. ``None`` when the baseline had
            no measurement.
        run_value: The run's statistic. ``None`` when the run had none.
        relative_change: ``(run - baseline) / |baseline|``, or ``None`` when
            either side is missing or the baseline is zero. **``None``, not
            infinity**: a change from zero is undefined, and reporting it as
            infinite would put a meaningless number at the top of a board.
        tolerance: The relative tolerance that was applied.
        statistic: Which statistic was compared - ``"median"``. Recorded on every
            regression so a reader never has to guess.
        reason: Why the comparison could not be made, for the inconclusive
            outcomes.

    Example:
        >>> change = BenchmarkRegression(
        ...     metric=BenchmarkMetric.ELAPSED_SECONDS,
        ...     outcome=ComparisonOutcome.REGRESSED,
        ...     baseline_value=1.0,
        ...     run_value=1.5,
        ...     relative_change=0.5,
        ...     tolerance=0.1,
        ... )
        >>> change.is_regression
        True
    """

    metric: BenchmarkMetric
    outcome: ComparisonOutcome
    baseline_value: float | None = None
    run_value: float | None = None
    relative_change: float | None = None
    tolerance: float = DEFAULT_TOLERANCE
    statistic: str = "median"
    reason: str = ""

    @property
    def is_regression(self) -> bool:
        """Return whether this metric moved the wrong way beyond the tolerance."""
        return self.outcome.is_regression

    @property
    def is_conclusive(self) -> bool:
        """Return whether the comparison could say anything at all."""
        return self.outcome.is_conclusive

    def to_dict(self) -> dict[str, Any]:
        """Return the comparison as a canonical JSON-ready mapping."""
        return stamp(
            {
                "metric": self.metric.value,
                "outcome": self.outcome.value,
                "baseline_value": self.baseline_value,
                "run_value": self.run_value,
                "relative_change": self.relative_change,
                "tolerance": self.tolerance,
                "statistic": self.statistic,
                "reason": self.reason,
                "direction": self.metric.regression_direction.value,
                "environment_dependent": self.metric.is_environment_dependent,
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> BenchmarkRegression:
        """Rebuild a comparison from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The record.

        Raises:
            BenchmarkSpecError: If the metric or outcome names no known member.
        """
        return cls(
            metric=_member(payload, "metric", BenchmarkMetric),
            outcome=_member(payload, "outcome", ComparisonOutcome),
            baseline_value=field_number(payload, "baseline_value"),
            run_value=field_number(payload, "run_value"),
            relative_change=field_number(payload, "relative_change"),
            tolerance=float(payload.get("tolerance", DEFAULT_TOLERANCE)),
            statistic=field_str(payload, "statistic", default="median"),
            reason=field_str(payload, "reason"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        if not self.is_conclusive:
            return f"{self.metric.value}: {self.outcome.value} ({self.reason})"
        change = "" if self.relative_change is None else f" {self.relative_change:+.1%}"
        return f"{self.metric.value}: {self.outcome.value}{change}"


@dataclass(frozen=True, slots=True, kw_only=True)
class BenchmarkComparison:
    """What one run did, metric by metric, against one baseline.

    Attributes:
        baseline_id: The ``bl-`` baseline compared against.
        run_id: The ``br-`` run compared.
        spec_id: The ``bs-`` specification both claim.
        regressions: One record per metric, **in the order the run measured
            them**. Never ordered by size of change - that would be ranking.
        tolerances: The declared thresholds that were applied.
        metadata: Structured metadata. Not in the identity.

    Example:
        >>> comparison = BenchmarkComparison(
        ...     baseline_id="bl-1",
        ...     run_id="br-1",
        ...     spec_id="bs-1",
        ...     tolerances=ToleranceSet(),
        ... )
        >>> comparison.comparison_id.startswith("bc-")
        True
        >>> comparison.has_regression
        False
    """

    baseline_id: str
    run_id: str
    spec_id: str
    regressions: tuple[BenchmarkRegression, ...] = ()
    tolerances: ToleranceSet = field(default_factory=ToleranceSet)
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse metadata that cannot be serialised.

        Raises:
            BenchmarkSpecError: If the metadata cannot be canonically serialised.
        """
        canonical_payload(dict(self.metadata), field="comparison.metadata")

    @property
    def comparison_id(self) -> str:
        """Return this comparison's deterministic identifier.

        Returns:
            The identifier under the ``bc-`` prefix, over the baseline, the run
            and the declared tolerances.
        """
        return comparison_identity(
            baseline_id=self.baseline_id,
            run_id=self.run_id,
            tolerance_digest=self.tolerances.digest,
        )

    @property
    def has_regression(self) -> bool:
        """Return whether any metric regressed beyond its tolerance.

        Returns:
            Whether any outcome is ``REGRESSED``. **A fact about the numbers, not
            a verdict on the change**: whether a 12% slowdown matters is a
            question for whoever set the tolerance, and they have already
            answered it by setting it.
        """
        return any(entry.is_regression for entry in self.regressions)

    @property
    def regression_count(self) -> int:
        """Return how many metrics regressed."""
        return sum(1 for entry in self.regressions if entry.is_regression)

    @property
    def inconclusive_count(self) -> int:
        """Return how many comparisons could say nothing.

        Returns:
            The count of ``INDETERMINATE`` and ``INCOMPARABLE`` outcomes.
            Surfaced beside :attr:`regression_count` because a suite reporting
            zero regressions out of twelve comparisons, nine of which were
            indeterminate, is not a passing suite.
        """
        return sum(1 for entry in self.regressions if not entry.is_conclusive)

    def outcome_for(self, metric: BenchmarkMetric) -> BenchmarkRegression | None:
        """Return the comparison of one metric, or ``None``.

        Args:
            metric: The metric.

        Returns:
            The record, or ``None`` when the comparison covered no such metric.
        """
        for entry in self.regressions:
            if entry.metric is metric:
                return entry
        return None

    def to_dict(self) -> dict[str, Any]:
        """Return the comparison as a canonical JSON-ready mapping."""
        return stamp(
            {
                "baseline_id": self.baseline_id,
                "run_id": self.run_id,
                "spec_id": self.spec_id,
                "regressions": [entry.to_dict() for entry in self.regressions],
                "tolerances": self.tolerances.to_dict(),
                "metadata": sorted_mapping(dict(self.metadata)),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the comparison as a JSON-ready mapping, counts included."""
        return {
            **self.to_dict(),
            "comparison_id": self.comparison_id,
            "regression_count": self.regression_count,
            "inconclusive_count": self.inconclusive_count,
            "has_regression": self.has_regression,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> BenchmarkComparison:
        """Rebuild a comparison from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The comparison, with the same ``bc-`` identifier it had.
        """
        return cls(
            baseline_id=field_str(payload, "baseline_id"),
            run_id=field_str(payload, "run_id"),
            spec_id=field_str(payload, "spec_id"),
            regressions=tuple(
                BenchmarkRegression.from_dict(entry)
                for entry in field_documents(payload, "regressions")
            ),
            tolerances=ToleranceSet.from_dict(field_mapping(payload, "tolerances")),
            metadata=field_mapping(payload, "metadata"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return (
            f"{self.run_id} vs {self.baseline_id}: "
            f"{self.regression_count} regressed, {self.inconclusive_count} inconclusive"
        )


class BenchmarkComparator:
    """Compares one run against one baseline, under declared tolerances.

    Stateless. Every call is a pure function of the run, the baseline and the
    tolerances - no history, no memory of previous comparisons, nothing that
    adapts.

    Example:
        >>> from aqrp.benchmarking.baseline import BenchmarkBaseline
        >>> from aqrp.benchmarking.measurement import BenchmarkMeasurement
        >>> from aqrp.benchmarking.run import BenchmarkRun
        >>> from aqrp.benchmarking.spec import BenchmarkSpec
        >>> from aqrp.benchmarking.workload import BenchmarkWorkload
        >>> spec = BenchmarkSpec(workload=BenchmarkWorkload(name="w", run=lambda: None))
        >>> slow = BenchmarkRun(
        ...     spec=spec,
        ...     environment="ci",
        ...     measurements=(
        ...         BenchmarkMeasurement(
        ...             metric=BenchmarkMetric.ELAPSED_SECONDS, samples=(2.0, 2.0)
        ...         ),
        ...     ),
        ... )
        >>> baseline = BenchmarkBaseline(
        ...     spec_id=spec.spec_id,
        ...     environment="ci",
        ...     reason="reference",
        ...     measurements=(
        ...         BenchmarkMeasurement(
        ...             metric=BenchmarkMetric.ELAPSED_SECONDS, samples=(1.0, 1.0)
        ...         ),
        ...     ),
        ... )
        >>> comparison = BenchmarkComparator().compare(run=slow, baseline=baseline)
        >>> comparison.has_regression
        True
    """

    __slots__ = ()

    def compare(
        self,
        *,
        run: BenchmarkRun,
        baseline: BenchmarkBaseline,
        tolerances: ToleranceSet | None = None,
    ) -> BenchmarkComparison:
        """Compare a run against a baseline, metric by metric.

        Args:
            run: The run.
            baseline: The reference. **Supplied**, never derived from the run.
            tolerances: The declared thresholds. Defaults to
                :data:`DEFAULT_TOLERANCE` on every metric.

        Returns:
            One record per metric the run measured, **in the run's own metric
            order**, plus one for any metric the baseline holds and the run does
            not - the second is why a run that quietly stopped measuring
            something shows up as ``INDETERMINATE`` rather than disappearing.

            Comparison is on the **median** of each side's samples, recorded on
            every record. No significance test is run; see the module docstring.

        Example:
            >>> BenchmarkComparator().compare  # doctest: +ELLIPSIS
            <bound method BenchmarkComparator.compare of ...>
        """
        applied = tolerances if tolerances is not None else ToleranceSet()
        records: list[BenchmarkRegression] = []
        seen: set[BenchmarkMetric] = set()

        for measurement in run.measurements:
            seen.add(measurement.metric)
            records.append(
                self._compare_metric(
                    metric=measurement.metric,
                    run=run,
                    baseline=baseline,
                    tolerances=applied,
                )
            )
        records.extend(
            self._compare_metric(
                metric=measurement.metric,
                run=run,
                baseline=baseline,
                tolerances=applied,
            )
            for measurement in baseline.measurements
            if measurement.metric not in seen
        )

        return BenchmarkComparison(
            baseline_id=baseline.baseline_id,
            run_id=run.run_id,
            spec_id=run.spec.spec_id,
            regressions=tuple(records),
            tolerances=applied,
        )

    def _compare_metric(  # noqa: PLR0911 - one return per obstacle, each reported rather than resolved
        self,
        *,
        metric: BenchmarkMetric,
        run: BenchmarkRun,
        baseline: BenchmarkBaseline,
        tolerances: ToleranceSet,
    ) -> BenchmarkRegression:
        """Compare one metric, reporting rather than resolving every obstacle.

        Args:
            metric: The metric.
            run: The run.
            baseline: The reference.
            tolerances: The declared thresholds.

        Returns:
            The record. The four inconclusive cases - different specifications,
            different environments on an environment-dependent metric, a missing
            measurement on either side, a zero baseline - are each reported with
            a reason rather than resolved into a pass.
        """
        tolerance = tolerances.for_metric(metric)

        if run.spec.spec_id != baseline.spec_id:
            return BenchmarkRegression(
                metric=metric,
                outcome=ComparisonOutcome.INCOMPARABLE,
                tolerance=tolerance,
                reason="the run and the baseline are of different specifications",
            )
        if (
            metric.is_environment_dependent
            and run.environment != baseline.environment
            and not tolerances.allow_cross_environment
        ):
            return BenchmarkRegression(
                metric=metric,
                outcome=ComparisonOutcome.INCOMPARABLE,
                tolerance=tolerance,
                reason=(
                    f"this metric moves with the machine and the environments differ "
                    f"({baseline.environment or 'unstated'} vs "
                    f"{run.environment or 'unstated'})"
                ),
            )

        run_measurement = run.measurement(metric)
        baseline_measurement = baseline.measurement(metric)
        if run_measurement is None or not run_measurement.is_measured:
            return BenchmarkRegression(
                metric=metric,
                outcome=ComparisonOutcome.INDETERMINATE,
                baseline_value=_median(baseline_measurement),
                tolerance=tolerance,
                reason="the run has no measurement of this metric",
            )
        if baseline_measurement is None or not baseline_measurement.is_measured:
            return BenchmarkRegression(
                metric=metric,
                outcome=ComparisonOutcome.INDETERMINATE,
                run_value=_median(run_measurement),
                tolerance=tolerance,
                reason="the baseline has no measurement of this metric",
            )

        baseline_value = _median(baseline_measurement)
        run_value = _median(run_measurement)
        if baseline_value is None or run_value is None:
            return BenchmarkRegression(
                metric=metric,
                outcome=ComparisonOutcome.INDETERMINATE,
                baseline_value=baseline_value,
                run_value=run_value,
                tolerance=tolerance,
                reason="a median could not be computed from the samples",
            )
        if baseline_value == 0:
            return BenchmarkRegression(
                metric=metric,
                outcome=ComparisonOutcome.INDETERMINATE,
                baseline_value=baseline_value,
                run_value=run_value,
                tolerance=tolerance,
                reason="the baseline is zero, so a relative change is undefined",
            )

        change = (run_value - baseline_value) / abs(baseline_value)
        direction = metric.regression_direction
        if abs(change) <= tolerance:
            outcome = ComparisonOutcome.WITHIN_TOLERANCE
        elif direction is RegressionDirection.NEITHER:
            outcome = ComparisonOutcome.CHANGED
        elif (direction is RegressionDirection.INCREASE) == (change > 0):
            outcome = ComparisonOutcome.REGRESSED
        else:
            outcome = ComparisonOutcome.IMPROVED

        return BenchmarkRegression(
            metric=metric,
            outcome=outcome,
            baseline_value=baseline_value,
            run_value=run_value,
            relative_change=change,
            tolerance=tolerance,
        )

    def scaling_ratio(
        self,
        *,
        smaller: BenchmarkRun,
        larger: BenchmarkRun,
        metric: BenchmarkMetric = BenchmarkMetric.ELAPSED_SECONDS,
    ) -> BenchmarkRegression:
        """Return how a metric grew between two runs of different workload sizes.

        Args:
            smaller: The run of the smaller workload.
            larger: The run of the larger one.
            metric: Which metric to compare. Defaults to elapsed time.

        Returns:
            A record whose ``relative_change`` is the **cost ratio divided by the
            size ratio** - so ``1.0`` means the cost grew exactly in proportion,
            above one means it grew faster, below one means it grew slower.

            The outcome is always ``CHANGED`` or an inconclusive member:
            ``SCALING_RATIO``'s regression direction is ``NEITHER``, because
            whether super-linear growth is acceptable depends entirely on the
            algorithm and this layer has no idea which one it measured.

            **Two points, no curve.** Nothing here fits a complexity class,
            extrapolates to a third size, or names an order of growth. Two
            measurements support a ratio and nothing more; a caller wanting a
            trend runs more sizes and looks at them.

        Example:
            >>> BenchmarkComparator().scaling_ratio  # doctest: +ELLIPSIS
            <bound method BenchmarkComparator.scaling_ratio of ...>
        """
        small_size = smaller.spec.workload.size
        large_size = larger.spec.workload.size
        if not small_size or not large_size:
            return BenchmarkRegression(
                metric=BenchmarkMetric.SCALING_RATIO,
                outcome=ComparisonOutcome.INDETERMINATE,
                reason="a scaling ratio needs a declared workload size on both runs",
            )
        small_measurement = smaller.measurement(metric)
        large_measurement = larger.measurement(metric)
        small_value = _median(small_measurement)
        large_value = _median(large_measurement)
        if small_value is None or large_value is None or small_value == 0:
            return BenchmarkRegression(
                metric=BenchmarkMetric.SCALING_RATIO,
                outcome=ComparisonOutcome.INDETERMINATE,
                baseline_value=small_value,
                run_value=large_value,
                reason="both runs need a non-zero measurement of the metric",
            )
        size_ratio = large_size / small_size
        cost_ratio = large_value / small_value
        return BenchmarkRegression(
            metric=BenchmarkMetric.SCALING_RATIO,
            outcome=ComparisonOutcome.CHANGED,
            baseline_value=small_value,
            run_value=large_value,
            relative_change=cost_ratio / size_ratio,
            statistic="median cost ratio over size ratio",
        )


def _median(measurement: BenchmarkMeasurement | None) -> float | None:
    """Return a measurement's median, or ``None``.

    Args:
        measurement: The measurement, or ``None``.

    Returns:
        The median of its samples, or ``None`` when there is no measurement, it
        holds no samples, or the median is undefined. **``None`` propagates**:
        every caller here turns it into an ``INDETERMINATE`` outcome rather than
        a zero.
    """
    if measurement is None or not measurement.is_measured:
        return None
    return measurement.summary.median


def _member(payload: Mapping[str, Any], key: str, enum_type: type[Any]) -> Any:
    """Read one closed-vocabulary member out of a serialised comparison.

    Args:
        payload: The document.
        key: The field name.
        enum_type: The enumeration the value must name.

    Returns:
        The member.

    Raises:
        BenchmarkSpecError: If the value names no member.
    """
    raw = field_str(payload, key)
    try:
        return enum_type(raw)
    except ValueError as error:
        message = "a benchmark comparison names a vocabulary member this build does not know"
        raise BenchmarkSpecError(
            message,
            context={"field": key, "found": raw, "known": [m.value for m in enum_type]},
        ) from error
