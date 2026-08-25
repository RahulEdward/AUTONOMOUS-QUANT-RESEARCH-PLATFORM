"""What is remembered, and every recording of it that was ever made.

Two records, and the split between them is the one thing in this package that has
to be right.

:class:`MemoryItem` is the **logical** memory: a type, a label, the scope it
belongs to and the episode it was recorded in. It is coarse on purpose - every
recording ever made of it shares one ``mi-`` identifier - and it is what makes "how
did this memory change?" a lookup rather than a search. It is also §6's promise
that *two identical memories resolve to the same logical identity*.

:class:`MemoryVersion` is one **immutable recording** of it: the structured
content, the grounding, the provenance, the references, the retention policy, the
status, the priority, the author, the tags, and the version it follows. It is
frozen, it is identified by its content, and nothing anywhere edits one.

**An update is a new version, never an overwrite.** §18 requires it and this is
where the requirement is met. :meth:`MemoryVersion.revise` produces revision *n+1*
naming *n* as its parent and leaves *n* exactly as it was. So do the ten other
successor methods. A change of standing is something somebody did, and it deserves
a record of its own rather than a field somebody set.

The status and priority transitions carry the **same content fingerprint** as the
version they follow, which is the honest encoding of what happened: expiring a
memory does not change what the memory said. It changes whether it is still in
play. A reader three years later sees both facts, separately, with the author of
each.

**Grounding is in the identity, and that is the point.** ``OBSERVED`` and
``INFERRED`` content can be word for word identical, so the grounding is the only
thing separating an observation from a conclusion somebody drew. Putting it in the
version identity means changing it cannot be an edit: it is a new version, with a
new identifier, naming the one it followed - and
:func:`~aqrp.memory.guard.check_grounding` refuses the change to ``OBSERVED``
unless somebody says what was observed. §2 says never silently turn an inference
into an observation; there is no code path here that could.

**Nothing here concludes anything.** There is no relevance, no usefulness, no
weight, no score and no method that compares two versions to decide which is
better. :attr:`MemoryVersion.stated_confidence` exists because §3 asks for
confidence metadata *where explicitly supplied*, and it is **text**: a float would
invite an average, a comparison and eventually a threshold, whereas "high, but one
run only" can be read by a person and cannot be arithmetic'd by anybody.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.memory.enums import (
    ActorKind,
    MemoryGrounding,
    MemoryPriority,
    MemoryStatus,
    MemoryType,
    ReferenceRole,
)
from aqrp.memory.errors import MemorySpecError
from aqrp.memory.guard import check_classification_is_declared, check_content_is_data
from aqrp.memory.identity import (
    canonical_payload,
    content_digest,
    duplicate_key,
    item_identity,
    normalise_label,
    version_identity,
)
from aqrp.memory.provenance import MemoryProvenance
from aqrp.memory.retention import MemoryRetentionPolicy
from aqrp.memory.scope import MemoryScope
from aqrp.memory.serialization import (
    check_known_keys,
    field_int,
    field_mapping,
    field_str,
    field_tuple,
    read_schema_version,
    require_non_negative,
    require_text,
    sorted_mapping,
    sorted_tuple,
    stamp,
    timestamp_from_text,
    timestamp_to_text,
    utc_now,
)
from aqrp.memory.source import MemoryReference
from aqrp.utils.hashing import canonical_json, hash_value

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence
    from datetime import datetime

    from aqrp.memory.retention import RetentionDecision, RetentionState

__all__ = ["MemoryAnnotation", "MemoryItem", "MemoryVersion"]


def _read_enum[EnumT: enum.StrEnum](
    payload: Mapping[str, Any],
    key: str,
    enum_type: type[EnumT],
    *,
    record: str,
) -> EnumT:
    """Return a stored enumeration member, refusing one outside the vocabulary.

    Args:
        payload: The stored document.
        key: The field holding the value.
        enum_type: The enumeration to read it as.
        record: What is being rebuilt, for the error message.

    Returns:
        The member.

    Raises:
        MemorySpecError: If the value is not a member.
    """
    raw = field_str(payload, key)
    try:
        return enum_type(raw)
    except ValueError as exc:
        message = "stored value is not a member of the vocabulary"
        raise MemorySpecError(
            message,
            context={
                "record": record,
                "field": key,
                "value": raw,
                "known": [member.value for member in enum_type],
            },
            cause=exc,
        ) from exc


@dataclass(frozen=True, slots=True, kw_only=True)
class MemoryItem:
    """One logical memory, independent of how many times it was recorded.

    Attributes:
        memory_type: What kind of memory this is. **Required, with no default**,
            because §4 says classification must be explicit or supplied by a
            caller and a default would be a classification nobody made. In the
            identity: the same sentence recorded as a ``LESSON`` and as a
            ``QUESTION`` are two memories, and collapsing them would destroy the
            distinction the caller was required to draw.
        label: The human title, stored exactly as written. Normalised only on its
            way into the identity, so that two spellings of one memory are one
            memory with two labels rather than two memories nobody reconciles.
        scope: Where the memory belongs. In the identity, because §5 requires a
            memory belonging to one experiment not to become global memory: two
            memories with the same words in two scopes are two memories.
        episode_id: The episode this was recorded in, where there was one. In the
            identity, because §6 asks for the episode to be part of it and because
            the same observation made in two runs is two observations.
        metadata: Structured metadata about the logical memory. Not in the
            identity.

    Raises:
        MemorySpecError: If the label is blank or the metadata is not canonically
            serialisable.

    Example:
        >>> from aqrp.memory.enums import MemoryScopeKind
        >>> item = MemoryItem(
        ...     memory_type=MemoryType.LESSON,
        ...     label="Purged splits change the answer",
        ...     scope=MemoryScope.of((MemoryScopeKind.PROJECT, "aqrp")),
        ... )
        >>> item.item_id.startswith("mi-")
        True
        >>> item.normalised_label
        'purged splits change the answer'
        >>> item.scope_path
        'project:aqrp'
    """

    memory_type: MemoryType
    label: str
    scope: MemoryScope = field(default_factory=MemoryScope.global_scope)
    episode_id: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a memory that cannot be identified or stored.

        Raises:
            MemorySpecError: If the label is blank or the metadata is not
                canonically serialisable.
        """
        object.__setattr__(
            self, "label", require_text(self.label, field="label", subject="a memory")
        )
        canonical_payload(dict(self.metadata), field="item.metadata")
        normalise_label(self.label)

    @property
    def item_id(self) -> str:
        """Return the logical identifier every version of this memory shares.

        Returns:
            The identifier under the ``mi-`` prefix.
        """
        return item_identity(
            memory_type=self.memory_type.value,
            label=self.label,
            scope_path=self.scope.path,
            episode_id=self.episode_id,
        )

    @property
    def normalised_label(self) -> str:
        """Return the label in the form the identity is derived from."""
        return normalise_label(self.label)

    @property
    def scope_path(self) -> str:
        """Return the rendered scope path."""
        return self.scope.path

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
        return stamp(
            {
                "memory_type": self.memory_type.value,
                "label": self.label,
                "scope": self.scope.to_dict(),
                "episode_id": self.episode_id,
                "metadata": sorted_mapping(self.metadata),
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MemoryItem:
        """Rebuild a memory from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed memory.

        Raises:
            MemorySpecError: If the schema version is unsupported, a key is
                unknown, the type is absent, or the type is not a member of the
                vocabulary.

        Example:
            >>> item = MemoryItem(memory_type=MemoryType.CONTEXT, label="ran on M5 bars")
            >>> MemoryItem.from_dict(item.to_dict()) == item
            True
        """
        read_schema_version(payload, record="item")
        check_known_keys(
            payload,
            known=["memory_type", "label", "scope", "episode_id", "metadata"],
            record="item",
        )
        # Checked before the enum is read, so the error a caller sees for an absent
        # type says "declare it" rather than "'' is not a member" - §4's rule is
        # about the caller having made a choice, not about a spelling.
        check_classification_is_declared(payload, record="item")
        scope_payload = payload.get("scope")
        scope = (
            MemoryScope.from_dict(scope_payload)
            if isinstance(scope_payload, dict)
            else MemoryScope.global_scope()
        )
        return cls(
            memory_type=_read_enum(payload, "memory_type", MemoryType, record="item"),
            label=field_str(payload, "label"),
            scope=scope,
            episode_id=field_str(payload, "episode_id"),
            metadata=field_mapping(payload, "metadata"),
        )

    def describe(self) -> dict[str, Any]:
        """Return the memory as a JSON-ready mapping, identifier included."""
        return {
            **self.to_dict(),
            "item_id": self.item_id,
            "normalised_label": self.normalised_label,
            "scope_path": self.scope_path,
            "is_outcome": self.memory_type.is_outcome,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        where = f" [{self.scope_path}]" if not self.scope.is_global else ""
        return f"{self.memory_type.value}: {self.label}{where}"


@dataclass(frozen=True, slots=True, kw_only=True)
class MemoryVersion:
    """One immutable recording of a memory.

    Attributes:
        item: The logical memory this records. Embedded rather than referenced by
            identifier so that a version document is self-describing: a snapshot,
            an export or a single file can be read without the store that produced
            it.
        content: The structured content. A mapping rather than a sentence, so it
            can be queried, fingerprinted and compared without anybody interpreting
            prose. Checked to be plain data by
            :func:`~aqrp.memory.guard.check_content_is_data`.
        grounding: How the platform came to hold this. In the identity; see the
            module docstring.
        provenance: Where it came from, or an explicit ``UNKNOWN``.
        references: What this memory points at and what it says about each -
            derived from, corrects, contradicts, supports, answers, about.
        retention: How long it is kept and what ends it. In the identity, because
            a memory kept forever and the same memory kept for an hour are two
            records of two different intentions.
        revision: The ordinal within the memory, counted from zero.
        sequence: The caller's declared recency ordinal - §8's *explicit recency*.
            Zero when the caller keeps no counter, which is the case in which two
            identical recordings collapse to one identifier.
        parent_version: The version this follows, when it follows one.
        status: Where this recording stands in its life.
        priority: The caller's declared handling priority, used by eviction and by
            nothing else.
        author: Who or what recorded it.
        author_kind: What sort of thing that was.
        summary: A one-line summary **the author wrote**. Nothing generates one:
            §26 forbids automatic summarisation, and a summary the machine wrote
            would be read by a person as though somebody had.
        tags: How the recording is filed. In the identity, for the reason Module
            025 gives: a version is immutable by contract, so the alternative would
            be a store that edits a stored version in place when somebody re-files
            it.
        stated_confidence: Confidence or quality metadata **as the caller supplied
            it**, stored verbatim as text. §3 asks for it where explicitly
            supplied; §15 forbids ordering by it, §19 forbids computing one, and
            keeping it as text rather than a number is what makes both refusals
            durable rather than a matter of self-restraint.
        created_at: When it was recorded. Metadata: never in an identifier, never
            in a snapshot's logical fingerprint, and never consulted by a retention
            sweep, which is passed the moment it evaluates against.
        metadata: Structured metadata. Not in the identity.

    Raises:
        MemorySpecError: If the revision or sequence is negative, the content is
            not canonically serialisable, or a tag is blank.
        ForbiddenCapabilityError: If the content is not plain data.

    Example:
        >>> item = MemoryItem(memory_type=MemoryType.FAILURE, label="Split leaked labels")
        >>> recorded = MemoryVersion(
        ...     item=item,
        ...     content={"what_failed": "walk-forward split", "observed": "labels overlapped"},
        ...     grounding=MemoryGrounding.INFERRED,
        ...     author="rk",
        ... )
        >>> recorded.version_id.startswith("mv-")
        True
        >>> revised = recorded.revise(
        ...     content={"what_failed": "walk-forward split", "observed": "embargo too short"},
        ...     reason="re-read the fold boundaries",
        ...     author="rk",
        ... )
        >>> revised.revision, revised.parent_version == recorded.version_id
        (1, True)
        >>> recorded.content["observed"]
        'labels overlapped'
    """

    item: MemoryItem
    content: Mapping[str, Any] = field(default_factory=dict)
    grounding: MemoryGrounding = MemoryGrounding.REPORTED
    provenance: MemoryProvenance = field(default_factory=MemoryProvenance.unknown)
    references: tuple[MemoryReference, ...] = ()
    retention: MemoryRetentionPolicy = field(default_factory=MemoryRetentionPolicy.permanent)
    revision: int = 0
    sequence: int = 0
    parent_version: str = ""
    status: MemoryStatus = MemoryStatus.DRAFT
    priority: MemoryPriority = MemoryPriority.NORMAL
    author: str = ""
    author_kind: ActorKind = ActorKind.UNKNOWN
    summary: str = ""
    tags: tuple[str, ...] = ()
    stated_confidence: str = ""
    created_at: datetime = field(default_factory=utc_now)
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a recording that cannot be identified or stored.

        Raises:
            MemorySpecError: If the revision or sequence is negative, a tag is
                blank, or the content or metadata is not canonically serialisable.
            ForbiddenCapabilityError: If the content is not plain data.
        """
        require_non_negative(self.revision, field="revision", subject="a memory version")
        require_non_negative(self.sequence, field="sequence", subject="a memory version")
        check_content_is_data(dict(self.content))
        canonical_payload(dict(self.content), field="version.content")
        canonical_payload(dict(self.metadata), field="version.metadata")
        cleaned = tuple(tag.strip() for tag in self.tags)
        if any(not tag for tag in cleaned):
            message = "a memory tag says something; a blank tag files nothing"
            raise MemorySpecError(message, context={"tags": list(self.tags)})
        object.__setattr__(self, "tags", sorted_tuple(cleaned))

    # ---- identity ----------------------------------------------------------

    @property
    def item_id(self) -> str:
        """Return the logical memory this records."""
        return self.item.item_id

    @property
    def scope(self) -> MemoryScope:
        """Return the scope the memory belongs to."""
        return self.item.scope

    @property
    def episode_id(self) -> str:
        """Return the episode this was recorded in, or the empty string."""
        return self.item.episode_id

    @property
    def memory_type(self) -> MemoryType:
        """Return the kind of memory this records."""
        return self.item.memory_type

    @property
    def content_fingerprint(self) -> str:
        """Return the digest of the structured content.

        Returns:
            The digest. Unchanged by every status and priority transition, which is
            what makes "this memory expired" and "this memory said something else"
            two separately visible facts.
        """
        return content_digest(dict(self.content))

    @property
    def content_size_bytes(self) -> int:
        """Return the size of the canonical content, in bytes.

        Returns:
            The length of the canonical JSON encoding. What a ``BOUNDED_SIZE``
            retention policy measures, computed from the canonical form so two
            processes measure the same memory identically.

        Example:
            >>> item = MemoryItem(memory_type=MemoryType.STATE, label="queue depth")
            >>> MemoryVersion(item=item, content={"depth": 3}).content_size_bytes
            11
        """
        return len(canonical_json(dict(self.content)).encode("utf-8"))

    @property
    def provenance_fingerprint(self) -> str:
        """Return the digest of the provenance record."""
        return self.provenance.fingerprint

    @property
    def retention_fingerprint(self) -> str:
        """Return the digest of the retention policy."""
        return self.retention.fingerprint

    @property
    def annotation(self) -> MemoryAnnotation:
        """Return the three authored fields as one value.

        Returns:
            The :class:`MemoryAnnotation` over this version's summary, tags and
            stated confidence. Assembled on demand rather than stored, because the
            version is the record and the annotation is a view of three of its
            fields; storing both would create two places for the same three
            strings to disagree.
        """
        return MemoryAnnotation(
            summary=self.summary,
            tags=self.tags,
            stated_confidence=self.stated_confidence,
        )

    @property
    def annotation_fingerprint(self) -> str:
        """Return the digest of the summary, tags and stated confidence.

        Returns:
            The digest, computed by :attr:`MemoryAnnotation.fingerprint`. Present
            in the version identity so that re-filing a memory produces revision
            *n+1* rather than an edit to a stored record - which is the only
            alternative given that a version is immutable by contract.
        """
        return self.annotation.fingerprint

    @property
    def version_id(self) -> str:
        """Return the identifier of this recording.

        Returns:
            The identifier under the ``mv-`` prefix.
        """
        return version_identity(
            self.item_id,
            content_fingerprint=self.content_fingerprint,
            provenance_fingerprint=self.provenance_fingerprint,
            retention_fingerprint=self.retention_fingerprint,
            grounding=self.grounding.value,
            revision=self.revision,
            sequence=self.sequence,
            parent_version=self.parent_version,
            status=self.status.value,
            priority=self.priority.value,
            author=self.author,
            annotation_fingerprint=self.annotation_fingerprint,
        )

    @property
    def duplicate_key(self) -> str:
        """Return the key this shares with an explicitly identical recording.

        Returns:
            The digest of the content and provenance fingerprints together. Two
            versions sharing it say the same thing on the same basis, and they are
            the **only** thing
            :meth:`~aqrp.memory.consolidation.MemoryConsolidator.merge` will merge.
        """
        return duplicate_key(
            content_fingerprint=self.content_fingerprint,
            provenance_fingerprint=self.provenance_fingerprint,
        )

    @property
    def reference_ids(self) -> tuple[str, ...]:
        """Return every reference identifier this recording carries, sorted."""
        return sorted_tuple(reference.reference_id for reference in self.references)

    def targets(self, role: ReferenceRole) -> tuple[str, ...]:
        """Return what this memory points at in one role.

        Args:
            role: The role to collect.

        Returns:
            The target identifiers, sorted. Enumeration of what somebody recorded;
            nothing here looks for a link that was not written down.

        Example:
            >>> item = MemoryItem(memory_type=MemoryType.SEMANTIC, label="costs matter")
            >>> version = MemoryVersion(
            ...     item=item,
            ...     references=(
            ...         MemoryReference.to_memory("mv-a", role=ReferenceRole.DERIVED_FROM),
            ...     ),
            ... )
            >>> version.targets(ReferenceRole.DERIVED_FROM)
            ('mv-a',)
        """
        return sorted_tuple(
            reference.target_id for reference in self.references if reference.role is role
        )

    @property
    def derived_from_ids(self) -> tuple[str, ...]:
        """Return every memory this one names as a source, sorted.

        Returns:
            The union of the ``DERIVED_FROM`` and ``CORRECTS`` references and the
            provenance's own ``derived_from``. §10 requires a derived memory to
            reference its sources, and a caller checking that should not have to
            know which of the two places the caller who wrote it chose.
        """
        return sorted_tuple(
            [
                *(
                    reference.target_id
                    for reference in self.references
                    if reference.implies_derivation
                ),
                *self.provenance.derived_from,
            ]
        )

    def evaluate_retention(self, state: RetentionState) -> RetentionDecision:
        """Return whether this recording has expired, and why.

        Args:
            state: The world to evaluate against, supplied by the caller.

        Returns:
            The decision. Deterministic from the policy and the state; nothing here
            reads a clock.

        Example:
            >>> from datetime import UTC, datetime
            >>> from aqrp.memory.retention import RetentionState
            >>> item = MemoryItem(memory_type=MemoryType.WORKING, label="trying M15")
            >>> version = MemoryVersion(item=item, retention=MemoryRetentionPolicy.for_run("rr-1"))
            >>> state = RetentionState(at=datetime(2026, 1, 1, tzinfo=UTC), ended_runs=("rr-1",))
            >>> version.evaluate_retention(state).expired
            True
        """
        return self.retention.evaluate(
            state, created_at=self.created_at, version_id=self.version_id
        )

    # ---- successors --------------------------------------------------------

    def _next(  # noqa: PLR0913 - one parameter per field a successor may restate
        self,
        *,
        content: Mapping[str, Any] | None = None,
        grounding: MemoryGrounding | None = None,
        provenance: MemoryProvenance | None = None,
        references: Sequence[MemoryReference] | None = None,
        retention: MemoryRetentionPolicy | None = None,
        status: MemoryStatus | None = None,
        priority: MemoryPriority | None = None,
        sequence: int | None = None,
        author: str = "",
        author_kind: ActorKind | None = None,
        summary: str | None = None,
        tags: Sequence[str] | None = None,
        stated_confidence: str | None = None,
        reason: str = "",
        extra_metadata: Mapping[str, Any] | None = None,
    ) -> MemoryVersion:
        """Return the successor every transition is built from.

        Args:
            content: New content, or ``None`` to carry the current content
                forward - which is what every status and priority transition does,
                and why the content fingerprint survives them.
            grounding: New grounding, or ``None`` to carry it forward.
            provenance: New provenance, or ``None`` to carry it forward.
            references: New references, or ``None`` to carry them forward.
            retention: New retention policy, or ``None`` to carry it forward.
            status: New status, or ``None`` to carry it forward.
            priority: New priority, or ``None`` to carry it forward.
            sequence: New declared recency ordinal, or ``None`` to carry it forward.
            author: Who is making this statement.
            author_kind: What sort of thing that is.
            summary: New summary, or ``None`` to carry it forward.
            tags: New tags, or ``None`` to carry them forward.
            stated_confidence: New stated confidence, or ``None`` to carry it
                forward.
            reason: Why, recorded in the successor's metadata under ``reason``.
            extra_metadata: Anything else to record about the transition.

        Returns:
            Revision *n+1*, naming this version as its parent. **This version is
            untouched**, which is the whole contract of the class.
        """
        metadata = dict(self.metadata)
        if reason:
            metadata["reason"] = reason
        if extra_metadata:
            metadata.update(extra_metadata)
        return MemoryVersion(
            item=self.item,
            content=dict(self.content) if content is None else dict(content),
            grounding=self.grounding if grounding is None else grounding,
            provenance=self.provenance if provenance is None else provenance,
            references=self.references if references is None else tuple(references),
            retention=self.retention if retention is None else retention,
            revision=self.revision + 1,
            sequence=self.sequence if sequence is None else sequence,
            parent_version=self.version_id,
            status=self.status if status is None else status,
            priority=self.priority if priority is None else priority,
            author=author or self.author,
            author_kind=self.author_kind if author_kind is None else author_kind,
            summary=self.summary if summary is None else summary,
            tags=self.tags if tags is None else tuple(tags),
            stated_confidence=(
                self.stated_confidence if stated_confidence is None else stated_confidence
            ),
            metadata=metadata,
        )

    def revise(
        self,
        *,
        content: Mapping[str, Any],
        reason: str,
        author: str = "",
        provenance: MemoryProvenance | None = None,
        references: Sequence[MemoryReference] | None = None,
        stated_confidence: str | None = None,
    ) -> MemoryVersion:
        """Return a successor saying something different.

        Args:
            content: What the memory says now.
            reason: Why it changed. Required: an unexplained revision is
                indistinguishable later from a mistake somebody made twice.
            author: Who is revising it.
            provenance: New provenance, where the revision came from somewhere new.
            references: New references.
            stated_confidence: New caller-supplied confidence text.

        Returns:
            Revision *n+1*.

        Raises:
            MemorySpecError: If the reason is blank.

        Example:
            >>> item = MemoryItem(memory_type=MemoryType.WORKING, label="trying M15")
            >>> first = MemoryVersion(item=item, content={"result": "flat"})
            >>> second = first.revise(content={"result": "negative"}, reason="costs applied")
            >>> second.content_fingerprint == first.content_fingerprint
            False
        """
        return self._next(
            content=content,
            provenance=provenance,
            references=references,
            stated_confidence=stated_confidence,
            author=author,
            reason=_require_reason(reason, action="revise"),
        )

    def reground(
        self,
        *,
        grounding: MemoryGrounding,
        reason: str,
        author: str = "",
        provenance: MemoryProvenance | None = None,
    ) -> MemoryVersion:
        """Return a successor asserting a different grounding.

        The one transition that gets its own method rather than riding on
        :meth:`revise`, because §2 singles it out: an inference must never silently
        become an observation. Making it a named act with a required reason is what
        stops it happening as a side effect of a content edit, and
        :func:`~aqrp.memory.guard.check_grounding` - called by the store on every
        write - is what stops the result being accepted without a witness.

        Args:
            grounding: The grounding now claimed.
            reason: Why. Required.
            author: Who is asserting it.
            provenance: New provenance, which is usually what changed - somebody
                found the source that turns an inference into an observation.

        Returns:
            Revision *n+1* with the same content fingerprint. The content did not
            change; what changed is what the platform says it knows about where the
            content came from.

        Raises:
            MemorySpecError: If the reason is blank.

        Example:
            >>> item = MemoryItem(memory_type=MemoryType.SUCCESS, label="embargo fixed the leak")
            >>> guessed = MemoryVersion(item=item, grounding=MemoryGrounding.INFERRED)
            >>> checked = guessed.reground(
            ...     grounding=MemoryGrounding.OBSERVED,
            ...     reason="found the fold report",
            ...     author="rk",
            ... )
            >>> checked.content_fingerprint == guessed.content_fingerprint
            True
            >>> checked.grounding
            <MemoryGrounding.OBSERVED: 'observed'>
        """
        return self._next(
            grounding=grounding,
            provenance=provenance,
            author=author,
            reason=_require_reason(reason, action="reground"),
        )

    def relabel(
        self,
        *,
        tags: Sequence[str] | None = None,
        summary: str | None = None,
        author: str = "",
        reason: str = "",
    ) -> MemoryVersion:
        """Return a successor filed differently, saying the same thing.

        Args:
            tags: The tags now applied.
            summary: The summary now written.
            author: Who re-filed it.
            reason: Why.

        Returns:
            Revision *n+1* with an identical content fingerprint.

        Example:
            >>> item = MemoryItem(memory_type=MemoryType.LESSON, label="costs dominate")
            >>> first = MemoryVersion(item=item, tags=("fx",))
            >>> first.relabel(tags=("fx", "costs")).tags
            ('costs', 'fx')
        """
        return self._next(tags=tags, summary=summary, author=author, reason=reason)

    def activate(self, *, author: str = "") -> MemoryVersion:
        """Return a successor that is asserted rather than drafted.

        Args:
            author: Who is asserting it.

        Returns:
            Revision *n+1* with status ``ACTIVE`` and identical content.

        Example:
            >>> item = MemoryItem(memory_type=MemoryType.DECISION, label="use purged CV")
            >>> MemoryVersion(item=item).activate(author="rk").status
            <MemoryStatus.ACTIVE: 'active'>
        """
        return self._next(status=MemoryStatus.ACTIVE, author=author)

    def promote(
        self, *, priority: MemoryPriority, author: str = "", reason: str = ""
    ) -> MemoryVersion:
        """Return a successor the caller has asked to be kept longer under pressure.

        Args:
            priority: The priority now declared. Must be higher than the current
                one.
            author: Who promoted it.
            reason: Why.

        Returns:
            Revision *n+1* with identical content.

        Raises:
            MemorySpecError: If the priority is not higher. Promotion and demotion
                are separate acts with separate ledger events, and one that
                silently did the other would make the ledger say the opposite of
                what happened.

        Example:
            >>> item = MemoryItem(memory_type=MemoryType.WORKING, label="current hypothesis")
            >>> version = MemoryVersion(item=item)
            >>> version.promote(priority=MemoryPriority.HIGH).priority
            <MemoryPriority.HIGH: 'high'>
        """
        if priority.rank <= self.priority.rank:
            message = "a promotion raises the declared priority; use demote to lower it"
            raise MemorySpecError(
                message, context={"current": self.priority.value, "proposed": priority.value}
            )
        return self._next(priority=priority, author=author, reason=reason)

    def demote(
        self, *, priority: MemoryPriority, author: str = "", reason: str = ""
    ) -> MemoryVersion:
        """Return a successor the caller has asked to be dropped sooner.

        Args:
            priority: The priority now declared. Must be lower than the current
                one.
            author: Who demoted it.
            reason: Why.

        Returns:
            Revision *n+1* with identical content.

        Raises:
            MemorySpecError: If the priority is not lower.

        Example:
            >>> item = MemoryItem(memory_type=MemoryType.WORKING, label="side note")
            >>> version = MemoryVersion(item=item, priority=MemoryPriority.HIGH)
            >>> version.demote(priority=MemoryPriority.LOW).priority
            <MemoryPriority.LOW: 'low'>
        """
        if priority.rank >= self.priority.rank:
            message = "a demotion lowers the declared priority; use promote to raise it"
            raise MemorySpecError(
                message, context={"current": self.priority.value, "proposed": priority.value}
            )
        return self._next(priority=priority, author=author, reason=reason)

    def supersede(
        self, *, successor_id: str = "", author: str = "", reason: str = ""
    ) -> MemoryVersion:
        """Return a successor recording that something replaced this.

        Args:
            successor_id: What replaced it, recorded as a ``SUPERSEDES`` reference
                pointing the other way so the trail is followable from here.
            author: Who recorded it.
            reason: Why.

        Returns:
            Revision *n+1* with status ``SUPERSEDED`` and identical content.

        Example:
            >>> item = MemoryItem(memory_type=MemoryType.PROCEDURAL, label="split protocol")
            >>> MemoryVersion(item=item).supersede(successor_id="mv-9").status
            <MemoryStatus.SUPERSEDED: 'superseded'>
        """
        references = self.references
        if successor_id:
            references = (
                *references,
                MemoryReference.to_memory(successor_id, role=ReferenceRole.SUPERSEDES),
            )
        return self._next(
            status=MemoryStatus.SUPERSEDED, references=references, author=author, reason=reason
        )

    def retract(self, *, reason: str, author: str = "") -> MemoryVersion:
        """Return a successor recording that the memory was withdrawn.

        Args:
            reason: Why it was withdrawn. Required, and usually the most valuable
                thing the store learns from the episode: an unexplained retraction
                is indistinguishable afterwards from a lost record.
            author: Who withdrew it.

        Returns:
            Revision *n+1* with status ``RETRACTED`` and **identical content**. §18
            requires the original to be preserved: retracting a memory does not
            change what it said, it changes whether anybody stands behind it.

        Raises:
            MemorySpecError: If the reason is blank.

        Example:
            >>> item = MemoryItem(memory_type=MemoryType.FAILURE, label="M15 is unusable")
            >>> stated = MemoryVersion(item=item, content={"reason": "no data"})
            >>> withdrawn = stated.retract(reason="the feed was misconfigured", author="rk")
            >>> withdrawn.content == stated.content
            True
            >>> withdrawn.status
            <MemoryStatus.RETRACTED: 'retracted'>
        """
        return self._next(
            status=MemoryStatus.RETRACTED,
            author=author,
            reason=_require_reason(reason, action="retract"),
        )

    def expire(self, *, decision: RetentionDecision, author: str = "") -> MemoryVersion:
        """Return a successor recording that the retention policy was met.

        Args:
            decision: What the policy decided, carrying the reason and the policy
                fingerprint. Passed in rather than recomputed here so the version
                that records the expiry and the sweep that found it can never
                disagree about why.
            author: Who or what ran the sweep.

        Returns:
            Revision *n+1* with status ``EXPIRED`` and identical content. §14: the
            memory becomes ``EXPIRED`` rather than disappearing.

        Raises:
            MemorySpecError: If the decision says the memory has not expired.
                Recording an expiry that did not happen would put a false statement
                in the ledger, which is the one thing the ledger cannot survive.

        Example:
            >>> from datetime import UTC, datetime
            >>> from aqrp.memory.retention import RetentionState
            >>> item = MemoryItem(memory_type=MemoryType.WORKING, label="scratch")
            >>> version = MemoryVersion(
            ...     item=item, retention=MemoryRetentionPolicy.for_session("s-1")
            ... )
            >>> state = RetentionState(at=datetime(2026, 1, 1, tzinfo=UTC), ended_sessions=("s-1",))
            >>> version.expire(decision=version.evaluate_retention(state)).status
            <MemoryStatus.EXPIRED: 'expired'>
        """
        if not decision.expired:
            message = "a memory is expired only when its policy says so"
            raise MemorySpecError(
                message,
                context={"reason": decision.reason, "policy": decision.policy_fingerprint},
            )
        return self._next(
            status=MemoryStatus.EXPIRED,
            author=author,
            reason=decision.reason,
            extra_metadata={"retention_policy": decision.policy_fingerprint},
        )

    def consolidate(
        self, *, derived_version_id: str, author: str = "", reason: str = ""
    ) -> MemoryVersion:
        """Return a successor recording that this was folded into something durable.

        Args:
            derived_version_id: The record it was folded into.
            author: Who performed the consolidation.
            reason: Why.

        Returns:
            Revision *n+1* with status ``CONSOLIDATED`` and identical content, plus
            a reference to what it became. Not an ending so much as a forwarding
            address: the derived record names this one as a source, and this one
            names the derived record, so the trail runs both ways.

        Raises:
            MemorySpecError: If no derived record is named. A consolidation that
                named nothing would be indistinguishable from a memory somebody
                marked and forgot.

        Example:
            >>> item = MemoryItem(memory_type=MemoryType.EPISODIC, label="fold 3 result")
            >>> MemoryVersion(item=item).consolidate(derived_version_id="mv-9").status
            <MemoryStatus.CONSOLIDATED: 'consolidated'>
        """
        named = require_text(
            derived_version_id, field="derived_version_id", subject="a consolidation"
        )
        return self._next(
            status=MemoryStatus.CONSOLIDATED,
            references=(
                *self.references,
                MemoryReference.to_memory(named, role=ReferenceRole.SUPERSEDES),
            ),
            author=author,
            reason=reason,
        )

    def archive(self, *, reason: str = "", author: str = "") -> MemoryVersion:
        """Return a successor moved out of the current set without being withdrawn.

        Args:
            reason: Why.
            author: Who archived it.

        Returns:
            Revision *n+1* with status ``ARCHIVED`` and identical content.

        Example:
            >>> item = MemoryItem(memory_type=MemoryType.CONTEXT, label="old venue hours")
            >>> MemoryVersion(item=item).archive(reason="venue closed").status
            <MemoryStatus.ARCHIVED: 'archived'>
        """
        return self._next(status=MemoryStatus.ARCHIVED, author=author, reason=reason)

    def with_sequence(self, sequence: int) -> MemoryVersion:
        """Return a successor carrying a new declared recency ordinal.

        Args:
            sequence: The caller's counter.

        Returns:
            Revision *n+1* with identical content. A successor rather than a copy
            because the sequence is in the identity, and a store that let it be
            edited would let a caller change which memory gets evicted without a
            record of having done so.

        Raises:
            MemorySpecError: If the sequence is negative.

        Example:
            >>> item = MemoryItem(memory_type=MemoryType.WORKING, label="scratch")
            >>> MemoryVersion(item=item).with_sequence(4).sequence
            4
        """
        checked = require_non_negative(sequence, field="sequence", subject="a memory version")
        return self._next(sequence=checked)

    # ---- serialisation -----------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
        return stamp(
            {
                "item": self.item.to_dict(),
                "content": sorted_mapping(self.content),
                "grounding": self.grounding.value,
                "provenance": self.provenance.to_dict(),
                "references": [reference.to_dict() for reference in self.references],
                "retention": self.retention.to_dict(),
                "revision": self.revision,
                "sequence": self.sequence,
                "parent_version": self.parent_version,
                "status": self.status.value,
                "priority": self.priority.value,
                "author": self.author,
                "author_kind": self.author_kind.value,
                "summary": self.summary,
                "tags": list(self.tags),
                "stated_confidence": self.stated_confidence,
                "created_at": timestamp_to_text(self.created_at),
                "metadata": sorted_mapping(self.metadata),
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MemoryVersion:
        """Rebuild a recording from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed recording.

        Raises:
            MemorySpecError: If the schema version is unsupported, a key is
                unknown, or a vocabulary value is not a member.

        Example:
            >>> item = MemoryItem(memory_type=MemoryType.QUESTION, label="does embargo help?")
            >>> version = MemoryVersion(item=item, content={"asked_by": "rk"})
            >>> MemoryVersion.from_dict(version.to_dict()).version_id == version.version_id
            True
        """
        read_schema_version(payload, record="version")
        check_known_keys(
            payload,
            known=[
                "item",
                "content",
                "grounding",
                "provenance",
                "references",
                "retention",
                "revision",
                "sequence",
                "parent_version",
                "status",
                "priority",
                "author",
                "author_kind",
                "summary",
                "tags",
                "stated_confidence",
                "created_at",
                "metadata",
            ],
            record="version",
        )
        return cls(
            item=MemoryItem.from_dict(field_mapping(payload, "item")),
            content=field_mapping(payload, "content"),
            grounding=_read_enum(payload, "grounding", MemoryGrounding, record="version"),
            provenance=MemoryProvenance.from_dict(field_mapping(payload, "provenance")),
            references=tuple(
                MemoryReference.from_dict(entry) for entry in _entries(payload, "references")
            ),
            retention=MemoryRetentionPolicy.from_dict(field_mapping(payload, "retention")),
            revision=field_int(payload, "revision"),
            sequence=field_int(payload, "sequence"),
            parent_version=field_str(payload, "parent_version"),
            status=_read_enum(payload, "status", MemoryStatus, record="version"),
            priority=_read_enum(payload, "priority", MemoryPriority, record="version"),
            author=field_str(payload, "author"),
            author_kind=_read_enum(payload, "author_kind", ActorKind, record="version"),
            summary=field_str(payload, "summary"),
            tags=field_tuple(payload, "tags"),
            stated_confidence=field_str(payload, "stated_confidence"),
            created_at=timestamp_from_text(field_str(payload, "created_at"), field="created_at"),
            metadata=field_mapping(payload, "metadata"),
        )

    def describe(self) -> dict[str, Any]:
        """Return the recording as a JSON-ready mapping, identifiers included."""
        return {
            **self.to_dict(),
            "item_id": self.item_id,
            "version_id": self.version_id,
            "content_fingerprint": self.content_fingerprint,
            "provenance_fingerprint": self.provenance_fingerprint,
            "retention_fingerprint": self.retention_fingerprint,
            "duplicate_key": self.duplicate_key,
            "scope_path": self.scope.path,
            "reference_ids": list(self.reference_ids),
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.item} (r{self.revision}, {self.status.value}, {self.grounding.value})"


def _require_reason(reason: str, *, action: str) -> str:
    """Return a non-empty reason, refusing a blank one.

    Args:
        reason: What the caller wrote.
        action: The transition being performed, for the error message.

    Returns:
        The reason, stripped.

    Raises:
        MemorySpecError: If it is blank.
    """
    stripped = reason.strip()
    if not stripped:
        message = f"a {action} states why; an unexplained change is a change nobody can audit"
        raise MemorySpecError(message, context={"action": action})
    return stripped


def _entries(payload: Mapping[str, Any], key: str) -> Iterable[Mapping[str, Any]]:
    """Return a stored sequence of documents, refusing anything else.

    Args:
        payload: The stored document.
        key: The field holding the sequence.

    Returns:
        The entries.

    Raises:
        MemorySpecError: If an entry is not a mapping.
    """
    collected: list[Mapping[str, Any]] = []
    for entry in payload.get(key) or ():
        if not isinstance(entry, dict):
            message = "a stored memory entry is not a JSON object"
            raise MemorySpecError(message, context={"field": key, "type": type(entry).__name__})
        collected.append(entry)
    return collected


@dataclass(frozen=True, slots=True, kw_only=True)
class MemoryAnnotation:
    """What an author wrote *about* a memory, as opposed to what the memory says.

    Three fields, and all three are somebody's words. A summary is written, not
    generated - rev. §26 of the module contract forbids automatic summarisation and
    there is no code path here that produces one. Tags are applied, not derived -
    there is no auto-tagger. Confidence is stated in prose, not computed, and it is
    text rather than a number because a float invites an average, an average
    invites a threshold, and a threshold is a decision this layer must not make.

    The annotation is **inside the version identity**, via
    :attr:`~MemoryVersion.annotation_fingerprint`. Re-summarising or re-tagging a
    memory is therefore a new revision naming its parent, never an edit: the
    filing somebody did in 2019 is still readable after somebody re-files it in
    2026, which is the whole point of rev. §14's immutability.

    Attributes:
        summary: The author's own precis, or empty. Never generated.
        tags: Labels the author applied, sorted and deduplicated by the version
            that holds them.
        stated_confidence: How sure the author was, in their own words.

    Example:
        >>> annotation = MemoryAnnotation(
        ...     summary="ridge sweep destabilised the feature",
        ...     tags=("eurusd", "m5"),
        ...     stated_confidence="high - but one run only",
        ... )
        >>> annotation.is_empty
        False
        >>> MemoryAnnotation().is_empty
        True
        >>> annotation.fingerprint == MemoryAnnotation(
        ...     summary="ridge sweep destabilised the feature",
        ...     tags=("eurusd", "m5"),
        ...     stated_confidence="high - but one run only",
        ... ).fingerprint
        True
    """

    summary: str = ""
    tags: tuple[str, ...] = ()
    stated_confidence: str = ""

    @property
    def is_empty(self) -> bool:
        """Return whether nobody has annotated this memory.

        Returns:
            Whether all three fields are blank. An unannotated memory is a normal
            thing to hold - rev. §26 makes annotation an authored act, so most memories
            arrive without one and nothing fills the gap.
        """
        return not (self.summary or self.tags or self.stated_confidence)

    @property
    def fingerprint(self) -> str:
        """Return the digest folded into the version identity.

        Returns:
            The digest over the three fields. **Adding a field to this class
            changes every version identifier in every store**, which is why the
            class holds exactly the three the version already carried and why a
            fourth would need the engine version bumped alongside it.
        """
        return hash_value(
            {
                "summary": self.summary,
                "tags": list(self.tags),
                "stated_confidence": self.stated_confidence,
            }
        )
