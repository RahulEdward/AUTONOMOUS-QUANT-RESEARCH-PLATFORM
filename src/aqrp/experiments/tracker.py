"""The recording facade, and the deterministic way back out.

:class:`ExperimentTracker` is what a caller holds. It records - a specification, a
run, the artefacts the run produced, the notes people wrote, the lineage between
them - and it retrieves, by identifier, by fingerprint, by tag and by lineage.

**It records what it is handed. It never produces any of it.** There is no method
here that runs a backtest, measures a metric, perturbs a result, proposes a
candidate, fits a model or decides anything. A caller runs Module 013 through
Module 021, calls ``describe()`` on what comes out, and hands the payload over. If
a method on this class looks like it could start a piece of research, it is a bug
- see ADR-0031.

**Evidence appears before the work does.** ``create_run`` writes the run to the
store in ``CREATED``, before anything executes, so a run that crashes without
completing still leaves evidence that it was attempted. The ledger entry is
written when the run reaches a terminal state; the run itself is written and
re-written throughout, which is why the lifecycle table rather than the store is
what keeps that honest.

**Retrieval is exact and never ranked.** Lookup by identifier, by fingerprint, by
tag; traversal by lineage. There is no semantic search, no similarity, no
relevance ordering and no recommendation. "Latest" exists and must be asked for by
name: a default that quietly returned the newest version would make every caller's
result depend on when they ran it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from aqrp.experiments.artifacts import ArtifactRecord
from aqrp.experiments.cache import LookupCache
from aqrp.experiments.comparison import (
    ExperimentComparison,
    compare_experiments,
    compare_records,
    compare_runs,
)
from aqrp.experiments.enums import ArtifactType, DerivationReason, NoteType, RecordKind, RunState
from aqrp.experiments.errors import RecordNotFoundError
from aqrp.experiments.identity import RECORD_SCHEMA_VERSION
from aqrp.experiments.integrity import IntegrityReport, verify_archive, verify_record
from aqrp.experiments.lineage import LineageEdge, LineageGraph
from aqrp.experiments.notes import ResearchNote
from aqrp.experiments.record import ResearchRecord
from aqrp.experiments.reproducibility import RunManifest
from aqrp.experiments.run import RunRecord
from aqrp.experiments.storage import InMemoryRecordStore, RecordStore
from aqrp.experiments.tags import check_tags

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from aqrp.experiments.provenance import Actor, Provenance
    from aqrp.experiments.spec import ExperimentSpec

__all__ = ["ExperimentTracker"]


class ExperimentTracker:
    """Records a study, and retrieves it deterministically.

    Example:
        >>> from aqrp.experiments.spec import ExperimentSpec
        >>> tracker = ExperimentTracker()
        >>> spec = tracker.create_experiment(ExperimentSpec(objective="does 20/50 survive costs?"))
        >>> run = tracker.create_run(spec)
        >>> run = tracker.start_run(run.run_id)
        >>> artifact = tracker.record_artifact(
        ...     run.run_id,
        ...     artifact_type=ArtifactType.BACKTEST_RESULT,
        ...     content={"final_equity": 101_250.0},
        ...     producer_module="engine",
        ...     role="backtest",
        ... )
        >>> entry = tracker.complete_run(run.run_id)
        >>> entry.finalized and entry.run.state.is_complete
        True
        >>> tracker.descendants(run.run_id) == (artifact.artifact_id,)
        True
    """

    __slots__ = ("_cache", "_open", "_store")

    def __init__(
        self,
        store: RecordStore | None = None,
        *,
        cache: LookupCache[ResearchRecord] | None = None,
    ) -> None:
        """Build a tracker over a store.

        Args:
            store: Where records live. An
                :class:`~aqrp.experiments.storage.InMemoryRecordStore` when
                omitted, which is right for a script or a session and wrong for
                anything that must survive a restart.
            cache: A bounded lookup cache. Constructed here rather than shared
                globally, so that one tracker's cache is never another's.
        """
        self._store: RecordStore = store or InMemoryRecordStore()
        self._cache: LookupCache[ResearchRecord] = cache or LookupCache()
        self._open: dict[str, ResearchRecord] = {}

    @property
    def store(self) -> RecordStore:
        """Return the store this tracker records into."""
        return self._store

    # -- recording --------------------------------------------------------

    def create_experiment(self, spec: ExperimentSpec) -> ExperimentSpec:
        """Record a specification.

        Args:
            spec: The specification.

        Returns:
            The stored specification. Recording the same specification twice is a
            no-op: the identity is derived from the content, so the second call
            finds the first already there.

        Raises:
            ExperimentSpecError: If a tag states a verdict about a result.
        """
        check_tags(spec.tags)
        return self._store.put_experiment(spec)

    def create_run(
        self,
        spec: ExperimentSpec,
        *,
        attempt: int = 1,
        input_artifact_ids: Sequence[str] = (),
        provenance: Provenance | None = None,
        tags: Sequence[str] = (),
        metadata: Mapping[str, Any] | None = None,
    ) -> RunRecord:
        """Record a run in ``CREATED``, before any work happens.

        Args:
            spec: The specification to execute.
            attempt: Which attempt this is. Two runs of one specification are
                distinguished by this and by nothing else.
            input_artifact_ids: Artefacts supplied to the run.
            provenance: Where the record came from.
            tags: Labels.
            metadata: Structured metadata.

        Returns:
            The created run, already in the store.

        Raises:
            ExperimentSpecError: If a tag states a verdict about a result.
        """
        check_tags(tags)
        self.create_experiment(spec)
        run = RunRecord.create(
            spec,
            attempt=attempt,
            input_artifact_ids=input_artifact_ids,
            provenance=provenance,
            tags=tags,
            metadata=metadata,
        )
        digests = {}
        for artifact_id in run.input_artifact_ids:
            try:
                digests[artifact_id] = self._store.get_artifact(artifact_id).content_digest
            except RecordNotFoundError:
                digests[artifact_id] = ""
        self._store.put_run(run)
        self._store.put_edge(
            LineageEdge(
                parent_id=spec.experiment_version,
                child_id=run.run_id,
                reason=DerivationReason.PRODUCED,
                detail=f"attempt {attempt}",
            )
        )
        for artifact_id in run.input_artifact_ids:
            self._store.put_edge(
                LineageEdge(
                    parent_id=artifact_id,
                    child_id=run.run_id,
                    reason=DerivationReason.CONFIGURED,
                )
            )
        self._open[run.run_id] = ResearchRecord.create(
            spec,
            run,
            manifest=RunManifest.from_run(spec, run, input_artifact_digests=digests),
        )
        return run

    def start_run(self, run_id: str, *, actor: Actor | None = None) -> RunRecord:
        """Move a run to ``RUNNING``.

        Args:
            run_id: The run.
            actor: Who or what started it.

        Returns:
            The running record.

        Raises:
            LifecycleTransitionError: If the run is not in ``CREATED``.
        """
        return self._advance(self._store.get_run(run_id).start(actor=actor))

    def record_artifact(  # noqa: PLR0913 - each argument is one independent field of the record
        self,
        run_id: str,
        *,
        artifact_type: ArtifactType,
        content: Mapping[str, Any],
        producer_module: str = "",
        producer_version: str = "",
        schema_version: str | None = None,
        role: str = "",
        parent_id: str = "",
        reason: DerivationReason = DerivationReason.PRODUCED,
        parent_artifact_ids: Sequence[str] = (),
        provenance: Provenance | None = None,
        tags: Sequence[str] = (),
        metadata: Mapping[str, Any] | None = None,
    ) -> ArtifactRecord:
        """Record an output a run produced, and the edge that says where it came from.

        Args:
            run_id: The run that produced it.
            artifact_type: The kind.
            content: The canonical payload - typically ``describe()`` on whatever
                the producing module returned. Passed as data, because this module
                imports none of those modules.
            producer_module: Which module produced it.
            producer_version: Its version.
            schema_version: The shape ``content`` is in; this module's record
                schema when omitted.
            role: One of :data:`~aqrp.experiments.record.RESULT_ROLES`, when this
                artefact fills one.
            parent_id: What it descends from. The run, when omitted.
            reason: Why it descends from it.
            parent_artifact_ids: Artefacts it was derived from, which also reach
                its identity.
            provenance: Where it came from.
            tags: Labels.
            metadata: Structured metadata.

        Returns:
            The recorded artefact.

        Raises:
            RecordNotFoundError: If the run has no open ledger entry - which is
                what a terminal run has, and attaching an output to a finished run
                is exactly the thing that must not silently work.
            ExperimentSpecError: If a tag states a verdict about a result.
        """
        check_tags(tags)
        artifact = ArtifactRecord.create(
            artifact_type=artifact_type,
            content=content,
            producer_module=producer_module,
            producer_version=producer_version,
            schema_version=schema_version or artifact_schema_version(),
            parent_artifact_ids=parent_artifact_ids,
            provenance=provenance,
            tags=tags,
            metadata=metadata,
        )
        return self.attach_artifact(run_id, artifact, role=role, parent_id=parent_id, reason=reason)

    def attach_artifact(
        self,
        run_id: str,
        artifact: ArtifactRecord,
        *,
        role: str = "",
        parent_id: str = "",
        reason: DerivationReason = DerivationReason.PRODUCED,
    ) -> ArtifactRecord:
        """Attach an already-built artefact to a run.

        Args:
            run_id: The run.
            artifact: The artefact.
            role: The role it fills, if any.
            parent_id: What it descends from; the run when omitted.
            reason: Why.

        Returns:
            The stored artefact.

        Raises:
            RecordNotFoundError: If the run has no open ledger entry.
            DuplicateRecordError: If the identifier is held by different content.
        """
        record = self._require_open(run_id)
        stored = self._store.put_artifact(artifact)
        self._store.put_edge(
            LineageEdge(
                parent_id=parent_id or run_id,
                child_id=stored.artifact_id,
                reason=reason,
            )
        )
        run = self._store.get_run(run_id).with_output(stored.artifact_id)
        self._store.put_run(run)
        self._open[run_id] = record.with_artifact(
            stored, role=role, parent_id=parent_id or run_id, reason=reason.value
        ).with_run(run)
        return stored

    def record_metrics(self, run_id: str, metrics: Mapping[str, float]) -> RunRecord:
        """Record measured numbers against a run.

        Args:
            run_id: The run.
            metrics: Metric identifier to value, exactly as measured.

        Returns:
            The updated run. Nothing is interpreted, thresholded or ranked.

        Raises:
            ImmutableRecordError: If the run has already ended.
        """
        return self._advance(self._store.get_run(run_id).with_metrics(metrics))

    def record_warning(self, run_id: str, *warnings: str) -> RunRecord:
        """Record non-fatal problems against a run.

        Args:
            run_id: The run.
            *warnings: The messages.

        Returns:
            The updated run.
        """
        return self._advance(self._store.get_run(run_id).with_warning(*warnings))

    def record_note(
        self,
        *,
        note_type: NoteType,
        subject_id: str,
        body: str,
        author: str = "",
        sequence: int = 1,
        run_id: str = "",
        tags: Sequence[str] = (),
        metadata: Mapping[str, Any] | None = None,
    ) -> ResearchNote:
        """Record something a person wrote.

        Args:
            note_type: What the note is doing.
            subject_id: The experiment, run or artefact it is about.
            body: The text.
            author: Who wrote it.
            sequence: The ordinal within the subject.
            run_id: Attach the note to this run's open ledger entry as well as to
                the archive. Optional: a note about an experiment outlives any one
                run.
            tags: Labels.
            metadata: Structured metadata.

        Returns:
            The recorded note.

        Raises:
            ExperimentSpecError: If a tag states a verdict about a result.
        """
        check_tags(tags)
        note = ResearchNote.create(
            note_type=note_type,
            subject_id=subject_id,
            body=body,
            author=author,
            sequence=sequence,
            tags=tags,
            metadata=metadata,
        )
        self._store.put_note(note)
        self._store.put_edge(
            LineageEdge(
                parent_id=subject_id,
                child_id=note.note_id,
                reason=DerivationReason.ANNOTATED,
            )
        )
        if run_id:
            self._open[run_id] = self._require_open(run_id).with_note(note)
        return note

    def record_lineage(
        self,
        parent_id: str,
        child_id: str,
        *,
        reason: DerivationReason,
        detail: str = "",
    ) -> LineageEdge:
        """Record an explicit derivation between two records.

        Args:
            parent_id: What it came from.
            child_id: What was derived.
            reason: How.
            detail: Free text.

        Returns:
            The stored edge.

        Raises:
            LineageError: If it would create a cycle.
        """
        return self._store.put_edge(
            LineageEdge(parent_id=parent_id, child_id=child_id, reason=reason, detail=detail)
        )

    # -- endings ----------------------------------------------------------

    def complete_run(self, run_id: str, **kwargs: Any) -> ResearchRecord:
        """End a run in ``COMPLETED`` and write its ledger entry.

        Args:
            run_id: The run.
            **kwargs: Passed to the lifecycle transition.

        Returns:
            The finalised ledger entry.

        Raises:
            LifecycleTransitionError: If the run is not ``RUNNING``.
        """
        return self._finish(self._store.get_run(run_id).complete(**kwargs))

    def fail_run(self, run_id: str, reason: str, **kwargs: Any) -> ResearchRecord:
        """End a run in ``FAILED`` and write its ledger entry.

        Args:
            run_id: The run.
            reason: What went wrong. Required.
            **kwargs: Passed to the lifecycle transition.

        Returns:
            The finalised ledger entry, holding whatever the run had produced
            before it broke - which is recorded rather than discarded, because a
            partial failure is evidence.
        """
        return self._finish(self._store.get_run(run_id).fail(reason, **kwargs))

    def invalidate_run(self, run_id: str, reason: str, **kwargs: Any) -> ResearchRecord:
        """End a run in ``INVALID`` and write its ledger entry.

        Args:
            run_id: The run.
            reason: Why it could not be accepted.
            **kwargs: Passed to the lifecycle transition.

        Returns:
            The finalised ledger entry.
        """
        return self._finish(self._store.get_run(run_id).invalidate(reason, **kwargs))

    def cancel_run(self, run_id: str, reason: str, **kwargs: Any) -> ResearchRecord:
        """End a run in ``CANCELLED`` and write its ledger entry.

        Args:
            run_id: The run.
            reason: Why it was stopped.
            **kwargs: Passed to the lifecycle transition.

        Returns:
            The finalised ledger entry.
        """
        return self._finish(self._store.get_run(run_id).cancel(reason, **kwargs))

    def partial_run(self, run_id: str, reason: str, **kwargs: Any) -> ResearchRecord:
        """End a run in ``PARTIAL`` and write its ledger entry.

        Args:
            run_id: The run.
            reason: What is missing, and why.
            **kwargs: Passed to the lifecycle transition.

        Returns:
            The finalised ledger entry. Not ``COMPLETED``, and not relabelled as
            such by anything downstream.
        """
        return self._finish(self._store.get_run(run_id).partial(reason, **kwargs))

    def _advance(self, run: RunRecord) -> RunRecord:
        """Store an advanced run and update its open ledger entry.

        Args:
            run: The advanced run.

        Returns:
            The stored run.
        """
        stored = self._store.put_run(run)
        open_record = self._open.get(run.run_id)
        if open_record is not None:
            self._open[run.run_id] = open_record.with_run(stored)
        return stored

    def _finish(self, run: RunRecord) -> ResearchRecord:
        """Store a terminal run, finalise its ledger entry and write it.

        Args:
            run: The terminal run.

        Returns:
            The finalised entry.
        """
        stored = self._store.put_run(run)
        record = self._open.pop(run.run_id, None)
        if record is None:
            record = ResearchRecord.create(
                self._store.get_experiment(run.experiment_version), stored
            )
        else:
            record = record.with_run(stored)
        finalised = record.finalize()
        self._store.put_record(finalised)
        return finalised

    def _require_open(self, run_id: str) -> ResearchRecord:
        """Return a run's open ledger entry.

        Args:
            run_id: The run.

        Returns:
            The open entry.

        Raises:
            RecordNotFoundError: If the run has ended, or was never created here.
        """
        record = self._open.get(run_id)
        if record is None:
            message = "that run has no open ledger entry"
            raise RecordNotFoundError(
                message,
                context={
                    "run_id": run_id,
                    "remedy": "record a new run; a finished run cannot gain outputs",
                },
            )
        return record

    # -- retrieval --------------------------------------------------------

    def get_experiment(self, experiment_version: str) -> ExperimentSpec:
        """Return one specification by its ``xv-`` identifier.

        Args:
            experiment_version: The identifier.

        Returns:
            The specification.

        Raises:
            RecordNotFoundError: If it is not held.
        """
        return self._store.get_experiment(experiment_version)

    def get_run(self, run_id: str) -> RunRecord:
        """Return one run by its ``rn-`` identifier.

        Args:
            run_id: The identifier.

        Returns:
            The run.

        Raises:
            RecordNotFoundError: If it is not held.
        """
        return self._store.get_run(run_id)

    def get_artifact(self, artifact_id: str) -> ArtifactRecord:
        """Return one artefact by its ``af-`` identifier.

        Args:
            artifact_id: The identifier.

        Returns:
            The artefact.

        Raises:
            RecordNotFoundError: If it is not held.
        """
        return self._store.get_artifact(artifact_id)

    def get_record(self, record_id: str) -> ResearchRecord:
        """Return one ledger entry by its ``rc-`` identifier.

        Args:
            record_id: The identifier.

        Returns:
            The entry, served from the bounded cache when it is warm - which
            changes how long the call takes and nothing else.

        Raises:
            RecordNotFoundError: If it is not held.
        """
        return self._cache.get_or_load(record_id, lambda: self._store.get_record(record_id))

    def list_experiments(self, *, tag: str | None = None) -> tuple[ExperimentSpec, ...]:
        """Return specifications, in identifier order.

        Args:
            tag: Restrict to those carrying this label.

        Returns:
            The matches. Ordered by identifier, never by recency - a listing whose
            order depended on when things were recorded would put the newest work
            first, which is a preference this module does not have.
        """
        items = self._store.list_experiments()
        return tuple(item for item in items if tag is None or tag in item.tags)

    def list_runs(
        self, *, experiment_id: str | None = None, state: RunState | None = None
    ) -> tuple[RunRecord, ...]:
        """Return runs, in identifier order.

        Args:
            experiment_id: Restrict to one question.
            state: Restrict to one lifecycle state.

        Returns:
            The matches.
        """
        items = self._store.list_runs(experiment_id)
        return tuple(item for item in items if state is None or item.state is state)

    def list_artifacts(
        self, *, artifact_type: ArtifactType | None = None, tag: str | None = None
    ) -> tuple[ArtifactRecord, ...]:
        """Return artefacts, in identifier order.

        Args:
            artifact_type: Restrict to one kind.
            tag: Restrict to those carrying this label.

        Returns:
            The matches.
        """
        items = self._store.list_artifacts()
        return tuple(
            item
            for item in items
            if (artifact_type is None or item.artifact_type is artifact_type)
            and (tag is None or tag in item.tags)
        )

    def list_records(self, *, experiment_id: str | None = None) -> tuple[ResearchRecord, ...]:
        """Return ledger entries, in identifier order.

        Args:
            experiment_id: Restrict to one question.

        Returns:
            The matches.
        """
        return self._store.list_records(experiment_id)

    def list_notes(self, *, subject_id: str | None = None) -> tuple[ResearchNote, ...]:
        """Return notes, in identifier order.

        Args:
            subject_id: Restrict to one subject.

        Returns:
            The matches.
        """
        return self._store.list_notes(subject_id)

    def find_by_id(self, identifier: str) -> tuple[RecordKind, Any]:
        """Return whatever is stored under an identifier, and which register it is in.

        Args:
            identifier: Any identifier this module derives.

        Returns:
            The register and the record. Registers are tried in a fixed order, so
            the answer does not depend on how the archive was filled.

        Raises:
            RecordNotFoundError: If no register holds it.
        """
        lookups = (
            (RecordKind.EXPERIMENT, self._store.get_experiment),
            (RecordKind.RUN, self._store.get_run),
            (RecordKind.ARTIFACT, self._store.get_artifact),
            (RecordKind.NOTE, self._store.get_note),
            (RecordKind.RECORD, self._store.get_record),
        )
        for kind, lookup in lookups:
            try:
                return kind, lookup(identifier)
            except RecordNotFoundError:
                continue
        message = "no record is held under that identifier in any register"
        raise RecordNotFoundError(message, context={"identifier": identifier})

    def find_by_fingerprint(self, fingerprint: str) -> tuple[Any, ...]:
        """Return every record whose fingerprint or content digest is this one.

        Args:
            fingerprint: The digest.

        Returns:
            The matches, specifications first, then runs, artefacts and entries.
            More than one is informative rather than wrong: it means the same
            content is recorded in more than one place, which is exactly what a
            caller asking this wants to know.
        """
        matches: list[Any] = [
            item for item in self._store.list_experiments() if item.fingerprint() == fingerprint
        ]
        matches.extend(
            item for item in self._store.list_runs() if item.fingerprint() == fingerprint
        )
        matches.extend(
            item
            for item in self._store.list_artifacts()
            if fingerprint in {item.fingerprint(), item.content_digest}
        )
        matches.extend(
            item for item in self._store.list_records() if item.fingerprint() == fingerprint
        )
        return tuple(matches)

    def find_by_tag(self, tag: str) -> tuple[Any, ...]:
        """Return every record carrying a label.

        Args:
            tag: The label.

        Returns:
            The matches across specifications, runs, artefacts and notes, in that
            order. No ranking: a tag either is on a record or is not.
        """
        matches: list[Any] = [item for item in self._store.list_experiments() if tag in item.tags]
        matches.extend(item for item in self._store.list_runs() if tag in item.tags)
        matches.extend(item for item in self._store.list_artifacts() if tag in item.tags)
        matches.extend(item for item in self._store.list_notes() if tag in item.tags)
        return tuple(matches)

    def latest_version(self, experiment_id: str) -> ExperimentSpec:
        """Return the highest-revision specification of one question.

        Explicit by design. Nothing else in this module returns "the latest"
        anything, because a default that did would make every caller's result
        depend on when they asked.

        Args:
            experiment_id: The ``xp-`` identifier.

        Returns:
            The specification with the greatest revision, and among equals the one
            whose version identifier sorts last - so the answer is deterministic
            even when two revisions share an ordinal.

        Raises:
            RecordNotFoundError: If the question has no specification.
        """
        candidates = [
            item for item in self._store.list_experiments() if item.experiment_id == experiment_id
        ]
        if not candidates:
            message = "no specification is recorded for that experiment"
            raise RecordNotFoundError(message, context={"experiment_id": experiment_id})
        return max(candidates, key=lambda item: (item.revision, item.experiment_version))

    # -- lineage ----------------------------------------------------------

    def lineage(self) -> LineageGraph:
        """Return the archive's whole derivation graph."""
        return self._store.lineage()

    def ancestors(self, record_id: str) -> tuple[str, ...]:
        """Return every record this one transitively descends from.

        Args:
            record_id: Where to start.

        Returns:
            The ancestors, in identifier order.
        """
        return self._store.lineage().ancestors(record_id)

    def descendants(self, record_id: str) -> tuple[str, ...]:
        """Return every record transitively derived from this one.

        Args:
            record_id: Where to start.

        Returns:
            The descendants, in identifier order.
        """
        return self._store.lineage().descendants(record_id)

    def orphans(self) -> tuple[str, ...]:
        """Return records the archive holds that participate in no lineage edge.

        Returns:
            The identifiers, in order. Usually an edge somebody forgot to record.
        """
        known = [
            *(item.experiment_version for item in self._store.list_experiments()),
            *(item.run_id for item in self._store.list_runs()),
            *(item.artifact_id for item in self._store.list_artifacts()),
            *(item.note_id for item in self._store.list_notes()),
        ]
        return self._store.lineage().orphans(known)

    # -- comparison and verification --------------------------------------

    def compare_experiments(self, left_version: str, right_version: str) -> ExperimentComparison:
        """Compare two stored specifications.

        Args:
            left_version: The first ``xv-`` identifier.
            right_version: The second.

        Returns:
            The structured differences. Never a verdict, a score or a winner.

        Raises:
            RecordNotFoundError: If either is not held.
        """
        return compare_experiments(
            self._store.get_experiment(left_version), self._store.get_experiment(right_version)
        )

    def compare_runs(self, left_run_id: str, right_run_id: str) -> ExperimentComparison:
        """Compare two stored runs.

        Args:
            left_run_id: The first ``rn-`` identifier.
            right_run_id: The second.

        Returns:
            The structured differences.

        Raises:
            RecordNotFoundError: If either is not held.
        """
        return compare_runs(self._store.get_run(left_run_id), self._store.get_run(right_run_id))

    def compare_records(self, left_record_id: str, right_record_id: str) -> ExperimentComparison:
        """Compare two stored ledger entries.

        Args:
            left_record_id: The first ``rc-`` identifier.
            right_record_id: The second.

        Returns:
            The structured differences.

        Raises:
            RecordNotFoundError: If either is not held.
        """
        return compare_records(self.get_record(left_record_id), self.get_record(right_record_id))

    def verify_record(self, record_id: str, *, strict: bool = False) -> IntegrityReport:
        """Verify one ledger entry against the archive.

        Args:
            record_id: The entry.
            strict: Raise after the pass rather than returning the report.

        Returns:
            The report. Nothing is repaired.

        Raises:
            RecordNotFoundError: If the entry is not held.
            IntegrityViolationError: If ``strict`` and anything was found.
        """
        return verify_record(self.get_record(record_id), store=self._store, strict=strict)

    def verify(self, *, strict: bool = False) -> IntegrityReport:
        """Verify the whole archive.

        Args:
            strict: Raise after the pass rather than returning the report.

        Returns:
            The report over every record and the lineage graph.

        Raises:
            IntegrityViolationError: If ``strict`` and anything was found.
        """
        return verify_archive(self._store, strict=strict)

    # -- diagnostics ------------------------------------------------------

    def open_runs(self) -> tuple[str, ...]:
        """Return the runs with an open ledger entry, in identifier order.

        Returns:
            The identifiers. A run left open is a run whose entry was never
            written, which is worth being able to see before a process exits.
        """
        return tuple(sorted(self._open))

    def describe(self) -> dict[str, Any]:
        """Return a JSON-ready summary of the archive."""
        return {
            "experiments": len(self._store.list_experiments()),
            "runs": len(self._store.list_runs()),
            "artifacts": len(self._store.list_artifacts()),
            "notes": len(self._store.list_notes()),
            "records": len(self._store.list_records()),
            "lineage_edges": len(self._store.lineage()),
            "open_runs": list(self.open_runs()),
            "cache": self._cache.statistics(),
        }

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"ExperimentTracker(store={self._store!r}, open_runs={len(self._open)})"


def artifact_schema_version() -> str:
    """Return the schema version stamped on artefacts recorded without one.

    Returns:
        This module's record schema version. A producing module that has its own
        should pass it: the field describes the shape of the *content*, and
        defaulting it to ours is only right when the caller has nothing better.
    """
    return RECORD_SCHEMA_VERSION
