"""Which memory this is, derived from its content alone.

Every identifier in this module is a digest of the thing it names. Nothing else
goes in - not the clock, not a random token, not the process that wrote it, not
the machine it was written on. §6 of this module's contract states the rule
directly and lists the four things an identifier must never depend on: current
time, random UUIDs, process ID, machine hostname. None of them is reachable from
here.

**Thirteen registers, each answering a question somebody actually asks.**

``MemoryItemId`` - "which memory?" The type, the normalised label, the scope path
and the episode it belongs to. Deliberately coarse: every version of one memory
shares it, which is what makes "how did this memory change?" a lookup rather than
a search, and what §6 means by *two identical memories must resolve to the same
logical identity*. Prefix ``mi-``.

``MemoryVersionId`` - "which recording of it?" The item, the content fingerprint,
the provenance fingerprint, the retention fingerprint, the grounding, the parent,
the revision, the status, the priority, the declared sequence, the author and the
annotations. Change any of them and there is a new version, never an edited one.
Prefix ``mv-``.

``MemoryEpisodeId`` - "which bounded sequence?" The kind, the normalised label,
the scope and the caller's origin key. **The events are not in it**, which is the
one identity decision in this module that needed thinking about: an episode
accumulates events, and an identifier that changed on every append would make the
``episode_id`` on a memory recorded at the start point at nothing by the end.
Prefix ``me-``.

``MemoryEventId`` - "which moment inside it?" The episode, the kind, the caller's
ordinal, the reference and the detail. Prefix ``mo-``.

``MemorySourceId`` - "where did this come from?" The kind, the identifier the
producing module minted, its version and the locator. Prefix ``ms-``.

``MemoryReferenceId`` - "what does it point at, and what does it say about it?"
The kind, the role, the target, the locator and the detail. Prefix ``mf-``.

``MemoryProvenanceId`` - "how did it get here?" The origin and everything it
names. Prefix ``mp-``.

``RetentionPolicyId`` - "how long is it kept?" The kind, the bound and the
lifecycle reference. In the version identity, because a memory kept forever and
the same memory kept for an hour are two different records of two different
intentions. Prefix ``mt-``.

``MemoryPolicyId`` - "under what rules?" The working-memory capacity, the default
retention, the eviction ordering and the schema. §22 requires a snapshot to
capture the policy version, and this is what it captures. Prefix ``mg-``.

``MemoryContextId`` - "which assembled context?" What was included, what was
excluded and why, the selection policy and the snapshot fingerprint. Prefix
``mx-``.

``MemoryLedgerEventId`` - "which lifecycle event?" The kind, the memory, the two
versions, the reason, the provenance and the append position. Prefix ``ml-``.

``MemorySnapshotId`` - "which state?" The schema, the engine version and the
digest of every document in the snapshot. §22 requires the same logical memory
state to produce the same snapshot fingerprint, and it does because nothing
time-varying reaches it. Prefix ``mk-``.

``MemoryConflictId`` - "which recorded disagreement?" The two versions, sorted,
and the role that links them. Prefix ``mc-``.

**Time is metadata everywhere and identity nowhere.** Versions carry timestamps
because a reader wants to know a memory is four years old, and a query can filter
on a range. No timestamp reaches a digest, so an identifier can be computed before
the thing it names is stored - which is exactly when a caller needs it, to ask
whether the memory is already held.

**The declared sequence is not a clock.** ``sequence`` is a counter the *caller*
maintains, and it is in the version identity for a reason worth stating: two
recordings of the same content at two different points in a session are two
recordings, and a store that collapsed them would lose the fact that the same
observation was made twice. It is the caller's ordinal, it is reproducible from
the caller's own record of what it did, and a caller who does not use it leaves it
at zero and gets identical identifiers - which is exactly §6's promise.

**A digest never covers free-form metadata.** Metadata annotates a record; it is
not what the record *is*. Tags are the one deliberate exception, for the same
reason Module 025 gives: a version here is immutable by contract, so the only
alternative to putting them in the identity would be a store that edits a stored
version in place when somebody re-files it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from aqrp.core.errors import SerializationError
from aqrp.memory.errors import MemorySpecError
from aqrp.utils.hashing import canonical_json, hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = [
    "CONFLICT_ID_PREFIX",
    "CONTEXT_ID_PREFIX",
    "EPISODE_ID_PREFIX",
    "EVENT_ID_PREFIX",
    "ITEM_ID_PREFIX",
    "LEDGER_ID_PREFIX",
    "LINK_ID_PREFIX",
    "MEMORY_ENGINE_VERSION",
    "MEMORY_SCHEMA_VERSION",
    "POLICY_ID_PREFIX",
    "PROVENANCE_ID_PREFIX",
    "RECALL_ID_PREFIX",
    "REFERENCE_ID_PREFIX",
    "RETENTION_ID_PREFIX",
    "SNAPSHOT_ID_PREFIX",
    "SOURCE_ID_PREFIX",
    "SUPPORTED_SCHEMA_VERSIONS",
    "VERSION_ID_PREFIX",
    "canonical_payload",
    "conflict_identity",
    "content_digest",
    "context_identity",
    "duplicate_key",
    "episode_identity",
    "event_identity",
    "item_identity",
    "ledger_event_identity",
    "link_identity",
    "normalise_label",
    "policy_identity",
    "provenance_identity",
    "recall_identity",
    "reference_identity",
    "retention_identity",
    "snapshot_identity",
    "source_identity",
    "version_identity",
]

#: The memory layer's own version. Bumped when a change to this package could
#: alter the identifier an unchanged input derives - a change to what a digest
#: covers, or to how a payload is canonicalised. It is inside every identifier, so
#: memory written by a different build of this layer is never silently mistaken for
#: memory written by this one. A change that alters only rendering does not bump it.
MEMORY_ENGINE_VERSION: Final[str] = "1.0.0"

#: The schema version stamped on every serialised memory document, and folded into
#: every identifier because §6 asks for the schema version to be part of identity.
#: Readers five years from now know which shape they are holding, and a document
#: written under a version this build does not know is refused rather than guessed
#: at.
MEMORY_SCHEMA_VERSION: Final[str] = "1.0.0"

#: Every schema version this build can read. A single entry today; the tuple exists
#: so adding a version is an edit to data rather than to logic.
SUPPORTED_SCHEMA_VERSIONS: Final[tuple[str, ...]] = (MEMORY_SCHEMA_VERSION,)

#: Prefix on every logical-memory identifier.
ITEM_ID_PREFIX: Final[str] = "mi-"

#: Prefix on every memory-version identifier.
VERSION_ID_PREFIX: Final[str] = "mv-"

#: Prefix on every episode identifier.
EPISODE_ID_PREFIX: Final[str] = "me-"

#: Prefix on every episode-event identifier.
EVENT_ID_PREFIX: Final[str] = "mo-"

#: Prefix on every source identifier.
SOURCE_ID_PREFIX: Final[str] = "ms-"

#: Prefix on every reference identifier.
REFERENCE_ID_PREFIX: Final[str] = "mf-"

#: Prefix on every provenance identifier.
PROVENANCE_ID_PREFIX: Final[str] = "mp-"

#: Prefix on every retention-policy identifier.
RETENTION_ID_PREFIX: Final[str] = "mt-"

#: Prefix on every memory-policy identifier.
POLICY_ID_PREFIX: Final[str] = "mg-"

#: Prefix on every assembled-context identifier.
CONTEXT_ID_PREFIX: Final[str] = "mx-"

#: Prefix on every ledger-event identifier.
LEDGER_ID_PREFIX: Final[str] = "ml-"

#: Prefix on every snapshot identifier.
SNAPSHOT_ID_PREFIX: Final[str] = "mk-"

#: Prefix on every recorded-conflict identifier.
CONFLICT_ID_PREFIX: Final[str] = "mc-"

#: Prefix on every relationship identifier. A link is a first-class record with a
#: content-derived identity of its own, which is what lets the same relationship
#: recorded twice be recognised as one edge rather than stored as two.
LINK_ID_PREFIX: Final[str] = "mn-"

#: Prefix on every recall identifier. Folded from the question and the answer
#: together, so the same query returning a different set is a different recall.
RECALL_ID_PREFIX: Final[str] = "mr-"


def canonical_payload(value: Any, *, field: str = "payload") -> Any:
    """Return a value proven to be canonically serialisable.

    Every payload this package fingerprints passes through here first. The check
    is a real serialisation rather than a type inspection, because the failure it
    prevents is subtle: an object JSON cannot represent would otherwise be rendered
    by its ``repr``, which frequently embeds a memory address, which would make the
    identifier depend on where the object happened to live in RAM. That memory
    would look perfectly normal and would never reproduce.

    It is also the first half of §23's rule that nothing executable is ever
    deserialised. Content that survives this check is data - strings, numbers,
    booleans, nulls, lists and mappings - and a callable, a code object or an
    instance carrying ``__reduce__`` never gets past it. See
    :func:`aqrp.memory.guard.check_content_is_data` for the second half.

    Args:
        value: The candidate payload.
        field: Name used in the error message, so a caller knows which field of a
            large memory was the problem.

    Returns:
        The value, unchanged. Nothing is coerced: a payload that needs coercing is
        one whose stored form would differ from the form the caller believes they
        stored.

    Raises:
        MemorySpecError: If the value cannot be canonically serialised.

    Example:
        >>> canonical_payload({"tried": "walk-forward", "folds": [1, 2, 3]})
        {'tried': 'walk-forward', 'folds': [1, 2, 3]}
    """
    try:
        canonical_json(value)
    except SerializationError as exc:
        message = "value is not canonically serialisable and cannot be stored as memory"
        raise MemorySpecError(
            message,
            context={"field": field, "type": type(value).__name__, "reason": str(exc)},
            cause=exc,
        ) from exc
    return value


def content_digest(payload: Any, *, field: str = "content") -> str:
    """Return the fingerprint of a memory's structured content.

    Args:
        payload: Any canonically serialisable value.
        field: Name used if the value is not serialisable.

    Returns:
        The hex digest of the canonical JSON form. Key order, insertion order and
        the process that built the mapping are all irrelevant to it, which is what
        makes §6's promise hold: two identical memories produce the same content
        identity.

    Raises:
        MemorySpecError: If the payload cannot be canonically serialised.

    Example:
        >>> content_digest({"a": 1, "b": 2}) == content_digest({"b": 2, "a": 1})
        True
    """
    return hash_value(canonical_payload(payload, field=field))


def normalise_label(label: str) -> str:
    """Return a label in the form the memory identity is derived from.

    Args:
        label: The human-written title of the memory.

    Returns:
        The label with surrounding whitespace removed, internal runs of whitespace
        collapsed to one space, and case folded. Three normalisations and no more:
        each corresponds to a difference a human reader would not consider a
        difference, and anything further - stripping punctuation, stemming,
        removing stop words - starts guessing at meaning, which §26 forbids.

        The *stored* label keeps whatever the caller wrote. Only the identity is
        derived from the normalised form, so that "Walk-forward split leaked" and
        "walk-forward  split leaked" are one memory with two labels rather than two
        memories nobody can reconcile.

    Raises:
        MemorySpecError: If nothing remains after normalising.

    Example:
        >>> normalise_label("  Walk-forward   split LEAKED ")
        'walk-forward split leaked'
    """
    collapsed = " ".join(label.split()).casefold()
    if not collapsed:
        message = "a memory needs a label; an unlabelled memory cannot be recalled by name"
        raise MemorySpecError(message, context={"label": label})
    return collapsed


def _digest(prefix: str, payload: Mapping[str, Any]) -> str:
    """Return a prefixed digest over a payload, stamped with engine and schema.

    Args:
        prefix: The register's prefix.
        payload: The identity-bearing mapping.

    Returns:
        The identifier. Both versions are folded in because §6 asks for the
        schema version to be part of identity: a record written under a schema this
        build reads differently must never share an identifier with one written
        under this schema.
    """
    stamped = {
        "engine": MEMORY_ENGINE_VERSION,
        "schema": MEMORY_SCHEMA_VERSION,
        **payload,
    }
    return f"{prefix}{hash_value(stamped)}"


def item_identity(
    *,
    memory_type: str,
    label: str,
    scope_path: str = "",
    episode_id: str = "",
) -> str:
    """Return the identifier of one logical memory.

    Args:
        memory_type: The member of :class:`~aqrp.memory.enums.MemoryType`, as its
            value. In the identity because §4 forbids automatic classification:
            the same sentence recorded as a ``LESSON`` and as a ``QUESTION`` are two
            memories, and collapsing them would destroy the distinction a caller
            was required to make.
        label: The human title. Normalised by :func:`normalise_label` before it
            reaches the digest.
        scope_path: The rendered scope path, from
            :attr:`~aqrp.memory.scope.MemoryScope.path`. In the identity because
            §5 requires a memory belonging to one experiment not to become global
            memory: two memories with the same words in two scopes are two
            memories, and without the scope they would collapse into one.
        episode_id: The episode this memory belongs to, where it belongs to one.
            §6 asks for the parent or episode to be part of identity, and this is
            it: the same observation recorded in two runs is two observations, and
            an archive that merged them would lose the fact that it happened twice.

    Returns:
        The identifier under the ``mi-`` prefix. This is the coarsest identity in
        the module: every version of the memory shares it, so the store can be
        asked for the history of a memory without knowing how many times it was
        restated.

    Raises:
        MemorySpecError: If the label is empty.

    Example:
        >>> first = item_identity(memory_type="lesson", label="Costs dominate the edge")
        >>> first == item_identity(memory_type="lesson", label="costs dominate the edge")
        True
        >>> first.startswith("mi-")
        True
        >>> first == item_identity(memory_type="question", label="Costs dominate the edge")
        False
    """
    return _digest(
        ITEM_ID_PREFIX,
        {
            "type": memory_type,
            "label": normalise_label(label),
            "scope": scope_path,
            "episode": episode_id,
        },
    )


def version_identity(  # noqa: PLR0913 - each argument is one independent part of a version
    item_id: str,
    *,
    content_fingerprint: str,
    provenance_fingerprint: str,
    retention_fingerprint: str,
    grounding: str,
    revision: int,
    sequence: int = 0,
    parent_version: str = "",
    status: str = "",
    priority: str = "",
    author: str = "",
    annotation_fingerprint: str = "",
) -> str:
    """Return the identifier of one immutable recording of a memory.

    Args:
        item_id: The logical memory this records.
        content_fingerprint: The digest of the structured content, from
            :func:`content_digest`.
        provenance_fingerprint: The digest of the provenance, from
            :func:`provenance_identity`. Present so that a memory recorded from a
            different run is a different memory even when the words did not change.
        retention_fingerprint: The digest of the retention policy, from
            :func:`retention_identity`. In the identity because a memory kept
            forever and the same memory kept until the session ends are two
            different records of two different intentions, and §14 requires the
            policy to be explicit rather than adjustable after the fact.
        grounding: The member of :class:`~aqrp.memory.enums.MemoryGrounding`, as a
            value. **This is the field §2 exists to protect.** It is in the
            identity so that turning an inference into an observation cannot be an
            edit: it is a new version, with a new identifier, naming the one it
            followed, and the ledger records who did it.
        revision: The ordinal within the memory, declared by the caller.
        sequence: The caller's declared recency ordinal - §8's "explicit recency".
            Zero when the caller does not maintain one, which is the case in which
            two identical recordings produce one identifier.
        parent_version: The version this follows, when it follows one.
        status: The lifecycle status, as its value. In the identity because
            expiring or retracting a memory is a new version rather than an edit to
            the old one; §14 and §18 both require the earlier record to survive.
        priority: The declared handling priority, as its value. In the identity
            because promoting a memory is something somebody did, and it deserves
            a record rather than a field somebody set.
        author: Who or what recorded it, as an opaque string.
        annotation_fingerprint: The digest of the version's summary, tags and
            stated confidence, from
            :meth:`~aqrp.memory.item.MemoryVersion.annotation_fingerprint`.

    Returns:
        The identifier under the ``mv-`` prefix.

    Example:
        >>> content = content_digest({"reason": "leakage in the split"})
        >>> left = version_identity(
        ...     "mi-x",
        ...     content_fingerprint=content,
        ...     provenance_fingerprint="mp-y",
        ...     retention_fingerprint="mt-z",
        ...     grounding="observed",
        ...     revision=0,
        ... )
        >>> right = version_identity(
        ...     "mi-x",
        ...     content_fingerprint=content,
        ...     provenance_fingerprint="mp-y",
        ...     retention_fingerprint="mt-z",
        ...     grounding="observed",
        ...     revision=0,
        ... )
        >>> left == right
        True
        >>> inferred = version_identity(
        ...     "mi-x",
        ...     content_fingerprint=content,
        ...     provenance_fingerprint="mp-y",
        ...     retention_fingerprint="mt-z",
        ...     grounding="inferred",
        ...     revision=0,
        ... )
        >>> inferred == left
        False
    """
    return _digest(
        VERSION_ID_PREFIX,
        {
            "item": item_id,
            "content": content_fingerprint,
            "provenance": provenance_fingerprint,
            "retention": retention_fingerprint,
            "grounding": grounding,
            "revision": revision,
            "sequence": sequence,
            "parent": parent_version,
            "status": status,
            "priority": priority,
            "author": author,
            "annotations": annotation_fingerprint,
        },
    )


def duplicate_key(*, content_fingerprint: str, provenance_fingerprint: str) -> str:
    """Return the key two versions share when they are the same logical recording.

    §10 permits merging *explicitly identical* memories and nothing else. This is
    what "explicitly identical" means, and both halves are needed. Content alone
    would call two independent recordings of the same phenomenon one recording,
    destroying the fact that two runs found it. Provenance alone would call every
    memory from one run the same memory.

    Args:
        content_fingerprint: The content digest.
        provenance_fingerprint: The provenance digest.

    Returns:
        The unprefixed digest. Nothing merges on it by itself: it is the key
        :meth:`~aqrp.memory.store.InProcessMemoryStore.duplicate_groups` reports,
        and the key
        :meth:`~aqrp.memory.consolidation.MemoryConsolidator.merge` refuses to work
        without. Two memories that merely *look* similar have different keys and
        are never brought together - a key that tolerated near-matches would
        perform exactly the automatic merge §10 forbids.

    Example:
        >>> duplicate_key(content_fingerprint="a", provenance_fingerprint="b") == duplicate_key(
        ...     content_fingerprint="a", provenance_fingerprint="b"
        ... )
        True
        >>> duplicate_key(content_fingerprint="a", provenance_fingerprint="b") == duplicate_key(
        ...     content_fingerprint="a", provenance_fingerprint="c"
        ... )
        False
    """
    return hash_value(
        {
            "engine": MEMORY_ENGINE_VERSION,
            "schema": MEMORY_SCHEMA_VERSION,
            "content": content_fingerprint,
            "provenance": provenance_fingerprint,
        }
    )


def episode_identity(*, label: str, scope_path: str = "", origin_key: str = "") -> str:
    """Return the identifier of one bounded sequence of events.

    Args:
        label: The episode's human title, normalised into the digest.
        scope_path: The rendered scope path the episode ran within.
        origin_key: The caller's own key for the thing that produced it - a run
            identifier, a session identifier, a ticket. Opaque and never parsed.

    Returns:
        The identifier under the ``me-`` prefix.

        **The events are deliberately not in it.** An episode accumulates events
        as it runs, and an identifier derived from its membership would change on
        every append - which would leave the ``episode_id`` recorded on a memory at
        the start of the run pointing at an episode that no longer exists by the
        end. The membership is fingerprinted separately by
        :attr:`~aqrp.memory.episode.MemoryEpisode.event_digest`, which is what a
        snapshot captures and what a reader compares.

    Raises:
        MemorySpecError: If the label is empty.

    Example:
        >>> episode_identity(label="EURUSD walk-forward", origin_key="run-7").startswith("me-")
        True
    """
    return _digest(
        EPISODE_ID_PREFIX,
        {"label": normalise_label(label), "scope": scope_path, "origin": origin_key},
    )


def event_identity(
    *,
    episode_id: str,
    kind: str,
    ordinal: int,
    reference_id: str = "",
    detail_fingerprint: str = "",
) -> str:
    """Return the identifier of one moment inside an episode.

    Args:
        episode_id: The episode it belongs to.
        kind: The member of :class:`~aqrp.memory.enums.EpisodeEventKind`, as a
            value.
        ordinal: The caller's declared position in the sequence. In the identity
            because §7 requires event ordering to be preserved deterministically,
            and an ordering that lived only in a list would be lost by any storage
            layer that did not happen to preserve insertion order.
        reference_id: What the event is about, as an opaque string.
        detail_fingerprint: The digest of the event's detail and payload.

    Returns:
        The identifier under the ``mo-`` prefix.

    Example:
        >>> event_identity(episode_id="me-1", kind="dataset_used", ordinal=1).startswith("mo-")
        True
    """
    return _digest(
        EVENT_ID_PREFIX,
        {
            "episode": episode_id,
            "kind": kind,
            "ordinal": ordinal,
            "reference": reference_id,
            "detail": detail_fingerprint,
        },
    )


def source_identity(
    *,
    kind: str,
    reference_id: str,
    reference_version: str = "",
    locator: str = "",
) -> str:
    """Return the identifier of one place a memory came from.

    Args:
        kind: The member of :class:`~aqrp.memory.enums.SourceKind`, as a value.
        reference_id: The identifier the producing module minted - a dataset
            identity, an experiment version, a run identifier, a knowledge version.
            Treated as an opaque string and never parsed: this package imports
            almost nothing that mints one, so it has no business asserting what
            their shape is.
        reference_version: That thing's version, where it has one.
        locator: Where inside it - a section, a table, a fold, a column.

    Returns:
        The identifier under the ``ms-`` prefix.

    Example:
        >>> source_identity(kind="research_run", reference_id="rr-1").startswith("ms-")
        True
    """
    return _digest(
        SOURCE_ID_PREFIX,
        {
            "kind": kind,
            "reference": reference_id,
            "version": reference_version,
            "locator": locator,
        },
    )


def reference_identity(
    *,
    kind: str,
    role: str,
    target_id: str,
    locator: str = "",
    detail: str = "",
    symmetric: bool = False,
) -> str:
    """Return the identifier of one link from a memory to something else.

    Args:
        kind: The member of :class:`~aqrp.memory.enums.ReferenceKind`, as a value.
        role: The member of :class:`~aqrp.memory.enums.ReferenceRole`, as a value.
        target_id: What the link points at, as an opaque string.
        locator: Where inside the target.
        detail: What the caller wrote about the link.
        symmetric: Whether the role reads the same in both directions. Passed by
            the reference record from
            :attr:`~aqrp.memory.enums.ReferenceRole.is_symmetric` rather than
            decided here, so the vocabulary owns the property and this owns the
            digest.

    Returns:
        The identifier under the ``mf-`` prefix. Symmetric roles do not sort their
        endpoints here, because a reference is held *by* one version and names the
        other: the pair is sorted where a conflict is built, by
        :func:`conflict_identity`, which is the record that has both sides.

    Example:
        >>> reference_identity(kind="memory", role="derived_from", target_id="mv-1").startswith(
        ...     "mf-"
        ... )
        True
    """
    return _digest(
        REFERENCE_ID_PREFIX,
        {
            "kind": kind,
            "role": role,
            "target": target_id,
            "locator": locator,
            "detail": detail,
            "symmetric": symmetric,
        },
    )


def provenance_identity(payload: Mapping[str, Any]) -> str:
    """Return the identifier of one provenance record.

    Args:
        payload: The provenance's canonical form - its origin, every source and
            reference it names, the memories it was derived from, the declared
            transformations and the actor.

    Returns:
        The identifier under the ``mp-`` prefix. It is folded into every version
        identity, which is how "a memory recorded from a different run is a
        different memory" is enforced rather than asked for.

    Raises:
        MemorySpecError: If the payload is not canonically serialisable.

    Example:
        >>> provenance_identity({"origin": "unknown"}).startswith("mp-")
        True
    """
    return _digest(PROVENANCE_ID_PREFIX, canonical_payload(dict(payload), field="provenance"))


def retention_identity(
    *,
    kind: str,
    ttl_seconds: int = 0,
    max_count: int = 0,
    max_bytes: int = 0,
    lifecycle_reference: str = "",
    bound_key: str = "",
) -> str:
    """Return the identifier of one retention policy.

    Args:
        kind: The member of :class:`~aqrp.memory.enums.RetentionKind`, as a value.
        ttl_seconds: The lifetime, for a ``TTL`` policy.
        max_count: The ceiling, for a ``BOUNDED_COUNT`` policy.
        max_bytes: The ceiling, for a ``BOUNDED_SIZE`` policy.
        lifecycle_reference: The session or run the policy is bound to.
        bound_key: The group the bounded kinds count or measure within, so that
            two independent bounded sets do not evict each other.

    Returns:
        The identifier under the ``mt-`` prefix.

    Example:
        >>> retention_identity(kind="ttl", ttl_seconds=3600).startswith("mt-")
        True
    """
    return _digest(
        RETENTION_ID_PREFIX,
        {
            "kind": kind,
            "ttl": ttl_seconds,
            "max_count": max_count,
            "max_bytes": max_bytes,
            "lifecycle": lifecycle_reference,
            "bound": bound_key,
        },
    )


def policy_identity(payload: Mapping[str, Any]) -> str:
    """Return the identifier of one memory policy.

    Args:
        payload: The policy's canonical form - the working-memory capacity, the
            default retention fingerprint, the eviction ordering and the cache
            ceiling.

    Returns:
        The identifier under the ``mg-`` prefix. §22 requires a snapshot to capture
        the policy version, and §24 requires a cache to be invalidated by a policy
        change; both are satisfied by this identifier appearing in the snapshot
        fingerprint and in the cache key.

    Raises:
        MemorySpecError: If the payload is not canonically serialisable.

    Example:
        >>> policy_identity({"capacity": 64}).startswith("mg-")
        True
    """
    return _digest(POLICY_ID_PREFIX, canonical_payload(dict(payload), field="policy"))


def context_identity(payload: Mapping[str, Any]) -> str:
    """Return the identifier of one assembled context.

    Args:
        payload: The context's canonical form - what was included, what was
            excluded and why, the selection policy, and the snapshot fingerprint of
            the store it was assembled from.

    Returns:
        The identifier under the ``mx-`` prefix. Two contexts assembled from the
        same store under the same policy share it, which is what makes "was this
        decision taken on the context I am looking at?" answerable.

    Raises:
        MemorySpecError: If the payload is not canonically serialisable.

    Example:
        >>> context_identity({"included": ["mv-1"]}).startswith("mx-")
        True
    """
    return _digest(CONTEXT_ID_PREFIX, canonical_payload(dict(payload), field="context"))


def ledger_event_identity(
    *,
    kind: str,
    item_id: str,
    previous_version: str = "",
    new_version: str = "",
    reason: str = "",
    provenance_fingerprint: str = "",
    position: int = 0,
) -> str:
    """Return the identifier of one lifecycle event.

    Args:
        kind: The member of :class:`~aqrp.memory.enums.MemoryEventKind`, as a
            value.
        item_id: The logical memory the event is about.
        previous_version: The version before the event, where there was one.
        new_version: The version after it, where the event produced one.
        reason: What the caller said about it.
        provenance_fingerprint: The provenance of the event itself - who caused it.
        position: The event's place in the append-only sequence. In the identity
            because two identical events at two points in a session are two events:
            recalling the same memory twice happened twice, and a ledger that
            collapsed them would under-report how often a memory influenced a
            decision.

    Returns:
        The identifier under the ``ml-`` prefix.

    Example:
        >>> ledger_event_identity(kind="created", item_id="mi-1").startswith("ml-")
        True
    """
    return _digest(
        LEDGER_ID_PREFIX,
        {
            "kind": kind,
            "item": item_id,
            "previous": previous_version,
            "new": new_version,
            "reason": reason,
            "provenance": provenance_fingerprint,
            "position": position,
        },
    )


def snapshot_identity(*, schema_version: str, digest: str) -> str:
    """Return the identifier of one captured memory state.

    Args:
        schema_version: The schema the documents in it were written under.
        digest: The logical fingerprint over everything the snapshot carries.

    Returns:
        The identifier under the ``mk-`` prefix. §22 requires the same logical
        state to produce the same fingerprint; it does, because no timestamp and no
        capture order reaches this.

    Example:
        >>> snapshot_identity(schema_version="1.0.0", digest="d").startswith("mk-")
        True
    """
    return _digest(SNAPSHOT_ID_PREFIX, {"schema": schema_version, "digest": digest})


def conflict_identity(*, role: str, version_ids: Sequence[str]) -> str:
    """Return the identifier of one recorded disagreement.

    Args:
        role: The member of :class:`~aqrp.memory.enums.ReferenceRole` linking the
            two, as a value.
        version_ids: The two versions. **Sorted before hashing**, so that one
            disagreement recorded from both sides is one conflict. Recording it
            twice is the normal thing for two people to do, and a store that
            counted both would report twice as many disagreements as it holds.

    Returns:
        The identifier under the ``mc-`` prefix.

    Example:
        >>> left = conflict_identity(role="contradicts", version_ids=["mv-a", "mv-b"])
        >>> right = conflict_identity(role="contradicts", version_ids=["mv-b", "mv-a"])
        >>> left == right
        True
    """
    return _digest(CONFLICT_ID_PREFIX, {"role": role, "versions": sorted(version_ids)})


def link_identity(
    *,
    source_id: str,
    target_id: str,
    role: str,
    target_kind: str,
    symmetric: bool = False,
) -> str:
    """Return the identifier of one relationship between two things.

    Args:
        source_id: The version the link is recorded from, as an opaque string.
        target_id: What it points at, as an opaque string.
        role: The member of :class:`~aqrp.memory.enums.ReferenceRole`, as a value.
        target_kind: The member of :class:`~aqrp.memory.enums.ReferenceKind`, as a
            value.
        symmetric: Whether the role reads the same in both directions. Supplied by
            :class:`~aqrp.memory.relations.MemoryLink` from
            :attr:`~aqrp.memory.enums.ReferenceRole.is_symmetric` rather than
            decided here.

    Returns:
        The identifier under the ``mn-`` prefix. **Symmetric roles sort their two
        endpoints into the digest**, so one disagreement recorded from both sides
        is one edge; directional roles keep their order, because "A was derived
        from B" and "B was derived from A" are different claims and only one of
        them can be right.

    Example:
        >>> forward = link_identity(
        ...     source_id="mv-a",
        ...     target_id="mv-b",
        ...     role="contradicts",
        ...     target_kind="memory",
        ...     symmetric=True,
        ... )
        >>> backward = link_identity(
        ...     source_id="mv-b",
        ...     target_id="mv-a",
        ...     role="contradicts",
        ...     target_kind="memory",
        ...     symmetric=True,
        ... )
        >>> forward == backward
        True
    """
    endpoints = sorted((source_id, target_id)) if symmetric else [source_id, target_id]
    return _digest(
        LINK_ID_PREFIX,
        {
            "endpoints": endpoints,
            "role": role,
            "target_kind": target_kind,
            "symmetric": symmetric,
        },
    )


def recall_identity(
    *,
    query_fingerprint: str,
    version_ids: Sequence[str],
    matched: int,
    actor: str = "",
) -> str:
    """Return the identifier of one recall.

    Args:
        query_fingerprint: The question that was asked.
        version_ids: What it returned, **in the order it returned them**. The
            order is inside the digest because §11 requires ordering to be
            explicit: the same versions returned in a different order came out of
            a different question and must not share an identifier with it.
        matched: How many matched before the window was applied.
        actor: Who asked, where the caller named somebody.

    Returns:
        The identifier under the ``mr-`` prefix. No clock: two identical recalls
        of an unchanged store share an identifier, which is what makes a recall
        replayable rather than merely repeatable.

    Example:
        >>> recall_identity(query_fingerprint="q1", version_ids=["mv-a"], matched=1).startswith(
        ...     "mr-"
        ... )
        True
    """
    return _digest(
        RECALL_ID_PREFIX,
        {
            "query": query_fingerprint,
            "versions": list(version_ids),
            "matched": matched,
            "actor": actor,
        },
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class MemoryIdentity:
    """The three identifiers that locate one recording, checked as a set.

    A logical memory, one of its recordings, and which recording it is. The three
    travel together everywhere in this package and are carried as separate fields
    on :class:`~aqrp.memory.item.MemoryVersion`; this is the value object for the
    places that pass them across a boundary - a snapshot entry, a ledger event, a
    link endpoint - where a mismatched trio would otherwise be assembled by hand
    at each site.

    **It validates shape, not existence.** The prefixes and the revision are
    checked here; whether the store holds them is the store's question, and this
    class never goes and looks.

    Attributes:
        item_id: The logical memory, under the ``mi-`` prefix.
        version_id: The recording, under the ``mv-`` prefix.
        revision: Which recording, counting from zero.

    Raises:
        MemorySpecError: If either identifier carries the wrong prefix, or the
            revision is negative.

    Example:
        >>> identity = MemoryIdentity(item_id="mi-a", version_id="mv-b", revision=0)
        >>> identity.is_first
        True
        >>> MemoryIdentity(item_id="mv-a", version_id="mv-b", revision=0)
        Traceback (most recent call last):
            ...
        aqrp.memory.errors.MemorySpecError: a memory identity needs an item ...
    """

    item_id: str
    version_id: str
    revision: int

    def __post_init__(self) -> None:
        """Refuse a trio that could not describe a recording.

        Raises:
            MemorySpecError: If a prefix is wrong or the revision is negative.
        """
        if not self.item_id.startswith(ITEM_ID_PREFIX):
            message = f"a memory identity needs an item under {ITEM_ID_PREFIX!r}"
            raise MemorySpecError(message, context={"item_id": self.item_id})
        if not self.version_id.startswith(VERSION_ID_PREFIX):
            message = f"a memory identity needs a version under {VERSION_ID_PREFIX!r}"
            raise MemorySpecError(message, context={"version_id": self.version_id})
        if self.revision < 0:
            message = "a memory identity cannot have a negative revision"
            raise MemorySpecError(message, context={"revision": self.revision})

    @property
    def is_first(self) -> bool:
        """Return whether this is the original recording.

        Returns:
            Whether the revision is zero. Revision zero is the memory as first
            recorded, and it is never edited away: every later revision names it
            as an ancestor.
        """
        return self.revision == 0

    def as_payload(self) -> dict[str, Any]:
        """Return the canonical mapping a document or snapshot stores.

        Returns:
            The three fields, keys sorted.
        """
        return {
            "item_id": self.item_id,
            "revision": self.revision,
            "version_id": self.version_id,
        }
