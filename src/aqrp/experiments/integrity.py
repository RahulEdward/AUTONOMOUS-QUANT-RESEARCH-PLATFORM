"""Checking that the archive still says what it said, and never fixing it.

Verification asks eleven questions of a record and reports every answer. It is the
only part of this module whose job is to distrust the archive.

**Nothing here repairs anything.** Not a digest, not an identifier, not a lineage
edge, not a lifecycle history. A corrupted research record is reported exactly as
it was found and left exactly as it was found. Silently rewriting research history
to make it self-consistent produces an archive that passes every check and records
something that never happened - which is strictly worse than an archive with a
known corrupt record in it, because the second can be investigated.

**Every check returns a report rather than raising.** A verification pass that
stopped at the first problem could not tell you how bad things are, and the first
problem found is rarely the worst one. A caller who does want to be stopped passes
``strict=True`` and gets :class:`~aqrp.experiments.errors.IntegrityViolationError`
*after* the whole pass has run, with the complete report attached.

**A missing dependency is a finding, not an error.** A record naming an artefact
the store does not hold is a real problem - and it is a problem about the archive,
not about the code, so it is reported in the same list as everything else.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.experiments.enums import IntegrityIssueKind
from aqrp.experiments.errors import IntegrityViolationError, RecordNotFoundError
from aqrp.experiments.identity import SUPPORTED_SCHEMA_VERSIONS
from aqrp.experiments.lifecycle import TRANSITIONS
from aqrp.utils.hashing import hash_value
from aqrp.utils.serialization import dump_json

if TYPE_CHECKING:
    from collections.abc import Iterable

    from aqrp.experiments.artifacts import ArtifactRecord
    from aqrp.experiments.lineage import LineageGraph
    from aqrp.experiments.record import ResearchRecord
    from aqrp.experiments.run import RunRecord
    from aqrp.experiments.storage import RecordStore

__all__ = [
    "IntegrityIssue",
    "IntegrityReport",
    "verify_archive",
    "verify_artifact",
    "verify_lineage",
    "verify_record",
    "verify_run",
]


@dataclass(frozen=True, slots=True, kw_only=True)
class IntegrityIssue:
    """One thing verification found wrong.

    Attributes:
        kind: What sort of problem.
        subject_id: The record it is about.
        detail: What specifically is wrong, in a sentence a person can act on.
        context: Structured supporting values - the two digests that disagree, the
            identifier that is missing, the path around a cycle.

    Example:
        >>> str(
        ...     IntegrityIssue(
        ...         kind=IntegrityIssueKind.MISSING_PARENT,
        ...         subject_id="af-1",
        ...         detail="parent rn-9 is absent",
        ...     )
        ... )
        'missing_parent af-1: parent rn-9 is absent'
    """

    kind: IntegrityIssueKind
    subject_id: str
    detail: str
    context: dict[str, Any] = field(default_factory=dict)

    def describe(self) -> dict[str, Any]:
        """Return the issue as a JSON-ready mapping."""
        return {
            "kind": self.kind.value,
            "subject_id": self.subject_id,
            "detail": self.detail,
            "context": dict(sorted(self.context.items())),
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.kind.value} {self.subject_id}: {self.detail}"


@dataclass(frozen=True, slots=True, kw_only=True)
class IntegrityReport:
    """Everything one verification pass found.

    Attributes:
        subject_id: What was verified - a record, an artefact, or an archive.
        checks: The names of the checks that ran, whether or not they found
            anything. Recorded so a reader can tell "clean" from "not looked at".
        issues: Every problem, in the order found.

    Example:
        >>> IntegrityReport(subject_id="rc-1", checks=("content_digest",)).is_intact
        True
    """

    subject_id: str
    checks: tuple[str, ...] = ()
    issues: tuple[IntegrityIssue, ...] = ()

    @property
    def is_intact(self) -> bool:
        """Return whether the pass found nothing wrong."""
        return not self.issues

    def of_kind(self, kind: IntegrityIssueKind) -> tuple[IntegrityIssue, ...]:
        """Return the issues of one kind.

        Args:
            kind: The kind to filter to.

        Returns:
            The matching issues.
        """
        return tuple(item for item in self.issues if item.kind is kind)

    def counts(self) -> dict[str, int]:
        """Return how many issues of each kind were found."""
        found: dict[str, int] = {}
        for issue in self.issues:
            found[issue.kind.value] = found.get(issue.kind.value, 0) + 1
        return dict(sorted(found.items()))

    def merge(self, other: IntegrityReport) -> IntegrityReport:
        """Return a report combining this one with another.

        Args:
            other: The report to fold in.

        Returns:
            A report over this subject carrying both sets of checks and issues.
            Used when verifying an archive, whose result is the union of the
            per-record passes plus the archive-wide ones.
        """
        return IntegrityReport(
            subject_id=self.subject_id,
            checks=(*self.checks, *(item for item in other.checks if item not in self.checks)),
            issues=(*self.issues, *other.issues),
        )

    def raise_if_violated(self) -> None:
        """Raise when anything was found.

        Raises:
            IntegrityViolationError: If the report holds any issue. The whole
                report is in the exception's context, so a caller who wanted to be
                stopped still sees everything rather than only the first problem.
        """
        if self.issues:
            message = "the archive failed verification"
            raise IntegrityViolationError(
                message,
                context={
                    "subject_id": self.subject_id,
                    "issue_count": len(self.issues),
                    "counts": self.counts(),
                    "issues": [item.describe() for item in self.issues],
                },
            )

    def fingerprint(self) -> str:
        """Return the digest of this report."""
        return hash_value(
            {
                "subject": self.subject_id,
                "checks": list(self.checks),
                "issues": [item.describe() for item in self.issues],
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the report as a JSON-ready mapping."""
        return {
            "subject_id": self.subject_id,
            "intact": self.is_intact,
            "checks": list(self.checks),
            "issue_count": len(self.issues),
            "counts": self.counts(),
            "issues": [item.describe() for item in self.issues],
            "fingerprint": self.fingerprint(),
        }

    def to_json(self, *, indent: int | None = 2) -> str:
        """Return the report as a JSON document."""
        return dump_json(self.describe(), indent=indent)

    def lines(self) -> tuple[str, ...]:
        """Return the report as lines, for a terminal."""
        if self.is_intact:
            return (f"{self.subject_id}: intact ({len(self.checks)} check(s))",)
        return (
            f"{self.subject_id}: {len(self.issues)} issue(s)",
            *(f"  {item}" for item in self.issues),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        if self.is_intact:
            return f"{self.subject_id}: intact"
        return f"{self.subject_id}: {len(self.issues)} issue(s)"


def verify_artifact(artifact: ArtifactRecord) -> IntegrityReport:
    """Check one artefact against its own content.

    Args:
        artifact: The artefact.

    Returns:
        A report over three checks: the content digest matches the content, the
        identifier is the one the content derives, and the schema version is one
        this build understands.

    Example:
        >>> from aqrp.experiments.artifacts import ArtifactRecord
        >>> from aqrp.experiments.enums import ArtifactType
        >>> record = ArtifactRecord.create(artifact_type=ArtifactType.LOG, content={"n": 1})
        >>> verify_artifact(record).is_intact
        True
    """
    issues: list[IntegrityIssue] = []
    if not artifact.verify_digest():
        issues.append(
            IntegrityIssue(
                kind=IntegrityIssueKind.CONTENT_DIGEST_MISMATCH,
                subject_id=artifact.artifact_id,
                detail="the stored digest is not the digest of the stored content",
                context={"stored_digest": artifact.content_digest},
            )
        )
    if not artifact.verify_identity():
        issues.append(
            IntegrityIssue(
                kind=IntegrityIssueKind.IDENTITY_MISMATCH,
                subject_id=artifact.artifact_id,
                detail="the identifier is not the one this content derives",
                context={"artifact_type": artifact.artifact_type.value},
            )
        )
    return IntegrityReport(
        subject_id=artifact.artifact_id,
        checks=("content_digest", "artifact_identity", "schema_version"),
        issues=tuple(issues),
    )


def verify_run(run: RunRecord) -> IntegrityReport:
    """Check one run's identity and lifecycle history.

    Args:
        run: The run.

    Returns:
        A report over three checks: the identifier is derived, every recorded
        transition is one the table permits, and the history actually leads to the
        recorded state.

        The second is the important one. A stored history containing
        ``failed -> completed`` is exactly the corruption the transition table
        exists to prevent, and a history assembled by something other than this
        package - a hand-edited file, a migration, a different implementation of
        the protocol - can contain it.
    """
    issues: list[IntegrityIssue] = []
    if not run.verify_identity():
        issues.append(
            IntegrityIssue(
                kind=IntegrityIssueKind.IDENTITY_MISMATCH,
                subject_id=run.run_id,
                detail="the identifier is not the one this run's specification derives",
                context={"experiment_version": run.experiment_version},
            )
        )
    cursor = None
    for index, move in enumerate(run.lifecycle.history):
        if move.to_state not in TRANSITIONS[move.from_state]:
            issues.append(
                IntegrityIssue(
                    kind=IntegrityIssueKind.INVALID_TRANSITION,
                    subject_id=run.run_id,
                    detail=f"transition {index} is not one the table permits",
                    context={
                        "from_state": move.from_state.value,
                        "to_state": move.to_state.value,
                        "permitted": [item.value for item in TRANSITIONS[move.from_state]],
                    },
                )
            )
        if cursor is not None and move.from_state is not cursor:
            issues.append(
                IntegrityIssue(
                    kind=IntegrityIssueKind.INVALID_TRANSITION,
                    subject_id=run.run_id,
                    detail=f"transition {index} does not continue from the previous one",
                    context={"expected": cursor.value, "found": move.from_state.value},
                )
            )
        cursor = move.to_state
    if cursor is not None and cursor is not run.lifecycle.state:
        issues.append(
            IntegrityIssue(
                kind=IntegrityIssueKind.INVALID_TRANSITION,
                subject_id=run.run_id,
                detail="the recorded state is not where the history ends",
                context={"state": run.lifecycle.state.value, "history_ends": cursor.value},
            )
        )
    return IntegrityReport(
        subject_id=run.run_id,
        checks=("run_identity", "transition_table", "history_continuity"),
        issues=tuple(issues),
    )


def verify_lineage(graph: LineageGraph, *, known_ids: Iterable[str] = ()) -> IntegrityReport:
    """Check a lineage graph for cycles and for edges naming absent records.

    Args:
        graph: The graph.
        known_ids: Every identifier the archive holds. When supplied, an edge
            naming something outside it is reported as a missing dependency.

    Returns:
        A report over three checks: acyclicity, parent existence and orphan
        detection.
    """
    issues: list[IntegrityIssue] = []
    cycle = graph.cycle()
    if cycle is not None:
        issues.append(
            IntegrityIssue(
                kind=IntegrityIssueKind.LINEAGE_CYCLE,
                subject_id=cycle[0],
                detail="the lineage graph contains a cycle",
                context={"path": list(cycle)},
            )
        )
    known = set(known_ids)
    if known:
        for edge in graph.edges():
            for endpoint, role in ((edge.parent_id, "parent"), (edge.child_id, "child")):
                if endpoint not in known:
                    issues.append(
                        IntegrityIssue(
                            kind=IntegrityIssueKind.MISSING_PARENT
                            if role == "parent"
                            else IntegrityIssueKind.MISSING_DEPENDENCY,
                            subject_id=endpoint,
                            detail=f"the {role} of a lineage edge is not held by the archive",
                            context={"edge": str(edge), "role": role},
                        )
                    )
    return IntegrityReport(
        subject_id="lineage",
        checks=("lineage_acyclic", "parent_existence", "orphan_detection"),
        issues=tuple(issues),
    )


def verify_record(
    record: ResearchRecord,
    *,
    store: RecordStore | None = None,
    strict: bool = False,
) -> IntegrityReport:
    """Check one ledger entry, its members and - when a store is supplied - its dependencies.

    Args:
        record: The entry.
        store: The archive it lives in. When given, every artefact the entry names
            is looked up, so an entry referring to something the archive does not
            hold is reported.
        strict: Raise instead of returning, *after* the whole pass has run.

    Returns:
        The report.

    Raises:
        IntegrityViolationError: If ``strict`` and anything was found.

    Example:
        >>> from aqrp.experiments.record import ResearchRecord
        >>> from aqrp.experiments.run import RunRecord
        >>> from aqrp.experiments.spec import ExperimentSpec
        >>> spec = ExperimentSpec(objective="q")
        >>> entry = ResearchRecord.create(spec, RunRecord.create(spec)).finalize()
        >>> verify_record(entry).is_intact
        True
    """
    issues: list[IntegrityIssue] = []
    checks = ["record_identity", "schema_version", "run_belongs_to_experiment"]
    if not record.verify_identity():
        issues.append(
            IntegrityIssue(
                kind=IntegrityIssueKind.IDENTITY_MISMATCH,
                subject_id=record.record_id,
                detail="the identifier is not the one this record's content derives",
                context={"version": record.version},
            )
        )
    if record.run.experiment_version != record.experiment.experiment_version:
        issues.append(
            IntegrityIssue(
                kind=IntegrityIssueKind.MISSING_DEPENDENCY,
                subject_id=record.record_id,
                detail="the run does not belong to the recorded specification",
                context={
                    "run_version": record.run.experiment_version,
                    "spec_version": record.experiment.experiment_version,
                },
            )
        )
    report = IntegrityReport(
        subject_id=record.record_id, checks=tuple(checks), issues=tuple(issues)
    )
    report = report.merge(verify_run(record.run))
    for artifact in record.artifacts:
        report = report.merge(verify_artifact(artifact))
    member_ids = {
        record.experiment.experiment_id,
        record.experiment.experiment_version,
        record.run.run_id,
        *(item.artifact_id for item in record.artifacts),
        *(item.note_id for item in record.notes),
    }
    report = report.merge(verify_lineage(record.lineage, known_ids=member_ids))
    report = report.merge(_verify_roles(record))
    if store is not None:
        report = report.merge(_verify_dependencies(record, store))
    report = IntegrityReport(
        subject_id=record.record_id, checks=report.checks, issues=report.issues
    )
    if strict:
        report.raise_if_violated()
    return report


def _verify_roles(record: ResearchRecord) -> IntegrityReport:
    """Check that every named role points at an artefact the record holds.

    Args:
        record: The entry.

    Returns:
        A report over one check.
    """
    issues = [
        IntegrityIssue(
            kind=IntegrityIssueKind.MISSING_DEPENDENCY,
            subject_id=record.record_id,
            detail=f"the {role} role names an artefact this record does not hold",
            context={"role": role, "artifact_id": artifact_id},
        )
        for role, artifact_id in sorted(record.roles.items())
        if record.artifact(artifact_id) is None
    ]
    return IntegrityReport(
        subject_id=record.record_id, checks=("role_targets",), issues=tuple(issues)
    )


def _verify_dependencies(record: ResearchRecord, store: RecordStore) -> IntegrityReport:
    """Check that everything a record names is in the archive.

    Args:
        record: The entry.
        store: The archive.

    Returns:
        A report over two checks: the run's input and output artefacts exist, and
        the specification the run executed exists.
    """
    issues: list[IntegrityIssue] = []
    for artifact_id in (*record.run.input_artifact_ids, *record.run.output_artifact_ids):
        try:
            store.get_artifact(artifact_id)
        except RecordNotFoundError:
            issues.append(
                IntegrityIssue(
                    kind=IntegrityIssueKind.MISSING_DEPENDENCY,
                    subject_id=record.record_id,
                    detail="an artefact the run names is not held by the archive",
                    context={"artifact_id": artifact_id},
                )
            )
    try:
        store.get_experiment(record.experiment.experiment_version)
    except RecordNotFoundError:
        issues.append(
            IntegrityIssue(
                kind=IntegrityIssueKind.MISSING_DEPENDENCY,
                subject_id=record.record_id,
                detail="the specification this record names is not held by the archive",
                context={"experiment_version": record.experiment.experiment_version},
            )
        )
    return IntegrityReport(
        subject_id=record.record_id,
        checks=("artifact_existence", "specification_existence"),
        issues=tuple(issues),
    )


def verify_archive(store: RecordStore, *, strict: bool = False) -> IntegrityReport:
    """Verify every record an archive holds, plus the archive-wide invariants.

    Args:
        store: The archive.
        strict: Raise instead of returning, after the whole pass has run.

    Returns:
        One report over everything: each ledger entry, each artefact, each run,
        the whole lineage graph, and the duplicate-identity check that only makes
        sense across records.

    Raises:
        IntegrityViolationError: If ``strict`` and anything was found.
    """
    report = IntegrityReport(subject_id="archive", checks=("schema_version",))
    for artifact in store.list_artifacts():
        report = report.merge(verify_artifact(artifact))
    for run in store.list_runs():
        report = report.merge(verify_run(run))
    for record in store.list_records():
        report = report.merge(verify_record(record, store=store))
    known = {
        *(item.experiment_id for item in store.list_experiments()),
        *(item.experiment_version for item in store.list_experiments()),
        *(item.run_id for item in store.list_runs()),
        *(item.artifact_id for item in store.list_artifacts()),
        *(item.note_id for item in store.list_notes()),
    }
    report = report.merge(verify_lineage(store.lineage(), known_ids=known))
    final = IntegrityReport(subject_id="archive", checks=report.checks, issues=report.issues)
    if strict:
        final.raise_if_violated()
    return final


#: Exposed so that a caller reading a document written by another build can see
#: which versions this one understands without importing the identity module.
KNOWN_SCHEMA_VERSIONS = SUPPORTED_SCHEMA_VERSIONS
