"""What a benchmark measured last time, recorded on purpose.

:class:`BenchmarkBaseline` is a set of measurements somebody deliberately kept as
the reference for one specification, in one environment, at one revision.
:class:`BaselineStore` is a Protocol for holding them, with an in-memory
implementation.

**A baseline is never invented.** This is the module's fifth guarantee and the
one with the strongest temptation behind it. When a comparison is asked for and
no baseline exists, the convenient thing is to adopt the current run - and a
regression check against a baseline taken from the run being checked passes every
time, forever, silently. So :meth:`BaselineStore.get` returns ``None`` and
:meth:`BaselineStore.require` raises
:class:`~aqrp.benchmarking.errors.BaselineError`. There is no ``get_or_create``,
no ``ensure``, and no flag that turns one on.

**Recording a baseline is an explicit act.** :meth:`BaselineStore.record` takes a
run and a stated reason - why this run, why now. Six months later, "why is the
baseline for this benchmark from a machine that was also running a build?" is a
question the record can answer.

**A baseline is keyed on three things, not one.** The specification, the declared
environment and the declared revision. Two baselines for one benchmark on two
machine classes are two baselines; overwriting one with the other would be
comparing a laptop against a CI box and calling the difference a regression.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from aqrp.benchmarking.errors import BaselineError, BenchmarkSpecError
from aqrp.benchmarking.identity import baseline_identity, canonical_payload
from aqrp.benchmarking.measurement import BenchmarkMeasurement
from aqrp.benchmarking.serialization import (
    field_documents,
    field_mapping,
    field_str,
    require_text,
    sorted_mapping,
    stamp,
    timestamp_from_text,
    timestamp_to_text,
)

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

    from aqrp.benchmarking.enums import BenchmarkMetric
    from aqrp.benchmarking.run import BenchmarkRun

__all__ = ["BaselineStore", "BenchmarkBaseline", "InMemoryBaselineStore"]


@dataclass(frozen=True, slots=True, kw_only=True)
class BenchmarkBaseline:
    """Measurements kept as the reference for one benchmark, deliberately.

    Attributes:
        spec_id: The ``bs-`` specification this is the baseline for.
        measurements: The reference measurements, **in the order recorded**.
        environment: The caller-declared environment it was measured in. Part of
            the key: a baseline from a laptop is not a baseline for CI.
        revision: The caller-declared code revision. Part of the key.
        reason: Why this run was chosen as the baseline. **Required** - a
            baseline nobody explained is one nobody can defend when it turns out
            to have been taken on a busy machine.
        recorded_at: When it was recorded. Metadata; reaches no digest.
        spec_label: The specification's name, kept for readability.
        metadata: Structured metadata. Not in the identity.

    Raises:
        BenchmarkSpecError: If the specification identifier is blank, the reason
            is blank, two measurements name the same metric, or the metadata is
            not canonically serialisable.

    Example:
        >>> from aqrp.benchmarking.enums import BenchmarkMetric
        >>> baseline = BenchmarkBaseline(
        ...     spec_id="bs-1",
        ...     measurements=(
        ...         BenchmarkMeasurement(
        ...             metric=BenchmarkMetric.ELAPSED_SECONDS, samples=(1.0, 1.1)
        ...         ),
        ...     ),
        ...     environment="ci-linux-x64",
        ...     revision="abc123",
        ...     reason="first green run after the rewrite",
        ... )
        >>> baseline.baseline_id.startswith("bl-")
        True
        >>> baseline.key
        ('bs-1', 'ci-linux-x64', 'abc123')
    """

    spec_id: str
    measurements: tuple[BenchmarkMeasurement, ...] = ()
    environment: str = ""
    revision: str = ""
    reason: str = ""
    recorded_at: datetime | None = None
    spec_label: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a baseline nobody could defend later.

        Raises:
            BenchmarkSpecError: If the specification identifier or the reason is
                blank; if two measurements name one metric; or if the metadata
                cannot be canonically serialised.
        """
        object.__setattr__(
            self,
            "spec_id",
            require_text(self.spec_id, field="spec_id", subject="a benchmark baseline"),
        )
        object.__setattr__(
            self,
            "reason",
            require_text(self.reason, field="reason", subject="a benchmark baseline"),
        )
        metrics = [m.metric for m in self.measurements]
        duplicates = sorted({m.value for m in metrics if metrics.count(m) > 1})
        if duplicates:
            message = "a benchmark baseline holds two measurements of the same metric"
            raise BenchmarkSpecError(message, context={"metrics": duplicates})
        canonical_payload(dict(self.metadata), field="baseline.metadata")

    @property
    def baseline_id(self) -> str:
        """Return this baseline's deterministic identifier.

        Returns:
            The identifier under the ``bl-`` prefix, over the specification, the
            environment, the revision and every measurement in order.
        """
        return baseline_identity(
            spec_id=self.spec_id,
            environment=self.environment,
            revision=self.revision,
            measurement_ids=[m.measurement_id for m in self.measurements],
        )

    @property
    def key(self) -> tuple[str, str, str]:
        """Return the three-part key a store files this under.

        Returns:
            ``(spec_id, environment, revision)``. Three parts rather than one,
            because a benchmark measured on two machine classes has two
            baselines and neither is wrong.
        """
        return (self.spec_id, self.environment, self.revision)

    def measurement(self, metric: BenchmarkMetric) -> BenchmarkMeasurement | None:
        """Return one reference measurement by metric, or ``None``.

        Args:
            metric: The metric.

        Returns:
            The measurement, or ``None`` when the baseline holds none of it - in
            which case a comparison of that metric is ``INDETERMINATE``, not
            passing.
        """
        for measurement in self.measurements:
            if measurement.metric is metric:
                return measurement
        return None

    @classmethod
    def from_run(
        cls, run: BenchmarkRun, *, reason: str, recorded_at: datetime | None = None
    ) -> BenchmarkBaseline:
        """Build a baseline out of a run, deliberately.

        Args:
            run: The run to keep as the reference.
            reason: Why this run. Required, and the reason this is a named
                constructor rather than something that happens automatically:
                promoting a run to a baseline is a decision, and a decision needs
                somebody's account of it.
            recorded_at: The caller's instant, if any.

        Returns:
            The baseline, carrying the run's measurements, environment and
            revision.

        Example:
            >>> from aqrp.benchmarking.run import BenchmarkRun
            >>> from aqrp.benchmarking.spec import BenchmarkSpec
            >>> from aqrp.benchmarking.workload import BenchmarkWorkload
            >>> spec = BenchmarkSpec(workload=BenchmarkWorkload(name="w", run=lambda: None))
            >>> run = BenchmarkRun(spec=spec, environment="ci")
            >>> BenchmarkBaseline.from_run(run, reason="post-rewrite").environment
            'ci'
        """
        return cls(
            spec_id=run.spec.spec_id,
            measurements=run.measurements,
            environment=run.environment,
            revision=run.revision,
            reason=reason,
            recorded_at=recorded_at,
            spec_label=run.spec.name,
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the baseline as a canonical JSON-ready mapping."""
        return stamp(
            {
                "spec_id": self.spec_id,
                "spec_label": self.spec_label,
                "measurements": [m.to_dict() for m in self.measurements],
                "environment": self.environment,
                "revision": self.revision,
                "reason": self.reason,
                "recorded_at": (timestamp_to_text(self.recorded_at) if self.recorded_at else ""),
                "metadata": sorted_mapping(dict(self.metadata)),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the baseline as a JSON-ready mapping, identifiers included."""
        return {
            **self.to_dict(),
            "baseline_id": self.baseline_id,
            "measurements": [m.describe() for m in self.measurements],
            "key": list(self.key),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> BenchmarkBaseline:
        """Rebuild a baseline from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The baseline, with the same ``bl-`` identifier it had.
        """
        moment = field_str(payload, "recorded_at")
        return cls(
            spec_id=field_str(payload, "spec_id"),
            spec_label=field_str(payload, "spec_label"),
            measurements=tuple(
                BenchmarkMeasurement.from_dict(entry)
                for entry in field_documents(payload, "measurements")
            ),
            environment=field_str(payload, "environment"),
            revision=field_str(payload, "revision"),
            reason=field_str(payload, "reason"),
            recorded_at=timestamp_from_text(moment, field="recorded_at") if moment else None,
            metadata=field_mapping(payload, "metadata"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return (
            f"{self.spec_label or self.spec_id} @ {self.revision or 'no revision'} "
            f"[{self.environment or 'no environment'}]"
        )


@runtime_checkable
class BaselineStore(Protocol):
    """What every baseline store provides.

    A Protocol so a deployment can hold baselines wherever it likes - a file, a
    table, an artefact registry - without inheriting from anything here.

    Two rules bind any implementation and neither can be checked mechanically:

    1. **A store never invents a baseline.** A lookup that finds nothing returns
       ``None``. There is no path by which the run being checked becomes the
       thing it is checked against.
    2. **A store never chooses between baselines.** Given a key it returns what
       is filed under it. It does not fall back to a different environment, a
       different revision, or the nearest match - each of those would silently
       compare two things a caller did not ask to have compared.
    """

    def record(self, baseline: BenchmarkBaseline) -> BenchmarkBaseline:
        """File a baseline under its key.

        Args:
            baseline: The baseline.

        Returns:
            The baseline as stored.
        """
        ...

    def get(
        self, *, spec_id: str, environment: str = "", revision: str = ""
    ) -> BenchmarkBaseline | None:
        """Return the baseline filed under a key, or ``None``.

        Args:
            spec_id: The ``bs-`` specification.
            environment: The declared environment.
            revision: The declared revision.

        Returns:
            The baseline, or ``None``. **Never a substitute.**
        """
        ...

    def list_for(self, spec_id: str) -> tuple[BenchmarkBaseline, ...]:
        """Return every baseline held for one specification.

        Args:
            spec_id: The ``bs-`` specification.

        Returns:
            The baselines, in a deterministic order.
        """
        ...


class InMemoryBaselineStore:
    """A baseline store backed by a dictionary.

    The reference implementation. Keyed on the full three-part key, so recording
    a baseline for one environment never displaces another's.

    Example:
        >>> store = InMemoryBaselineStore()
        >>> store.get(spec_id="bs-1") is None
        True
        >>> _ = store.record(
        ...     BenchmarkBaseline(spec_id="bs-1", environment="ci", revision="r1", reason="first")
        ... )
        >>> store.get(spec_id="bs-1", environment="ci", revision="r1").revision
        'r1'
        >>> store.get(spec_id="bs-1", environment="laptop", revision="r1") is None
        True
    """

    __slots__ = ("_held",)

    def __init__(self) -> None:
        """Create an empty store."""
        self._held: dict[tuple[str, str, str], BenchmarkBaseline] = {}

    def record(self, baseline: BenchmarkBaseline) -> BenchmarkBaseline:
        """File a baseline under its key, replacing any baseline already there.

        Args:
            baseline: The baseline.

        Returns:
            The baseline as stored.

            Replacement is deliberate and is the caller's act: re-recording under
            an identical key means somebody decided the reference had moved. What
            the store will not do is decide that for them.
        """
        self._held[baseline.key] = baseline
        return baseline

    def get(
        self, *, spec_id: str, environment: str = "", revision: str = ""
    ) -> BenchmarkBaseline | None:
        """Return the baseline filed under a key, or ``None``.

        Args:
            spec_id: The ``bs-`` specification.
            environment: The declared environment.
            revision: The declared revision.

        Returns:
            The baseline filed under exactly that key, or ``None``. **No
            fallback**: not to a different revision, not to an unlabelled
            environment, not to the most recent. Each would compare two things
            the caller did not ask to have compared, and would do it invisibly.
        """
        return self._held.get((spec_id, environment, revision))

    def require(
        self, *, spec_id: str, environment: str = "", revision: str = ""
    ) -> BenchmarkBaseline:
        """Return the baseline filed under a key, refusing when there is none.

        Args:
            spec_id: The ``bs-`` specification.
            environment: The declared environment.
            revision: The declared revision.

        Returns:
            The baseline.

        Raises:
            BaselineError: If nothing is filed under that key. The error lists
                what *is* held for the specification, so a caller who mistyped an
                environment sees it immediately - and a caller who genuinely has
                no baseline is told to record one rather than being handed the
                run they were about to check.

        Example:
            >>> InMemoryBaselineStore().require(spec_id="bs-1")
            Traceback (most recent call last):
            ...
            aqrp.benchmarking.errors.BaselineError: no baseline is recorded for...
        """
        found = self.get(spec_id=spec_id, environment=environment, revision=revision)
        if found is None:
            message = "no baseline is recorded for this specification, environment and revision"
            raise BaselineError(
                message,
                context={
                    "spec_id": spec_id,
                    "environment": environment,
                    "revision": revision,
                    "available": [list(entry.key) for entry in self.list_for(spec_id)],
                    "remedy": "record one deliberately with a stated reason",
                },
            )
        return found

    def list_for(self, spec_id: str) -> tuple[BenchmarkBaseline, ...]:
        """Return every baseline held for one specification.

        Args:
            spec_id: The ``bs-`` specification.

        Returns:
            The baselines, sorted on their key so the answer is deterministic.
            Sorted by key rather than by measurement, because ordering baselines
            by how fast they were would be ranking them.
        """
        return tuple(self._held[key] for key in sorted(self._held) if key[0] == spec_id)

    def list_all(self) -> tuple[BenchmarkBaseline, ...]:
        """Return every baseline held, in key order."""
        return tuple(self._held[key] for key in sorted(self._held))

    def __len__(self) -> int:
        """Return how many baselines are held."""
        return len(self._held)

    def __repr__(self) -> str:
        """Return a compact rendering."""
        return f"InMemoryBaselineStore(held={len(self._held)})"
