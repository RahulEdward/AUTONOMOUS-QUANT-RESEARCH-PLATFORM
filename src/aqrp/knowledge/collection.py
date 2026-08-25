"""A named, immutable grouping of statements.

:class:`KnowledgeCollection` is how a caller says "these seventeen versions, as
they stood, are what the March review was about". It is not a folder and not a
saved query: membership is a fixed set of version identifiers, it is in the
collection's identity, and adding a member therefore produces a *new* collection
rather than editing one.

That is the whole design, and it exists so that a citation means something. A
report that cites a collection cites a set of statements that cannot change
afterwards. A collection that could gain a member would let a document written in
March silently come to refer to work done in November, and nobody reading either
would be able to tell.

**A collection groups versions, not items.** The distinction matters: an item is
the claim and a version is the statement of it, and a review that meant "whatever
the current version happens to be" would be exactly the mutable thing this record
refuses to be. A caller who wants the current statements builds the collection from
:meth:`~aqrp.knowledge.store.KnowledgeStore.latest_version` at the moment of
building it, and the collection records what that was.

**Nothing here orders, ranks or selects.** A collection has no primary member, no
head, no ordering beyond identifier order, and no method that picks one member out
of the set.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.knowledge.identity import canonical_payload, collection_identity
from aqrp.knowledge.serialization import (
    field_mapping,
    field_str,
    field_tuple,
    read_schema_version,
    require_text,
    sorted_mapping,
    sorted_tuple,
    stamp,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

__all__ = ["KnowledgeCollection"]


@dataclass(frozen=True, slots=True, kw_only=True)
class KnowledgeCollection:
    """One named, fixed set of knowledge versions.

    Attributes:
        name: What it is called. Required and in the identity.
        purpose: What it is for, in one line. In the identity, because two
            collections over the same members assembled for two different reasons
            are two collections.
        member_ids: The versions in it. Order-independent and de-duplicated.
        author: Who assembled it.
        metadata: Structured metadata. Not in the identity.

    Raises:
        KnowledgeSpecError: If the name is blank or the metadata is not
            canonically serialisable.

    Example:
        >>> review = KnowledgeCollection(
        ...     name="march-review", purpose="items reviewed", member_ids=("kv-b", "kv-a")
        ... )
        >>> review.member_ids
        ('kv-a', 'kv-b')
        >>> review.collection_id.startswith("kc-")
        True
        >>> widened = review.with_members(["kv-c"])
        >>> widened.collection_id == review.collection_id
        False
    """

    name: str
    purpose: str = ""
    member_ids: tuple[str, ...] = ()
    author: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Normalise the membership and refuse an unnamed collection.

        Raises:
            KnowledgeSpecError: If the name is blank or the metadata is not
                canonically serialisable.
        """
        object.__setattr__(
            self, "name", require_text(self.name, field="name", subject="a knowledge collection")
        )
        object.__setattr__(self, "member_ids", sorted_tuple(self.member_ids))
        canonical_payload(dict(self.metadata), field="collection.metadata")

    @property
    def collection_id(self) -> str:
        """Return this collection's deterministic identifier.

        Returns:
            The identifier under the ``kc-`` prefix, over the name, the purpose and
            the sorted membership.
        """
        return collection_identity(name=self.name, purpose=self.purpose, member_ids=self.member_ids)

    def __len__(self) -> int:
        """Return how many versions are in the collection."""
        return len(self.member_ids)

    def __contains__(self, version_id: object) -> bool:
        """Return whether a version identifier is a member."""
        return version_id in self.member_ids

    def with_members(self, version_ids: Iterable[str]) -> KnowledgeCollection:
        """Return a new collection with further members added.

        Args:
            version_ids: The versions to add.

        Returns:
            A new collection with a new identity. The original is untouched, which
            is the point: a citation of the original still means what it meant.

        Example:
            >>> base = KnowledgeCollection(name="x", member_ids=("kv-a",))
            >>> base.with_members(["kv-b"]).member_ids
            ('kv-a', 'kv-b')
            >>> base.member_ids
            ('kv-a',)
        """
        return KnowledgeCollection(
            name=self.name,
            purpose=self.purpose,
            member_ids=(*self.member_ids, *version_ids),
            author=self.author,
            metadata=self.metadata,
        )

    def without_members(self, version_ids: Iterable[str]) -> KnowledgeCollection:
        """Return a new collection with members removed.

        Args:
            version_ids: The versions to drop.

        Returns:
            A new collection with a new identity. **Nothing is deleted**: the
            versions remain in the store and the original collection remains
            exactly as it was. This narrows a grouping, it does not erase
            knowledge.
        """
        dropped = set(version_ids)
        return KnowledgeCollection(
            name=self.name,
            purpose=self.purpose,
            member_ids=tuple(member for member in self.member_ids if member not in dropped),
            author=self.author,
            metadata=self.metadata,
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
        return stamp(
            {
                "name": self.name,
                "purpose": self.purpose,
                "member_ids": list(self.member_ids),
                "author": self.author,
                "metadata": sorted_mapping(self.metadata),
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> KnowledgeCollection:
        """Rebuild a collection from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed collection.

        Raises:
            KnowledgeSpecError: If the schema version is unsupported.
        """
        read_schema_version(payload, record="collection")
        return cls(
            name=field_str(payload, "name"),
            purpose=field_str(payload, "purpose"),
            member_ids=field_tuple(payload, "member_ids"),
            author=field_str(payload, "author"),
            metadata=field_mapping(payload, "metadata"),
        )

    def describe(self) -> dict[str, Any]:
        """Return the collection as a JSON-ready mapping, identifier included."""
        return {
            **self.to_dict(),
            "collection_id": self.collection_id,
            "size": len(self.member_ids),
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.name} ({len(self.member_ids)} versions)"
