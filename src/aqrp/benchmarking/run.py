"""What one execution of a specification produced.

Three records. :class:`BenchmarkRun` is one execution and its measurements;
:class:`BenchmarkIdentity` carries the identifiers with the build that produced
them; :class:`BenchmarkResult` collects several runs under one label.

**A run names the environment it happened in, and the caller declared it.**
``"ci-linux-x64"``, ``"bench-rig-2"``, ``"dev-laptop"``. Nothing here reads a
hostname, a CPU model or an environment variable - see
:mod:`aqrp.benchmarking.identity` for why. The consequence is that comparing two
runs across environments is something a caller has to do knowingly, and
:class:`~aqrp.benchmarking.comparison.BenchmarkComparator` refuses to do it
silently for a metric that moves with the machine.

**A failed run is still a run.** When a workload raises, the failure is recorded
on the run - a ``FAILED`` measurement and an explanatory note - and the run is
returned rather than discarded. A suite that dropped its failures would show a
green board for a broken system, which is the worst possible output from a
benchmark.

**A run carries no verdict.** There is no ``passed``, no ``score``, no
``is_acceptable``. Whether a set of measurements is good is a question about a
tolerance somebody declared, and it is answered by a comparison, on demand,
against a baseline that was recorded deliberately.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.benchmarking.enums import (
    BenchmarkMetric,
    MeasurementStatus,
    ReproducibilityStatus,
)
from aqrp.benchmarking.errors import BenchmarkSpecError
from aqrp.benchmarking.identity import (
    BENCHMARKING_ENGINE_VERSION,
    canonical_payload,
    result_identity,
    run_identity,
)
from aqrp.benchmarking.measurement import BenchmarkMeasurement
from aqrp.benchmarking.serialization import (
    BENCHMARK_SCHEMA_VERSION,
    field_documents,
    field_mapping,
    field_str,
    require_text,
    sorted_mapping,
    stamp,
    timestamp_from_text,
    timestamp_to_text,
)
from aqrp.benchmarking.spec import BenchmarkSpec

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

__all__ = ["BenchmarkIdentity", "BenchmarkResult", "BenchmarkRun"]


@dataclass(frozen=True, slots=True, kw_only=True)
class BenchmarkIdentity:
    """A run's identifiers, with the build and environment that produced them.

    Attributes:
        run_id: The ``br-`` identifier.
        spec_id: The ``bs-`` specification that was run.
        environment: The caller-declared environment.
        engine_version: The benchmarking layer version.
        schema_version: The document schema stamped on it.

    Example:
        >>> identity = BenchmarkIdentity(run_id="br-1", spec_id="bs-1", environment="ci")
        >>> identity.engine_version
        '1.0.0'
    """

    run_id: str
    spec_id: str
    environment: str = ""
    engine_version: str = BENCHMARKING_ENGINE_VERSION
    schema_version: str = BENCHMARK_SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        """Return the identity as a canonical JSON-ready mapping."""
        return {
            "run_id": self.run_id,
            "spec_id": self.spec_id,
            "environment": self.environment,
            "engine_version": self.engine_version,
            "schema_version": self.schema_version,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> BenchmarkIdentity:
        """Rebuild an identity from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The identity.
        """
        return cls(
            run_id=field_str(payload, "run_id"),
            spec_id=field_str(payload, "spec_id"),
            environment=field_str(payload, "environment"),
            engine_version=field_str(
                payload, "engine_version", default=BENCHMARKING_ENGINE_VERSION
            ),
            schema_version=field_str(payload, "schema_version", default=BENCHMARK_SCHEMA_VERSION),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.run_id} [{self.environment or 'no environment'}]"


@dataclass(frozen=True, slots=True, kw_only=True)
class BenchmarkRun:
    """One execution of one specification, and what it measured.

    Attributes:
        spec: What was run.
        measurements: What came out, **in the order the metrics were taken**.
            Absences included.
        environment: The caller-declared environment. Required in practice for
            anything comparable; empty means "unstated", and a comparison of an
            environment-dependent metric between two unstated environments is
            reported as incomparable rather than assumed to be like for like.
        revision: The caller-declared code revision - a commit, a tag, a build
            number. **Declared**: nothing here shells out to ``git``.
        reproducibility: Whether repetitions produced the same result.
        started_at: When the run began. **Metadata; reaches no digest.**
        notes: Anything the caller wants on the record - a note that the machine
            was also building something else, which is exactly the sort of thing
            that explains an outlier six months later.
        metadata: Structured metadata. Not in the identity.

    Raises:
        BenchmarkSpecError: If two measurements are of the same metric, or the
            metadata is not canonically serialisable.

    Example:
        >>> from aqrp.benchmarking.workload import BenchmarkWorkload
        >>> spec = BenchmarkSpec(workload=BenchmarkWorkload(name="w", run=lambda: None))
        >>> run = BenchmarkRun(
        ...     spec=spec,
        ...     measurements=(
        ...         BenchmarkMeasurement(
        ...             metric=BenchmarkMetric.ELAPSED_SECONDS, samples=(1.0, 1.1)
        ...         ),
        ...     ),
        ...     environment="ci-linux-x64",
        ... )
        >>> run.run_id.startswith("br-")
        True
        >>> run.failed
        False
    """

    spec: BenchmarkSpec
    measurements: tuple[BenchmarkMeasurement, ...] = ()
    environment: str = ""
    revision: str = ""
    reproducibility: ReproducibilityStatus = ReproducibilityStatus.NOT_CHECKED
    started_at: datetime | None = None
    notes: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a run whose measurements could not be told apart.

        Raises:
            BenchmarkSpecError: If two measurements name the same metric, which
                would make ``measurement(metric)`` ambiguous and a comparison
                silently pick one; or if the metadata cannot be canonically
                serialised.
        """
        metrics = [measurement.metric for measurement in self.measurements]
        duplicates = sorted({m.value for m in metrics if metrics.count(m) > 1})
        if duplicates:
            message = "a benchmark run holds two measurements of the same metric"
            raise BenchmarkSpecError(
                message, context={"metrics": duplicates, "spec": self.spec.name}
            )
        canonical_payload(dict(self.metadata), field="run.metadata")

    @property
    def run_id(self) -> str:
        """Return this run's deterministic identifier.

        Returns:
            The identifier under the ``br-`` prefix, over the specification, the
            declared environment, every measurement **in order**, and the
            reproducibility status. The instant, the revision and the notes are
            excluded - so re-running an unchanged benchmark that produces
            identical measurements produces an identical ``br-``, which is the
            strongest reproducibility statement this module can make.
        """
        return run_identity(
            spec_id=self.spec.spec_id,
            environment=self.environment,
            measurement_ids=[m.measurement_id for m in self.measurements],
            reproducibility=self.reproducibility.value,
        )

    @property
    def identity(self) -> BenchmarkIdentity:
        """Return the identifiers with the build and environment."""
        return BenchmarkIdentity(
            run_id=self.run_id, spec_id=self.spec.spec_id, environment=self.environment
        )

    @property
    def failed(self) -> bool:
        """Return whether any measurement records that the workload raised.

        Returns:
            Whether any measurement is ``FAILED``. **A fact about the run, not a
            verdict on the code**: the run is still a run and its other
            measurements, if any, are still real.
        """
        return any(m.measurement_status is MeasurementStatus.FAILED for m in self.measurements)

    @property
    def measured_count(self) -> int:
        """Return how many measurements carry samples."""
        return sum(1 for m in self.measurements if m.is_measured)

    @property
    def absent_count(self) -> int:
        """Return how many do not.

        Returns:
            The count. Reported beside :attr:`measured_count` so a run that asked
            for eight metrics and got three says so.
        """
        return len(self.measurements) - self.measured_count

    @property
    def is_environment_dependent(self) -> bool:
        """Return whether any measurement moves with the machine."""
        return any(m.is_environment_dependent for m in self.measurements)

    def measurement(self, metric: BenchmarkMetric) -> BenchmarkMeasurement | None:
        """Return one measurement by metric, or ``None``.

        Args:
            metric: The metric.

        Returns:
            The measurement, or ``None`` when the run holds none of it. ``None``
            means *this run says nothing about that metric*, which is different
            from an ``UNAVAILABLE`` measurement, which says the harness tried.
        """
        for measurement in self.measurements:
            if measurement.metric is metric:
                return measurement
        return None

    def to_dict(self) -> dict[str, Any]:
        """Return the run as a canonical JSON-ready mapping."""
        return stamp(
            {
                "spec": self.spec.to_dict(),
                "measurements": [m.to_dict() for m in self.measurements],
                "environment": self.environment,
                "revision": self.revision,
                "reproducibility": self.reproducibility.value,
                "started_at": timestamp_to_text(self.started_at) if self.started_at else "",
                "notes": self.notes,
                "metadata": sorted_mapping(dict(self.metadata)),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the run as a JSON-ready mapping, derived values included."""
        return {
            **self.to_dict(),
            "identity": self.identity.to_dict(),
            "spec": self.spec.describe(),
            "measurements": [m.describe() for m in self.measurements],
            "measured_count": self.measured_count,
            "absent_count": self.absent_count,
            "failed": self.failed,
            "environment_dependent": self.is_environment_dependent,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any], *, run: Any = None) -> BenchmarkRun:
        """Rebuild a run from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.
            run: A callable to re-attach to the specification's workload, where
                the caller has one.

        Returns:
            The run, with the same ``br-`` identifier it had when written.

        Raises:
            BenchmarkSpecError: If a rebuilt part is invalid.
        """
        raw = field_str(payload, "reproducibility", default=ReproducibilityStatus.NOT_CHECKED.value)
        try:
            reproducibility = ReproducibilityStatus(raw)
        except ValueError as error:
            message = "a benchmark run names a reproducibility status this build does not know"
            raise BenchmarkSpecError(
                message,
                context={
                    "found": raw,
                    "known": [m.value for m in ReproducibilityStatus],
                },
            ) from error
        moment = field_str(payload, "started_at")
        return cls(
            spec=BenchmarkSpec.from_dict(field_mapping(payload, "spec"), run=run),
            measurements=tuple(
                BenchmarkMeasurement.from_dict(entry)
                for entry in field_documents(payload, "measurements")
            ),
            environment=field_str(payload, "environment"),
            revision=field_str(payload, "revision"),
            reproducibility=reproducibility,
            started_at=timestamp_from_text(moment, field="started_at") if moment else None,
            notes=field_str(payload, "notes"),
            metadata=field_mapping(payload, "metadata"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        state = "failed" if self.failed else "ok"
        return (
            f"{self.spec.name} [{self.environment or 'no environment'}]: "
            f"{self.measured_count}/{len(self.measurements)} measured, {state}"
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class BenchmarkResult:
    """Several runs collected under one label.

    What a suite produces: the runs, **in the order they were run**, with nothing
    ordered by outcome and nothing selected. There is no ``fastest``, no ``best``
    and no ``winner``, because picking one would be the selection Module 029's
    contract forbids in as many words.

    Attributes:
        label: What the collection is called. Required.
        runs: The runs, in execution order.
        environment: The caller-declared environment, where every run shares one.
        revision: The caller-declared revision, where every run shares one.
        metadata: Structured metadata. Not in the identity.

    Raises:
        BenchmarkSpecError: If the label is blank, or the metadata is not
            canonically serialisable.

    Example:
        >>> from aqrp.benchmarking.workload import BenchmarkWorkload
        >>> spec = BenchmarkSpec(workload=BenchmarkWorkload(name="w", run=lambda: None))
        >>> result = BenchmarkResult(
        ...     label="nightly",
        ...     runs=(BenchmarkRun(spec=spec, environment="ci"),),
        ... )
        >>> result.result_id.startswith("bo-")
        True
        >>> result.failed_count
        0
    """

    label: str
    runs: tuple[BenchmarkRun, ...] = ()
    environment: str = ""
    revision: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a collection nobody could identify.

        Raises:
            BenchmarkSpecError: If the label is blank, or the metadata cannot be
                canonically serialised.
        """
        object.__setattr__(
            self, "label", require_text(self.label, field="label", subject="a benchmark result")
        )
        canonical_payload(dict(self.metadata), field="result.metadata")

    @property
    def result_id(self) -> str:
        """Return this collection's deterministic identifier.

        Returns:
            The identifier under the ``bo-`` prefix, over the label and every run
            **in execution order**.
        """
        return result_identity(run_ids=[run.run_id for run in self.runs], label=self.label)

    @property
    def failed_count(self) -> int:
        """Return how many runs recorded a workload failure."""
        return sum(1 for run in self.runs if run.failed)

    def run_for(self, spec_id: str) -> BenchmarkRun | None:
        """Return the first run of one specification, or ``None``.

        Args:
            spec_id: The ``bs-`` identifier.

        Returns:
            The first matching run in execution order, or ``None``. **First, not
            fastest**: selecting by outcome is what this layer does not do.
        """
        for run in self.runs:
            if run.spec.spec_id == spec_id:
                return run
        return None

    def to_dict(self) -> dict[str, Any]:
        """Return the collection as a canonical JSON-ready mapping."""
        return stamp(
            {
                "label": self.label,
                "environment": self.environment,
                "revision": self.revision,
                "runs": [run.to_dict() for run in self.runs],
                "metadata": sorted_mapping(dict(self.metadata)),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the collection as a JSON-ready mapping, derived values included."""
        return {
            **self.to_dict(),
            "result_id": self.result_id,
            "runs": [run.describe() for run in self.runs],
            "run_count": len(self.runs),
            "failed_count": self.failed_count,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> BenchmarkResult:
        """Rebuild a collection from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The collection, runs in their recorded order.
        """
        return cls(
            label=field_str(payload, "label"),
            environment=field_str(payload, "environment"),
            revision=field_str(payload, "revision"),
            runs=tuple(BenchmarkRun.from_dict(entry) for entry in field_documents(payload, "runs")),
            metadata=field_mapping(payload, "metadata"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.label}: {len(self.runs)} runs, {self.failed_count} failed"
