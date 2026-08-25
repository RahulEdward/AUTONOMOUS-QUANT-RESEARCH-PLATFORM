"""Typed failures the memory engine raises.

Fifteen kinds. They are separated because the correct response to each differs,
and because one exception type for all fifteen would make a caller's typo
indistinguishable from a memory that quietly outlived its retention policy.

**The base class is not called ``MemoryError``.** That name is a Python builtin
raised when the interpreter runs out of RAM, and a package that shadowed it would
make ``except MemoryError`` catch a malformed memory record - or, far worse, make
a real out-of-memory condition look like a validation failure somebody could
retry. :class:`MemoryEngineError` costs one word and removes the ambiguity
permanently.

**A memory object cannot be built.** :class:`MemorySpecError`, raised at
construction: an item with no label, content JSON cannot represent, a negative
revision, a reference naming nothing. Raised where the value is built rather than
where it is stored, because a malformed object discovered at store time has
already been fingerprinted.

**Provenance is missing or was invented.** :class:`MemoryProvenanceError`. A
derived memory naming nothing it was derived from, a consolidated memory naming no
source memories, an ``UNKNOWN`` provenance carrying half a chain. Its own type
because a memory whose origin was lost is a memory nobody can check, and the
remedy is to say ``UNKNOWN`` explicitly rather than to guess.

**A scope is malformed or was widened.** :class:`MemoryScopeError`. A scope path
whose segments run from narrow to broad, a segment naming nothing, or an attempt
to read a memory recorded inside one experiment as though it were global. §5 of
this module's contract says a memory belonging to one experiment must not silently
become global memory; this is that sentence with a type behind it.

**A stored version was asked to change.** :class:`ImmutableMemoryError`. Its own
type because immutability is what makes the ledger worth reading, and because the
remedy is :meth:`~aqrp.memory.item.MemoryVersion.revise`, which the message names.

**An inference was asked to become an observation.** :class:`GroundingError`.
Raised when a memory's grounding would move to ``OBSERVED`` without an author and
a source saying what was observed. §2 of the contract says an inference must never
silently become an observation; this is where that is refused.

**A retention policy cannot be evaluated.** :class:`RetentionError`: a TTL policy
with no lifetime, a session-bound policy naming no session, a bounded-count policy
with no bound, or an expiry asked for without the state it is computed from.
Refused rather than defaulted, because a policy that silently became "permanent"
would look identical afterwards to one somebody chose.

**A consolidation was asked to conclude.** :class:`ConsolidationError`: a merge of
memories that are not explicitly identical, a promotion with no caller-supplied
content, a derived memory naming no sources. Consolidation moves records between
layers; §10 forbids it inventing anything on the way.

**The ledger was asked to forget.** :class:`LedgerError`: an event appended out of
sequence, an event that would overwrite a recorded one, or a removal. §17 says
historical ledger events are never rewritten.

**A query is not answerable.** :class:`MemoryQueryError`: an ordering field the
result set does not carry, a negative limit, a time range that ends before it
starts, a text match with an empty term. Refused rather than silently returning
nothing, because an empty result and an unanswerable question look identical to
the caller and mean opposite things.

**A relationship is malformed or contradicts a recorded one.**
:class:`MemoryRelationError`: a blank endpoint, a self-relation under a role that
forbids one, two links between the same pair whose roles cannot both hold, or a
cycle under a role declared acyclic. Nothing is repaired - §13 says so, and every
available repair invents a graph nobody recorded.

**Something is missing.** :class:`MemoryNotFoundError`, a subclass of the
platform's :class:`~aqrp.core.errors.NotFoundError` so a caller catching the
general kind still catches this.

**Something already exists with different content.**
:class:`DuplicateMemoryError`, a subclass of the platform's
:class:`~aqrp.core.errors.DuplicateRegistrationError`. Storing the *same* content
under the same identifier again is a no-op - identity is content-derived - and
only a collision with different content is reported.

**A snapshot cannot be taken or restored.** :class:`MemorySnapshotError`: a
selection naming an absent version, a document whose digest does not match its
contents, a restore into a store holding a conflicting version.

**Storage refused.** :class:`MemoryStorageError`, for a backing store that could
not read or write. Deliberately distinct from corruption: an unwritable directory
is an operational problem and a mismatched digest is a research problem.

**Something asked this module to think.**
:class:`ForbiddenCapabilityError`, raised by :mod:`aqrp.memory.guard`. Ranking,
relevance, semantic similarity, embedding, automatic classification, automatic
summarisation, deciding which of two conflicting memories is true, deciding what
to remember. The memory engine stores and recalls; it does not judge.

Every class derives from :class:`~aqrp.core.errors.PlatformError`, so each carries
a machine-readable ``code`` and JSON-serialisable ``context``.
"""

from __future__ import annotations

from aqrp.core.errors import DuplicateRegistrationError, NotFoundError, PlatformError

__all__ = [
    "ConsolidationError",
    "DuplicateMemoryError",
    "ForbiddenCapabilityError",
    "GroundingError",
    "ImmutableMemoryError",
    "LedgerError",
    "MemoryEngineError",
    "MemoryNotFoundError",
    "MemoryProvenanceError",
    "MemoryQueryError",
    "MemoryRelationError",
    "MemoryScopeError",
    "MemorySnapshotError",
    "MemorySpecError",
    "MemoryStorageError",
    "RetentionError",
]


class MemoryEngineError(PlatformError):
    """Base class for every failure originating in the memory engine.

    Named ``MemoryEngineError`` rather than ``MemoryError`` because the latter is
    a builtin the interpreter raises when it runs out of RAM. A package that
    shadowed it would let one ``except`` clause catch both an exhausted heap and a
    memory record with a blank label, which are not situations any caller responds
    to in the same way.
    """


class MemorySpecError(MemoryEngineError):
    """A memory object cannot be built from what was supplied.

    An item with an empty label, content containing something JSON cannot
    represent, a negative revision, a tag that is only whitespace, a reference
    with no target. Raised at construction so that a malformed object never
    reaches a digest - a fingerprint over a value that should not exist is an
    identifier for a thing nobody can explain.
    """


class MemoryProvenanceError(MemoryEngineError):
    """Provenance is absent, incomplete, or was asserted without support.

    Four situations reach here, and they share a type because they share a
    remedy - state what is actually known, and say ``UNKNOWN`` where nothing is:

    * ``DERIVED`` provenance naming nothing it was derived from. A memory
      consolidated out of other memories that does not name them is a claim with
      no origin, and §10 forbids the detachment happening silently.
    * ``CONSOLIDATED`` provenance naming no source memories.
    * ``IMPORTED`` provenance naming no source.
    * ``UNKNOWN`` provenance that nonetheless carries sources, references or a
      chain. ``UNKNOWN`` means *this is not known*; a half-populated one is a
      guess wearing the label for absence.
    """


class MemoryRelationError(MemoryEngineError):
    """A relationship is malformed, contradicts one already recorded, or closes a cycle.

    Four situations reach here, and they share a type because they share a
    remedy - the caller has to say what they actually meant:

    * A link with a blank endpoint, or one pointing at itself under a role that
      forbids it. A memory cannot be derived from itself or supersede itself, and
      a self-loop under those roles is a mistake rather than a claim.
    * Two links between the same endpoints whose roles cannot both hold - a pair
      recorded as both contradicting and bearing out, or as each superseding the
      other.
    * A cycle under a role declared acyclic by
      :attr:`~aqrp.memory.enums.ReferenceRole.is_acyclic`.
    * A link naming a role and a target kind that cannot go together.

    **Nothing is repaired.** §13 says never silently repair a relationship, and the
    reason is that every available repair - dropping the newest edge, dropping the
    weakest, breaking the cycle at an arbitrary point - produces a graph that
    describes something nobody recorded, and describes it convincingly.
    """


class MemoryScopeError(MemoryEngineError):
    """A scope is malformed, or a memory was asked to leave the one it was recorded in.

    A scope is an ordered path from broad to narrow, and three things are refused:
    a path whose segments run the other way, a segment naming nothing, and a
    segment of kind ``GLOBAL``, which names nothing by definition - global memory
    is the empty path.

    Widening is the substantive refusal. §5 of the contract says a memory
    belonging to one experiment must not silently become global memory, so
    inheritance is something a caller asks for by name and never something a
    lookup performs on a caller's behalf.
    """


class ImmutableMemoryError(MemoryEngineError):
    """A stored version was asked to change.

    Raised by a store asked to overwrite a version with different content, and by
    a removal that would erase history. The remedy is never to force the write; it
    is :meth:`~aqrp.memory.item.MemoryVersion.revise`, which produces a new version
    naming the one it follows and leaves the original exactly as it was, or
    :meth:`~aqrp.memory.item.MemoryVersion.retract`, which records that a memory
    was withdrawn without deleting what it said.
    """


class GroundingError(MemoryEngineError):
    """An inference was asked to become an observation.

    ``OBSERVED``, ``INFERRED``, ``REPORTED``, ``USER_SUPPLIED`` and
    ``SYSTEM_STATE`` record *how the platform came to hold* a memory, and they are
    the one field a later reader cannot reconstruct from anything else. Nothing in
    this package computes a grounding, and nothing upgrades one: a memory engine
    that could decide an inference had become an observation would be one whose
    observations mean nothing.
    """


class RetentionError(MemoryEngineError):
    """A retention policy cannot be built or cannot be evaluated.

    A ``TTL`` policy with no lifetime, a ``SESSION`` or ``RUN`` policy naming no
    session or run, a ``BOUNDED_COUNT`` or ``BOUNDED_SIZE`` policy with no bound,
    or an expiry asked for without the state it is computed from. Refused rather
    than defaulted: a policy that silently became "permanent" is indistinguishable
    afterwards from one somebody chose, and §14 requires expiry to be deterministic
    from the supplied policy and state.
    """


class ConsolidationError(MemoryEngineError):
    """A consolidation was asked to do more than move records between layers.

    A merge of memories that are not explicitly identical, a promotion with no
    caller-supplied content, a derived memory naming no source memories, or a
    consolidation of a memory the store does not hold. §10 lists what
    consolidation may do and what it may never do; everything it may never do
    reaches here.
    """


class LedgerError(MemoryEngineError):
    """The append-only ledger was asked to forget or to be rewritten.

    An event appended out of sequence, an event that would replace one already
    recorded, or a removal. §17 says historical ledger events are never rewritten,
    and a ledger that could be edited is a ledger with no evidential value at all -
    the one property it has is that nothing in it changed after the fact.
    """


class MemoryQueryError(MemoryEngineError):
    """A query cannot be answered as asked.

    A sort field the result set does not carry, a negative limit or offset, a time
    range that ends before it begins, an empty text term. Refused rather than
    quietly returning nothing, because an empty result set and an unanswerable
    question look identical to the caller and mean opposite things.
    """


class MemoryNotFoundError(NotFoundError, MemoryEngineError):
    """A requested memory, version, episode, event or snapshot is not held."""


class DuplicateMemoryError(DuplicateRegistrationError, MemoryEngineError):
    """An identifier is already held by an object with different content.

    Not raised when identical content is stored twice: identifiers here are
    derived from content, so a repeat store is a no-op by definition. This
    exception means two different things claim one identity, which is either a
    digest collision or - far more likely - an identifier that was constructed by
    hand rather than derived.
    """


class MemorySnapshotError(MemoryEngineError):
    """A snapshot could not be taken or restored.

    A selection naming a version the store does not hold, a document whose
    recorded digest does not match the contents it carries, or a restore that
    would put different content under an identifier the target store already
    holds. A snapshot exists to reproduce a state exactly; one that reproduced it
    approximately would be worse than none.
    """


class MemoryStorageError(MemoryEngineError):
    """A backing store could not complete an operation.

    An unwritable directory, a file that vanished between listing and reading, a
    document that could not be encoded. Deliberately distinct from corruption:
    this is operational, and a version whose digest does not match its content is
    a research problem.
    """


class ForbiddenCapabilityError(MemoryEngineError):
    """Something asked this module to think rather than to remember.

    Raised by :mod:`aqrp.memory.guard` when a caller asks for a ranking, a
    relevance score, a semantic or embedding-based recall, an automatic
    classification, an automatic summary, or a decision about which of two
    conflicting memories is correct. All of those are judgements, and this module
    holds what it was told and hands it back unchanged.
    """
