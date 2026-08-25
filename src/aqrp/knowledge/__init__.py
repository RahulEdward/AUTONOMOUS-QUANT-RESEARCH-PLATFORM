"""Module 025 - Knowledge base.

**Module 025 stores knowledge; it does not conclude anything.**

That sentence is the package. Everything below it is a consequence.

Scope
    Deterministic, provenance-first storage and retrieval for what a research
    programme has learned: observations, results, hypotheses, assumptions,
    decisions, definitions, methodology, limitations and citations. Negative
    results are first-class here - they are the majority of what a research
    programme learns, and discarding them is how a firm pays repeatedly for the
    same lesson.

What it does
    Keeps eight kinds of knowledge apart rather than collapsing them into text.
    Derives every identifier from content, with no clock anywhere in one. Makes a
    version immutable and an update a new version. Records where each claim came
    from, refuses derived knowledge detached from its source, and says ``UNKNOWN``
    where nothing is known rather than guessing. Holds an explicit relation graph
    with dangling edges, self-references, cycles and self-contradicting edge pairs
    refused. Represents a contradiction between two claims as a contradiction.
    Stores evidence. Answers exact, structural, deterministically ordered queries.
    Takes snapshots that restore without changing an identity, and round-trips
    through canonical JSON.

What it does not do
    It does not rank, score or compute relevance. It does not embed anything, run
    a vector search, compare two claims semantically or measure similarity. It
    does not decide which of two contradicting claims is correct, compute a truth
    score or weigh evidence. It does not tag or summarise on an author's behalf.
    It does not promote a claim from unverified to verified. It does not generate
    a hypothesis, a conclusion, a research plan, a strategy or a parameter set. It
    does not optimise, search, select, fit a model or run an autonomous loop. And
    it never erases a knowledge record because the record turned out to be wrong.

    Those refusals are enforced by :mod:`aqrp.knowledge.guard`, which checks a
    quality label on every write, checks knowledge content is data, checks a query
    orders by fields the record carries, and checks this package's own public
    surface for a name that claims a capability it must not have.

Where a judgement belongs
    With whoever produced the evidence. The knowledge base holds both sides of a
    disagreement, both provenances and both bodies of evidence, and makes the
    disagreement visible; the research layer decides. A store that could decide
    would be a store whose "verified" set means nothing, because nobody could say
    who verified it.

Boundary
    Layer: **application**.
    It imports **no application package at all** - not :mod:`aqrp.experiments`,
    not :mod:`aqrp.research`, not :mod:`aqrp.ml`, not the evaluation layers
    beneath them. Every reference to another module's work is an opaque
    identifier, which is what §12 of the module's contract asks for and what keeps
    a storage layer from acquiring the ability to run the research it is meant to
    be a neutral record of. See the ``knowledge-stores-and-does-not-conclude``
    boundary in ``architecture.yaml`` and
    ``docs/adr/0035-knowledge-is-stored-and-not-concluded.md``.

See ``docs/KNOWLEDGE.md`` for the full account and ``docs/ROADMAP.md`` for this
module's dependencies, deliverables and completion criteria.
"""

from __future__ import annotations

from aqrp.knowledge.attestation import KnowledgeAttestation, KnowledgeCounterEvidence
from aqrp.knowledge.cache import (
    DEFAULT_CACHE_CAPACITY,
    KnowledgeQueryCache,
    content_stamp,
)
from aqrp.knowledge.claim import CLAIM_CONTENT_KEY, KnowledgeClaim
from aqrp.knowledge.collection import KnowledgeCollection
from aqrp.knowledge.conflicts import KnowledgeConflict, detect_conflicts
from aqrp.knowledge.document import (
    DOCUMENT_KEYS,
    dumps_knowledge,
    export_knowledge,
    import_knowledge,
    loads_knowledge,
    read_knowledge,
    write_knowledge,
)
from aqrp.knowledge.enums import (
    ActorKind,
    ClaimState,
    ConflictState,
    EvidenceKind,
    EvidenceStance,
    KnowledgeAssurance,
    KnowledgeQuality,
    KnowledgeStatus,
    KnowledgeType,
    ProvenanceOrigin,
    ProvenanceStage,
    RelationKind,
    SortDirection,
    SortField,
    SourceKind,
    TextMatch,
)
from aqrp.knowledge.errors import (
    DuplicateKnowledgeError,
    ForbiddenCapabilityError,
    ImmutableKnowledgeError,
    KnowledgeError,
    KnowledgeNotFoundError,
    KnowledgeQueryError,
    KnowledgeSpecError,
    KnowledgeStorageError,
    ProvenanceError,
    QualityLabelError,
    RelationError,
    SnapshotError,
)
from aqrp.knowledge.evidence import KnowledgeEvidence
from aqrp.knowledge.guard import (
    FORBIDDEN_CAPABILITIES,
    FORBIDDEN_NAME_FRAGMENTS,
    JUDGEMENT_LAYER,
    check_assurance_is_not_ordered,
    check_content_is_data,
    check_ordering_is_declared,
    check_quality_label,
    verify_no_search_surface,
)
from aqrp.knowledge.identity import (
    KNOWLEDGE_ENGINE_VERSION,
    KNOWLEDGE_SCHEMA_VERSION,
    SUPPORTED_SCHEMA_VERSIONS,
    attestation_identity,
    claim_identity,
    collection_identity,
    content_digest,
    duplicate_key,
    evidence_identity,
    item_identity,
    normalise_label,
    provenance_identity,
    reference_identity,
    relation_identity,
    snapshot_identity,
    source_identity,
    version_identity,
)
from aqrp.knowledge.index import KnowledgeIndex
from aqrp.knowledge.inspection import (
    InspectionCode,
    InspectionFinding,
    KnowledgeInspection,
    inspect_knowledge,
)
from aqrp.knowledge.item import KnowledgeItem, KnowledgeVersion
from aqrp.knowledge.provenance import KnowledgeProvenance, ProvenanceLink
from aqrp.knowledge.query import (
    KnowledgeFilter,
    KnowledgeQuery,
    KnowledgeResult,
    RelationCriterion,
    TextCriterion,
    apply_order,
    latest_by_item,
)
from aqrp.knowledge.relations import KnowledgeRelation, KnowledgeRelationGraph
from aqrp.knowledge.retrieval import (
    DEFAULT_ORDER,
    find_by_kind,
    find_by_relation,
    find_by_source,
    find_by_state,
    find_by_status,
    find_by_subject,
    find_by_validity,
    get,
    get_version,
    retrieve_snapshot,
)
from aqrp.knowledge.snapshot import KnowledgeSnapshot
from aqrp.knowledge.source import KnowledgeReference, KnowledgeSource
from aqrp.knowledge.statements import (
    KnowledgeDefinition,
    KnowledgeFinding,
    KnowledgeLimitation,
    KnowledgeMethod,
    KnowledgeObservation,
    KnowledgeStatement,
)
from aqrp.knowledge.store import (
    FilesystemKnowledgeStore,
    InMemoryKnowledgeStore,
    KnowledgeStore,
    register_versions,
)
from aqrp.knowledge.validity import TemporalValidity

__all__ = [
    "CLAIM_CONTENT_KEY",
    "DEFAULT_CACHE_CAPACITY",
    "DEFAULT_ORDER",
    "DOCUMENT_KEYS",
    "FORBIDDEN_CAPABILITIES",
    "FORBIDDEN_NAME_FRAGMENTS",
    "JUDGEMENT_LAYER",
    "KNOWLEDGE_ENGINE_VERSION",
    "KNOWLEDGE_SCHEMA_VERSION",
    "SUPPORTED_SCHEMA_VERSIONS",
    "ActorKind",
    "ClaimState",
    "ConflictState",
    "DuplicateKnowledgeError",
    "EvidenceKind",
    "EvidenceStance",
    "FilesystemKnowledgeStore",
    "ForbiddenCapabilityError",
    "ImmutableKnowledgeError",
    "InMemoryKnowledgeStore",
    "InspectionCode",
    "InspectionFinding",
    "KnowledgeAssurance",
    "KnowledgeAttestation",
    "KnowledgeClaim",
    "KnowledgeCollection",
    "KnowledgeConflict",
    "KnowledgeCounterEvidence",
    "KnowledgeDefinition",
    "KnowledgeError",
    "KnowledgeEvidence",
    "KnowledgeFilter",
    "KnowledgeFinding",
    "KnowledgeIndex",
    "KnowledgeInspection",
    "KnowledgeItem",
    "KnowledgeLimitation",
    "KnowledgeMethod",
    "KnowledgeNotFoundError",
    "KnowledgeObservation",
    "KnowledgeProvenance",
    "KnowledgeQuality",
    "KnowledgeQuery",
    "KnowledgeQueryCache",
    "KnowledgeQueryError",
    "KnowledgeReference",
    "KnowledgeRelation",
    "KnowledgeRelationGraph",
    "KnowledgeResult",
    "KnowledgeSnapshot",
    "KnowledgeSource",
    "KnowledgeSpecError",
    "KnowledgeStatement",
    "KnowledgeStatus",
    "KnowledgeStorageError",
    "KnowledgeStore",
    "KnowledgeType",
    "KnowledgeVersion",
    "ProvenanceError",
    "ProvenanceLink",
    "ProvenanceOrigin",
    "ProvenanceStage",
    "QualityLabelError",
    "RelationCriterion",
    "RelationError",
    "RelationKind",
    "SnapshotError",
    "SortDirection",
    "SortField",
    "SourceKind",
    "TemporalValidity",
    "TextCriterion",
    "TextMatch",
    "apply_order",
    "attestation_identity",
    "check_assurance_is_not_ordered",
    "check_content_is_data",
    "check_ordering_is_declared",
    "check_quality_label",
    "claim_identity",
    "collection_identity",
    "content_digest",
    "content_stamp",
    "detect_conflicts",
    "dumps_knowledge",
    "duplicate_key",
    "evidence_identity",
    "export_knowledge",
    "find_by_kind",
    "find_by_relation",
    "find_by_source",
    "find_by_state",
    "find_by_status",
    "find_by_subject",
    "find_by_validity",
    "get",
    "get_version",
    "import_knowledge",
    "inspect_knowledge",
    "item_identity",
    "latest_by_item",
    "loads_knowledge",
    "normalise_label",
    "provenance_identity",
    "read_knowledge",
    "reference_identity",
    "register_versions",
    "relation_identity",
    "retrieve_snapshot",
    "snapshot_identity",
    "source_identity",
    "verify_no_search_surface",
    "version_identity",
    "write_knowledge",
]
