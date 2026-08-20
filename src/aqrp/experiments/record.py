"""The ledger entry: one study, one run, and everything either produced.

A :class:`ResearchRecord` is the self-contained document an archive holds. It
carries the specification, the run, the reproducibility envelope, every artefact,
every note and the lineage between them - enough that a reader who has the record
and nothing else can see what was done, what came out, what was written about it
and what it descended from.

**Append-only, then frozen.** Artefacts, notes and lineage edges accumulate while
the record is open. :meth:`ResearchRecord.finalize` closes it, and every mutating
method on a finalised record raises
:class:`~aqrp.experiments.errors.ImmutableRecordError`. There is no ``force``, no
``unfreeze`` and no private setter, because the value is a frozen dataclass - the
immutability is the type's, not a policy the code politely observes.

**A change is a new version.** :meth:`ResearchRecord.revise` returns version *n+1*
naming the record it supersedes. The original stays in the archive exactly as it
was, so a reader can see both what was recorded and what it was corrected to.
Overwriting would leave the two indistinguishable, which is the failure mode that
makes a research archive worthless: not that it is wrong, but that nobody can tell
whether it is.

**Named result slots point at artefacts; they do not contain them.** The
validation, backtest, performance, robustness and optimisation results are all
artefacts in the same register, and the record names which artefact is playing
which role. One artefact can be in several records, and a role that was never
filled is simply absent - never a placeholder, never an empty dictionary standing
in for a measurement nobody took.

**Nothing in here forms a judgement.** There is no verdict field, no score field
and no conclusion field. Metrics live on the run, exactly as measured. What they
mean is written by a person, as a :class:`~aqrp.experiments.notes.ResearchNote`.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from aqrp.experiments.artifacts import ArtifactRecord
from aqrp.experiments.enums import DerivationReason
from aqrp.experiments.errors import ExperimentSpecError, ImmutableRecordError
from aqrp.experiments.identity import content_digest, record_identity
from aqrp.experiments.lineage import LineageEdge, LineageGraph
from aqrp.experiments.notes import ResearchNote
from aqrp.experiments.reproducibility import RunManifest
from aqrp.experiments.run import RunRecord
from aqrp.experiments.serialization import (
    field_mapping,
    field_str,
    read_schema_version,
    sorted_mapping,
    stamp,
)
from aqrp.experiments.spec import ExperimentSpec
from aqrp.utils.hashing import hash_value
from aqrp.utils.serialization import dump_json

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

__all__ = ["RESULT_ROLES", "ResearchRecord"]

#: The named roles an artefact can play in a record. A closed list, because a role
#: is how a reader finds the performance table without knowing its identifier, and
#: a free-form role would make that a guess.
RESULT_ROLES: tuple[str, ...] = (
    "dataset",
    "validation",
    "backtest",
    "performance",
    "robustness",
    "optimization",
    "configuration",
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ResearchRecord:
    """One immutable entry in the research ledger.

    Attributes:
        record_id: The derived ``rc-`` identifier. Recomputed on every append, so
            two records holding the same content have the same identifier whatever
            order they were assembled in.
        version: The version ordinal. 1 for a first record; incremented by
            :meth:`revise`.
        experiment: The specification.
        run: The run, with its inputs, outputs, metrics, warnings and errors.
        manifest: The reproducibility envelope.
        artifacts: Every artefact, in identifier order.
        notes: Every note, in identifier order.
        lineage: The derivation graph relating them.
        roles: Role name to artefact identifier, from :data:`RESULT_ROLES`.
        finalized: Whether the record is closed to further appends.
        supersedes: The record this version replaces, if any.
        metadata: Structured metadata. Outside the digest.

    Example:
        >>> from aqrp.experiments.spec import ExperimentSpec
        >>> from aqrp.experiments.run import RunRecord
        >>> spec = ExperimentSpec(objective="q")
        >>> record = ResearchRecord.create(spec, RunRecord.create(spec)).finalize()
        >>> record.finalized
        True
        >>> from aqrp.experiments.enums import NoteType
        >>> note = ResearchNote.create(
        ...     note_type=NoteType.OBSERVATION, subject_id=spec.experiment_id, body="y"
        ... )
        >>> try:
        ...     record.with_note(note)
        ... except ImmutableRecordError as error:
        ...     print(error.message)
        a finalised record cannot be changed
    """

    record_id: str
    version: int = 1
    experiment: ExperimentSpec
    run: RunRecord
    manifest: RunManifest = field(default_factory=RunManifest)
    artifacts: tuple[ArtifactRecord, ...] = ()
    notes: tuple[ResearchNote, ...] = ()
    lineage: LineageGraph = field(default_factory=LineageGraph)
    roles: Mapping[str, str] = field(default_factory=dict)
    finalized: bool = False
    supersedes: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def create(
        cls,
        experiment: ExperimentSpec,
        run: RunRecord,
        *,
        manifest: RunManifest | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> ResearchRecord:
        """Open a record for one run of one specification.

        Args:
            experiment: The specification.
            run: The run. Must belong to the specification.
            manifest: The reproducibility envelope; assembled from the two
                arguments when omitted.
            metadata: Structured metadata.

        Returns:
            An open record at version 1, with the experiment-to-run lineage edge
            already present - that one edge is not a guess, it is what ``create``
            means.

        Raises:
            ExperimentSpecError: If the run does not belong to the specification.
        """
        if run.experiment_version != experiment.experiment_version:
            message = "that run does not belong to that experiment specification"
            raise ExperimentSpecError(
                message,
                context={
                    "run_id": run.run_id,
                    "run_version": run.experiment_version,
                    "spec_version": experiment.experiment_version,
                },
            )
        lineage = LineageGraph(
            (
                LineageEdge(
                    parent_id=experiment.experiment_version,
                    child_id=run.run_id,
                    reason=DerivationReason.PRODUCED,
                    detail=f"attempt {run.attempt}",
                ),
            )
        )
        record = cls(
            record_id="",
            experiment=experiment,
            run=run,
            manifest=manifest or RunManifest.from_run(experiment, run),
            lineage=lineage,
            metadata=sorted_mapping(dict(metadata or {})),
        )
        return _identified(record)

    # -- identity ---------------------------------------------------------

    def content(self) -> dict[str, Any]:
        """Return the digest-bearing content of this record.

        Returns:
            The experiment's fingerprint, the run's fingerprint, the manifest's,
            every artefact's and note's, the lineage graph's, the roles and the
            version. Deliberately fingerprints rather than full payloads: each
            component already has a stable digest over exactly the parts of itself
            that are substance rather than occasion, so the record inherits that
            discipline instead of restating it.
        """
        return {
            "experiment": self.experiment.fingerprint(),
            "run": self.run.fingerprint(),
            "manifest": self.manifest.fingerprint(),
            "artifacts": [item.fingerprint() for item in self.artifacts],
            "notes": [item.fingerprint() for item in self.notes],
            "lineage": self.lineage.fingerprint(),
            "roles": sorted_mapping(self.roles),
            "version": self.version,
            "supersedes": self.supersedes,
        }

    def content_digest(self) -> str:
        """Return the digest of this record's content."""
        return content_digest(self.content(), field="record")

    def fingerprint(self) -> str:
        """Return the digest of this record.

        Returns:
            A digest over the content and the finalisation flag, so an open record
            and the finalised record with the same content are distinguishable -
            which they must be, because only one of them is quotable.
        """
        return hash_value({"content": self.content_digest(), "finalized": self.finalized})

    def verify_identity(self) -> bool:
        """Return whether the stored identifier is the one this content derives."""
        return self.record_id == record_identity(
            experiment_id=self.experiment.experiment_id,
            experiment_version=self.experiment.experiment_version,
            run_id=self.run.run_id,
            digest=self.content_digest(),
            version=self.version,
        )

    # -- accumulation -----------------------------------------------------

    def _require_open(self, action: str) -> None:
        """Refuse to change a finalised record.

        Args:
            action: What was attempted, for the message.

        Raises:
            ImmutableRecordError: If the record has been finalised.
        """
        if self.finalized:
            message = "a finalised record cannot be changed"
            raise ImmutableRecordError(
                message,
                context={
                    "record_id": self.record_id,
                    "version": self.version,
                    "action": action,
                    "remedy": "call revise() to create the next version",
                },
            )

    def with_artifact(
        self,
        artifact: ArtifactRecord,
        *,
        role: str = "",
        parent_id: str = "",
        reason: str = "",
    ) -> ResearchRecord:
        """Attach an artefact, optionally in a named role and with a lineage edge.

        Args:
            artifact: The artefact to attach.
            role: One of :data:`RESULT_ROLES`, when this artefact fills one.
            parent_id: The record this artefact was derived from - the run, or an
                earlier artefact. Defaults to the run.
            reason: The derivation reason's value; defaults to ``produced``.

        Returns:
            A new record carrying the artefact, the role and the edge.

        Raises:
            ImmutableRecordError: If the record has been finalised.
            ExperimentSpecError: If the role is not a member of
                :data:`RESULT_ROLES`.
            LineageError: If the edge would create a cycle.
        """
        self._require_open("attach an artefact")
        if role and role not in RESULT_ROLES:
            message = "that artefact role is not a member of the vocabulary"
            raise ExperimentSpecError(message, context={"role": role, "known": list(RESULT_ROLES)})
        edge = LineageEdge(
            parent_id=parent_id or self.run.run_id,
            child_id=artifact.artifact_id,
            reason=DerivationReason(reason) if reason else DerivationReason.PRODUCED,
        )
        artifacts = _merged(self.artifacts, artifact, key=lambda item: item.artifact_id)
        roles = {**dict(self.roles), role: artifact.artifact_id} if role else dict(self.roles)
        updated = replace(
            self,
            artifacts=artifacts,
            roles=sorted_mapping(roles),
            lineage=LineageGraph((*self.lineage.edges(), edge)),
        )
        return _identified(updated)

    def with_note(self, note: ResearchNote) -> ResearchRecord:
        """Attach a written note, with the edge that says what it annotates.

        Args:
            note: The note.

        Returns:
            A new record carrying it.

        Raises:
            ImmutableRecordError: If the record has been finalised.
        """
        self._require_open("attach a note")
        edge = LineageEdge(
            parent_id=note.subject_id,
            child_id=note.note_id,
            reason=DerivationReason.ANNOTATED,
        )
        updated = replace(
            self,
            notes=_merged(self.notes, note, key=lambda item: item.note_id),
            lineage=LineageGraph((*self.lineage.edges(), edge)),
        )
        return _identified(updated)

    def with_lineage(self, edge: LineageEdge) -> ResearchRecord:
        """Record an explicit derivation between two of this record's members.

        Args:
            edge: The edge.

        Returns:
            A new record carrying it.

        Raises:
            ImmutableRecordError: If the record has been finalised.
            LineageError: If the edge would create a cycle.
        """
        self._require_open("record a lineage edge")
        updated = replace(self, lineage=LineageGraph((*self.lineage.edges(), edge)))
        return _identified(updated)

    def with_run(self, run: RunRecord) -> ResearchRecord:
        """Replace the run snapshot with a later one.

        Args:
            run: The advanced run. Must be the same run - the identifier is
                checked - so this can carry a state change, an attached output or a
                new metric, and can never quietly substitute a different execution.

        Returns:
            A new record carrying it, with the manifest left alone: the envelope
            describes the setup, and the setup does not change while a run
            executes.

        Raises:
            ImmutableRecordError: If the record has been finalised.
            ExperimentSpecError: If the run identifier does not match.
        """
        self._require_open("update the run")
        if run.run_id != self.run.run_id:
            message = "that is a different run"
            raise ExperimentSpecError(
                message, context={"expected": self.run.run_id, "received": run.run_id}
            )
        return _identified(replace(self, run=run))

    # -- closing and versioning -------------------------------------------

    def finalize(self) -> ResearchRecord:
        """Close the record to further change.

        Returns:
            The finalised record, with its identifier recomputed - a finalised
            record and an open one with the same content are different documents
            and get different identifiers, because only the first is quotable.
            Finalising an already-finalised record returns it unchanged rather
            than raising: the operation is idempotent, and a caller closing a
            closed record has not done anything wrong.
        """
        if self.finalized:
            return self
        return _identified(replace(self, finalized=True))

    def revise(self, **changes: Any) -> ResearchRecord:
        """Return the next version of this record, superseding it.

        The only way to change a finalised record. The original stays exactly as it
        was; the new version names it in ``supersedes`` and carries the next
        version ordinal, and both are in the archive.

        Args:
            **changes: Fields to replace - typically ``run``, ``artifacts`` or
                ``notes``. ``version``, ``supersedes``, ``finalized`` and
                ``record_id`` are set by this method and refused as arguments.

        Returns:
            The open successor record.

        Raises:
            ExperimentSpecError: If a managed field was supplied.
        """
        managed = {"version", "supersedes", "finalized", "record_id"} & set(changes)
        if managed:
            message = "those fields are managed by revise() and cannot be supplied"
            raise ExperimentSpecError(message, context={"fields": sorted(managed)})
        successor = replace(
            self,
            version=self.version + 1,
            supersedes=self.record_id,
            finalized=False,
            **changes,
        )
        return _identified(successor)

    # -- retrieval --------------------------------------------------------

    def artifact(self, artifact_id: str) -> ArtifactRecord | None:
        """Return one attached artefact, or ``None``.

        Args:
            artifact_id: The identifier.

        Returns:
            The artefact if this record holds it.
        """
        return next(
            (item for item in self.artifacts if item.artifact_id == artifact_id),
            None,
        )

    def role(self, role: str) -> ArtifactRecord | None:
        """Return the artefact filling a named role, or ``None``.

        Args:
            role: One of :data:`RESULT_ROLES`.

        Returns:
            The artefact, or ``None`` when the role was never filled. ``None``
            means nobody recorded one - it is not an empty result.
        """
        artifact_id = self.roles.get(role)
        return self.artifact(artifact_id) if artifact_id else None

    def notes_of(self, subject_id: str) -> tuple[ResearchNote, ...]:
        """Return the notes attached to one subject, in identifier order.

        Args:
            subject_id: The experiment, run or artefact.

        Returns:
            The notes about it.
        """
        return tuple(item for item in self.notes if item.subject_id == subject_id)

    # -- serialisation ----------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
        return stamp(
            {
                "record_id": self.record_id,
                "version": self.version,
                "experiment": self.experiment.to_dict(),
                "run": self.run.to_dict(),
                "manifest": self.manifest.to_dict(),
                "artifacts": [item.to_dict() for item in self.artifacts],
                "notes": [item.to_dict() for item in self.notes],
                "lineage": self.lineage.to_dict(),
                "roles": sorted_mapping(self.roles),
                "finalized": self.finalized,
                "supersedes": self.supersedes,
                "metadata": sorted_mapping(self.metadata),
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ResearchRecord:
        """Rebuild a record from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed record, carrying exactly the identifier that was
            stored rather than a recomputed one. A stored record whose identifier
            does not match its content is what
            :func:`~aqrp.experiments.integrity.verify_record` exists to find, and
            recomputing on read would make that check unable to fail.

        Raises:
            ExperimentSpecError: If the schema version is unknown.
        """
        read_schema_version(payload, record="research_record")
        artifacts: Iterable[Any] = payload.get("artifacts") or ()
        notes: Iterable[Any] = payload.get("notes") or ()
        return cls(
            record_id=field_str(payload, "record_id"),
            version=int(payload.get("version", 1)),
            experiment=ExperimentSpec.from_dict(field_mapping(payload, "experiment")),
            run=RunRecord.from_dict(field_mapping(payload, "run")),
            manifest=RunManifest.from_dict(field_mapping(payload, "manifest")),
            artifacts=tuple(ArtifactRecord.from_dict(item) for item in artifacts),
            notes=tuple(ResearchNote.from_dict(item) for item in notes),
            lineage=LineageGraph.from_dict(field_mapping(payload, "lineage")),
            roles={key: str(value) for key, value in field_mapping(payload, "roles").items()},
            finalized=bool(payload.get("finalized", False)),
            supersedes=field_str(payload, "supersedes"),
            metadata=field_mapping(payload, "metadata"),
        )

    def describe(self, *, content: bool = False) -> dict[str, Any]:
        """Return the record as a JSON-ready mapping.

        Args:
            content: Whether to include each artefact's payload. Off by default:
                a record's artefacts are frequently large, and the digests
                identify them exactly without them.

        Returns:
            The rendered record.
        """
        return {
            **self.to_dict(),
            "experiment": self.experiment.describe(),
            "run": self.run.describe(),
            "manifest": self.manifest.describe(),
            "artifacts": [item.describe(content=content) for item in self.artifacts],
            "notes": [item.describe() for item in self.notes],
            "lineage": self.lineage.describe(),
            "artifact_count": len(self.artifacts),
            "note_count": len(self.notes),
            "identity_verified": self.verify_identity(),
            "content_digest": self.content_digest(),
            "fingerprint": self.fingerprint(),
        }

    def to_json(self, *, indent: int | None = 2) -> str:
        """Return the record as a canonical JSON document."""
        return dump_json(self.to_dict(), indent=indent)

    @classmethod
    def from_json(cls, text: str) -> ResearchRecord:
        """Rebuild a record from a JSON document.

        Args:
            text: The document produced by :meth:`to_json`.

        Returns:
            The reconstructed record.

        Raises:
            ExperimentSpecError: If the document is not a mapping or its schema
                version is unknown.
        """
        from aqrp.utils.serialization import load_json  # noqa: PLC0415 - keeps imports flat

        parsed = load_json(text)
        if not isinstance(parsed, dict):
            message = "a research record document must be a JSON object"
            raise ExperimentSpecError(message, context={"type": type(parsed).__name__})
        return cls.from_dict(parsed)

    def lines(self) -> tuple[str, ...]:
        """Return the record as lines, for a terminal."""
        return (
            f"record      {self.record_id} (version {self.version})"
            + (" [final]" if self.finalized else " [open]"),
            *self.experiment.lines(),
            *self.run.lines(),
            f"artifacts   {len(self.artifacts)}",
            *(f"  {item}" for item in self.artifacts),
            f"notes       {len(self.notes)}",
            *(f"  {item}" for item in self.notes),
            f"lineage     {len(self.lineage)} edge(s)",
            *(f"  {item}" for item in self.lineage.lines()),
            *self.manifest.assess().lines(),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        status = "final" if self.finalized else "open"
        return (
            f"{self.record_id} v{self.version} [{status}] {self.run.state.value}: "
            f"{len(self.artifacts)} artefact(s), {len(self.notes)} note(s)"
        )

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return (
            f"ResearchRecord(record_id={self.record_id!r}, version={self.version}, "
            f"finalized={self.finalized})"
        )


def _identified(record: ResearchRecord) -> ResearchRecord:
    """Return a record with its identifier derived from its content.

    A module-level function rather than a method because it is called on records
    other than ``self`` - the freshly replaced copy - and reaching into another
    instance's private method is exactly the pattern that hides a mutation.

    Args:
        record: The record whose content has changed.

    Returns:
        The record, with ``record_id`` recomputed from its content.
    """
    return replace(
        record,
        record_id=record_identity(
            experiment_id=record.experiment.experiment_id,
            experiment_version=record.experiment.experiment_version,
            run_id=record.run.run_id,
            digest=record.content_digest(),
            version=record.version,
        ),
    )


def _merged[T](existing: tuple[T, ...], item: T, *, key: Any) -> tuple[T, ...]:
    """Return a tuple with an item added, in key order, without duplicates.

    Args:
        existing: What is already there.
        item: What to add.
        key: Callable returning the identifier to sort and de-duplicate on.

    Returns:
        The merged tuple, sorted by key. Sorted rather than appended so that two
        records assembled in different orders hold their members in the same order
        and therefore fingerprint alike - which is the property that makes "have we
        recorded this already?" answerable.
    """
    if any(key(candidate) == key(item) for candidate in existing):
        return existing
    return tuple(sorted((*existing, item), key=key))
