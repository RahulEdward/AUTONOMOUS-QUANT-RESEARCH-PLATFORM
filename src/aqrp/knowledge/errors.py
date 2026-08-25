"""Typed failures the knowledge base raises.

Ten kinds. They are separated because the correct response to each differs, and
because one exception type for all ten would make a caller's typo
indistinguishable from an archive that has lost an edge.

**A knowledge object cannot be built.** :class:`KnowledgeSpecError`, raised at
construction: an item with no label, content that JSON cannot represent, a
version whose revision is negative, an evidence reference naming no source. Raised
where the value is built rather than where it is stored, because a malformed
object discovered at store time has already been fingerprinted.

**Provenance is missing or was invented.** :class:`ProvenanceError`. Derived
knowledge that names nothing it was derived from, an imported item with no source,
an ``UNKNOWN`` provenance carrying half a chain, a chain whose stages run
backwards. Its own type because §4 of this module's contract is the one rule that
cannot be recovered from later: a claim whose origin was lost is a claim nobody
can check, and the remedy is to say ``UNKNOWN`` explicitly rather than to guess.

**A relationship cannot be recorded.** :class:`RelationError`. An endpoint that is
not in the store, a self-reference, an edge that would close a cycle in one of the
four relation kinds that must stay acyclic, or a second edge that contradicts one
already recorded. Nothing here repairs the graph; the offending path or pair is in
the context.

**A stored version was asked to change.** :class:`ImmutableKnowledgeError`. Its
own type because immutability is this module's central promise being enforced
rather than a programming mistake, and because the remedy is
:meth:`~aqrp.knowledge.item.KnowledgeVersion.revise`, which the message names.

**A label was asked to promote itself.** :class:`QualityLabelError`. Raised when a
quality label would move to ``VERIFIED`` without an author asserting it. §17 of
the contract says the knowledge base never promotes an item from unverified to
verified; this is that sentence with teeth.

**A query is not answerable.** :class:`KnowledgeQueryError`: an ordering field the
result set does not carry, a negative limit, a date range that ends before it
starts, a text match with an empty term. Refused rather than silently returning
nothing, because an empty result and an unanswerable question look identical to
the caller and mean opposite things.

**Something is missing.** :class:`KnowledgeNotFoundError`, a subclass of the
platform's :class:`~aqrp.core.errors.NotFoundError` so a caller catching the
general kind still catches this.

**Something already exists with different content.**
:class:`DuplicateKnowledgeError`, a subclass of the platform's
:class:`~aqrp.core.errors.DuplicateRegistrationError`. Storing the *same* content
under the same identifier again is a no-op - identity is content-derived - and only
a collision with different content is reported.

**A snapshot cannot be taken or restored.** :class:`SnapshotError`: a selection
naming an absent version, a document whose digest does not match its contents, a
restore into a store that already holds a conflicting version.

**Storage refused.** :class:`KnowledgeStorageError`, for a backing store that
could not read or write. Deliberately distinct from corruption: an unwritable
directory is an operational problem and a mismatched digest is a research problem.

**Something asked this module to conclude.**
:class:`ForbiddenCapabilityError`, raised by :mod:`aqrp.knowledge.guard`. Ranking,
scoring, semantic similarity, embedding, automatic tagging, automatic
summarisation, deciding which of two contradicting claims is true. The knowledge
base stores and retrieves; it does not judge.

Every class derives from :class:`~aqrp.core.errors.PlatformError`, so each carries
a machine-readable ``code`` and JSON-serialisable ``context``.
"""

from __future__ import annotations

from aqrp.core.errors import DuplicateRegistrationError, NotFoundError, PlatformError

__all__ = [
    "DuplicateKnowledgeError",
    "ForbiddenCapabilityError",
    "ImmutableKnowledgeError",
    "KnowledgeError",
    "KnowledgeNotFoundError",
    "KnowledgeQueryError",
    "KnowledgeSpecError",
    "KnowledgeStorageError",
    "ProvenanceError",
    "QualityLabelError",
    "RelationError",
    "SnapshotError",
]


class KnowledgeError(PlatformError):
    """Base class for every failure originating in the knowledge base."""


class KnowledgeSpecError(KnowledgeError):
    """A knowledge object cannot be built from what was supplied.

    An item with an empty label, content containing something JSON cannot
    represent, a negative revision, a tag that is only whitespace, an evidence
    reference with no source. Raised at construction so that a malformed object
    never reaches a digest - a fingerprint over a value that should not exist is
    an identifier for a thing nobody can explain.
    """


class ProvenanceError(KnowledgeError):
    """Provenance is absent, incomplete, or was asserted without support.

    Four situations reach here, and they share a type because they share a
    remedy - state what is actually known, and say ``UNKNOWN`` where nothing is:

    * ``DERIVED`` provenance naming nothing it was derived from. Derived knowledge
      detached from its source is a claim with no origin, and §4 forbids the
      detachment happening silently.
    * ``IMPORTED`` provenance naming no source document.
    * ``UNKNOWN`` provenance that nonetheless carries sources, artefacts or a
      chain. ``UNKNOWN`` means *this is not known*; a half-populated one is a
      guess wearing the label for absence.
    * A provenance chain whose stages run backwards. The chain is ordered
      ``SOURCE`` to ``ARTIFACT`` to ``OBSERVATION`` to ``FINDING`` to
      ``KNOWLEDGE_ITEM``, and a chain that goes the other way describes a
      derivation that did not happen.
    """


class RelationError(KnowledgeError):
    """A relationship cannot be recorded.

    An endpoint that is not held, an edge from a node to itself, an edge that
    would close a cycle in ``derived_from``, ``supersedes``, ``depends_on`` or
    ``produced_by``, or an edge whose kind contradicts one already recorded
    between the same pair. Nothing here repairs the graph: an edge silently
    dropped is indistinguishable afterwards from one nobody drew.
    """


class ImmutableKnowledgeError(KnowledgeError):
    """A stored version was asked to change.

    Raised by a store asked to overwrite a version with different content, and by
    a removal that would erase history. The remedy is never to force the write; it
    is :meth:`~aqrp.knowledge.item.KnowledgeVersion.revise`, which produces a new
    version naming the one it supersedes and leaves the original exactly as it
    was, or :meth:`~aqrp.knowledge.item.KnowledgeVersion.retract`, which records
    that a claim was withdrawn without deleting what it said.
    """


class QualityLabelError(KnowledgeError):
    """A validity label was asked to promote itself.

    ``VERIFIED``, ``DISPUTED`` and the rest are labels a person or a named process
    applies. Nothing in this package computes one, and nothing moves an item to
    ``VERIFIED`` on its own: a knowledge base that could decide its own claims
    were verified would be a knowledge base whose verified set means nothing.
    """


class KnowledgeQueryError(KnowledgeError):
    """A query cannot be answered as asked.

    A sort field the result set does not carry, a negative limit or offset, a date
    range that ends before it begins, an empty text term. Refused rather than
    quietly returning nothing, because an empty result set and an unanswerable
    question look identical to the caller and mean opposite things.
    """


class KnowledgeNotFoundError(NotFoundError, KnowledgeError):
    """A requested item, version, relation, collection or snapshot is not held."""


class DuplicateKnowledgeError(DuplicateRegistrationError, KnowledgeError):
    """An identifier is already held by an object with different content.

    Not raised when identical content is stored twice: identifiers here are
    derived from content, so a repeat store is a no-op by definition. This
    exception means two different things claim one identity, which is either a
    digest collision or - far more likely - an identifier that was constructed by
    hand rather than derived.
    """


class SnapshotError(KnowledgeError):
    """A snapshot could not be taken or restored.

    A selection naming a version the store does not hold, a document whose
    recorded digest does not match the contents it carries, or a restore that
    would put different content under an identifier the target store already
    holds. A snapshot exists to reproduce a state exactly; one that reproduced it
    approximately would be worse than none.
    """


class KnowledgeStorageError(KnowledgeError):
    """A backing store could not complete an operation.

    An unwritable directory, a file that vanished between listing and reading, a
    document that could not be encoded. Deliberately distinct from corruption:
    this is operational, and a version whose digest does not match its content is
    a research problem.
    """


class ForbiddenCapabilityError(KnowledgeError):
    """Something asked this module to conclude rather than to store.

    Raised by :mod:`aqrp.knowledge.guard` when a caller asks for a ranking, a
    relevance score, a semantic or embedding-based search, an automatic tag, an
    automatic summary, or a decision about which of two contradicting claims is
    correct. All of those are judgements, and this module holds evidence rather
    than forming opinions about it.
    """
