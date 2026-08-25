"""One metric, measured several times, reported with its spread.

:class:`BenchmarkMeasurement` holds the samples taken for one metric across the
repetitions of one run, and reports them as a distribution rather than as a
number.

**This is the module's third guarantee made structural.** Module 029's contract
says *measurement uncertainty is never presented as exact certainty*. A benchmark
that reports "1.42 seconds" is asserting something no timer can support: the next
run will produce a different number, and the difference between 1.42 and 1.58 may
be the machine rather than the code. So the record has no single headline value.
It has :attr:`samples`, and it has a
:class:`~aqrp.statistics.DistributionSummary` over them - count, mean, median,
standard deviation, minimum, maximum and quantiles - and a reader gets all of it
or none of it.

There is deliberately **no** ``value`` property. A caller who wants one number
takes ``summary.median`` and has written down which one they took.

**The distribution is Module 019's, not a reimplementation.** ``summarise`` is the
platform's descriptive-statistics primitive and it already does the careful thing
at the edges: at one sample the standard deviation is ``None`` rather than zero,
and at zero samples everything is ``None``. Reimplementing that here would have
meant reimplementing the judgement in it. This is the only place in
:mod:`aqrp.benchmarking` that imports another application package, and it is
confined to this module so the whole dependency is auditable by reading one file.

**An absent measurement carries no samples and states why.** ``UNAVAILABLE`` for
a counter this platform does not have, ``SKIPPED`` for one nobody asked for,
``FAILED`` for one whose workload raised. All three keep their place in the run
rather than being dropped, because a benchmark board that omits what it could not
measure looks complete.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import numpy as np

from aqrp.benchmarking.enums import BenchmarkMetric, MeasurementStatus, MetricUnit
from aqrp.benchmarking.errors import BenchmarkSpecError
from aqrp.benchmarking.guard import check_measurement_is_not_invented
from aqrp.benchmarking.identity import (
    canonical_payload,
    content_digest,
    measurement_identity,
)
from aqrp.benchmarking.serialization import (
    field_mapping,
    field_str,
    sorted_mapping,
    stamp,
)
from aqrp.statistics import DistributionSummary, summarise

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["BenchmarkMeasurement"]


@dataclass(frozen=True, slots=True, kw_only=True)
class BenchmarkMeasurement:
    """The samples taken for one metric, with their spread.

    Attributes:
        metric: What was measured.
        samples: The readings, **in repetition order**. Order is preserved and is
            in the identity, because the first repetition is the cold one and a
            reader comparing it with the rest is doing something legitimate.
        status: Whether it was measured, and if not, why not.
        reason: Why there are no samples. **Required** for every absence.
        unit: What the samples are measured in. Defaults to the metric's own
            unit and should not be overridden - the argument exists so a
            document can round-trip, not so a caller can relabel seconds as
            bytes.
        metadata: Structured metadata. Not in the identity.

    Raises:
        UnmeasuredValueError: If the samples and the status disagree, or an
            absence states no reason.
        BenchmarkSpecError: If a sample is not finite, or the metadata is not
            canonically serialisable.

    Example:
        >>> measured = BenchmarkMeasurement(
        ...     metric=BenchmarkMetric.ELAPSED_SECONDS,
        ...     samples=(1.42, 1.51, 1.44),
        ... )
        >>> measured.sample_count
        3
        >>> round(measured.summary.median, 2)
        1.44
        >>> absent = BenchmarkMeasurement.unavailable(
        ...     BenchmarkMetric.ALLOCATION_COUNT, reason="tracing was not enabled"
        ... )
        >>> absent.samples
        ()
    """

    metric: BenchmarkMetric
    samples: tuple[float, ...] = ()
    status: MeasurementStatus | None = None
    reason: str = ""
    unit: MetricUnit | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a measurement that disagrees with its own status.

        The status defaults to ``MEASURED`` when samples are present and the
        caller stated none. It never defaults the other way: an absence is always
        declared, because inferring ``UNAVAILABLE`` from an empty tuple would
        make a forgotten argument indistinguishable from a probe that failed.

        Raises:
            UnmeasuredValueError: If an absent measurement carries samples, a
                measured one carries none, or an absence has no reason.
            BenchmarkSpecError: If a sample is not finite - an infinite or
                not-a-number timing is a broken measurement, and letting one into
                a distribution poisons every statistic computed from it - or if
                the metadata cannot be canonically serialised.
        """
        if self.status is None:
            object.__setattr__(
                self,
                "status",
                MeasurementStatus.MEASURED if self.samples else MeasurementStatus.UNAVAILABLE,
            )
        if self.unit is None:
            object.__setattr__(self, "unit", self.metric.unit)
        for index, sample in enumerate(self.samples):
            if not np.isfinite(sample):
                message = "a benchmark sample must be a finite number"
                raise BenchmarkSpecError(
                    message,
                    context={
                        "metric": self.metric.value,
                        "index": index,
                        "found": repr(sample),
                    },
                )
        canonical_payload(dict(self.metadata), field="measurement.metadata")
        self._check_agreement()

    def _check_agreement(self) -> None:
        """Refuse the three ways samples and a status can contradict.

        Delegates to
        :func:`aqrp.benchmarking.guard.check_measurement_is_not_invented` rather
        than repeating the rule, so the guard is load-bearing rather than
        decorative: every measurement in the package passes through it, and a
        change to the rule happens in one place.

        Raises:
            UnmeasuredValueError: On the first contradiction found.
        """
        check_measurement_is_not_invented(
            status=self.measurement_status,
            samples=self.samples,
            reason=self.reason,
            metric=self.metric.value,
        )

    @property
    def measurement_status(self) -> MeasurementStatus:
        """Return the status, resolved.

        Returns:
            The status. A property because :attr:`status` is typed optional to
            allow the constructor's one inference.
        """
        return self.status if self.status is not None else MeasurementStatus.MEASURED

    @property
    def measurement_unit(self) -> MetricUnit:
        """Return the unit, resolved to the metric's own where unset."""
        return self.unit if self.unit is not None else self.metric.unit

    @property
    def is_measured(self) -> bool:
        """Return whether this measurement carries samples."""
        return self.measurement_status.is_measured

    @property
    def sample_count(self) -> int:
        """Return how many samples were taken."""
        return len(self.samples)

    @property
    def summary(self) -> DistributionSummary:
        """Return the distribution over the samples.

        Returns:
            Module 019's :class:`~aqrp.statistics.DistributionSummary` - count,
            total, mean, median, variance, standard deviation, skewness,
            kurtosis, minimum, maximum and quantiles.

            **Read it whole.** A single number from a benchmark is an assertion
            no timer supports, which is why there is no ``value`` property on
            this record: a caller who wants one takes ``summary.median``, and has
            written down which one they took.

            At one sample the standard deviation is ``None`` rather than zero,
            and at none everything is ``None``. That is Module 019's behaviour,
            not something added here, and it is the reason this module reuses it
            rather than computing its own.

        Example:
            >>> single = BenchmarkMeasurement(
            ...     metric=BenchmarkMetric.ELAPSED_SECONDS, samples=(1.0,)
            ... )
            >>> single.summary.standard_deviation is None
            True
        """
        return summarise(np.asarray(self.samples, dtype=np.float64))

    @property
    def is_environment_dependent(self) -> bool:
        """Return whether this metric moves with the machine.

        Returns:
            Whatever the metric says. Carried onto the measurement so a renderer
            does not have to reach back to the enumeration to know whether to
            print the environment beside the number.
        """
        return self.metric.is_environment_dependent

    @property
    def samples_digest(self) -> str:
        """Return the fingerprint of the samples, in order."""
        return content_digest(list(self.samples), field="measurement.samples")

    @property
    def measurement_id(self) -> str:
        """Return this measurement's deterministic identifier.

        Returns:
            The identifier under the ``bm-`` prefix, over the metric, the status,
            the sample fingerprint and the unit. The reason and the metadata are
            excluded.
        """
        return measurement_identity(
            metric=self.metric.value,
            status=self.measurement_status.value,
            samples_digest=self.samples_digest,
            unit=self.measurement_unit.value,
        )

    @classmethod
    def unavailable(cls, metric: BenchmarkMetric, *, reason: str) -> BenchmarkMeasurement:
        """Build a measurement that could not be taken on this platform.

        Args:
            metric: What would have been measured.
            reason: Why it could not be.

        Returns:
            The measurement, with no samples.
        """
        return cls(metric=metric, status=MeasurementStatus.UNAVAILABLE, reason=reason)

    @classmethod
    def skipped(cls, metric: BenchmarkMetric, *, reason: str) -> BenchmarkMeasurement:
        """Build a measurement nobody asked for.

        Args:
            metric: What was not measured.
            reason: Why it was not requested.

        Returns:
            The measurement, with no samples. Distinct from :meth:`unavailable`:
            one is a gap in the harness and the other is a choice.
        """
        return cls(metric=metric, status=MeasurementStatus.SKIPPED, reason=reason)

    @classmethod
    def failed(cls, metric: BenchmarkMetric, *, reason: str) -> BenchmarkMeasurement:
        """Build a measurement whose workload raised.

        Args:
            metric: What was being measured.
            reason: What went wrong.

        Returns:
            The measurement, with no samples. **Kept on the run** rather than
            dropped, because "we tried and it broke" is the most important thing
            a benchmark can report.
        """
        return cls(metric=metric, status=MeasurementStatus.FAILED, reason=reason)

    def to_dict(self) -> dict[str, Any]:
        """Return the measurement as a canonical JSON-ready mapping.

        Returns:
            The samples in order, the status, the reason and the unit. An absent
            measurement serialises as an empty sample list and its reason -
            **never as a zero sample**.
        """
        return stamp(
            {
                "metric": self.metric.value,
                "samples": list(self.samples),
                "status": self.measurement_status.value,
                "reason": self.reason,
                "unit": self.measurement_unit.value,
                "metadata": sorted_mapping(dict(self.metadata)),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the measurement as a JSON-ready mapping, distribution included.

        Returns:
            :meth:`to_dict` with the identifier, the sample count, the
            environment-dependence flag and the whole distribution - never a
            single headline number.
        """
        described: dict[str, Any] = {
            **self.to_dict(),
            "measurement_id": self.measurement_id,
            "sample_count": self.sample_count,
            "measured": self.is_measured,
            "environment_dependent": self.is_environment_dependent,
        }
        if self.is_measured:
            summary = self.summary
            described["distribution"] = {
                "count": summary.count,
                "mean": summary.mean,
                "median": summary.median,
                "standard_deviation": summary.standard_deviation,
                "minimum": summary.minimum,
                "maximum": summary.maximum,
            }
        return described

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> BenchmarkMeasurement:
        """Rebuild a measurement from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The measurement, with the same ``bm-`` identifier it had.

        Raises:
            BenchmarkSpecError: If a vocabulary value names no known member.
            UnmeasuredValueError: If the stored document disagrees with itself.

        Example:
            >>> original = BenchmarkMeasurement.skipped(
            ...     BenchmarkMetric.CPU_SECONDS, reason="not requested"
            ... )
            >>> BenchmarkMeasurement.from_dict(original.to_dict()) == original
            True
        """
        raw_samples = payload.get("samples", [])
        if not isinstance(raw_samples, list):
            message = "a benchmark measurement's samples must be a list"
            raise BenchmarkSpecError(message, context={"found": type(raw_samples).__name__})
        return cls(
            metric=_member(payload, "metric", BenchmarkMetric),
            samples=tuple(float(sample) for sample in raw_samples),
            status=_member(payload, "status", MeasurementStatus, MeasurementStatus.MEASURED),
            reason=field_str(payload, "reason"),
            unit=_member(payload, "unit", MetricUnit, None),
            metadata=field_mapping(payload, "metadata"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering, spread included rather than hidden."""
        if not self.is_measured:
            return f"{self.metric.value}: {self.measurement_status.value} ({self.reason})"
        summary = self.summary
        spread = (
            "" if summary.standard_deviation is None else f" +/- {summary.standard_deviation:.4g}"
        )
        return (
            f"{self.metric.value}: median {summary.median:.6g}{spread} "
            f"{self.measurement_unit.value} (n={self.sample_count})"
        )


def _member(payload: Mapping[str, Any], key: str, enum_type: type[Any], default: Any = ...) -> Any:
    """Read one closed-vocabulary member out of a serialised measurement.

    Args:
        payload: The document.
        key: The field name.
        enum_type: The enumeration the value must name.
        default: Returned when the field is absent. Omit to make it required.

    Returns:
        The member.

    Raises:
        BenchmarkSpecError: If the value names no member, or the field is absent
            and required.
    """
    raw = field_str(payload, key)
    if not raw:
        if default is ...:
            message = "a benchmark measurement is missing a required field"
            raise BenchmarkSpecError(message, context={"field": key})
        return default
    try:
        return enum_type(raw)
    except ValueError as error:
        message = "a benchmark measurement names a vocabulary member this build does not know"
        raise BenchmarkSpecError(
            message,
            context={"field": key, "found": raw, "known": [m.value for m in enum_type]},
        ) from error
