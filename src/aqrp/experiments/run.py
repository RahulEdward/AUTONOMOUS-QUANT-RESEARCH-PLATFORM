"""One execution of one specification, from creation to its ending.

A :class:`RunRecord` is what the archive holds about an attempt: which
specification it executed, which attempt it was, what it was given, what it
produced, how it moved through the lifecycle, what it measured, and what went
wrong on the way.

**A run is created before it starts.** The record exists in ``CREATED`` before any
work happens, so a run that crashes without completing still leaves evidence that
it was attempted. The absence of that evidence is how silent survivorship bias
enters a research archive: the studies that broke leave no trace, the studies that
worked leave records, and the archive reads as though everything worked.

**The attempt ordinal is declared, not counted.** Two executions of an identical
specification are distinguished by it and by nothing else. A caller who wants a
second run says ``attempt=2``; a caller who re-runs the same script gets the same
run identifier back and can see that the work is already recorded. A clock in the
identity would have made every re-run a new trial, and the trial count is what
every correction above this layer consumes.

**Outputs are attached while the run is live, never afterwards.** A terminal run
refuses a new output, a new metric and a new warning, with
:class:`~aqrp.experiments.errors.ImmutableRecordError`. A result that arrived after
a run was declared finished belongs to a different run.

**Metrics are recorded verbatim and never interpreted.** They are numbers the
caller measured with Module 019 and handed over. Nothing here ranks them, compares
them, thresholds them, or derives a tag from them.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from aqrp.experiments.enums import RunState
from aqrp.experiments.errors import ExperimentSpecError, ImmutableRecordError
from aqrp.experiments.identity import canonical_payload, run_identity
from aqrp.experiments.lifecycle import RunLifecycle
from aqrp.experiments.provenance import Actor, Provenance
from aqrp.experiments.serialization import (
    field_mapping,
    field_str,
    field_tuple,
    read_schema_version,
    sorted_mapping,
    sorted_tuple,
    stamp,
)
from aqrp.utils.hashing import hash_value
from aqrp.utils.serialization import dump_json

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from aqrp.experiments.spec import ExperimentSpec

__all__ = ["RunRecord"]


@dataclass(frozen=True, slots=True, kw_only=True)
class RunRecord:
    """One immutable snapshot of an execution.

    Immutable in the same sense as :class:`~aqrp.experiments.lifecycle.RunLifecycle`:
    every method that advances the run returns a new record, and the previous one
    stays exactly as it was. A caller keeping both has the run's whole history in
    two variables.

    Attributes:
        run_id: The derived ``rn-`` identifier.
        experiment_id: The question this answers.
        experiment_version: The specification this executes.
        attempt: Which attempt this is, declared by the caller.
        lifecycle: The state and the history of how it got there.
        input_artifact_ids: What the run was given.
        output_artifact_ids: What it produced, in the order attached.
        metrics: Headline numbers, kept flat so they tabulate across runs.
        warnings: Non-fatal problems, in the order recorded.
        errors: Fatal problems, in the order recorded. A run with errors and a
            ``COMPLETED`` state is reported by verification, not silently accepted.
        provenance: Where the record came from.
        tags: Labels. Outside every identity.
        metadata: Structured metadata. Outside every identity.

    Example:
        >>> from aqrp.experiments.spec import ExperimentSpec
        >>> run = RunRecord.create(ExperimentSpec(objective="q"))
        >>> run.state
        <RunState.CREATED: 'created'>
        >>> run.run_id == RunRecord.create(ExperimentSpec(objective="q")).run_id
        True
    """

    run_id: str
    experiment_id: str
    experiment_version: str
    attempt: int = 1
    lifecycle: RunLifecycle = field(default_factory=RunLifecycle)
    input_artifact_ids: tuple[str, ...] = ()
    output_artifact_ids: tuple[str, ...] = ()
    metrics: Mapping[str, float] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    provenance: Provenance = field(default_factory=Provenance)
    tags: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Validate the record where it is built.

        Raises:
            ExperimentSpecError: If the attempt is not positive, or the metadata is
                not canonically serialisable.
        """
        if self.attempt < 1:
            message = "a run attempt ordinal starts at 1"
            raise ExperimentSpecError(message, context={"field": "attempt", "value": self.attempt})
        canonical_payload(dict(self.metadata), field="run.metadata")

    @classmethod
    def create(
        cls,
        spec: ExperimentSpec,
        *,
        attempt: int = 1,
        input_artifact_ids: Sequence[str] = (),
        provenance: Provenance | None = None,
        tags: Sequence[str] = (),
        metadata: Mapping[str, Any] | None = None,
    ) -> RunRecord:
        """Create a run in ``CREATED``, before any work happens.

        Args:
            spec: The specification to execute.
            attempt: Which attempt this is.
            input_artifact_ids: Artefacts supplied to the run.
            provenance: Where the record came from.
            tags: Labels.
            metadata: Structured metadata.

        Returns:
            The run, with its identifier derived from the specification version,
            the attempt and the inputs.

        Raises:
            ExperimentSpecError: If the attempt is not positive or the metadata is
                not canonically serialisable.
        """
        inputs = sorted_tuple(input_artifact_ids)
        version = spec.experiment_version
        return cls(
            run_id=run_identity(version, attempt=attempt, input_artifact_ids=inputs),
            experiment_id=spec.experiment_id,
            experiment_version=version,
            attempt=attempt,
            input_artifact_ids=inputs,
            provenance=provenance or spec.provenance,
            tags=sorted_tuple(tags),
            metadata=sorted_mapping(dict(metadata or {})),
        )

    # -- state ------------------------------------------------------------

    @property
    def state(self) -> RunState:
        """Return where the run is now."""
        return self.lifecycle.state

    @property
    def is_terminal(self) -> bool:
        """Return whether the run will not move again."""
        return self.lifecycle.is_terminal

    def _require_live(self, action: str) -> None:
        """Refuse to change a terminal run.

        Args:
            action: What was attempted, for the message.

        Raises:
            ImmutableRecordError: If the run has already ended.
        """
        if self.is_terminal:
            message = "a run that has ended cannot be changed"
            raise ImmutableRecordError(
                message,
                context={
                    "run_id": self.run_id,
                    "state": self.state.value,
                    "action": action,
                    "remedy": "record a new run with the next attempt ordinal",
                },
            )

    def transition_to(self, state: RunState, **kwargs: Any) -> RunRecord:
        """Move the run to a new state.

        Args:
            state: The destination.
            **kwargs: Passed to
                :meth:`~aqrp.experiments.lifecycle.RunLifecycle.transition_to` -
                ``reason``, ``actor``, ``metadata``, ``moment``.

        Returns:
            A new record in the destination state.

        Raises:
            LifecycleTransitionError: If the table does not permit the move.
        """
        return replace(self, lifecycle=self.lifecycle.transition_to(state, **kwargs))

    def start(self, *, actor: Actor | None = None, **kwargs: Any) -> RunRecord:
        """Move the run to ``RUNNING``.

        Args:
            actor: Who or what started it.
            **kwargs: Passed to :meth:`transition_to`.

        Returns:
            The running record.
        """
        return self.transition_to(RunState.RUNNING, actor=actor, **kwargs)

    def complete(self, **kwargs: Any) -> RunRecord:
        """Move the run to ``COMPLETED``.

        Args:
            **kwargs: Passed to :meth:`transition_to`.

        Returns:
            The completed record. Reachable only from ``RUNNING``.
        """
        return self.transition_to(RunState.COMPLETED, **kwargs)

    def fail(self, reason: str, **kwargs: Any) -> RunRecord:
        """Move the run to ``FAILED``, recording the error as well.

        Args:
            reason: What went wrong.
            **kwargs: Passed to :meth:`transition_to`.

        Returns:
            The failed record, with ``reason`` appended to ``errors`` so that the
            failure is visible both in the history and in the error list - a reader
            scanning either one sees it.
        """
        failed = self.transition_to(RunState.FAILED, reason=reason, **kwargs)
        return replace(failed, errors=(*failed.errors, reason))

    def invalidate(self, reason: str, **kwargs: Any) -> RunRecord:
        """Move the run to ``INVALID``.

        Args:
            reason: Why the run could not be accepted.
            **kwargs: Passed to :meth:`transition_to`.

        Returns:
            The invalidated record, with the reason appended to ``errors``.
        """
        invalid = self.transition_to(RunState.INVALID, reason=reason, **kwargs)
        return replace(invalid, errors=(*invalid.errors, reason))

    def cancel(self, reason: str, **kwargs: Any) -> RunRecord:
        """Move the run to ``CANCELLED``.

        Args:
            reason: Why it was stopped.
            **kwargs: Passed to :meth:`transition_to`.

        Returns:
            The cancelled record.
        """
        return self.transition_to(RunState.CANCELLED, reason=reason, **kwargs)

    def partial(self, reason: str, **kwargs: Any) -> RunRecord:
        """Move the run to ``PARTIAL``.

        Args:
            reason: What is missing, and why.
            **kwargs: Passed to :meth:`transition_to`.

        Returns:
            The partial record. Whatever it produced stays attached and is not
            relabelled as complete.
        """
        return self.transition_to(RunState.PARTIAL, reason=reason, **kwargs)

    # -- accumulation -----------------------------------------------------

    def with_output(self, *artifact_ids: str) -> RunRecord:
        """Attach produced artefacts.

        Args:
            *artifact_ids: Identifiers of artefacts the run produced.

        Returns:
            A new record naming them, in the order attached, with duplicates
            dropped. Order is preserved here rather than sorted because the
            sequence in which a run emitted its outputs is itself information.

        Raises:
            ImmutableRecordError: If the run has already ended.
        """
        self._require_live("attach an output artefact")
        known = set(self.output_artifact_ids)
        added = tuple(item for item in artifact_ids if item not in known)
        return replace(self, output_artifact_ids=(*self.output_artifact_ids, *added))

    def with_metrics(self, metrics: Mapping[str, float]) -> RunRecord:
        """Record measured numbers.

        Args:
            metrics: Metric identifier to value, exactly as measured. Merged over
                anything already recorded.

        Returns:
            A new record carrying them. Nothing is interpreted: no threshold, no
            comparison, no derived label.

        Raises:
            ImmutableRecordError: If the run has already ended.
        """
        self._require_live("record metrics")
        merged = {**dict(self.metrics), **{key: float(value) for key, value in metrics.items()}}
        return replace(self, metrics=sorted_mapping(merged))

    def with_warning(self, *warnings: str) -> RunRecord:
        """Record non-fatal problems.

        Args:
            *warnings: The messages, in the order they occurred.

        Returns:
            A new record carrying them.

        Raises:
            ImmutableRecordError: If the run has already ended.
        """
        self._require_live("record a warning")
        return replace(self, warnings=(*self.warnings, *warnings))

    def with_error(self, *errors: str) -> RunRecord:
        """Record fatal problems without changing the state.

        Args:
            *errors: The messages.

        Returns:
            A new record carrying them. The state is untouched: moving to
            ``FAILED`` is a separate, explicit act, because an error that was
            caught and handled is not the same as a run that stopped.

        Raises:
            ImmutableRecordError: If the run has already ended.
        """
        self._require_live("record an error")
        return replace(self, errors=(*self.errors, *errors))

    def tagged(self, *tags: str) -> RunRecord:
        """Return a copy carrying additional labels.

        Args:
            *tags: Labels to add.

        Returns:
            The tagged record. Permitted on a terminal run: a label is not part of
            what happened, and organising the archive is not editing it.
        """
        return replace(self, tags=sorted_tuple((*self.tags, *tags)))

    # -- identity and serialisation ---------------------------------------

    def fingerprint(self) -> str:
        """Return the digest of this record.

        Returns:
            A digest over the identity, the attempt, the inputs, the outputs, the
            lifecycle, the metrics and the problem lists. No timestamp reaches it,
            so two identical runs a year apart fingerprint alike.
        """
        return hash_value(
            {
                "run": self.run_id,
                "experiment": self.experiment_id,
                "version": self.experiment_version,
                "attempt": self.attempt,
                "inputs": list(self.input_artifact_ids),
                "outputs": list(self.output_artifact_ids),
                "lifecycle": self.lifecycle.fingerprint(),
                "metrics": sorted_mapping(self.metrics),
                "warnings": list(self.warnings),
                "errors": list(self.errors),
            }
        )

    def verify_identity(self) -> bool:
        """Return whether the stored identifier is the one this content derives."""
        return self.run_id == run_identity(
            self.experiment_version,
            attempt=self.attempt,
            input_artifact_ids=self.input_artifact_ids,
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
        return stamp(
            {
                "run_id": self.run_id,
                "experiment_id": self.experiment_id,
                "experiment_version": self.experiment_version,
                "attempt": self.attempt,
                "lifecycle": self.lifecycle.to_dict(),
                "input_artifact_ids": list(self.input_artifact_ids),
                "output_artifact_ids": list(self.output_artifact_ids),
                "metrics": sorted_mapping(self.metrics),
                "warnings": list(self.warnings),
                "errors": list(self.errors),
                "provenance": self.provenance.to_dict(),
                "tags": list(self.tags),
                "metadata": sorted_mapping(self.metadata),
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> RunRecord:
        """Rebuild a run from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed run, carrying exactly the identifier that was stored.

        Raises:
            ExperimentSpecError: If the schema version is unknown or a stored state
                is not a member of the vocabulary.
        """
        read_schema_version(payload, record="run")
        return cls(
            run_id=field_str(payload, "run_id"),
            experiment_id=field_str(payload, "experiment_id"),
            experiment_version=field_str(payload, "experiment_version"),
            attempt=int(payload.get("attempt", 1)),
            lifecycle=RunLifecycle.from_dict(field_mapping(payload, "lifecycle")),
            input_artifact_ids=field_tuple(payload, "input_artifact_ids"),
            output_artifact_ids=field_tuple(payload, "output_artifact_ids"),
            metrics={key: float(value) for key, value in field_mapping(payload, "metrics").items()},
            warnings=field_tuple(payload, "warnings"),
            errors=field_tuple(payload, "errors"),
            provenance=Provenance.from_dict(field_mapping(payload, "provenance")),
            tags=field_tuple(payload, "tags"),
            metadata=field_mapping(payload, "metadata"),
        )

    def describe(self) -> dict[str, Any]:
        """Return the run as a JSON-ready mapping."""
        return {
            **self.to_dict(),
            "lifecycle": self.lifecycle.describe(),
            "provenance": self.provenance.describe(),
            "state": self.state.value,
            "is_terminal": self.is_terminal,
            "identity_verified": self.verify_identity(),
            "fingerprint": self.fingerprint(),
        }

    def to_json(self, *, indent: int | None = 2) -> str:
        """Return the run as a canonical JSON document."""
        return dump_json(self.to_dict(), indent=indent)

    def lines(self) -> tuple[str, ...]:
        """Return the run as lines, for a terminal."""
        rows = [
            f"run         {self.run_id} (attempt {self.attempt})",
            f"experiment  {self.experiment_id}",
            f"version     {self.experiment_version}",
            *self.lifecycle.lines(),
            f"inputs      {len(self.input_artifact_ids)}",
            f"outputs     {len(self.output_artifact_ids)}",
            f"metrics     {len(self.metrics)}",
        ]
        rows.extend(f"  warning {item}" for item in self.warnings)
        rows.extend(f"  error   {item}" for item in self.errors)
        return tuple(rows)

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return (
            f"{self.run_id} {self.state.value} "
            f"({len(self.output_artifact_ids)} output(s), {len(self.metrics)} metric(s))"
        )

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return (
            f"RunRecord(run_id={self.run_id!r}, state={self.state.value!r}, attempt={self.attempt})"
        )
