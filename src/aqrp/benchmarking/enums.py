"""The closed vocabularies a benchmark is written in.

Five enumerations. The interesting ones are :class:`BenchmarkMetric`, which knows
what each quantity is measured in and how much a reader should trust it, and
:class:`ComparisonOutcome`, which is the only place in the platform where the
word "regression" appears in a vocabulary.

**Every metric declares whether it is environment-dependent.** Elapsed time on a
laptop under a compiler build is not elapsed time on an idle CI box, and a
benchmark board that presented the two as comparable numbers would be lying by
omission. :attr:`BenchmarkMetric.is_environment_dependent` marks the ones that
move with the machine, and every record that carries such a metric carries the
environment it was measured in.

**Every metric declares which direction is a regression, and that is a fact
about the quantity rather than a judgement about a result.** Elapsed time going
up is a regression *of the metric*; throughput going down is. This is not the
platform's forbidden ranking: it does not order strategies, configurations or
research outputs against one another, and it cannot be used to pick a winner. It
answers one mechanical question - "did this number move the wrong way?" - about
one metric, against a tolerance the caller declared.

**Three absences are deliberate.**

*There is no ``SCORE`` and no composite metric.* A single number combining time,
memory and throughput requires weights, and weights chosen here would decide what
"faster" means for every workload forever.

*There is no ``PASS`` or ``FAIL``.* :class:`ComparisonOutcome` says what the
numbers did relative to a stated tolerance. Whether that is acceptable is a
decision belonging to whoever set the tolerance.

*There is no ``AUTO`` tolerance.* Nothing here derives a threshold from the
variance it observed. A tolerance learned from the data is a tolerance that
widens every time the system gets slower.
"""

from __future__ import annotations

import enum

__all__ = [
    "BenchmarkMetric",
    "ComparisonOutcome",
    "MeasurementStatus",
    "MetricUnit",
    "RegressionDirection",
    "ReproducibilityStatus",
]


class MetricUnit(enum.StrEnum):
    """What a benchmark number is measured in.

    A closed vocabulary rather than free text. Nothing here converts between
    units: a measurement recorded in bytes stays in bytes, and a caller who wants
    megabytes divides, knowing they did.
    """

    SECONDS = "seconds"
    """Elapsed or consumed time."""

    BYTES = "bytes"
    """Memory."""

    COUNT = "count"
    """A plain number of things."""

    PER_SECOND = "per_second"
    """A rate."""

    RATIO = "ratio"
    """A dimensionless fraction."""

    NONE = "none"
    """Dimensionless."""


class RegressionDirection(enum.StrEnum):
    """Which way a metric has to move to count as a regression.

    A property of the physical quantity, not an opinion about a result. Time
    going up is worse *for the metric* whatever the run was for.
    """

    INCREASE = "increase"
    """Going up is a regression - elapsed time, latency, memory, misses."""

    DECREASE = "decrease"
    """Going down is a regression - throughput, cache hit ratio."""

    NEITHER = "neither"
    """Neither direction is a regression. Workload size and record counts
    describe *what was measured* rather than how well it went, and comparing two
    of them says the runs were different, not that one was worse."""


class BenchmarkMetric(enum.StrEnum):
    """What a benchmark measures.

    Closed deliberately: a metric this vocabulary does not name is one a caller
    has to justify adding, and a free-text metric name would let two runs record
    "memory" meaning two different things and compare them.
    """

    ELAPSED_SECONDS = "elapsed_seconds"
    """Wall-clock time for one repetition, from ``time.perf_counter``."""

    CPU_SECONDS = "cpu_seconds"
    """Processor time consumed by this process, from ``time.process_time``.
    Excludes time blocked on I/O, which is why it is reported beside the wall
    clock rather than instead of it."""

    THROUGHPUT = "throughput"
    """Workload units per second. Derived from the elapsed time and the
    **caller-declared** workload size; undefined when no size was declared,
    rather than assumed to be one."""

    LATENCY = "latency"
    """Seconds per workload unit. The reciprocal of throughput, reported
    separately because the two are read by different people."""

    PEAK_MEMORY_BYTES = "peak_memory_bytes"
    """The high-water mark of traced Python allocations, from ``tracemalloc``.
    **Not resident set size**: it counts what Python allocated, not what the
    operating system gave the process, and the two differ by the allocator's
    arenas and by anything a C extension took."""

    ALLOCATED_BYTES = "allocated_bytes"
    """Bytes still allocated at the end of the repetition, from ``tracemalloc``.
    A rough proxy for retention, not a leak detector."""

    ALLOCATION_COUNT = "allocation_count"
    """The number of traced allocation blocks outstanding at the end. Available
    only while tracing is on, and heavily affected by it."""

    CACHE_HITS = "cache_hits"
    """Hits reported by the workload. **Caller-supplied**: nothing here inspects
    a cache."""

    CACHE_MISSES = "cache_misses"
    """Misses reported by the workload."""

    CACHE_HIT_RATIO = "cache_hit_ratio"
    """Hits over hits plus misses. Undefined when neither was reported, rather
    than zero - a workload with no cache and one with a cache that never hit are
    different situations."""

    WORKLOAD_SIZE = "workload_size"
    """How many units the workload declared it would process."""

    RECORDS_PROCESSED = "records_processed"
    """How many units it reported having processed. Recorded separately from the
    declared size, because a run that processed fewer than it declared is the
    single most useful thing a benchmark can tell you and averaging them would
    hide it."""

    SCALING_RATIO = "scaling_ratio"
    """Observed cost growth between two workload sizes, computed by
    :class:`~aqrp.benchmarking.comparison.BenchmarkComparator` from two runs the
    caller nominated. Never fitted, never extrapolated."""

    @property
    def unit(self) -> MetricUnit:
        """Return what this metric is measured in.

        Returns:
            The unit. Fixed per metric so that two runs recording the same metric
            are always in the same unit, which is the precondition for comparing
            them at all.

        Example:
            >>> BenchmarkMetric.ELAPSED_SECONDS.unit
            <MetricUnit.SECONDS: 'seconds'>
            >>> BenchmarkMetric.PEAK_MEMORY_BYTES.unit
            <MetricUnit.BYTES: 'bytes'>
        """
        return {
            BenchmarkMetric.ELAPSED_SECONDS: MetricUnit.SECONDS,
            BenchmarkMetric.CPU_SECONDS: MetricUnit.SECONDS,
            BenchmarkMetric.THROUGHPUT: MetricUnit.PER_SECOND,
            BenchmarkMetric.LATENCY: MetricUnit.SECONDS,
            BenchmarkMetric.PEAK_MEMORY_BYTES: MetricUnit.BYTES,
            BenchmarkMetric.ALLOCATED_BYTES: MetricUnit.BYTES,
            BenchmarkMetric.ALLOCATION_COUNT: MetricUnit.COUNT,
            BenchmarkMetric.CACHE_HITS: MetricUnit.COUNT,
            BenchmarkMetric.CACHE_MISSES: MetricUnit.COUNT,
            BenchmarkMetric.CACHE_HIT_RATIO: MetricUnit.RATIO,
            BenchmarkMetric.WORKLOAD_SIZE: MetricUnit.COUNT,
            BenchmarkMetric.RECORDS_PROCESSED: MetricUnit.COUNT,
            BenchmarkMetric.SCALING_RATIO: MetricUnit.RATIO,
        }[self]

    @property
    def regression_direction(self) -> RegressionDirection:
        """Return which way this metric has to move to count as a regression.

        Returns:
            The direction. ``NEITHER`` for the four descriptive metrics - workload
            size, records processed, cache hits and misses in isolation - because
            a change in any of them says the runs were **different**, not that one
            was worse, and a comparison that called a larger workload a regression
            would be nonsense.

        Example:
            >>> BenchmarkMetric.ELAPSED_SECONDS.regression_direction
            <RegressionDirection.INCREASE: 'increase'>
            >>> BenchmarkMetric.THROUGHPUT.regression_direction
            <RegressionDirection.DECREASE: 'decrease'>
            >>> BenchmarkMetric.WORKLOAD_SIZE.regression_direction
            <RegressionDirection.NEITHER: 'neither'>
        """
        if self in {
            BenchmarkMetric.THROUGHPUT,
            BenchmarkMetric.CACHE_HIT_RATIO,
        }:
            return RegressionDirection.DECREASE
        if self in {
            BenchmarkMetric.WORKLOAD_SIZE,
            BenchmarkMetric.RECORDS_PROCESSED,
            BenchmarkMetric.CACHE_HITS,
            BenchmarkMetric.CACHE_MISSES,
            BenchmarkMetric.SCALING_RATIO,
        }:
            return RegressionDirection.NEITHER
        return RegressionDirection.INCREASE

    @property
    def is_environment_dependent(self) -> bool:
        """Return whether this metric moves with the machine it was measured on.

        Returns:
            ``True`` for everything derived from a timer or the allocator, and
            ``False`` for the counts a workload reports about itself. A caller
            comparing two runs of a ``True`` metric across environments is
            comparing two machines as much as two builds, and
            :class:`~aqrp.benchmarking.comparison.BenchmarkComparator` refuses to
            do it silently.

        Example:
            >>> BenchmarkMetric.ELAPSED_SECONDS.is_environment_dependent
            True
            >>> BenchmarkMetric.RECORDS_PROCESSED.is_environment_dependent
            False
        """
        return self not in {
            BenchmarkMetric.WORKLOAD_SIZE,
            BenchmarkMetric.RECORDS_PROCESSED,
            BenchmarkMetric.CACHE_HITS,
            BenchmarkMetric.CACHE_MISSES,
            BenchmarkMetric.CACHE_HIT_RATIO,
        }


class MeasurementStatus(enum.StrEnum):
    """Whether a metric was measured, and if not, why not.

    Four members, one more than the vocabularies in Modules 019, 028 and
    :mod:`aqrp.monitoring`, because a benchmark has a failure mode those do not:
    the thing being measured can raise.
    """

    MEASURED = "measured"
    """Samples were taken."""

    UNAVAILABLE = "unavailable"
    """The measurement could not be taken on this platform or in this
    configuration - no such counter, tracing switched off. A reason is
    **required**."""

    SKIPPED = "skipped"
    """Nobody asked for it. A reason is required, and it stays distinct from
    ``UNAVAILABLE``: one is a gap in the harness and the other is a choice."""

    FAILED = "failed"
    """The workload raised while this was being measured. A reason is required,
    and the run keeps the measurement rather than dropping it, because "we tried
    and it broke" is the most important thing a benchmark can report."""

    @property
    def is_measured(self) -> bool:
        """Return whether samples accompany this status.

        Example:
            >>> MeasurementStatus.MEASURED.is_measured
            True
            >>> MeasurementStatus.FAILED.is_measured
            False
        """
        return self is MeasurementStatus.MEASURED

    @property
    def needs_reason(self) -> bool:
        """Return whether this status must be accompanied by an explanation.

        Example:
            >>> MeasurementStatus.SKIPPED.needs_reason
            True
        """
        return self is not MeasurementStatus.MEASURED


class ComparisonOutcome(enum.StrEnum):
    """What one measurement did relative to a baseline and a stated tolerance.

    **Every member is relative to a tolerance the caller declared.** Nothing here
    derives one, and nothing here says whether the outcome is acceptable.
    """

    WITHIN_TOLERANCE = "within_tolerance"
    """The change is inside the declared tolerance. **Not "no change"** - the
    number moved and the caller said that much movement does not count."""

    REGRESSED = "regressed"
    """The metric moved in its regression direction by more than the tolerance
    allows."""

    IMPROVED = "improved"
    """It moved the other way by more than the tolerance. Reported for symmetry
    and because an unexplained tenfold speed-up is usually a broken benchmark
    rather than good news."""

    CHANGED = "changed"
    """It moved by more than the tolerance, on a metric whose
    :class:`RegressionDirection` is ``NEITHER``. The runs measured different
    things; neither is worse."""

    INDETERMINATE = "indeterminate"
    """One side or the other has no measurement, so nothing can be said. **Not
    ``WITHIN_TOLERANCE``**: "we could not tell" and "it was fine" are the two
    answers a comparison must never confuse."""

    INCOMPARABLE = "incomparable"
    """The two measurements are not of the same thing - different specifications,
    or an environment-dependent metric measured in two different environments."""

    @property
    def is_regression(self) -> bool:
        """Return whether this outcome is a regression.

        Example:
            >>> ComparisonOutcome.REGRESSED.is_regression
            True
            >>> ComparisonOutcome.INDETERMINATE.is_regression
            False
        """
        return self is ComparisonOutcome.REGRESSED

    @property
    def is_conclusive(self) -> bool:
        """Return whether the comparison could say anything at all.

        Returns:
            ``False`` for ``INDETERMINATE`` and ``INCOMPARABLE``. Surfaced so a
            caller counting regressions across a suite can also count how many
            comparisons told them nothing - a suite where half the comparisons
            are indeterminate is not a passing suite.
        """
        return self not in {
            ComparisonOutcome.INDETERMINATE,
            ComparisonOutcome.INCOMPARABLE,
        }


class ReproducibilityStatus(enum.StrEnum):
    """Whether repeated executions produced the same result.

    About the workload's **output**, not its timing. Timings never repeat exactly
    and nobody expects them to; a workload that returns a different answer on the
    second run is a different and much more serious thing.
    """

    NOT_CHECKED = "not_checked"
    """The workload reported no result fingerprint, so nothing was compared. The
    default, and honest: an unchecked workload is unchecked, not reproducible."""

    REPRODUCED = "reproduced"
    """Every repetition reported the same result fingerprint."""

    DIVERGED = "diverged"
    """Repetitions reported different fingerprints. **Recorded, never
    investigated**: this layer reports that the answers differed and does not
    guess why."""
