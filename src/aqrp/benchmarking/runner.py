"""Executing a declared specification and recording what the timers said.

:class:`BenchmarkRunner` is the only thing in Module 029 that causes anything to
happen. :class:`BenchmarkContext` is what it is told about the world;
:class:`BenchmarkRegistry` holds named specifications; :class:`BenchmarkCache`
remembers runs so an unchanged benchmark need not be repeated.

**The runner executes exactly what the specification declares.** Warm-ups, then
repeats, then the metrics that were requested. It does not adjust the repeat
count because the numbers looked noisy, add a warm-up because the first
repetition was slow, or skip a metric because collecting it was expensive. Module
029's contract calls this *no hidden parameter changes during benchmarking*, and
the failure it prevents is the ordinary one: a run that came out badly, re-run
with different settings, reported without saying so.

**A failed workload produces a run, not an exception.** By default the failure is
captured onto the run as a ``FAILED`` measurement with the exception text, and
the run is returned. A suite that discarded its failures would show a green board
for a broken system. A caller who wants the exception passes ``strict=True``.

**What the runner measures, and how much to trust it.**

*Wall-clock time*, from ``time.perf_counter`` - the highest-resolution monotonic
timer Python offers. Its resolution is platform-dependent and its readings
include everything else the machine was doing.

*Processor time*, from ``time.process_time`` - this process only, excluding time
blocked on I/O. Reported beside the wall clock rather than instead of it, because
the difference between them is usually the interesting part.

*Memory*, from ``tracemalloc`` - and only when the configuration asks, because
tracing allocations **slows the workload it is measuring**. That is why the
tracing flag is inside the configuration identity: timings from a traced run and
an untraced one are not comparable, and the specification records which kind
these were.

*Throughput and latency*, derived from the elapsed time and the **declared**
workload size. Undefined when no size was declared, rather than computed against
an assumed one.

*Counters*, from the workload itself. Cache hits, records processed, a result
fingerprint - the only thing that can count a cache hit is the thing with the
cache.

**Nothing here is deterministic in its values, and the module says so
everywhere.** Two runs of an unchanged benchmark produce different numbers. What
*is* deterministic is the specification identity, the shape of the record, and
the fact that every absence is explained. See ``docs/MONITORING.md`` for the full
list of what makes a timing move.
"""

from __future__ import annotations

import time
import tracemalloc
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.benchmarking.enums import (
    BenchmarkMetric,
    ReproducibilityStatus,
)
from aqrp.benchmarking.errors import BenchmarkSpecError, WorkloadFailedError
from aqrp.benchmarking.identity import canonical_payload
from aqrp.benchmarking.measurement import BenchmarkMeasurement
from aqrp.benchmarking.run import BenchmarkRun
from aqrp.benchmarking.serialization import require_text, sorted_mapping
from aqrp.benchmarking.workload import WorkloadOutcome

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import datetime

    from aqrp.benchmarking.spec import BenchmarkSpec

__all__ = [
    "BenchmarkCache",
    "BenchmarkContext",
    "BenchmarkRegistry",
    "BenchmarkRunner",
]


@dataclass(frozen=True, slots=True, kw_only=True)
class BenchmarkContext:
    """What a runner is told about the world it is running in.

    Every field is **declared by the caller**. Nothing here is detected: no
    hostname, no CPU model, no core count, no environment variable. The reason is
    :mod:`aqrp.benchmarking.identity`'s - a benchmark record that stamped itself
    with a detected hostname would stop being reproducible off the machine that
    made it, and the environment would silently enter identities.

    It is less convenient than auto-detection and that is the trade. A caller who
    wants the CPU model on the record puts it in :attr:`notes`, where it is
    visibly something a person wrote.

    Attributes:
        environment: The machine class - ``"ci-linux-x64"``, ``"bench-rig-2"``.
            The single most important field here: baselines are keyed on it, and
            comparisons across differing environments are refused for
            environment-dependent metrics.
        revision: The code revision - a commit, a tag, a build number.
            **Declared**: nothing here shells out to ``git``, because a benchmark
            harness that ran a subprocess to find out where it was would be
            measuring the subprocess too.
        started_at: The caller's instant for the run, if any. The runner reads no
            wall clock of its own - only ``perf_counter``, which is a duration
            source rather than a date.
        notes: Anything worth knowing when reading these numbers in a year - that
            the machine was also building something, that the disk was nearly
            full.
        metadata: Structured metadata.

    Raises:
        BenchmarkSpecError: If the metadata is not canonically serialisable.

    Example:
        >>> context = BenchmarkContext(environment="ci-linux-x64", revision="abc123")
        >>> context.environment
        'ci-linux-x64'
    """

    environment: str = ""
    revision: str = ""
    started_at: datetime | None = None
    notes: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse metadata that cannot be serialised.

        Raises:
            BenchmarkSpecError: If the metadata cannot be canonically serialised.
        """
        canonical_payload(dict(self.metadata), field="context.metadata")

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.environment or 'no environment'}@{self.revision or 'no revision'}"


class BenchmarkRunner:
    """Runs a declared specification and records what the timers said.

    Stateless between calls. Two runs of one specification share nothing but the
    specification.

    Example:
        >>> from aqrp.benchmarking.spec import BenchmarkSpec
        >>> from aqrp.benchmarking.workload import BenchmarkWorkload
        >>> spec = BenchmarkSpec(
        ...     workload=BenchmarkWorkload(
        ...         name="sum", run=lambda: None, size=100, size_unit="items"
        ...     ),
        ... )
        >>> run = BenchmarkRunner().run(spec, context=BenchmarkContext(environment="test"))
        >>> run.run_id.startswith("br-")
        True
        >>> run.measurement(BenchmarkMetric.ELAPSED_SECONDS).sample_count
        3
        >>> run.failed
        False
    """

    __slots__ = ()

    def run(
        self,
        spec: BenchmarkSpec,
        *,
        context: BenchmarkContext | None = None,
        strict: bool = False,
    ) -> BenchmarkRun:
        """Execute a specification and return what was measured.

        Args:
            spec: What to run. Executed **exactly as declared** - the runner
                never adjusts the repeat count, adds a warm-up or drops a metric.
            context: The declared environment and revision.
            strict: Raise when the workload fails, instead of recording the
                failure onto the run. Off by default, because a suite that raised
                on the first failing benchmark would stop measuring the rest.

        Returns:
            The run, with one measurement per requested metric. A metric that
            could not be taken is present and ``UNAVAILABLE`` or ``SKIPPED`` with
            a reason; a metric whose workload raised is present and ``FAILED``.
            Nothing is omitted, because a benchmark board that leaves out what it
            could not measure looks complete.

        Raises:
            WorkloadFailedError: If the workload raises and ``strict`` is set.
        """
        resolved = context if context is not None else BenchmarkContext()
        config = spec.config

        for _ in range(config.warmups):
            failure = self._execute_quietly(spec)
            if failure is not None:
                return self._failed_run(spec, resolved, failure, strict=strict)

        elapsed: list[float] = []
        cpu: list[float] = []
        peak_memory: list[float] = []
        retained_memory: list[float] = []
        allocation_counts: list[float] = []
        outcomes: list[WorkloadOutcome] = []

        for _ in range(config.repeats):
            if config.collect_memory:
                tracemalloc.start()
            cpu_before = time.process_time()
            wall_before = time.perf_counter()
            try:
                returned = spec.workload.run()
            except Exception as error:  # noqa: BLE001 - the workload is arbitrary caller code
                if config.collect_memory:
                    tracemalloc.stop()
                return self._failed_run(spec, resolved, error, strict=strict)
            wall_after = time.perf_counter()
            cpu_after = time.process_time()
            if config.collect_memory:
                current, peak = tracemalloc.get_traced_memory()
                snapshot = tracemalloc.take_snapshot()
                tracemalloc.stop()
                peak_memory.append(float(peak))
                retained_memory.append(float(current))
                allocation_counts.append(
                    float(sum(entry.count for entry in snapshot.statistics("filename")))
                )
            elapsed.append(wall_after - wall_before)
            cpu.append(cpu_after - cpu_before)
            outcomes.append(
                returned if isinstance(returned, WorkloadOutcome) else WorkloadOutcome()
            )

        measurements = self._assemble(
            spec=spec,
            elapsed=elapsed,
            cpu=cpu,
            peak_memory=peak_memory,
            retained_memory=retained_memory,
            allocation_counts=allocation_counts,
            outcomes=outcomes,
        )
        return BenchmarkRun(
            spec=spec,
            measurements=measurements,
            environment=resolved.environment,
            revision=resolved.revision,
            reproducibility=self._reproducibility(spec, outcomes),
            started_at=resolved.started_at,
            notes=resolved.notes,
            metadata=sorted_mapping(dict(resolved.metadata)),
        )

    def run_all(
        self,
        specs: Sequence[BenchmarkSpec],
        *,
        context: BenchmarkContext | None = None,
        strict: bool = False,
    ) -> tuple[BenchmarkRun, ...]:
        """Run several specifications, **in the order given**.

        Args:
            specs: The specifications.
            context: The declared environment and revision.
            strict: Raise on the first workload failure.

        Returns:
            One run per specification, in the order supplied. Never reordered,
            never interleaved, and never sorted by outcome - the runs come back
            in the order somebody asked for them.
        """
        return tuple(self.run(spec, context=context, strict=strict) for spec in specs)

    def _execute_quietly(self, spec: BenchmarkSpec) -> Exception | None:
        """Run a warm-up repetition, returning any exception rather than raising.

        Args:
            spec: The specification.

        Returns:
            The exception, or ``None``. Warm-ups are unmeasured, but a warm-up
            that fails means the measured repetitions would too, so the failure
            is surfaced rather than swallowed.
        """
        try:
            spec.workload.run()
        except Exception as error:  # noqa: BLE001 - the workload is arbitrary caller code
            return error
        return None

    def _failed_run(
        self,
        spec: BenchmarkSpec,
        context: BenchmarkContext,
        error: Exception,
        *,
        strict: bool,
    ) -> BenchmarkRun:
        """Return a run recording that the workload raised.

        Args:
            spec: The specification.
            context: The declared environment.
            error: What was raised.
            strict: Re-raise instead of recording.

        Returns:
            A run whose every requested metric is ``FAILED``, carrying the
            exception text as the reason. **Every metric, not just one**: the
            workload did not run, so nothing about it was measured, and marking
            only the timing would leave the others looking merely unavailable.

        Raises:
            WorkloadFailedError: If ``strict`` is set.
        """
        reason = f"{type(error).__name__}: {error}"
        if strict:
            message = "the benchmark workload raised while being measured"
            raise WorkloadFailedError(
                message, context={"workload": spec.workload.name, "error": reason}
            ) from error
        return BenchmarkRun(
            spec=spec,
            measurements=tuple(
                BenchmarkMeasurement.failed(metric, reason=reason) for metric in spec.metrics
            ),
            environment=context.environment,
            revision=context.revision,
            reproducibility=ReproducibilityStatus.NOT_CHECKED,
            started_at=context.started_at,
            notes=context.notes,
            metadata=sorted_mapping(dict(context.metadata)),
        )

    def _assemble(
        self,
        *,
        spec: BenchmarkSpec,
        elapsed: Sequence[float],
        cpu: Sequence[float],
        peak_memory: Sequence[float],
        retained_memory: Sequence[float],
        allocation_counts: Sequence[float],
        outcomes: Sequence[WorkloadOutcome],
    ) -> tuple[BenchmarkMeasurement, ...]:
        """Turn the collected sample columns into one measurement per requested metric.

        Args:
            spec: The specification, which says which metrics were requested.
            elapsed: Wall-clock samples, one per repetition.
            cpu: Processor-time samples.
            peak_memory: Peak traced allocation samples, empty when not traced.
            retained_memory: Retained allocation samples.
            allocation_counts: Traced block counts.
            outcomes: What the workload reported, one per repetition.

        Returns:
            One measurement per metric **in the order the specification requested
            them**, each measured or explicitly absent. A metric the harness
            cannot supply becomes ``UNAVAILABLE`` with the reason, never a zero.
        """
        size = spec.workload.size
        columns: dict[BenchmarkMetric, tuple[Sequence[float], str]] = {
            BenchmarkMetric.ELAPSED_SECONDS: (elapsed, ""),
            BenchmarkMetric.CPU_SECONDS: (
                cpu if spec.config.collect_cpu else [],
                "processor time was not requested on this configuration",
            ),
            BenchmarkMetric.PEAK_MEMORY_BYTES: (
                peak_memory,
                "allocation tracing was not enabled on this configuration",
            ),
            BenchmarkMetric.ALLOCATED_BYTES: (
                retained_memory,
                "allocation tracing was not enabled on this configuration",
            ),
            BenchmarkMetric.ALLOCATION_COUNT: (
                allocation_counts,
                "allocation tracing was not enabled on this configuration",
            ),
        }

        built: list[BenchmarkMeasurement] = []
        for metric in spec.metrics:
            if metric in columns:
                samples, absent_reason = columns[metric]
                built.append(
                    BenchmarkMeasurement(metric=metric, samples=tuple(samples))
                    if samples
                    else BenchmarkMeasurement.unavailable(metric, reason=absent_reason)
                )
                continue
            built.append(
                self._derived(metric, spec=spec, elapsed=elapsed, outcomes=outcomes, size=size)
            )
        return tuple(built)

    def _derived(  # noqa: PLR0911 - one return per metric family, each explaining its own absence
        self,
        metric: BenchmarkMetric,
        *,
        spec: BenchmarkSpec,
        elapsed: Sequence[float],
        outcomes: Sequence[WorkloadOutcome],
        size: int | None,
    ) -> BenchmarkMeasurement:
        """Build one measurement that comes from arithmetic or from the workload.

        Args:
            metric: The metric.
            spec: The specification.
            elapsed: Wall-clock samples.
            outcomes: What the workload reported per repetition.
            size: The declared workload size.

        Returns:
            The measurement. Throughput and latency need a **declared** size and
            are ``UNAVAILABLE`` without one rather than computed against an
            assumed size of one. The counters need the workload to have reported
            them and are ``UNAVAILABLE`` when it did not - which stays distinct
            from a reported zero.
        """
        if metric in {BenchmarkMetric.THROUGHPUT, BenchmarkMetric.LATENCY}:
            if not size:
                return BenchmarkMeasurement.unavailable(
                    metric,
                    reason="the workload declared no size, so a rate is undefined",
                )
            usable = [value for value in elapsed if value > 0]
            if not usable:
                return BenchmarkMeasurement.unavailable(
                    metric,
                    reason="every repetition measured zero elapsed time; the timer "
                    "resolution is too coarse for this workload",
                )
            if metric is BenchmarkMetric.THROUGHPUT:
                return BenchmarkMeasurement(
                    metric=metric, samples=tuple(size / value for value in usable)
                )
            return BenchmarkMeasurement(
                metric=metric, samples=tuple(value / size for value in usable)
            )

        if metric is BenchmarkMetric.WORKLOAD_SIZE:
            if size is None:
                return BenchmarkMeasurement.unavailable(
                    metric, reason="the workload declared no size"
                )
            return BenchmarkMeasurement(metric=metric, samples=tuple(float(size) for _ in outcomes))

        reported: dict[BenchmarkMetric, list[float]] = {
            BenchmarkMetric.RECORDS_PROCESSED: [
                float(o.records_processed) for o in outcomes if o.records_processed is not None
            ],
            BenchmarkMetric.CACHE_HITS: [
                float(o.cache_hits) for o in outcomes if o.cache_hits is not None
            ],
            BenchmarkMetric.CACHE_MISSES: [
                float(o.cache_misses) for o in outcomes if o.cache_misses is not None
            ],
            BenchmarkMetric.CACHE_HIT_RATIO: [
                o.cache_hit_ratio for o in outcomes if o.cache_hit_ratio is not None
            ],
        }
        if metric in reported:
            samples = reported[metric]
            if samples:
                return BenchmarkMeasurement(metric=metric, samples=tuple(samples))
            return BenchmarkMeasurement.unavailable(
                metric, reason="the workload reported no such counter"
            )

        return BenchmarkMeasurement.skipped(
            metric, reason=f"{spec.name} does not produce this metric at run time"
        )

    def _reproducibility(
        self, spec: BenchmarkSpec, outcomes: Sequence[WorkloadOutcome]
    ) -> ReproducibilityStatus:
        """Return whether the repetitions produced the same result.

        Args:
            spec: The specification, which says whether to check.
            outcomes: What the workload reported per repetition.

        Returns:
            ``NOT_CHECKED`` when the configuration switched the check off or the
            workload supplied no fingerprint - **not** ``REPRODUCED``, because an
            unchecked workload is unchecked. ``REPRODUCED`` when every
            fingerprint matched, ``DIVERGED`` when they did not.

            About the workload's **output**, never its timing. Timings never
            repeat and nobody expects them to.
        """
        if not spec.config.check_reproducibility:
            return ReproducibilityStatus.NOT_CHECKED
        fingerprints = [
            outcome.result_fingerprint
            for outcome in outcomes
            if outcome.result_fingerprint is not None
        ]
        if len(fingerprints) < len(outcomes) or not fingerprints:
            return ReproducibilityStatus.NOT_CHECKED
        return (
            ReproducibilityStatus.REPRODUCED
            if len(set(fingerprints)) == 1
            else ReproducibilityStatus.DIVERGED
        )


class BenchmarkRegistry:
    """Named specifications, held so a document can name one and get it back.

    A benchmark read from a stored document has no callable - a function cannot
    be serialised. The registry is how a name in a document is re-attached to
    something runnable.

    **It holds what it is given and enumerates in declaration order.** There is
    no discovery, no scanning of modules for decorated functions, and no
    generation. Module 029's contract forbids workload generation, and a registry
    that found its own benchmarks would be deciding what gets measured.

    Example:
        >>> from aqrp.benchmarking.spec import BenchmarkSpec
        >>> from aqrp.benchmarking.workload import BenchmarkWorkload
        >>> registry = BenchmarkRegistry()
        >>> spec = BenchmarkSpec(workload=BenchmarkWorkload(name="sum", run=lambda: None))
        >>> _ = registry.register("sum", spec)
        >>> registry.get("sum").workload.name
        'sum'
        >>> registry.names
        ('sum',)
    """

    __slots__ = ("_order", "_specs")

    def __init__(self) -> None:
        """Create an empty registry."""
        self._specs: dict[str, BenchmarkSpec] = {}
        self._order: list[str] = []

    def register(self, name: str, spec: BenchmarkSpec) -> BenchmarkSpec:
        """File a specification under a name.

        Args:
            name: The name. Required.
            spec: The specification.

        Returns:
            The specification as stored.

        Raises:
            BenchmarkSpecError: If the name is blank, or something is already
                registered under it. **Refused rather than replaced**: two
                benchmarks quietly sharing a name is how a suite ends up
                measuring one thing twice and reporting it as two.
        """
        key = require_text(name, field="name", subject="a benchmark registration")
        if key in self._specs:
            message = "a benchmark is already registered under this name"
            raise BenchmarkSpecError(
                message,
                context={"name": key, "held": self._specs[key].spec_id},
            )
        self._specs[key] = spec
        self._order.append(key)
        return spec

    def get(self, name: str) -> BenchmarkSpec:
        """Return the specification filed under a name.

        Args:
            name: The name.

        Returns:
            The specification.

        Raises:
            BenchmarkSpecError: If nothing is registered under it. The error
                lists what is, so a mistyped name is obvious.
        """
        found = self._specs.get(name)
        if found is None:
            message = "no benchmark is registered under this name"
            raise BenchmarkSpecError(
                message, context={"name": name, "registered": list(self._order)}
            )
        return found

    @property
    def names(self) -> tuple[str, ...]:
        """Return every registered name, **in registration order**.

        Returns:
            The names. Registration order rather than alphabetical, because a
            suite is usually declared in the order somebody wants it run.
        """
        return tuple(self._order)

    def specs(self) -> tuple[BenchmarkSpec, ...]:
        """Return every registered specification, in registration order."""
        return tuple(self._specs[name] for name in self._order)

    def __len__(self) -> int:
        """Return how many specifications are held."""
        return len(self._specs)

    def __contains__(self, name: object) -> bool:
        """Return whether a name is registered."""
        return name in self._specs

    def __repr__(self) -> str:
        """Return a compact rendering."""
        return f"BenchmarkRegistry(held={len(self._specs)})"


class BenchmarkCache:
    """Runs remembered by specification and environment, so one need not be repeated.

    Keyed on ``(spec_id, environment)`` - both content-derived or
    caller-declared, never on a clock. A hit means *this exact specification has
    already been run in this environment during this session*.

    **The cache changes no semantics.** A cached run is the run that was
    performed, returned unchanged. There is no expiry that could return a stale
    figure as a fresh one, no partial hit that would merge two runs, and no
    invalidation rule this class decides for itself: :meth:`clear` is the
    caller's.

    It is also **bounded and refuses at capacity** rather than evicting, for the
    reason :class:`~aqrp.monitoring.collector.InMemoryMonitorCollector` refuses:
    an eviction policy is a decision about which measurements matter least.

    Example:
        >>> from aqrp.benchmarking.spec import BenchmarkSpec
        >>> from aqrp.benchmarking.workload import BenchmarkWorkload
        >>> cache = BenchmarkCache()
        >>> spec = BenchmarkSpec(workload=BenchmarkWorkload(name="w", run=lambda: None))
        >>> cache.get(spec_id=spec.spec_id, environment="ci") is None
        True
        >>> cache.hits, cache.misses
        (0, 1)
    """

    __slots__ = ("_capacity", "_held", "_hits", "_misses")

    def __init__(self, *, capacity: int = 1_000) -> None:
        """Create a cache.

        Args:
            capacity: The most runs to hold.

        Raises:
            BenchmarkSpecError: If the capacity is not positive.
        """
        if capacity <= 0:
            message = "a benchmark cache's capacity must be positive"
            raise BenchmarkSpecError(message, context={"capacity": capacity})
        self._capacity = capacity
        self._held: dict[tuple[str, str], BenchmarkRun] = {}
        self._hits = 0
        self._misses = 0

    def get(self, *, spec_id: str, environment: str = "") -> BenchmarkRun | None:
        """Return a remembered run, or ``None``.

        Args:
            spec_id: The ``bs-`` specification.
            environment: The declared environment.

        Returns:
            The run, or ``None``. **No fallback to a different environment**: a
            run from another machine class is not this one's.
        """
        found = self._held.get((spec_id, environment))
        if found is None:
            self._misses += 1
        else:
            self._hits += 1
        return found

    def put(self, run: BenchmarkRun) -> BenchmarkRun:
        """Remember a run under its specification and environment.

        Args:
            run: The run.

        Returns:
            The run as stored.

        Raises:
            BenchmarkSpecError: If the cache is at capacity. Refused rather than
                evicted.
        """
        key = (run.spec.spec_id, run.environment)
        if key not in self._held and len(self._held) >= self._capacity:
            message = "a benchmark cache is at capacity and will not evict a run"
            raise BenchmarkSpecError(
                message,
                context={
                    "capacity": self._capacity,
                    "remedy": "clear the cache, or raise the capacity",
                },
            )
        self._held[key] = run
        return run

    @property
    def hits(self) -> int:
        """Return how many lookups found a run."""
        return self._hits

    @property
    def misses(self) -> int:
        """Return how many did not."""
        return self._misses

    @property
    def hit_ratio(self) -> float | None:
        """Return hits over lookups, or ``None`` when nothing has been looked up.

        Returns:
            The ratio, or ``None``. **``None``, not zero**: a cache nobody has
            queried and one that never hits are different situations, and this is
            the same distinction the rest of Module 029 keeps everywhere.
        """
        total = self._hits + self._misses
        return None if total == 0 else self._hits / total

    def clear(self) -> int:
        """Discard every remembered run and return how many were discarded.

        Returns:
            The count. Returned rather than silently discarded, so a caller can
            record that it happened.
        """
        dropped = len(self._held)
        self._held.clear()
        return dropped

    def __len__(self) -> int:
        """Return how many runs are remembered."""
        return len(self._held)

    def __repr__(self) -> str:
        """Return a compact rendering."""
        return f"BenchmarkCache(held={len(self._held)}, hits={self._hits}, misses={self._misses})"
