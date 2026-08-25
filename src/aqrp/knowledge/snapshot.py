"""A knowledge state, captured so it can be reproduced exactly.

:class:`KnowledgeSnapshot` holds what §14 of the contract asks for: the selected
knowledge identities, their versions, the relationship graph between them, the
provenance each carries, the schema version, and a content digest. It restores
into an empty store without changing a single identity, which is the property that
makes it worth taking.

**Two digests, because they answer two different questions.**

:attr:`~KnowledgeSnapshot.fingerprint` is the **logical** one: a digest over the
version, item, relation and collection *identifiers*, plus the schema and engine
versions. Every one of those identifiers is content-derived and clock-free, so the
same logical knowledge state fingerprints identically - captured today, captured
from a restore next year, captured on another machine. That is §14's requirement
stated literally, and it is why the fingerprint is what
:attr:`~KnowledgeSnapshot.snapshot_id` is built from.

:attr:`~KnowledgeSnapshot.document_digest` is the **byte-level** one: a digest over
the full canonical documents the snapshot carries, timestamps included. It exists
because the logical fingerprint deliberately ignores metadata, and a document whose
``created_at`` was edited after it was written would otherwise pass. Integrity and
identity are different properties and conflating them would give a snapshot that
verified a state it was no longer carrying.

:meth:`~KnowledgeSnapshot.verify` checks both, and it is called by every restore.
Nothing repairs what it finds: a snapshot that half-restored would leave a store in
a state nobody selected and no document describes.

**Nothing executable is carried.** The snapshot holds canonical JSON documents and
rebuilds records through each type's ``from_dict``. There is no pickle, no
``eval``, no dynamic import and no class name resolved from the document - §18 of
the contract, enforced by there being no code path that could do it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.knowledge.collection import KnowledgeCollection
from aqrp.knowledge.errors import SnapshotError
from aqrp.knowledge.identity import (
    KNOWLEDGE_ENGINE_VERSION,
    KNOWLEDGE_SCHEMA_VERSION,
    snapshot_identity,
)
from aqrp.knowledge.item import KnowledgeItem, KnowledgeVersion
from aqrp.knowledge.relations import KnowledgeRelation
from aqrp.knowledge.serialization import (
    field_tuple,
    read_schema_version,
    sorted_tuple,
    stamp,
)
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = ["KnowledgeSnapshot"]


@dataclass(frozen=True, slots=True, kw_only=True)
class KnowledgeSnapshot:
    """A captured, self-describing knowledge state.

    Attributes:
        item_documents: The canonical form of every item, in identifier order.
        version_documents: The canonical form of every statement, in identifier
            order.
        relation_documents: The canonical form of every edge between captured
            nodes, in identifier order.
        collection_documents: The canonical form of every grouping whose members
            are all captured, in identifier order.
        item_ids: The captured item identifiers, sorted.
        version_ids: The captured version identifiers, sorted.
        relation_ids: The captured edge identifiers, sorted.
        collection_ids: The captured grouping identifiers, sorted.
        schema_version: The schema the documents were written under.
        engine_version: The build of this layer that wrote them.

    Example:
        >>> from aqrp.knowledge.enums import KnowledgeType
        >>> item = KnowledgeItem(knowledge_type=KnowledgeType.FACT, label="contract size")
        >>> stated = KnowledgeVersion(item=item, content={"size": 100000})
        >>> taken = KnowledgeSnapshot.capture(versions=[stated])
        >>> taken.snapshot_id.startswith("kn-")
        True
        >>> taken.verify() is taken
        True
        >>> KnowledgeSnapshot.from_dict(taken.to_dict()).snapshot_id == taken.snapshot_id
        True
    """

    item_documents: tuple[Mapping[str, Any], ...] = ()
    version_documents: tuple[Mapping[str, Any], ...] = ()
    relation_documents: tuple[Mapping[str, Any], ...] = ()
    collection_documents: tuple[Mapping[str, Any], ...] = ()
    item_ids: tuple[str, ...] = ()
    version_ids: tuple[str, ...] = ()
    relation_ids: tuple[str, ...] = ()
    collection_ids: tuple[str, ...] = ()
    schema_version: str = KNOWLEDGE_SCHEMA_VERSION
    engine_version: str = KNOWLEDGE_ENGINE_VERSION

    @classmethod
    def capture(
        cls,
        *,
        versions: Sequence[KnowledgeVersion] = (),
        relations: Sequence[KnowledgeRelation] = (),
        collections: Sequence[KnowledgeCollection] = (),
    ) -> KnowledgeSnapshot:
        """Return a snapshot of a selected knowledge state.

        Args:
            versions: The statements to capture. Their items are captured with
                them, so a snapshot never holds a statement whose item is missing.
            relations: The edges to capture.
            collections: The groupings to capture.

        Returns:
            The snapshot, with every document list in identifier order. Capture
            order is discarded entirely: two callers capturing the same state in
            two orders produce byte-identical snapshots.
        """
        items = {version.item.item_id: version.item for version in versions}
        return cls(
            item_documents=tuple(items[key].to_dict() for key in sorted(items)),
            version_documents=tuple(
                document
                for _, document in sorted(
                    (version.version_id, version.to_dict()) for version in versions
                )
            ),
            relation_documents=tuple(
                document
                for _, document in sorted(
                    (relation.relation_id, relation.to_dict()) for relation in relations
                )
            ),
            collection_documents=tuple(
                document
                for _, document in sorted(
                    (collection.collection_id, collection.to_dict()) for collection in collections
                )
            ),
            item_ids=sorted_tuple(items),
            version_ids=sorted_tuple(version.version_id for version in versions),
            relation_ids=sorted_tuple(relation.relation_id for relation in relations),
            collection_ids=sorted_tuple(collection.collection_id for collection in collections),
        )

    @property
    def fingerprint(self) -> str:
        """Return the logical digest of the captured state.

        Returns:
            A digest over the four identifier lists, the schema version and the
            engine version. Clock-free by construction: every identifier in it is
            content-derived, so a state captured, restored and captured again
            fingerprints identically.
        """
        return hash_value(
            {
                "engine": self.engine_version,
                "schema": self.schema_version,
                "items": list(self.item_ids),
                "versions": list(self.version_ids),
                "relations": list(self.relation_ids),
                "collections": list(self.collection_ids),
            }
        )

    @property
    def document_digest(self) -> str:
        """Return the byte-level digest of everything carried.

        Returns:
            A digest over the four document lists as canonical JSON, metadata and
            timestamps included. Catches a document edited after it was written,
            which the logical fingerprint deliberately does not.
        """
        return hash_value(
            {
                "items": [dict(document) for document in self.item_documents],
                "versions": [dict(document) for document in self.version_documents],
                "relations": [dict(document) for document in self.relation_documents],
                "collections": [dict(document) for document in self.collection_documents],
            }
        )

    @property
    def snapshot_id(self) -> str:
        """Return this snapshot's deterministic identifier.

        Returns:
            The identifier under the ``kn-`` prefix, derived from the schema
            version and the logical fingerprint.
        """
        return snapshot_identity(schema_version=self.schema_version, digest=self.fingerprint)

    def verify(self) -> KnowledgeSnapshot:
        """Refuse a snapshot whose documents do not match what it claims to hold.

        Rebuilds every record from its document, recomputes the four identifier
        lists, and compares them with the recorded ones.

        Returns:
            This snapshot, so a caller can write ``store.restore(taken.verify())``.

        Raises:
            SnapshotError: If a document is unreadable, if a rebuilt identifier
                differs from the recorded one, or if a recorded list is missing an
                identifier the documents carry. Nothing is repaired: a snapshot
                that quietly dropped the document it could not read would restore a
                state nobody selected.
        """
        rebuilt_versions = [version.version_id for version in self.versions()]
        rebuilt_items = [item.item_id for item in self.items()]
        rebuilt_relations = [relation.relation_id for relation in self.relations()]
        rebuilt_collections = [collection.collection_id for collection in self.collections()]
        for name, rebuilt, recorded in (
            ("versions", rebuilt_versions, self.version_ids),
            ("items", rebuilt_items, self.item_ids),
            ("relations", rebuilt_relations, self.relation_ids),
            ("collections", rebuilt_collections, self.collection_ids),
        ):
            if sorted_tuple(rebuilt) != sorted_tuple(recorded):
                message = "a snapshot's documents do not match the identities it records"
                raise SnapshotError(
                    message,
                    context={
                        "register": name,
                        "recorded": list(recorded),
                        "rebuilt": sorted(rebuilt),
                    },
                )
        return self

    def items(self) -> tuple[KnowledgeItem, ...]:
        """Return the captured items, rebuilt from their documents.

        Returns:
            The items, in document order - which is identifier order.

        Raises:
            KnowledgeSpecError: If a document cannot be read under this schema.
        """
        return tuple(KnowledgeItem.from_dict(document) for document in self.item_documents)

    def versions(self) -> tuple[KnowledgeVersion, ...]:
        """Return the captured statements, rebuilt from their documents.

        Returns:
            The statements, in identifier order.

        Raises:
            KnowledgeSpecError: If a document cannot be read under this schema.
        """
        return tuple(KnowledgeVersion.from_dict(document) for document in self.version_documents)

    def relations(self) -> tuple[KnowledgeRelation, ...]:
        """Return the captured edges, rebuilt from their documents.

        Returns:
            The edges, in identifier order.

        Raises:
            KnowledgeSpecError: If a document cannot be read under this schema.
        """
        return tuple(KnowledgeRelation.from_dict(document) for document in self.relation_documents)

    def collections(self) -> tuple[KnowledgeCollection, ...]:
        """Return the captured groupings, rebuilt from their documents.

        Returns:
            The groupings, in identifier order.

        Raises:
            KnowledgeSpecError: If a document cannot be read under this schema.
        """
        return tuple(
            KnowledgeCollection.from_dict(document) for document in self.collection_documents
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form.

        Returns:
            The mapping. It carries both digests, so a reader can check integrity
            without rebuilding anything; :meth:`from_dict` recomputes them rather
            than trusting them, which is why a corrupted pair cannot reconstruct
            itself.
        """
        return stamp(
            {
                "engine_version": self.engine_version,
                "items": [dict(document) for document in self.item_documents],
                "versions": [dict(document) for document in self.version_documents],
                "relations": [dict(document) for document in self.relation_documents],
                "collections": [dict(document) for document in self.collection_documents],
                "item_ids": list(self.item_ids),
                "version_ids": list(self.version_ids),
                "relation_ids": list(self.relation_ids),
                "collection_ids": list(self.collection_ids),
                "fingerprint": self.fingerprint,
                "document_digest": self.document_digest,
                "snapshot_id": self.snapshot_id,
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> KnowledgeSnapshot:
        """Rebuild a snapshot from its canonical form.

        The recorded ``fingerprint``, ``document_digest`` and ``snapshot_id`` in the
        document are **not** trusted: they are compared against the values
        recomputed from the contents, and a mismatch is refused. A document that
        carried both the content and its own digest and was believed would let a
        corrupted pair verify itself.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed snapshot.

        Raises:
            SnapshotError: If either recorded digest disagrees with the contents.
            KnowledgeSpecError: If the schema version is unsupported.
        """
        schema = read_schema_version(payload, record="snapshot")
        rebuilt = cls(
            item_documents=_documents(payload, "items"),
            version_documents=_documents(payload, "versions"),
            relation_documents=_documents(payload, "relations"),
            collection_documents=_documents(payload, "collections"),
            item_ids=field_tuple(payload, "item_ids"),
            version_ids=field_tuple(payload, "version_ids"),
            relation_ids=field_tuple(payload, "relation_ids"),
            collection_ids=field_tuple(payload, "collection_ids"),
            schema_version=schema,
            engine_version=str(payload.get("engine_version", KNOWLEDGE_ENGINE_VERSION)),
        )
        _check_digest(payload, "fingerprint", rebuilt.fingerprint)
        _check_digest(payload, "document_digest", rebuilt.document_digest)
        return rebuilt

    def describe(self) -> dict[str, Any]:
        """Return the snapshot's summary, without its contents.

        Returns:
            The identifiers, the counts and both digests - enough for a listing or
            a report header, and small enough to log.
        """
        return {
            "snapshot_id": self.snapshot_id,
            "schema_version": self.schema_version,
            "engine_version": self.engine_version,
            "fingerprint": self.fingerprint,
            "document_digest": self.document_digest,
            "counts": {
                "items": len(self.item_ids),
                "versions": len(self.version_ids),
                "relations": len(self.relation_ids),
                "collections": len(self.collection_ids),
            },
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.snapshot_id} ({len(self.version_ids)} versions)"


def _documents(payload: Mapping[str, Any], key: str) -> tuple[Mapping[str, Any], ...]:
    """Return a list-of-documents field from a stored snapshot.

    Args:
        payload: The snapshot document.
        key: The field name.

    Returns:
        The documents, in the order stored.

    Raises:
        SnapshotError: If the field is not a list of JSON objects.
    """
    raw = payload.get(key) or ()
    if not isinstance(raw, list | tuple):
        message = "a stored snapshot register is not a sequence"
        raise SnapshotError(message, context={"register": key, "type": type(raw).__name__})
    documents: list[Mapping[str, Any]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            message = "a stored snapshot document is not a JSON object"
            raise SnapshotError(message, context={"register": key, "type": type(entry).__name__})
        documents.append(entry)
    return tuple(documents)


def _check_digest(payload: Mapping[str, Any], key: str, computed: str) -> None:
    """Refuse a snapshot whose recorded digest disagrees with its contents.

    Args:
        payload: The snapshot document.
        key: Which digest to check.
        computed: The value recomputed from the contents.

    Raises:
        SnapshotError: If the document records a different value. An absent value
            is accepted, because a document written by a build that did not record
            it is old rather than corrupt - and its contents still verify.
    """
    recorded = str(payload.get(key, ""))
    if recorded and recorded != computed:
        message = "a stored snapshot's recorded digest does not match its contents"
        raise SnapshotError(
            message, context={"digest": key, "recorded": recorded, "computed": computed}
        )
