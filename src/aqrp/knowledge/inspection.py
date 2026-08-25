"""Checks the archive against itself, and reports what it finds.

§17 of the revised contract names eleven defects an archive can carry - missing
provenance, an invalid identity, a broken version chain, a missing source, a
broken citation, a backwards temporal interval, an impossible relation, a
duplicate relation, a forbidden self-relation, a contradictory state transition
and orphaned evidence - and then makes the demand that shapes this whole module:
**validation must report findings, and must not rewrite or repair invalid
knowledge automatically.**

So nothing here mutates anything. :func:`inspect_knowledge` takes what a caller
holds, returns a :class:`KnowledgeInspection`, and that is the end of its
authority. There is no ``repair``, no ``fix``, no ``prune`` and no argument that
turns one on. The reason is the same one that runs through the rest of the
package: a repair is a decision about which of two disagreeing records is right,
and an archive that quietly made those decisions would end up full of records that
look exactly like records a careful person wrote.

**Nor does it grade.** There is no severity, no score and no ordering over the
findings beyond a deterministic sort, because ranking eleven kinds of defect
against one another is a judgement about what matters to a particular reader, and
this layer does not have that reader. A caller who wants to treat a dangling
relation as fatal and a missing summary as cosmetic filters by
:class:`InspectionCode`, which is theirs to interpret.

**Most of these defects cannot be constructed through this package's own
records.** :class:`~aqrp.knowledge.validity.TemporalValidity` refuses a backwards
interval, :class:`~aqrp.knowledge.relations.KnowledgeRelationGraph` refuses a
cycle and a self-relation, and :class:`~aqrp.knowledge.claim.KnowledgeClaim`
refuses a mismatched attestation. The checks exist anyway, because knowledge
arrives from documents written by other builds, hand-edited files and imports, and
the constructor refusals only guard the door this package owns.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.knowledge.claim import CLAIM_CONTENT_KEY, KnowledgeClaim
from aqrp.knowledge.enums import ClaimState
from aqrp.knowledge.errors import KnowledgeError
from aqrp.knowledge.identity import (
    ITEM_ID_PREFIX,
    RELATION_ID_PREFIX,
    VERSION_ID_PREFIX,
)
from aqrp.knowledge.serialization import stamp

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from aqrp.knowledge.item import KnowledgeVersion
    from aqrp.knowledge.relations import KnowledgeRelation

__all__ = ["InspectionCode", "InspectionFinding", "KnowledgeInspection", "inspect_knowledge"]


class InspectionCode(enum.StrEnum):
    """The eleven defects §17 names, one member each.

    Closed, and closed deliberately: a check that found something none of these
    describes is a check whose finding nobody can act on programmatically. Adding
    a twelfth means naming it here first.
    """

    MISSING_PROVENANCE = "missing_provenance"
    """A version records no origin, no source, no artefact and no chain - nothing
    a reader could follow back."""

    INVALID_IDENTITY = "invalid_identity"
    """An identifier does not carry its register's prefix, or a version's item
    identifier disagrees with the item it holds."""

    INVALID_VERSION_CHAIN = "invalid_version_chain"
    """A revision ordinal, a parent link, or the two together, describe a history
    that cannot have happened."""

    MISSING_SOURCE = "missing_source"
    """A piece of evidence names a source identifier the caller does not hold."""

    BROKEN_CITATION = "broken_citation"
    """A version's provenance cites a source identifier the caller does not hold."""

    INVALID_TEMPORAL_INTERVAL = "invalid_temporal_interval"
    """An interval in stored content ends before it begins."""

    IMPOSSIBLE_RELATION = "impossible_relation"
    """An edge names an endpoint that is not held."""

    DUPLICATE_RELATION = "duplicate_relation"
    """The same edge appears more than once in the supplied set."""

    FORBIDDEN_SELF_RELATION = "forbidden_self_relation"
    """An edge joins a node to itself under a kind where that is meaningless."""

    CONTRADICTORY_STATE_TRANSITION = "contradictory_state_transition"
    """A claim moved between states its own lifecycle does not permit."""

    ORPHANED_EVIDENCE = "orphaned_evidence"
    """An attestation names a claim that is not held."""


@dataclass(frozen=True, slots=True, kw_only=True)
class InspectionFinding:
    """One defect found, named and located.

    Attributes:
        code: Which of the eleven defects this is.
        subject_id: The identifier of the record carrying it.
        detail: What is wrong, in a sentence a person can act on.
        context: The values that made the check fail, for whoever has to fix it.

    Example:
        >>> finding = InspectionFinding(
        ...     code=InspectionCode.MISSING_PROVENANCE,
        ...     subject_id="kv-1",
        ...     detail="no origin, source, artefact or chain is recorded",
        ... )
        >>> finding.code
        <InspectionCode.MISSING_PROVENANCE: 'missing_provenance'>
    """

    code: InspectionCode
    subject_id: str
    detail: str
    context: Mapping[str, Any] = field(default_factory=dict)

    @property
    def sort_key(self) -> tuple[str, str, str]:
        """Return the tuple this finding sorts on.

        Returns:
            The code, the subject and the detail, which together are unique for
            every check this module performs - so the report's order is total and
            two processes given the same archive produce the same list.
        """
        return (self.code.value, self.subject_id, self.detail)

    def to_dict(self) -> dict[str, Any]:
        """Return the finding as a canonical JSON-ready mapping."""
        return {
            "code": self.code.value,
            "subject_id": self.subject_id,
            "detail": self.detail,
            "context": dict(self.context),
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.code.value} [{self.subject_id}]: {self.detail}"


@dataclass(frozen=True, slots=True, kw_only=True)
class KnowledgeInspection:
    """Everything one pass over an archive found.

    Attributes:
        findings: The defects, in :attr:`InspectionFinding.sort_key` order.
        inspected: How many versions were looked at, so a report of zero findings
            is distinguishable from a pass that inspected nothing.

    Example:
        >>> report = KnowledgeInspection(findings=(), inspected=3)
        >>> report.is_clean
        True
        >>> report.count(InspectionCode.MISSING_PROVENANCE)
        0
    """

    findings: tuple[InspectionFinding, ...]
    inspected: int

    @property
    def is_clean(self) -> bool:
        """Return whether nothing was found.

        Returns:
            Whether the report is empty. **Not a certificate**: it says these
            eleven checks found nothing, not that the knowledge is correct. No
            check in this module reads what a claim asserts.
        """
        return not self.findings

    @property
    def codes(self) -> tuple[InspectionCode, ...]:
        """Return every code that occurred at least once, sorted.

        Returns:
            The distinct codes, in value order.
        """
        return tuple(sorted({finding.code for finding in self.findings}, key=lambda c: c.value))

    def count(self, code: InspectionCode) -> int:
        """Return how many findings carry one code.

        Args:
            code: The defect kind.

        Returns:
            The count. A count of occurrences of a named defect - not a score, and
            not comparable across codes.
        """
        return sum(1 for finding in self.findings if finding.code is code)

    def findings_for(self, code: InspectionCode) -> tuple[InspectionFinding, ...]:
        """Return every finding carrying one code.

        Args:
            code: The defect kind.

        Returns:
            The findings, in the report's order.
        """
        return tuple(finding for finding in self.findings if finding.code is code)

    def describe(self) -> dict[str, Any]:
        """Return the report as a JSON-ready mapping, schema stamped.

        Returns:
            Every finding, the inspected count, and the per-code totals.
        """
        return stamp(
            {
                "inspected": self.inspected,
                "clean": self.is_clean,
                "findings": [finding.to_dict() for finding in self.findings],
                "totals": {code.value: self.count(code) for code in self.codes},
            }
        )

    def __len__(self) -> int:
        """Return how many findings there are."""
        return len(self.findings)

    def __str__(self) -> str:
        """Return a compact human rendering."""
        if self.is_clean:
            return f"clean: {self.inspected} versions inspected"
        return f"{len(self.findings)} findings across {self.inspected} versions"


def inspect_knowledge(
    versions: Sequence[KnowledgeVersion],
    *,
    relations: Sequence[KnowledgeRelation] = (),
    source_ids: Iterable[str] = (),
) -> KnowledgeInspection:
    """Check an archive against §17's eleven defects and report what is wrong.

    Args:
        versions: The statements to inspect. The version chain, provenance,
            identity, temporal and claim checks all run over these.
        relations: The edges to inspect. Endpoints are checked against the
            versions supplied, so inspecting a subset of an archive reports
            edges leaving it - which is correct, and is why the argument is
            explicit rather than read from a store.
        source_ids: The source identifiers the caller holds. Citation checks run
            only when this is non-empty: an empty register means "I am not
            telling you which sources exist", and reporting every citation as
            broken would bury the real findings.

    Returns:
        The report. Deterministic: the same archive inspected twice produces the
        same findings in the same order.

        **Nothing is modified.** No version is rewritten, no relation dropped, no
        field filled in. A caller who wants a repaired archive builds one, with
        their name on the change.

    Raises:
        KnowledgeError: Never. Defects are reported, not raised - the whole
            purpose of the pass is to see all of them at once.

    Example:
        >>> from aqrp.knowledge.enums import KnowledgeType
        >>> from aqrp.knowledge.item import KnowledgeItem, KnowledgeVersion
        >>> item = KnowledgeItem(knowledge_type=KnowledgeType.FACT, label="a fact")
        >>> orphan = KnowledgeVersion(item=item, content={"n": 1})
        >>> report = inspect_knowledge([orphan])
        >>> report.count(InspectionCode.MISSING_PROVENANCE)
        1
        >>> report.is_clean
        False
    """
    held_versions = {version.version_id: version for version in versions}
    known_sources = set(source_ids)
    findings: list[InspectionFinding] = []

    for version in versions:
        findings.extend(_check_provenance(version, known_sources=known_sources))
        findings.extend(_check_identity(version))
        findings.extend(_check_chain(version, held=held_versions))
        findings.extend(_check_intervals(version))
        findings.extend(_check_claim(version, held=held_versions))

    findings.extend(_check_relations(relations, held=set(held_versions)))

    # De-duplicated on the sort key, which is what a reader acts on. An edge
    # supplied twice earns one DUPLICATE_RELATION finding and one of everything
    # else, rather than two copies of every defect it has - the repetition is the
    # finding, and repeating the other findings alongside it only buries them.
    unique: dict[tuple[str, str, str], InspectionFinding] = {}
    for finding in findings:
        unique.setdefault(finding.sort_key, finding)

    return KnowledgeInspection(
        findings=tuple(sorted(unique.values(), key=lambda finding: finding.sort_key)),
        inspected=len(versions),
    )


def _check_provenance(
    version: KnowledgeVersion, *, known_sources: set[str]
) -> list[InspectionFinding]:
    """Report a version with nothing to trace back, or an unheld source.

    Args:
        version: The statement.
        known_sources: The source identifiers the caller holds.

    Returns:
        Findings for missing provenance, a missing source and a broken citation.

        The two source checks divide §17's "missing source" and "broken citation"
        along the line the records already draw: a **citation** is a source the
        *provenance* names, and a **source** is the one a piece of *evidence* was
        read out of. Both are reported only when the caller supplied a register,
        because an empty register means "I am not telling you which sources
        exist" and reporting every reference as broken would bury the real
        findings.

        Neither check duplicates a constructor refusal.
        :class:`~aqrp.knowledge.provenance.KnowledgeProvenance` already refuses
        imported knowledge naming no source and derived knowledge naming nothing
        it was derived from, on construction and on read - so those two defects
        cannot reach here and are deliberately not re-checked. What a constructor
        cannot know is whether the identifier a caller *did* supply names anything
        that exists, which is exactly what these two answer.
    """
    found: list[InspectionFinding] = []
    provenance = version.provenance
    if not provenance.is_traceable:
        found.append(
            InspectionFinding(
                code=InspectionCode.MISSING_PROVENANCE,
                subject_id=version.version_id,
                detail="no origin, source, artefact or chain is recorded",
                context={"origin": provenance.origin.value},
            )
        )
    if not known_sources:
        return found
    found.extend(
        InspectionFinding(
            code=InspectionCode.BROKEN_CITATION,
            subject_id=version.version_id,
            detail="the provenance cites a source that is not held",
            context={"source_id": source_id},
        )
        for source_id in provenance.source_ids
        if source_id not in known_sources
    )
    found.extend(
        InspectionFinding(
            code=InspectionCode.MISSING_SOURCE,
            subject_id=version.version_id,
            detail="evidence names a source that is not held",
            context={"source_id": evidence.source_id, "evidence_id": evidence.evidence_id},
        )
        for evidence in version.evidence
        if evidence.source_id not in known_sources
    )
    return found


def _check_identity(version: KnowledgeVersion) -> list[InspectionFinding]:
    """Report an identifier that does not belong to its register.

    Args:
        version: The statement.

    Returns:
        Findings for a malformed version or item identifier, or a version whose
        item identifier disagrees with the item it carries.
    """
    found: list[InspectionFinding] = []
    if not version.version_id.startswith(VERSION_ID_PREFIX):
        found.append(
            InspectionFinding(
                code=InspectionCode.INVALID_IDENTITY,
                subject_id=version.version_id,
                detail=f"version identifier does not carry the {VERSION_ID_PREFIX} prefix",
                context={"expected_prefix": VERSION_ID_PREFIX},
            )
        )
    if not version.item_id.startswith(ITEM_ID_PREFIX):
        found.append(
            InspectionFinding(
                code=InspectionCode.INVALID_IDENTITY,
                subject_id=version.version_id,
                detail=f"item identifier does not carry the {ITEM_ID_PREFIX} prefix",
                context={"item_id": version.item_id},
            )
        )
    if version.item_id != version.item.item_id:
        found.append(
            InspectionFinding(
                code=InspectionCode.INVALID_IDENTITY,
                subject_id=version.version_id,
                detail="the version's item identifier disagrees with the item it holds",
                context={"version_item_id": version.item_id, "item_id": version.item.item_id},
            )
        )
    return found


def _check_chain(
    version: KnowledgeVersion, *, held: Mapping[str, KnowledgeVersion]
) -> list[InspectionFinding]:
    """Report a version history that cannot have happened.

    Args:
        version: The statement.
        held: Every version available, by identifier.

    Returns:
        Findings for a negative revision, a first revision with a parent, a later
        revision without one, a parent that is not held, a parent belonging to a
        different item, and a revision that does not follow its parent's.
    """
    found: list[InspectionFinding] = []
    if version.revision < 0:
        found.append(
            InspectionFinding(
                code=InspectionCode.INVALID_VERSION_CHAIN,
                subject_id=version.version_id,
                detail="the revision ordinal is negative",
                context={"revision": version.revision},
            )
        )
    if version.revision == 0 and version.parent_version:
        found.append(
            InspectionFinding(
                code=InspectionCode.INVALID_VERSION_CHAIN,
                subject_id=version.version_id,
                detail="a first revision names a parent",
                context={"parent_version": version.parent_version},
            )
        )
    if version.revision > 0 and not version.parent_version:
        found.append(
            InspectionFinding(
                code=InspectionCode.INVALID_VERSION_CHAIN,
                subject_id=version.version_id,
                detail="a later revision names no parent",
                context={"revision": version.revision},
            )
        )
    if not version.parent_version:
        return found
    parent = held.get(version.parent_version)
    if parent is None:
        found.append(
            InspectionFinding(
                code=InspectionCode.INVALID_VERSION_CHAIN,
                subject_id=version.version_id,
                detail="names a parent version that is not held",
                context={"parent_version": version.parent_version},
            )
        )
        return found
    if parent.item_id != version.item_id:
        found.append(
            InspectionFinding(
                code=InspectionCode.INVALID_VERSION_CHAIN,
                subject_id=version.version_id,
                detail="the parent version belongs to a different item",
                context={"item_id": version.item_id, "parent_item_id": parent.item_id},
            )
        )
    if version.revision != parent.revision + 1:
        found.append(
            InspectionFinding(
                code=InspectionCode.INVALID_VERSION_CHAIN,
                subject_id=version.version_id,
                detail="the revision ordinal does not follow its parent's",
                context={"revision": version.revision, "parent_revision": parent.revision},
            )
        )
    return found


def _check_intervals(version: KnowledgeVersion) -> list[InspectionFinding]:
    """Report a backwards temporal interval in stored content.

    Reads the raw mapping rather than rebuilding a
    :class:`~aqrp.knowledge.validity.TemporalValidity`, because the record refuses
    a backwards interval at construction and rebuilding would raise instead of
    reporting - which is the opposite of what §17 asks for.

    Args:
        version: The statement.

    Returns:
        One finding per backwards interval found anywhere in the content.
    """
    found: list[InspectionFinding] = []
    for path, window in _windows(version.content):
        for start_key, end_key in (
            ("valid_from", "valid_until"),
            ("observed_from", "observed_until"),
        ):
            start = str(window.get(start_key, ""))
            end = str(window.get(end_key, ""))
            if start and end and end < start:
                found.append(
                    InspectionFinding(
                        code=InspectionCode.INVALID_TEMPORAL_INTERVAL,
                        subject_id=version.version_id,
                        detail=f"{start_key} is later than {end_key}",
                        context={"path": path, "start": start, "end": end},
                    )
                )
    return found


def _windows(content: Mapping[str, Any]) -> list[tuple[str, Mapping[str, Any]]]:
    """Return every interval-shaped mapping in a content tree, with its path.

    Args:
        content: The version's content.

    Returns:
        Pairs of dotted path and mapping, for every nested mapping carrying an
        interval key. ISO-8601 UTC text sorts in chronological order, which is why
        the caller can compare the bounds as strings.
    """
    keys = {"valid_from", "valid_until", "observed_from", "observed_until"}
    found: list[tuple[str, Mapping[str, Any]]] = []

    def walk(node: Any, path: str) -> None:
        if isinstance(node, dict):
            if keys & set(node):
                found.append((path or ".", node))
            for key, value in node.items():
                walk(value, f"{path}.{key}" if path else str(key))
        elif isinstance(node, list):
            for index, value in enumerate(node):
                walk(value, f"{path}[{index}]")

    walk(dict(content), "")
    return found


def _check_claim(
    version: KnowledgeVersion, *, held: Mapping[str, KnowledgeVersion]
) -> list[InspectionFinding]:
    """Report a claim whose state transition or evidence does not hold up.

    Args:
        version: The statement.
        held: Every version available, by identifier.

    Returns:
        Findings for a state its parent's state could not become, and for an
        attestation naming a different claim.
    """
    if CLAIM_CONTENT_KEY not in version.content:
        return []
    try:
        claim = KnowledgeClaim.from_content(version.content)
    except KnowledgeError as error:
        return [
            InspectionFinding(
                code=InspectionCode.INVALID_IDENTITY,
                subject_id=version.version_id,
                detail="the stored claim cannot be read back",
                context={"error": str(error)},
            )
        ]

    found: list[InspectionFinding] = []
    found.extend(_check_orphans(claim, version_id=version.version_id))

    parent = held.get(version.parent_version) if version.parent_version else None
    if parent is None or CLAIM_CONTENT_KEY not in parent.content:
        return found
    try:
        before = KnowledgeClaim.from_content(parent.content)
    except KnowledgeError:
        return found
    if before.state is not claim.state and not before.state.may_become(claim.state):
        found.append(
            InspectionFinding(
                code=InspectionCode.CONTRADICTORY_STATE_TRANSITION,
                subject_id=version.version_id,
                detail="the claim moved between states its lifecycle does not permit",
                context={
                    "claim_id": claim.claim_id,
                    "from": before.state.value,
                    "to": claim.state.value,
                    "permitted": [
                        member.value for member in ClaimState if before.state.may_become(member)
                    ],
                },
            )
        )
    return found


def _check_orphans(claim: KnowledgeClaim, *, version_id: str) -> list[InspectionFinding]:
    """Report an attestation attached to a claim it does not name.

    Args:
        claim: The claim read out of the version.
        version_id: The version carrying it, for the finding's subject.

    Returns:
        One finding per mismatched attestation.
    """
    bound = [
        *claim.evidence,
        *(item.attestation for item in claim.counter_evidence),
    ]
    return [
        InspectionFinding(
            code=InspectionCode.ORPHANED_EVIDENCE,
            subject_id=version_id,
            detail="an attestation names a claim other than the one holding it",
            context={
                "claim_id": claim.claim_id,
                "attestation_claim_id": attestation.claim_id,
                "attestation_id": attestation.attestation_id,
            },
        )
        for attestation in bound
        if attestation.claim_id != claim.claim_id
    ]


def _check_relations(
    relations: Sequence[KnowledgeRelation], *, held: set[str]
) -> list[InspectionFinding]:
    """Report edges that cannot be what they say they are.

    Args:
        relations: The edges to inspect.
        held: The identifiers of every version supplied.

    Returns:
        Findings for a malformed identifier, an endpoint that is not held, a
        self-relation, and an edge that appears more than once.
    """
    found: list[InspectionFinding] = []
    seen: dict[str, int] = {}
    for relation in relations:
        relation_id = relation.relation_id
        seen[relation_id] = seen.get(relation_id, 0) + 1
        if not relation_id.startswith(RELATION_ID_PREFIX):
            found.append(
                InspectionFinding(
                    code=InspectionCode.INVALID_IDENTITY,
                    subject_id=relation_id,
                    detail=f"relation identifier does not carry the {RELATION_ID_PREFIX} prefix",
                    context={"expected_prefix": RELATION_ID_PREFIX},
                )
            )
        if relation.source_id == relation.target_id:
            found.append(
                InspectionFinding(
                    code=InspectionCode.FORBIDDEN_SELF_RELATION,
                    subject_id=relation_id,
                    detail=f"a {relation.kind.value} edge joins a node to itself",
                    context={"kind": relation.kind.value, "node_id": relation.source_id},
                )
            )
        if held:
            for role, endpoint in (("source", relation.source_id), ("target", relation.target_id)):
                if endpoint not in held:
                    found.append(
                        InspectionFinding(
                            code=InspectionCode.IMPOSSIBLE_RELATION,
                            subject_id=relation_id,
                            detail=f"the {role} endpoint is not held",
                            context={"kind": relation.kind.value, role: endpoint},
                        )
                    )
    found.extend(
        InspectionFinding(
            code=InspectionCode.DUPLICATE_RELATION,
            subject_id=relation_id,
            detail="the same edge appears more than once in the supplied set",
            context={"occurrences": count},
        )
        for relation_id, count in sorted(seen.items())
        if count > 1
    )
    return found
