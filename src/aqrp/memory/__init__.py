"""Module 026 - Memory engine.

**Module 026 remembers and recalls; it does not decide anything.**

That sentence is the package. Everything below it is a consequence.

Scope
    A persistent, provenance-aware layer for what an autonomous research programme
    needs to carry across runs: what is being worked on now, what happened during a
    run, what was learned, what was decided, what failed, what worked, what was ruled
    out, what limits were found, what is still unresolved, and what the system's own
    state was. Sixteen kinds of memory kept apart rather than flattened into notes,
    with the epistemic question - *how did the platform come to hold this?* -
    answered separately, because the content of an observed failure and an inferred
    failure can be word for word identical.

How it differs from Module 025
    The knowledge base stores what a research programme **knows**. The memory engine
    stores what it **has been through**. A knowledge item is a claim somebody is
    prepared to stand behind; a memory is a record that something happened, was
    tried, was decided or was left open - including the ones that never become
    knowledge, which are the majority. Memory is scoped, bounded, expiring and
    episodic; knowledge is none of those things. Memory *consolidates into*
    knowledge through :mod:`aqrp.memory.knowledge_link`, and the edge runs one way
    only.

What it does
    Derives every identifier from content, with no clock, no random token, no process
    identifier and no hostname in any of them. Makes a recording immutable and an
    update a new version. Records where each memory came from, and refuses a derived
    memory detached from its sources. Holds scopes as ordered paths so that a memory
    recorded inside one experiment never silently becomes global memory. Bounds
    working memory and evicts deterministically from a priority and a sequence the
    caller declared. Expires from a policy and a state the caller supplies, and marks
    the result ``EXPIRED`` rather than deleting it. Consolidates by five explicit
    operations that move records between layers and invent nothing. Keeps an
    append-only ledger of ten lifecycle events, recalls included. Answers exact,
    structural, deterministically ordered retrieval, and records each recall as a
    citable :class:`~aqrp.memory.retrieval.MemoryRecall` whose identity carries the
    order it answered in. Holds relationships as first-class edges with
    content-derived identities, refusing blank endpoints, forbidden self-relations,
    incompatible duplicate edges and cycles under the six roles that run one way -
    and repairing none of them. Assembles contexts that record what was left out and
    why. Snapshots and round-trips through canonical JSON.

What it does not do
    It does not rank, score or compute relevance. It does not embed anything, run a
    vector search, compare two memories semantically or measure similarity. It does
    not classify a memory by reading it, summarise one, draw a lesson from an
    episode, or close a question. It does not decide which of two conflicting
    memories is correct, compute a confidence, or weigh evidence. It does not decide
    what to remember or what to forget. It does not turn an inference into an
    observation. It does not infer profitability or general validity from a success
    memory. It does not read the rejections and return the survivors, which is
    selection performed backwards. It does not count recurrences for itself or turn a
    repeated failure into a rule. It does not infer that two memories contradict,
    confirm or caused one another - an edge exists because somebody recorded it. It
    does not generate a hypothesis, a research plan, a strategy or a parameter set;
    does not optimise, search, select or fit; and does not run an autonomous loop.

    Those refusals are enforced by :mod:`aqrp.memory.guard`, which checks a grounding
    on every write, checks that a stored memory declares its own type, checks memory
    content is data, checks a retrieval orders by fields the record carries, and
    checks this package's own public surface for a name that claims a capability it
    must not have.

Where a judgement belongs
    With whoever produced the memory. This layer holds both sides of a
    disagreement, both provenances and both contexts, and makes the disagreement
    visible; the research or agent layer decides. A memory engine that could decide
    would be one whose observations mean nothing, because nobody could say who
    observed them.

Boundary
    Layer: **application**.
    It imports exactly one application package - :mod:`aqrp.knowledge`, Module 025,
    which it depends on - and that import lives in a single file,
    :mod:`aqrp.memory.knowledge_link`, so the whole dependency is auditable by
    reading one module. Every other reference to another module's work is an opaque
    identifier. See the ``memory-remembers-and-does-not-decide`` boundary in
    ``architecture.yaml`` and
    ``docs/adr/0036-memory-remembers-and-does-not-decide.md``.

Two contract revisions
    A bare ``§n`` in this package refers to the original Module 026 contract. A
    ``rev. §n`` refers to the revised memory-engine contract of 2026-08-24, against
    which the module was extended - five memory types, five relationship roles and
    an alias, a rejection vocabulary, two identity registers, three contract value
    objects and two structured records. The two revisions number their clauses
    differently, so the prefix is the only way to tell which one a sentence means.
    Recorded in
    ``docs/adr/0037-the-memory-engine-vocabulary-is-extended-not-replaced.md``.

See ``docs/MEMORY.md`` for the full account and ``docs/ROADMAP.md`` for this
module's dependencies, deliverables and completion criteria.
"""

from __future__ import annotations

from aqrp.memory.cache import MemoryQueryCache, content_stamp
from aqrp.memory.conflicts import MemoryConflict, collect_conflicts
from aqrp.memory.consolidation import ConsolidationOutcome, MemoryConsolidator
from aqrp.memory.context import (
    ExcludedMemory,
    MemoryContext,
    assemble_context,
)
from aqrp.memory.document import (
    dumps_memory,
    export_memory,
    import_memory,
    loads_memory,
    read_memory,
    write_memory,
)
from aqrp.memory.enums import (
    ActorKind,
    ConflictState,
    ConsolidationKind,
    EpisodeEventKind,
    ExclusionReason,
    MemoryEventKind,
    MemoryGrounding,
    MemoryPriority,
    MemoryScopeKind,
    MemorySortField,
    MemoryStatus,
    MemoryType,
    ProvenanceOrigin,
    QuestionStatus,
    ReferenceKind,
    ReferenceRole,
    RejectionKind,
    RetentionKind,
    SortDirection,
    SourceKind,
    TextMatch,
)
from aqrp.memory.episode import EpisodeEvent, MemoryEpisode
from aqrp.memory.errors import (
    ConsolidationError,
    DuplicateMemoryError,
    ForbiddenCapabilityError,
    GroundingError,
    ImmutableMemoryError,
    LedgerError,
    MemoryEngineError,
    MemoryNotFoundError,
    MemoryProvenanceError,
    MemoryQueryError,
    MemoryRelationError,
    MemoryScopeError,
    MemorySnapshotError,
    MemorySpecError,
    MemoryStorageError,
    RetentionError,
)
from aqrp.memory.guard import (
    FORBIDDEN_CAPABILITIES,
    FORBIDDEN_NAME_FRAGMENTS,
    JUDGEMENT_LAYER,
    PERMITTED_NAMES,
    check_classification_is_declared,
    check_content_is_data,
    check_grounding,
    check_ordering_is_declared,
    verify_no_inference_surface,
)
from aqrp.memory.identity import (
    LINK_ID_PREFIX,
    MEMORY_ENGINE_VERSION,
    MEMORY_SCHEMA_VERSION,
    RECALL_ID_PREFIX,
    SUPPORTED_SCHEMA_VERSIONS,
    MemoryIdentity,
    conflict_identity,
    content_digest,
    context_identity,
    duplicate_key,
    episode_identity,
    event_identity,
    item_identity,
    ledger_event_identity,
    link_identity,
    normalise_label,
    policy_identity,
    provenance_identity,
    recall_identity,
    reference_identity,
    retention_identity,
    snapshot_identity,
    source_identity,
    version_identity,
)
from aqrp.memory.index import MemoryIndex
from aqrp.memory.item import MemoryAnnotation, MemoryItem, MemoryVersion
from aqrp.memory.knowledge_link import KnowledgeRef, knowledge_source, promote_to_knowledge
from aqrp.memory.ledger import MemoryEvent, MemoryLedger
from aqrp.memory.policy import (
    DEFAULT_CACHE_CAPACITY,
    DEFAULT_WORKING_CAPACITY,
    MemoryPolicy,
)
from aqrp.memory.provenance import MemoryProvenance
from aqrp.memory.query import (
    MemoryFilter,
    MemoryQuery,
    MemoryResult,
    ReferenceCriterion,
    TextCriterion,
    apply_order,
    latest_by_item,
)
from aqrp.memory.records import (
    DecisionRecord,
    ExperienceRecord,
    FailureRecord,
    LessonRecord,
    QuestionRecord,
    RejectionRecord,
    SuccessRecord,
)
from aqrp.memory.relations import (
    INCOMPATIBLE_ROLE_PAIRS,
    MemoryLink,
    check_links_acyclic,
    check_no_conflicting_links,
    collect_link_conflicts,
)
from aqrp.memory.retention import (
    BoundedCandidate,
    MemoryRetentionPolicy,
    RetentionDecision,
    RetentionState,
    eviction_key,
    plan_bounded_expiry,
)
from aqrp.memory.retrieval import DEFAULT_ORDER, MemoryRecall, MemoryRetrieval
from aqrp.memory.scope import SCOPE_SEPARATOR, MemoryScope, ScopeSegment
from aqrp.memory.snapshot import MemorySnapshot
from aqrp.memory.source import MemoryReference, MemorySource
from aqrp.memory.store import (
    FilesystemMemoryStore,
    InProcessMemoryStore,
    MemoryStore,
    register_versions,
)
from aqrp.memory.working import WorkingMemory

__all__ = [
    "DEFAULT_CACHE_CAPACITY",
    "DEFAULT_ORDER",
    "DEFAULT_WORKING_CAPACITY",
    "FORBIDDEN_CAPABILITIES",
    "FORBIDDEN_NAME_FRAGMENTS",
    "INCOMPATIBLE_ROLE_PAIRS",
    "JUDGEMENT_LAYER",
    "LINK_ID_PREFIX",
    "MEMORY_ENGINE_VERSION",
    "MEMORY_SCHEMA_VERSION",
    "PERMITTED_NAMES",
    "RECALL_ID_PREFIX",
    "SCOPE_SEPARATOR",
    "SUPPORTED_SCHEMA_VERSIONS",
    "ActorKind",
    "BoundedCandidate",
    "ConflictState",
    "ConsolidationError",
    "ConsolidationKind",
    "ConsolidationOutcome",
    "DecisionRecord",
    "DuplicateMemoryError",
    "EpisodeEvent",
    "EpisodeEventKind",
    "ExcludedMemory",
    "ExclusionReason",
    "ExperienceRecord",
    "FailureRecord",
    "FilesystemMemoryStore",
    "ForbiddenCapabilityError",
    "GroundingError",
    "ImmutableMemoryError",
    "InProcessMemoryStore",
    "KnowledgeRef",
    "LedgerError",
    "LessonRecord",
    "MemoryAnnotation",
    "MemoryConflict",
    "MemoryConsolidator",
    "MemoryContext",
    "MemoryEngineError",
    "MemoryEpisode",
    "MemoryEvent",
    "MemoryEventKind",
    "MemoryFilter",
    "MemoryGrounding",
    "MemoryIdentity",
    "MemoryIndex",
    "MemoryItem",
    "MemoryLedger",
    "MemoryLink",
    "MemoryNotFoundError",
    "MemoryPolicy",
    "MemoryPriority",
    "MemoryProvenance",
    "MemoryProvenanceError",
    "MemoryQuery",
    "MemoryQueryCache",
    "MemoryQueryError",
    "MemoryRecall",
    "MemoryReference",
    "MemoryRelationError",
    "MemoryResult",
    "MemoryRetentionPolicy",
    "MemoryRetrieval",
    "MemoryScope",
    "MemoryScopeError",
    "MemoryScopeKind",
    "MemorySnapshot",
    "MemorySnapshotError",
    "MemorySortField",
    "MemorySource",
    "MemorySpecError",
    "MemoryStatus",
    "MemoryStorageError",
    "MemoryStore",
    "MemoryType",
    "MemoryVersion",
    "ProvenanceOrigin",
    "QuestionRecord",
    "QuestionStatus",
    "ReferenceCriterion",
    "ReferenceKind",
    "ReferenceRole",
    "RejectionKind",
    "RejectionRecord",
    "RetentionDecision",
    "RetentionError",
    "RetentionKind",
    "RetentionState",
    "ScopeSegment",
    "SortDirection",
    "SourceKind",
    "SuccessRecord",
    "TextCriterion",
    "TextMatch",
    "WorkingMemory",
    "apply_order",
    "assemble_context",
    "check_classification_is_declared",
    "check_content_is_data",
    "check_grounding",
    "check_links_acyclic",
    "check_no_conflicting_links",
    "check_ordering_is_declared",
    "collect_conflicts",
    "collect_link_conflicts",
    "conflict_identity",
    "content_digest",
    "content_stamp",
    "context_identity",
    "dumps_memory",
    "duplicate_key",
    "episode_identity",
    "event_identity",
    "eviction_key",
    "export_memory",
    "import_memory",
    "item_identity",
    "knowledge_source",
    "latest_by_item",
    "ledger_event_identity",
    "link_identity",
    "loads_memory",
    "normalise_label",
    "plan_bounded_expiry",
    "policy_identity",
    "promote_to_knowledge",
    "provenance_identity",
    "read_memory",
    "recall_identity",
    "reference_identity",
    "register_versions",
    "retention_identity",
    "snapshot_identity",
    "source_identity",
    "verify_no_inference_surface",
    "version_identity",
    "write_memory",
]
