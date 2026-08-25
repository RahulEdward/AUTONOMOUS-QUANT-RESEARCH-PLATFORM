"""Module 029 - Benchmarking.

**Module 029 measures what it was told to measure; it does not choose what to
measure, and it does not choose a winner.**

That sentence is the package. Everything below it is a consequence.

Scope
    Deterministic records for measuring declared workloads: specifications,
    configurations, runs, measurements, baselines, comparisons and reports. The
    other half of Module 029 is :mod:`aqrp.monitoring`, which observes rather than
    measures; the two are independent by construction and sit in different layers.

What it does
    Fixes everything before it runs. A :class:`BenchmarkSpec` declares the
    workload, the repeat and warm-up counts, the metrics and the size, and
    fingerprints to a ``bs-`` that is the same on any machine - so the same
    workload and configuration produce the same benchmark identity, which is the
    module's second guarantee. Reports a distribution rather than a number:
    there is deliberately no ``value`` property on a measurement, because a single
    figure is an assertion no timer supports. Marks every metric that moves with
    the machine, and refuses to compare one across two declared environments
    unless a caller says so. Keeps a measurement that could not be taken, with a
    reason - ``UNAVAILABLE``, ``SKIPPED`` or ``FAILED``, three distinct facts.
    Records a failed workload as a run rather than discarding it. Round-trips
    through canonical JSON.

What it does not do
    It does not generate, discover or sweep workloads - a suite that chose what
    to measure would be searching a space nobody declared. It does not tune a
    tolerance: every threshold is the caller's, because one derived from observed
    variance widens each time the system gets slower and after a year the suite
    cannot fail. It does not rank runs, select a fastest or return a winner. It
    does not fit a complexity class or extrapolate to a size nobody measured -
    two points support a ratio and nothing more. It does not invent a baseline,
    and in particular never adopts the run being checked as the thing to check it
    against. It does not adjust the specification mid-run.

    Those refusals are enforced by :mod:`aqrp.benchmarking.guard`, which checks
    every measurement against its own status, refuses a tolerance describing
    itself as derived, verifies that every metric still declares its unit,
    direction and environment sensitivity, and walks this package's public
    surface for a name that claims a capability it must not have.

Where a choice belongs
    With the caller. Which workloads matter, what counts as an acceptable
    slowdown, and which run deserves to be the baseline are all decisions
    somebody has to own, and a benchmark suite that made them would be marking
    its own homework.

Boundary
    Layer: **application**.
    It imports :mod:`aqrp.core`, :mod:`aqrp.utils`, :mod:`aqrp.observability` and
    **exactly one application package**: :mod:`aqrp.statistics`, for
    ``summarise``, confined to :mod:`aqrp.benchmarking.measurement` so the whole
    dependency is auditable by reading one file. It does **not** import
    :mod:`aqrp.monitoring`, which Module 029 also owns but which sits in the
    infrastructure layer - the two halves cannot see each other, which is why each
    has its own guard. See the ``benchmarking-measures-and-does-not-choose``
    boundary in ``architecture.yaml`` and
    ``docs/adr/0041-measurement-observes-and-does-not-steer.md``.

See ``docs/MONITORING.md`` for the full account, including an honest list of what
makes a timing move, and ``docs/ROADMAP.md`` for this module's dependencies,
deliverables and completion criteria.
"""

from __future__ import annotations

from aqrp.benchmarking.baseline import (
    BaselineStore,
    BenchmarkBaseline,
    InMemoryBaselineStore,
)
from aqrp.benchmarking.comparison import (
    DEFAULT_TOLERANCE,
    BenchmarkComparator,
    BenchmarkComparison,
    BenchmarkRegression,
    ToleranceSet,
)
from aqrp.benchmarking.enums import (
    BenchmarkMetric,
    ComparisonOutcome,
    MeasurementStatus,
    MetricUnit,
    RegressionDirection,
    ReproducibilityStatus,
)
from aqrp.benchmarking.errors import (
    BaselineError,
    BenchmarkError,
    BenchmarkSpecError,
    ForbiddenCapabilityError,
    UnmeasuredValueError,
    WorkloadFailedError,
)
from aqrp.benchmarking.guard import (
    CHOICE_LAYER,
    FORBIDDEN_CAPABILITIES,
    FORBIDDEN_NAME_FRAGMENTS,
    check_measurement_is_not_invented,
    check_metrics_declare_their_environment_sensitivity,
    check_tolerance_is_declared,
    verify_no_selection_surface,
)
from aqrp.benchmarking.identity import (
    BENCHMARKING_ENGINE_VERSION,
    baseline_identity,
    comparison_identity,
    config_identity,
    content_digest,
    measurement_identity,
    report_identity,
    result_identity,
    run_identity,
    spec_identity,
    workload_identity,
)
from aqrp.benchmarking.measurement import BenchmarkMeasurement
from aqrp.benchmarking.report import BenchmarkReport
from aqrp.benchmarking.run import BenchmarkIdentity, BenchmarkResult, BenchmarkRun
from aqrp.benchmarking.runner import (
    BenchmarkCache,
    BenchmarkContext,
    BenchmarkRegistry,
    BenchmarkRunner,
)
from aqrp.benchmarking.serialization import (
    BENCHMARK_SCHEMA_VERSION,
    SUPPORTED_SCHEMA_VERSIONS,
)
from aqrp.benchmarking.spec import DEFAULT_METRICS, BenchmarkSpec
from aqrp.benchmarking.workload import (
    BenchmarkConfig,
    BenchmarkWorkload,
    WorkloadOutcome,
)

__all__ = [
    "BENCHMARKING_ENGINE_VERSION",
    "BENCHMARK_SCHEMA_VERSION",
    "CHOICE_LAYER",
    "DEFAULT_METRICS",
    "DEFAULT_TOLERANCE",
    "FORBIDDEN_CAPABILITIES",
    "FORBIDDEN_NAME_FRAGMENTS",
    "SUPPORTED_SCHEMA_VERSIONS",
    "BaselineError",
    "BaselineStore",
    "BenchmarkBaseline",
    "BenchmarkCache",
    "BenchmarkComparator",
    "BenchmarkComparison",
    "BenchmarkConfig",
    "BenchmarkContext",
    "BenchmarkError",
    "BenchmarkIdentity",
    "BenchmarkMeasurement",
    "BenchmarkMetric",
    "BenchmarkRegistry",
    "BenchmarkRegression",
    "BenchmarkReport",
    "BenchmarkResult",
    "BenchmarkRun",
    "BenchmarkRunner",
    "BenchmarkSpec",
    "BenchmarkSpecError",
    "BenchmarkWorkload",
    "ComparisonOutcome",
    "ForbiddenCapabilityError",
    "InMemoryBaselineStore",
    "MeasurementStatus",
    "MetricUnit",
    "RegressionDirection",
    "ReproducibilityStatus",
    "ToleranceSet",
    "UnmeasuredValueError",
    "WorkloadFailedError",
    "WorkloadOutcome",
    "baseline_identity",
    "check_measurement_is_not_invented",
    "check_metrics_declare_their_environment_sensitivity",
    "check_tolerance_is_declared",
    "comparison_identity",
    "config_identity",
    "content_digest",
    "measurement_identity",
    "report_identity",
    "result_identity",
    "run_identity",
    "spec_identity",
    "verify_no_selection_surface",
    "workload_identity",
]
