"""What is known, and every statement of it that was ever made.

Two records, and the split between them is the one thing in this package that has
to be right.

:class:`KnowledgeItem` is the **logical** piece of knowledge: a type, a label and
the scope the claim is stated within. It is coarse on purpose - every statement
ever made about it shares one ``ki-`` identifier - and it is what makes "show me
the history of this claim" a lookup rather than a search.

:class:`KnowledgeVersion` is one **immutable statement** of it: the structured
content, the provenance, the evidence, the status, the quality label, the author,
the tags, and the version it revises. It is frozen, it is identified by its
content, and nothing anywhere edits one.

**An update is a new version, never an overwrite.** §6 of the contract requires
it and this is where the requirement is met. :meth:`KnowledgeVersion.revise`
produces revision *n+1* naming *n* as its parent and leaves *n* exactly as it was.
So do :meth:`~KnowledgeVersion.retract`, :meth:`~KnowledgeVersion.archive`,
:meth:`~KnowledgeVersion.supersede`, :meth:`~KnowledgeVersion.activate` and
:meth:`~KnowledgeVersion.relabel`: a change of standing is a statement somebody
made, and it deserves a record of its own rather than a field somebody set.

The status transitions carry the **same content fingerprint** as the version they
follow, which is the honest encoding of what happened: retracting a claim does not
change what the claim said. It changes whether anybody stands behind it. A reader
three years later sees both facts, separately, with the author of each.

**Two identical statements produce one identity.** The version identifier covers
the item, the content fingerprint, the provenance fingerprint, the parent, the
revision, the status, the quality label, the author and the annotation
fingerprint. Two researchers who independently record the same finding from the
same run derive the same ``kv-`` identifier, which is what makes storing it twice a
no-op rather than a duplicate. Change the *source* and the identifier changes even
though the words did not - §6 again, and it is the half of the rule that is easy to
forget: the same sentence supported by a different run is a different claim.

**Nothing here concludes anything.** There is no confidence, no weight, no score,
no truth value and no method that compares two versions to decide which is
better. The item holds what was said and what supports it; §10 and §21 leave the
judging to whoever is doing the research.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.knowledge.enums import ActorKind, KnowledgeQuality, KnowledgeStatus, KnowledgeType
from aqrp.knowledge.errors import KnowledgeSpecError
from aqrp.knowledge.evidence import KnowledgeEvidence
from aqrp.knowledge.guard import check_content_is_data
from aqrp.knowledge.identity import (
    canonical_payload,
    content_digest,
    duplicate_key,
    item_identity,
    normalise_label,
    version_identity,
)
from aqrp.knowledge.provenance import KnowledgeProvenance
from aqrp.knowledge.serialization import (
    field_int,
    field_mapping,
    field_str,
    field_tuple,
    read_schema_version,
    require_text,
    sorted_mapping,
    sorted_tuple,
    stamp,
    timestamp_from_text,
    timestamp_to_text,
    utc_now,
)
from aqrp.knowledge.source import KnowledgeReference
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import datetime

__all__ = ["KnowledgeItem", "KnowledgeVersion"]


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
        KnowledgeSpecError: If the value is not a member.
    """
    raw = field_str(payload, key)
    try:
        return enum_type(raw)
    except ValueError as exc:
        message = "stored value is not a member of the vocabulary"
        raise KnowledgeSpecError(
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
class KnowledgeItem:
    """One logical piece of knowledge, independent of how it was stated.

    Attributes:
        knowledge_type: What kind of thing this is. In the identity: the same
            sentence recorded as a hypothesis and as a result are two different
            objects, and collapsing them would destroy the only distinction that
            makes a research archive worth keeping.
        label: The human title, stored exactly as written. Normalised only on its
            way into the identity, so that two spellings of one claim are one item
            with two labels rather than two items nobody reconciles.
        scope: What the claim is stated *within* - the instrument, dataset, regime
            or study it concerns. In the identity, because two findings with the
            same words about two different instruments are two findings.
        categories: How the item is filed. Not in the item identity; see
            :class:`KnowledgeVersion`, which carries the tags and categories of the
            statement rather than of the logical item.
        metadata: Structured metadata about the item. Not in the identity.

    Raises:
        KnowledgeSpecError: If the label is blank or the scope or metadata is not
            canonically serialisable.

    Example:
        >>> item = KnowledgeItem(
        ...     knowledge_type=KnowledgeType.OBSERVATION,
        ...     label="Feature X carries no signal after costs",
        ...     scope={"instrument": "EURUSD"},
        ... )
        >>> item.item_id.startswith("ki-")
        True
        >>> item.normalised_label
        'feature x carries no signal after costs'
    """

    knowledge_type: KnowledgeType
    label: str
    scope: Mapping[str, Any] = field(default_factory=dict)
    categories: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse an item that cannot be identified or stored.

        Raises:
            KnowledgeSpecError: If the label is blank, or the scope or metadata is
                not canonically serialisable.
        """
        object.__setattr__(
            self, "label", require_text(self.label, field="label", subject="a knowledge item")
        )
        object.__setattr__(self, "categories", sorted_tuple(self.categories))
        canonical_payload(dict(self.scope), field="item.scope")
        canonical_payload(dict(self.metadata), field="item.metadata")
        normalise_label(self.label)

    @property
    def item_id(self) -> str:
        """Return the logical identifier every version of this item shares.

        Returns:
            The identifier under the ``ki-`` prefix.
        """
        return item_identity(
            knowledge_type=self.knowledge_type.value,
            label=self.label,
            scope=dict(self.scope),
        )

    @property
    def normalised_label(self) -> str:
        """Return the label in the form the identity is derived from.

        Returns:
            The whitespace-collapsed, case-folded label.
        """
        return normalise_label(self.label)

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
        return stamp(
            {
                "knowledge_type": self.knowledge_type.value,
                "label": self.label,
                "scope": sorted_mapping(self.scope),
                "categories": list(self.categories),
                "metadata": sorted_mapping(self.metadata),
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> KnowledgeItem:
        """Rebuild an item from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed item.

        Raises:
            KnowledgeSpecError: If the schema version is unsupported or the type
                is not a member of the vocabulary.
        """
        read_schema_version(payload, record="item")
        return cls(
            knowledge_type=_read_enum(payload, "knowledge_type", KnowledgeType, record="item"),
            label=field_str(payload, "label"),
            scope=field_mapping(payload, "scope"),
            categories=field_tuple(payload, "categories"),
            metadata=field_mapping(payload, "metadata"),
        )

    def describe(self) -> dict[str, Any]:
        """Return the item as a JSON-ready mapping, identifier included."""
        return {
            **self.to_dict(),
            "item_id": self.item_id,
            "normalised_label": self.normalised_label,
            "is_claim": self.knowledge_type.is_claim,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.knowledge_type.value}: {self.label}"


@dataclass(frozen=True, slots=True, kw_only=True)
class KnowledgeVersion:
    """One immutable statement of a knowledge item.

    Attributes:
        item: The logical item this states. Embedded rather than referenced by
            identifier so that a version document is self-describing: a snapshot,
            an export or a single file can be read without the store that produced
            it, which is what §14 and §15 need.
        content: The structured content. A mapping, canonically serialisable, and
            never a free-form blob: §2 forbids collapsing the eight kinds of
            knowledge into text, and a mapping is what lets an observation carry
            ``{"metric": "sharpe", "value": 0.31, "sample": "2019-2021"}`` instead
            of a sentence nobody can query.
        provenance: Where it came from. Defaults to
            :meth:`~aqrp.knowledge.provenance.KnowledgeProvenance.unknown`, which is
            the honest default and the one §4 asks for.
        evidence: What supports it. Stored, never weighed.
        references: Citations of things outside the platform.
        revision: The ordinal within the item, from zero.
        parent_version: The version this follows, when it follows one.
        status: Where this statement stands.
        quality: How established it is, as a label. Never computed here.
        author: Who or what asserted it.
        author_kind: What sort of actor that is.
        summary: A one-line human summary, written by the author. **Never
            generated**: §21 forbids automatic summarisation, and nothing in this
            package writes into this field.
        tags: How the statement is filed.
        created_at: When it was written. Metadata only - it reaches no identifier,
            no fingerprint and no snapshot digest.
        metadata: Structured metadata. Not in any identity.

    Raises:
        KnowledgeSpecError: If the revision is negative, the content is not a
            canonically serialisable mapping, or a required text field is blank.

    Example:
        >>> item = KnowledgeItem(knowledge_type=KnowledgeType.RESULT, label="No edge after costs")
        >>> stated = KnowledgeVersion(item=item, content={"net_return": -0.4})
        >>> stated.revision
        0
        >>> stated.version_id.startswith("kv-")
        True
        >>> withdrawn = stated.retract(reason="cost model was wrong", author="rk")
        >>> withdrawn.revision
        1
        >>> withdrawn.status
        <KnowledgeStatus.RETRACTED: 'retracted'>
        >>> withdrawn.content_fingerprint == stated.content_fingerprint
        True
        >>> withdrawn.version_id == stated.version_id
        False
    """

    item: KnowledgeItem
    content: Mapping[str, Any] = field(default_factory=dict)
    provenance: KnowledgeProvenance = field(default_factory=KnowledgeProvenance.unknown)
    evidence: tuple[KnowledgeEvidence, ...] = ()
    references: tuple[KnowledgeReference, ...] = ()
    revision: int = 0
    parent_version: str = ""
    status: KnowledgeStatus = KnowledgeStatus.DRAFT
    quality: KnowledgeQuality = KnowledgeQuality.UNVERIFIED
    author: str = ""
    author_kind: ActorKind = ActorKind.UNKNOWN
    summary: str = ""
    tags: tuple[str, ...] = ()
    created_at: datetime = field(default_factory=utc_now)
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Normalise the order-independent fields and refuse a malformed version.

        Raises:
            KnowledgeSpecError: If the revision is negative, the content is not a
                mapping, or anything is not canonically serialisable.
            ForbiddenCapabilityError: If the content holds something that is not
                plain data - §18 of the contract, checked here so the refusal names
                the offending key.
        """
        if self.revision < 0:
            message = "a knowledge version's revision ordinal counts from zero"
            raise KnowledgeSpecError(message, context={"revision": self.revision})
        if not isinstance(self.content, dict):
            message = (
                "knowledge content is a structured mapping, not a text blob; "
                "collapsing the eight kinds of knowledge into prose is what §2 forbids"
            )
            raise KnowledgeSpecError(message, context={"type": type(self.content).__name__})
        object.__setattr__(self, "tags", sorted_tuple(self.tags))
        check_content_is_data(dict(self.content))
        canonical_payload(dict(self.content), field="version.content")
        canonical_payload(dict(self.metadata), field="version.metadata")

    @property
    def item_id(self) -> str:
        """Return the logical item this states.

        Returns:
            The ``ki-`` identifier.
        """
        return self.item.item_id

    @property
    def content_fingerprint(self) -> str:
        """Return the digest of the structured content alone.

        Returns:
            The digest. Two identical statements produce the same value whatever
            order the mappings were built in, which is §6's requirement that
            identical knowledge objects produce the same content identity.
            Unchanged by a status transition, a re-tagging or a change of author -
            all of which change the *version* and none of which change what was
            said.
        """
        return content_digest(dict(self.content), field="version.content")

    @property
    def provenance_fingerprint(self) -> str:
        """Return the digest of the provenance.

        Returns:
            The ``kp-`` identifier of the provenance record.
        """
        return self.provenance.fingerprint()

    @property
    def annotation_fingerprint(self) -> str:
        """Return the digest of how this statement is filed and summarised.

        Returns:
            A digest over the summary, the tags and the item's categories. Folded
            into the version identity so that re-filing a statement produces a new
            revision rather than an in-place edit of a record this module promises
            is immutable. See :func:`~aqrp.knowledge.identity.version_identity` for
            why this departs from Module 022's rule about tags.
        """
        return hash_value(
            {
                "summary": self.summary,
                "tags": list(self.tags),
                "categories": list(self.item.categories),
            }
        )

    @property
    def version_id(self) -> str:
        """Return this statement's deterministic identifier.

        Returns:
            The identifier under the ``kv-`` prefix.
        """
        return version_identity(
            self.item_id,
            content_fingerprint=self.content_fingerprint,
            provenance_fingerprint=self.provenance_fingerprint,
            revision=self.revision,
            parent_version=self.parent_version,
            status=self.status.value,
            quality=self.quality.value,
            author=self.author,
            annotation_fingerprint=self.annotation_fingerprint,
        )

    @property
    def duplicate_key(self) -> str:
        """Return the key this statement shares with a duplicate of it.

        Returns:
            The digest over the content and provenance fingerprints, from
            :func:`~aqrp.knowledge.identity.duplicate_key`. Two statements sharing
            it say the same thing on the same basis. **Nothing merges on it**: §9
            requires that separate source references be preserved and forbids
            automatic merging, so this is a grouping key a caller reads and never
            an action this package takes.

        Example:
            >>> item = KnowledgeItem(knowledge_type=KnowledgeType.FACT, label="Contract size 100k")
            >>> KnowledgeVersion(item=item, content={"size": 100000}).duplicate_key == (
            ...     KnowledgeVersion(item=item, content={"size": 100000}, author="rk").duplicate_key
            ... )
            True
        """
        return duplicate_key(
            content_fingerprint=self.content_fingerprint,
            provenance_fingerprint=self.provenance_fingerprint,
        )

    @property
    def evidence_ids(self) -> tuple[str, ...]:
        """Return the identifiers of every piece of evidence, sorted.

        Returns:
            The ``ke-`` identifiers.
        """
        return sorted_tuple(entry.evidence_id for entry in self.evidence)

    def _next(
        self,
        *,
        content: Mapping[str, Any],
        provenance: KnowledgeProvenance,
        status: KnowledgeStatus,
        quality: KnowledgeQuality,
        author: str,
        note: Mapping[str, Any],
    ) -> KnowledgeVersion:
        """Return the next revision, carrying everything not explicitly changed.

        The single place a successor version is built, so that "an update is a new
        version" is implemented once and cannot be forgotten by one of the six
        public methods that need it.

        Args:
            content: The content of the successor.
            provenance: Its provenance.
            status: Its status.
            quality: Its quality label.
            author: Who is making the change.
            note: Metadata to merge into the successor, recording why.

        Returns:
            Revision *n+1*, naming this version as its parent. This version is
            untouched and remains exactly as it was stored.
        """
        return KnowledgeVersion(
            item=self.item,
            content=content,
            provenance=provenance,
            evidence=self.evidence,
            references=self.references,
            revision=self.revision + 1,
            parent_version=self.version_id,
            status=status,
            quality=quality,
            author=author or self.author,
            author_kind=self.author_kind,
            summary=self.summary,
            tags=self.tags,
            metadata={**dict(self.metadata), **dict(note)},
        )

    def revise(
        self,
        *,
        content: Mapping[str, Any],
        provenance: KnowledgeProvenance | None = None,
        author: str = "",
        quality: KnowledgeQuality | None = None,
        reason: str = "",
    ) -> KnowledgeVersion:
        """Return a new version stating something different.

        Args:
            content: The new structured content.
            provenance: The new provenance; the existing one is carried forward
                when omitted.
            author: Who is restating it.
            quality: The new quality label. Carried forward when omitted. A move
                to ``VERIFIED`` is checked by
                :func:`aqrp.knowledge.guard.check_quality_label`, which the store
                calls on every write.
            reason: Why, recorded in the successor's metadata.

        Returns:
            Revision *n+1*, naming this version as its parent. §6 in one method:
            the previous statement is not overwritten, edited or marked; it stays
            in the store exactly as it was, and the new one names it.

        Raises:
            KnowledgeSpecError: If the new content is not a canonically
                serialisable mapping.

        Example:
            >>> item = KnowledgeItem(knowledge_type=KnowledgeType.RESULT, label="Sharpe estimate")
            >>> first = KnowledgeVersion(item=item, content={"sharpe": 0.31})
            >>> second = first.revise(content={"sharpe": 0.18}, reason="costs corrected")
            >>> second.parent_version == first.version_id
            True
            >>> second.content_fingerprint == first.content_fingerprint
            False
        """
        return self._next(
            content=content,
            provenance=provenance if provenance is not None else self.provenance,
            status=self.status,
            quality=quality if quality is not None else self.quality,
            author=author,
            note={"revision_reason": reason} if reason else {},
        )

    def relabel(
        self, *, tags: Sequence[str] = (), summary: str = "", author: str = ""
    ) -> KnowledgeVersion:
        """Return a new version filed differently, saying exactly the same thing.

        Args:
            tags: The new tags, replacing the old set.
            summary: The new one-line summary, written by a person. Carried
                forward when blank.
            author: Who is re-filing it.

        Returns:
            Revision *n+1* with an identical ``content_fingerprint``. Re-filing is
            a new version because a version is immutable; it is *cheap* because
            nothing about the claim changed, and it still groups with its
            predecessor under :attr:`duplicate_key`.

        Example:
            >>> item = KnowledgeItem(knowledge_type=KnowledgeType.FACT, label="Session opens 07:00")
            >>> first = KnowledgeVersion(item=item, content={"open": "07:00"})
            >>> filed = first.relabel(tags=["sessions", "london"])
            >>> filed.tags
            ('london', 'sessions')
            >>> filed.duplicate_key == first.duplicate_key
            True
        """
        successor = self._next(
            content=self.content,
            provenance=self.provenance,
            status=self.status,
            quality=self.quality,
            author=author,
            note={},
        )
        return KnowledgeVersion(
            item=successor.item,
            content=successor.content,
            provenance=successor.provenance,
            evidence=successor.evidence,
            references=successor.references,
            revision=successor.revision,
            parent_version=successor.parent_version,
            status=successor.status,
            quality=successor.quality,
            author=successor.author,
            author_kind=successor.author_kind,
            summary=summary or self.summary,
            tags=tuple(tags),
            metadata=successor.metadata,
        )

    def activate(self, *, author: str = "") -> KnowledgeVersion:
        """Return a new version asserting this statement.

        Args:
            author: Who is asserting it.

        Returns:
            Revision *n+1* with status ``ACTIVE`` and identical content. The usual
            move out of ``DRAFT``.
        """
        return self._next(
            content=self.content,
            provenance=self.provenance,
            status=KnowledgeStatus.ACTIVE,
            quality=self.quality,
            author=author,
            note={},
        )

    def supersede(self, *, author: str = "", successor_id: str = "") -> KnowledgeVersion:
        """Return a new version recording that this statement was replaced.

        Args:
            author: Who is recording the replacement.
            successor_id: What replaced it, where the caller knows. Recorded in
                metadata; the authoritative statement of the relationship is a
                ``supersedes`` edge in the relation graph.

        Returns:
            Revision *n+1* with status ``SUPERSEDED`` and identical content.
        """
        return self._next(
            content=self.content,
            provenance=self.provenance,
            status=KnowledgeStatus.SUPERSEDED,
            quality=self.quality,
            author=author,
            note={"superseded_by": successor_id} if successor_id else {},
        )

    def retract(self, *, reason: str, author: str = "") -> KnowledgeVersion:
        """Return a new version withdrawing this statement, preserving what it said.

        §16 of the contract: retraction must preserve the historical record, and
        knowledge is never erased merely because it turned out to be wrong. The
        successor carries the **same content** and the same content fingerprint;
        what changes is that nobody stands behind it any more, and who said so.

        Args:
            reason: Why it is being withdrawn. Required - an unexplained retraction
                is indistinguishable from a lost record, and the reason is usually
                the most valuable thing the archive learns from the episode.
            author: Who is withdrawing it.

        Returns:
            Revision *n+1* with status ``RETRACTED``.

        Raises:
            KnowledgeSpecError: If no reason is given.

        Example:
            >>> item = KnowledgeItem(knowledge_type=KnowledgeType.RESULT, label="Edge in ES")
            >>> first = KnowledgeVersion(item=item, content={"edge": True})
            >>> gone = first.retract(reason="lookahead in the feature", author="rk")
            >>> gone.content == first.content
            True
            >>> gone.metadata["retraction_reason"]
            'lookahead in the feature'
        """
        text = require_text(reason, field="reason", subject="a retraction")
        return self._next(
            content=self.content,
            provenance=self.provenance,
            status=KnowledgeStatus.RETRACTED,
            quality=self.quality,
            author=author,
            note={"retraction_reason": text},
        )

    def archive(self, *, reason: str = "", author: str = "") -> KnowledgeVersion:
        """Return a new version filing this statement away without withdrawing it.

        Args:
            reason: Why it is no longer current.
            author: Who is filing it.

        Returns:
            Revision *n+1* with status ``ARCHIVED`` and identical content. Distinct
            from a retraction: the claim is not disowned, it has simply stopped
            being about anything anybody is working on.
        """
        return self._next(
            content=self.content,
            provenance=self.provenance,
            status=KnowledgeStatus.ARCHIVED,
            quality=self.quality,
            author=author,
            note={"archive_reason": reason} if reason else {},
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
        return stamp(
            {
                "item": self.item.to_dict(),
                "content": sorted_mapping(self.content),
                "provenance": self.provenance.to_dict(),
                "evidence": [entry.to_dict() for entry in self.evidence],
                "references": [entry.to_dict() for entry in self.references],
                "revision": self.revision,
                "parent_version": self.parent_version,
                "status": self.status.value,
                "quality": self.quality.value,
                "author": self.author,
                "author_kind": self.author_kind.value,
                "summary": self.summary,
                "tags": list(self.tags),
                "created_at": timestamp_to_text(self.created_at),
                "metadata": sorted_mapping(self.metadata),
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> KnowledgeVersion:
        """Rebuild a version from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed version. ``from_dict(x.to_dict()) == x`` holds, which
            is §15's round-trip requirement.

        Raises:
            KnowledgeSpecError: If the schema version is unsupported or any
                enumerated field is not a member of its vocabulary.
        """
        read_schema_version(payload, record="version")
        return cls(
            item=KnowledgeItem.from_dict(field_mapping(payload, "item")),
            content=field_mapping(payload, "content"),
            provenance=KnowledgeProvenance.from_dict(field_mapping(payload, "provenance")),
            evidence=tuple(
                KnowledgeEvidence.from_dict(entry) for entry in _entries(payload, "evidence")
            ),
            references=tuple(
                KnowledgeReference.from_dict(entry) for entry in _entries(payload, "references")
            ),
            revision=field_int(payload, "revision"),
            parent_version=field_str(payload, "parent_version"),
            status=_read_enum(payload, "status", KnowledgeStatus, record="version"),
            quality=_read_enum(payload, "quality", KnowledgeQuality, record="version"),
            author=field_str(payload, "author"),
            author_kind=_read_enum(payload, "author_kind", ActorKind, record="version"),
            summary=field_str(payload, "summary"),
            tags=field_tuple(payload, "tags"),
            created_at=timestamp_from_text(field_str(payload, "created_at"), field="created_at"),
            metadata=field_mapping(payload, "metadata"),
        )

    def describe(self) -> dict[str, Any]:
        """Return the version as a JSON-ready mapping, derived values included."""
        return {
            **self.to_dict(),
            "version_id": self.version_id,
            "item_id": self.item_id,
            "content_fingerprint": self.content_fingerprint,
            "provenance_fingerprint": self.provenance_fingerprint,
            "annotation_fingerprint": self.annotation_fingerprint,
            "duplicate_key": self.duplicate_key,
            "evidence_ids": list(self.evidence_ids),
            "is_current": self.status.is_current,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.item.label} (r{self.revision}, {self.status.value})"


def _entries(payload: Mapping[str, Any], key: str) -> list[Mapping[str, Any]]:
    """Return a list-of-mappings field from a stored document.

    Args:
        payload: The document.
        key: The field name.

    Returns:
        The entries, or an empty list when absent.

    Raises:
        KnowledgeSpecError: If the field is not a list of mappings.
    """
    raw = payload.get(key) or ()
    if not isinstance(raw, list | tuple):
        message = "stored field is not a sequence"
        raise KnowledgeSpecError(message, context={"field": key, "type": type(raw).__name__})
    entries: list[Mapping[str, Any]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            message = "stored sequence entry is not a mapping"
            raise KnowledgeSpecError(message, context={"field": key, "type": type(entry).__name__})
        entries.append(entry)
    return entries
