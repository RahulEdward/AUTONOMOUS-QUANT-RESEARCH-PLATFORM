"""Where knowledge lives, behind a seam that does not care.

:class:`KnowledgeStore` is the protocol. Two implementations ship with Module 025 -
one in memory, one over a directory of canonical JSON files - and the protocol is
shaped so that SQLite, a relational database or an object store can be added later
without a caller changing a line.

**No external database is introduced, and §7 asks for none.** The reference store
is a dictionary and the durable one is a directory of files, both in the standard
library. A knowledge base that required a server to be running would be a knowledge
base that stopped recording whenever the server was down - and the finding that was
lost because the archive was unavailable is exactly the finding that most needed
recording.

**Four invariants hold in every implementation**, and they are the point of the
seam.

*Identity is content-derived and therefore stable.* Storing the same version twice
is a no-op. Storing different content under an identifier already held raises
:class:`~aqrp.knowledge.errors.DuplicateKnowledgeError` rather than overwriting.

*Nothing is ever updated in place.* There is no ``update`` and no ``upsert``. A
correction is :meth:`~aqrp.knowledge.item.KnowledgeVersion.revise`; a withdrawal is
:meth:`~aqrp.knowledge.item.KnowledgeVersion.retract`. Both produce a new version
recorded beside the original. A store that could overwrite would make the base
unable to distinguish "this is what we found" from "this is what we now say we
found".

*Removal is possible only where nothing is lost.* :meth:`KnowledgeStore.remove_draft`
is the only removal, it accepts only a ``DRAFT``, and it refuses one anything
references. §16 requires that history survive being wrong; a draft has no history
to survive, and everything else has.

*Listings are ordered by identifier, never by insertion.* Insertion order depends
on what a process happened to do first, and a listing that depends on that is a
listing two people cannot compare.

**Relations are validated against what is held.** A ``put_relation`` naming a node
the store does not have is refused rather than accepted and reported later. This is
the one check that cannot live on the graph itself, because the graph does not know
what exists - and a dangling edge accepted quietly is a dangling edge discovered by
whoever audits the base under pressure.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from aqrp.knowledge.cache import DEFAULT_CACHE_CAPACITY, KnowledgeQueryCache, content_stamp
from aqrp.knowledge.collection import KnowledgeCollection
from aqrp.knowledge.conflicts import KnowledgeConflict, detect_conflicts
from aqrp.knowledge.enums import KnowledgeStatus
from aqrp.knowledge.errors import (
    DuplicateKnowledgeError,
    ImmutableKnowledgeError,
    KnowledgeNotFoundError,
    KnowledgeStorageError,
    RelationError,
    SnapshotError,
)
from aqrp.knowledge.guard import check_quality_label
from aqrp.knowledge.index import KnowledgeIndex
from aqrp.knowledge.item import KnowledgeItem, KnowledgeVersion
from aqrp.knowledge.query import (
    KnowledgeQuery,
    KnowledgeResult,
    apply_order,
    latest_by_item,
)
from aqrp.knowledge.relations import KnowledgeRelation, KnowledgeRelationGraph
from aqrp.knowledge.snapshot import KnowledgeSnapshot
from aqrp.utils.serialization import dump_json, load_json

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence
    from pathlib import Path

__all__ = [
    "FilesystemKnowledgeStore",
    "InMemoryKnowledgeStore",
    "KnowledgeStore",
    "register_versions",
]


@runtime_checkable
class KnowledgeStore(Protocol):
    """The durable home of a knowledge base.

    Four registers - items, versions, relations and collections - plus the
    operations §7 of the contract names: ``put``, ``get``, ``exists``, a
    version-aware removal, ``list``, ``query``, ``snapshot`` and ``restore``.
    """

    def put_item(self, item: KnowledgeItem) -> KnowledgeItem:
        """Record a logical item.

        Args:
            item: The item, keyed by its ``ki-`` identifier.

        Returns:
            The stored item; the existing one when the content matches.

        Raises:
            DuplicateKnowledgeError: If the identifier is held by different
                content.
        """
        ...

    def get_item(self, item_id: str) -> KnowledgeItem:
        """Return one item.

        Args:
            item_id: The ``ki-`` identifier.

        Returns:
            The stored item.

        Raises:
            KnowledgeNotFoundError: If it is not held.
        """
        ...

    def list_items(self) -> tuple[KnowledgeItem, ...]:
        """Return every item, in identifier order."""
        ...

    def put_version(self, version: KnowledgeVersion) -> KnowledgeVersion:
        """Record one immutable statement, and its item if it is new.

        Args:
            version: The statement.

        Returns:
            The stored statement; the existing one when the content matches.

        Raises:
            DuplicateKnowledgeError: If the identifier is held by different
                content.
            QualityLabelError: If the statement claims a label nobody signed.
        """
        ...

    def get_version(self, version_id: str) -> KnowledgeVersion:
        """Return one statement.

        Args:
            version_id: The ``kv-`` identifier.

        Returns:
            The stored statement.

        Raises:
            KnowledgeNotFoundError: If it is not held.
        """
        ...

    def list_versions(self, item_id: str | None = None) -> tuple[KnowledgeVersion, ...]:
        """Return statements, in identifier order.

        Args:
            item_id: Restrict to one item; ``None`` returns everything.

        Returns:
            The matching statements.
        """
        ...

    def latest_version(self, item_id: str) -> KnowledgeVersion:
        """Return the highest revision of one item.

        Args:
            item_id: The ``ki-`` identifier.

        Returns:
            The statement with the highest revision ordinal, ties broken on the
            version identifier so the answer does not depend on write order.

        Raises:
            KnowledgeNotFoundError: If the item has no statements.
        """
        ...

    def put_relation(self, relation: KnowledgeRelation) -> KnowledgeRelation:
        """Record one edge.

        Args:
            relation: The edge.

        Returns:
            The stored edge; the existing one when it is already held.

        Raises:
            RelationError: If an endpoint is not held, if the edge contradicts one
                already recorded, or if it would close a cycle in an acyclic kind.
        """
        ...

    def list_relations(self) -> tuple[KnowledgeRelation, ...]:
        """Return every edge, in identifier order."""
        ...

    def put_collection(self, collection: KnowledgeCollection) -> KnowledgeCollection:
        """Record one grouping.

        Args:
            collection: The grouping.

        Returns:
            The stored grouping.

        Raises:
            DuplicateKnowledgeError: If the identifier is held by different
                content.
        """
        ...

    def get_collection(self, collection_id: str) -> KnowledgeCollection:
        """Return one grouping.

        Args:
            collection_id: The ``kc-`` identifier.

        Returns:
            The stored grouping.

        Raises:
            KnowledgeNotFoundError: If it is not held.
        """
        ...

    def list_collections(self) -> tuple[KnowledgeCollection, ...]:
        """Return every grouping, in identifier order."""
        ...

    def exists(self, identifier: str) -> bool:
        """Return whether any register holds an identifier.

        Args:
            identifier: An item, version, relation or collection identifier.

        Returns:
            Whether it is held.
        """
        ...

    def remove_draft(self, version_id: str) -> bool:
        """Remove one unasserted statement, if removing it loses nothing.

        Args:
            version_id: The ``kv-`` identifier.

        Returns:
            Whether anything was removed.

        Raises:
            ImmutableKnowledgeError: If the statement is not a ``DRAFT``, or if
                anything references it.
        """
        ...

    def query(self, request: KnowledgeQuery) -> KnowledgeResult:
        """Answer a structured question.

        Args:
            request: The filter, the ordering and the window.

        Returns:
            The matching statements in the stated order, and how many matched
            before the window was applied.
        """
        ...

    def snapshot(self, version_ids: Sequence[str] | None = None) -> KnowledgeSnapshot:
        """Capture a knowledge state that can be reproduced exactly.

        Args:
            version_ids: The statements to capture; ``None`` captures everything.

        Returns:
            The snapshot.

        Raises:
            SnapshotError: If a named statement is not held.
        """
        ...

    def restore(self, snapshot: KnowledgeSnapshot) -> int:
        """Load a captured state, without changing any identity.

        Args:
            snapshot: The snapshot to load.

        Returns:
            How many statements were loaded.

        Raises:
            SnapshotError: If the snapshot's digest does not match its contents.
            DuplicateKnowledgeError: If an identifier is already held by different
                content.
        """
        ...


class InMemoryKnowledgeStore:
    """The reference store: four dictionaries, a graph and a bounded cache.

    Satisfies :class:`KnowledgeStore` in full. Used directly wherever durability is
    not needed, and used by :class:`FilesystemKnowledgeStore` as its in-process
    view - which is what keeps the two implementations from drifting apart, since
    all the logic lives here and the filesystem store only adds reading and
    writing.

    Example:
        >>> from aqrp.knowledge.enums import KnowledgeType
        >>> store = InMemoryKnowledgeStore()
        >>> item = KnowledgeItem(knowledge_type=KnowledgeType.RESULT, label="no edge after costs")
        >>> stated = KnowledgeVersion(item=item, content={"net": -0.4})
        >>> _ = store.put_version(stated)
        >>> store.get_version(stated.version_id) == stated
        True
        >>> _ = store.put_version(stated)
        >>> len(store.list_versions())
        1
        >>> revised = stated.revise(content={"net": -0.2}, reason="costs corrected")
        >>> _ = store.put_version(revised)
        >>> store.latest_version(item.item_id).revision
        1
    """

    __slots__ = ("_cache", "_collections", "_graph", "_index", "_items", "_versions")

    def __init__(self, *, cache_capacity: int = DEFAULT_CACHE_CAPACITY) -> None:
        """Build an empty store.

        Args:
            cache_capacity: How many query answers this store's own cache
                remembers. The cache is owned by this instance and reachable
                nowhere else; §19 requires exactly that.
        """
        self._items: dict[str, KnowledgeItem] = {}
        self._versions: dict[str, KnowledgeVersion] = {}
        self._collections: dict[str, KnowledgeCollection] = {}
        self._graph = KnowledgeRelationGraph()
        self._cache = KnowledgeQueryCache(capacity=cache_capacity)
        self._index: KnowledgeIndex | None = None

    # ---- items -------------------------------------------------------------

    def put_item(self, item: KnowledgeItem) -> KnowledgeItem:
        """Record a logical item.

        Args:
            item: The item.

        Returns:
            The stored item.

        Raises:
            DuplicateKnowledgeError: If the identifier is held by different
                content.
        """
        held = self._items.get(item.item_id)
        if held is not None:
            _refuse_collision(held.to_dict(), item.to_dict(), identifier=item.item_id, kind="item")
            return held
        self._items[item.item_id] = item
        self._invalidate()
        return item

    def get_item(self, item_id: str) -> KnowledgeItem:
        """Return one item.

        Args:
            item_id: The ``ki-`` identifier.

        Returns:
            The stored item.

        Raises:
            KnowledgeNotFoundError: If it is not held.
        """
        found = self._items.get(item_id)
        if found is None:
            message = "no knowledge item is held under that identifier"
            raise KnowledgeNotFoundError(message, context={"item_id": item_id})
        return found

    def list_items(self) -> tuple[KnowledgeItem, ...]:
        """Return every item, in identifier order."""
        return tuple(self._items[key] for key in sorted(self._items))

    # ---- versions ----------------------------------------------------------

    def put_version(self, version: KnowledgeVersion) -> KnowledgeVersion:
        """Record one immutable statement.

        The item is recorded alongside it if it is new, so that a caller never has
        to remember to store the item first and a store can never hold a statement
        whose item is missing.

        Args:
            version: The statement.

        Returns:
            The stored statement; the existing one when the content matches.

        Raises:
            DuplicateKnowledgeError: If the identifier is held by different
                content.
            QualityLabelError: If the statement claims ``VERIFIED`` or ``DISPUTED``
                without an author.
        """
        previous = self._versions.get(version.parent_version) if version.parent_version else None
        check_quality_label(
            previous=previous.quality if previous is not None else None,
            proposed=version.quality,
            author=version.author,
        )
        held = self._versions.get(version.version_id)
        if held is not None:
            _refuse_collision(
                held.to_dict(), version.to_dict(), identifier=version.version_id, kind="version"
            )
            return held
        self.put_item(version.item)
        self._versions[version.version_id] = version
        self._invalidate()
        return version

    def get_version(self, version_id: str) -> KnowledgeVersion:
        """Return one statement.

        Args:
            version_id: The ``kv-`` identifier.

        Returns:
            The stored statement.

        Raises:
            KnowledgeNotFoundError: If it is not held.
        """
        found = self._versions.get(version_id)
        if found is None:
            message = "no knowledge version is held under that identifier"
            raise KnowledgeNotFoundError(message, context={"version_id": version_id})
        return found

    def list_versions(self, item_id: str | None = None) -> tuple[KnowledgeVersion, ...]:
        """Return statements, in identifier order.

        Args:
            item_id: Restrict to one item; ``None`` returns everything.

        Returns:
            The matching statements.
        """
        return tuple(
            self._versions[key]
            for key in sorted(self._versions)
            if item_id is None or self._versions[key].item_id == item_id
        )

    def latest_version(self, item_id: str) -> KnowledgeVersion:
        """Return the highest revision of one item.

        Args:
            item_id: The ``ki-`` identifier.

        Returns:
            The most recent statement, ties broken on the version identifier.

        Raises:
            KnowledgeNotFoundError: If the item has no statements.
        """
        held = self.list_versions(item_id)
        if not held:
            message = "no knowledge version is held for that item"
            raise KnowledgeNotFoundError(message, context={"item_id": item_id})
        return max(held, key=lambda version: (version.revision, version.version_id))

    def history(self, item_id: str) -> tuple[KnowledgeVersion, ...]:
        """Return every statement of one item, oldest revision first.

        Args:
            item_id: The ``ki-`` identifier.

        Returns:
            The statements, in revision order with the version identifier as the
            tie-break. The whole record, including the retracted ones: §16 keeps
            them and this is where a reader sees them.
        """
        return tuple(
            sorted(
                self.list_versions(item_id),
                key=lambda version: (version.revision, version.version_id),
            )
        )

    # ---- relations ---------------------------------------------------------

    def put_relation(self, relation: KnowledgeRelation) -> KnowledgeRelation:
        """Record one edge, refusing one that names something absent.

        Args:
            relation: The edge.

        Returns:
            The stored edge.

        Raises:
            RelationError: If an endpoint is not held, if the edge contradicts one
                already recorded between the pair, or if it would close a cycle.
        """
        known = set(self._versions) | set(self._items)
        missing = sorted({relation.source_id, relation.target_id} - known)
        if missing:
            message = (
                "a relation names a node this store does not hold; a dangling edge "
                "accepted quietly is one discovered by whoever audits the base later"
            )
            raise RelationError(message, context={"missing": missing, "kind": relation.kind.value})
        stored = self._graph.add(relation)
        self._invalidate()
        return stored

    def get_relation(self, relation_id: str) -> KnowledgeRelation:
        """Return one edge.

        Args:
            relation_id: The ``kr-`` identifier.

        Returns:
            The stored edge.

        Raises:
            KnowledgeNotFoundError: If it is not held.
        """
        found = self._graph.get(relation_id)
        if found is None:
            message = "no knowledge relation is held under that identifier"
            raise KnowledgeNotFoundError(message, context={"relation_id": relation_id})
        return found

    def list_relations(self) -> tuple[KnowledgeRelation, ...]:
        """Return every edge, in identifier order."""
        return self._graph.relations()

    @property
    def graph(self) -> KnowledgeRelationGraph:
        """Return the relation graph, for traversal.

        Returns:
            The graph this store holds. Exposed read-only in practice: adding an
            edge through it directly would bypass the endpoint check, so callers
            add through :meth:`put_relation` and traverse through here.
        """
        return self._graph

    def conflicts(self) -> tuple[KnowledgeConflict, ...]:
        """Return every recorded contradiction, with both sides resolved.

        Returns:
            The conflicts, in conflict-identifier order. Nothing is decided: see
            :mod:`aqrp.knowledge.conflicts`.
        """
        return detect_conflicts(self._versions.values(), self._graph)

    # ---- collections -------------------------------------------------------

    def put_collection(self, collection: KnowledgeCollection) -> KnowledgeCollection:
        """Record one grouping.

        Args:
            collection: The grouping.

        Returns:
            The stored grouping.

        Raises:
            DuplicateKnowledgeError: If the identifier is held by different
                content.
        """
        held = self._collections.get(collection.collection_id)
        if held is not None:
            _refuse_collision(
                held.to_dict(),
                collection.to_dict(),
                identifier=collection.collection_id,
                kind="collection",
            )
            return held
        self._collections[collection.collection_id] = collection
        return collection

    def get_collection(self, collection_id: str) -> KnowledgeCollection:
        """Return one grouping.

        Args:
            collection_id: The ``kc-`` identifier.

        Returns:
            The stored grouping.

        Raises:
            KnowledgeNotFoundError: If it is not held.
        """
        found = self._collections.get(collection_id)
        if found is None:
            message = "no knowledge collection is held under that identifier"
            raise KnowledgeNotFoundError(message, context={"collection_id": collection_id})
        return found

    def list_collections(self) -> tuple[KnowledgeCollection, ...]:
        """Return every grouping, in identifier order."""
        return tuple(self._collections[key] for key in sorted(self._collections))

    # ---- existence and removal ---------------------------------------------

    def exists(self, identifier: str) -> bool:
        """Return whether any register holds an identifier.

        Args:
            identifier: An item, version, relation or collection identifier.

        Returns:
            Whether it is held.
        """
        return (
            identifier in self._versions
            or identifier in self._items
            or identifier in self._collections
            or identifier in self._graph
        )

    def remove_draft(self, version_id: str) -> bool:
        """Remove one unasserted statement, if removing it loses nothing.

        The only removal this module offers, and it is deliberately narrow. §16
        forbids erasing historical knowledge merely because it became incorrect,
        and every status but ``DRAFT`` is history: an ``ACTIVE`` claim was
        asserted, a ``RETRACTED`` one records that somebody withdrew it, a
        ``SUPERSEDED`` one records what was believed before, and an ``ARCHIVED``
        one records what was true of a system that is gone.

        Args:
            version_id: The ``kv-`` identifier.

        Returns:
            Whether anything was removed. ``False`` when nothing was held, which is
            not an error - removing something absent is the state the caller wanted.

        Raises:
            ImmutableKnowledgeError: If the statement is not a ``DRAFT``, or if a
                relation or a later revision references it.

        Example:
            >>> from aqrp.knowledge.enums import KnowledgeStatus, KnowledgeType
            >>> store = InMemoryKnowledgeStore()
            >>> item = KnowledgeItem(knowledge_type=KnowledgeType.HYPOTHESIS, label="maybe")
            >>> draft = store.put_version(KnowledgeVersion(item=item, content={}))
            >>> store.remove_draft(draft.version_id)
            True
            >>> live = store.put_version(
            ...     KnowledgeVersion(item=item, content={}, status=KnowledgeStatus.ACTIVE)
            ... )
            >>> try:
            ...     store.remove_draft(live.version_id)
            ... except ImmutableKnowledgeError as error:
            ...     print(error.message)
            only an unasserted draft may be removed; everything else is the historical record
        """
        held = self._versions.get(version_id)
        if held is None:
            return False
        if held.status is not KnowledgeStatus.DRAFT:
            message = (
                "only an unasserted draft may be removed; everything else is the historical record"
            )
            raise ImmutableKnowledgeError(
                message, context={"version_id": version_id, "status": held.status.value}
            )
        self._refuse_removal_of_referenced(version_id)
        del self._versions[version_id]
        self._invalidate()
        return True

    def _refuse_removal_of_referenced(self, version_id: str) -> None:
        """Refuse to remove a draft something else points at.

        Args:
            version_id: The candidate.

        Raises:
            ImmutableKnowledgeError: If a relation or a later revision names it.
        """
        edges = self._graph.relations(node_id=version_id)
        children = [
            version.version_id
            for version in self._versions.values()
            if version.parent_version == version_id
        ]
        if edges or children:
            message = "a draft that something references cannot be removed"
            raise ImmutableKnowledgeError(
                message,
                context={
                    "version_id": version_id,
                    "relations": [edge.relation_id for edge in edges],
                    "revisions": sorted(children),
                },
            )

    # ---- retrieval ---------------------------------------------------------

    def _invalidate(self) -> None:
        """Drop the index and the cache after a write.

        The index is rebuilt lazily on the next query and the cache is emptied.
        The cache's keys already carry the content stamp, so the emptying is
        belt-and-braces rather than the mechanism - see :mod:`aqrp.knowledge.cache`.
        """
        self._index = None
        self._cache.clear()

    @property
    def index(self) -> KnowledgeIndex:
        """Return the inverted index, building it if a write invalidated it.

        Returns:
            The index over everything currently held.
        """
        if self._index is None:
            self._index = KnowledgeIndex.build(self._versions.values())
        return self._index

    def content_stamp(self) -> str:
        """Return a digest over everything this store holds.

        Returns:
            The stamp, which changes whenever anything is written. It is part of
            every cache key.
        """
        return content_stamp(self._versions)

    def query(self, request: KnowledgeQuery) -> KnowledgeResult:
        """Answer a structured question, deterministically.

        Args:
            request: The filter, the ordering and the window.

        Returns:
            The matching statements in the stated order, with the pre-window match
            count. Identical for the same store state and the same question, and
            identical whether or not the cache or the index happened to be warm -
            which is the invariant that makes both of them safe.

        Example:
            >>> from aqrp.knowledge.enums import KnowledgeType
            >>> from aqrp.knowledge.query import KnowledgeFilter, KnowledgeQuery
            >>> store = InMemoryKnowledgeStore()
            >>> item = KnowledgeItem(knowledge_type=KnowledgeType.RESULT, label="no edge")
            >>> _ = store.put_version(KnowledgeVersion(item=item, content={}, tags=("negative",)))
            >>> answer = store.query(
            ...     KnowledgeQuery(selector=KnowledgeFilter(tags_all=("negative",)))
            ... )
            >>> answer.matched
            1
            >>> answer.is_truncated
            False
        """
        stamp = self.content_stamp()
        cached = self._cache.get(request.fingerprint(), stamp=stamp)
        if cached is not None:
            return KnowledgeResult(
                versions=tuple(self._versions[key] for key in cached),
                matched=len(cached),
                query_fingerprint=request.fingerprint(),
            )
        matches = self._evaluate(request)
        ordered = apply_order(matches, order_by=request.order_by, direction=request.direction)
        windowed = self._window(ordered, request)
        if len(windowed) == len(ordered):
            self._cache.put(
                request.fingerprint(),
                stamp=stamp,
                version_ids=[version.version_id for version in windowed],
            )
        return KnowledgeResult(
            versions=windowed,
            matched=len(ordered),
            query_fingerprint=request.fingerprint(),
        )

    def _evaluate(self, request: KnowledgeQuery) -> list[KnowledgeVersion]:
        """Return every statement satisfying the filter, unordered.

        Args:
            request: The query.

        Returns:
            The matches. The index narrows the candidate set and the filter is then
            evaluated in full against each candidate, so the answer is exactly what
            a full scan would produce.
        """
        narrowed = self.index.candidates(request.selector)
        pool = (
            [self._versions[key] for key in sorted(narrowed) if key in self._versions]
            if narrowed is not None
            else [self._versions[key] for key in sorted(self._versions)]
        )
        matches = [version for version in pool if request.selector.matches(version)]
        if request.selector.relation is not None:
            matches = [version for version in matches if self._matches_relation(version, request)]
        if request.latest_only:
            matches = list(latest_by_item(matches))
        return matches

    def _matches_relation(self, version: KnowledgeVersion, request: KnowledgeQuery) -> bool:
        """Return whether a statement satisfies the query's relation criterion.

        Args:
            version: The candidate.
            request: The query, whose selector carries the criterion.

        Returns:
            Whether the stated edge exists in the graph.
        """
        criterion = request.selector.relation
        if criterion is None:
            return True
        neighbours = self._graph.neighbours(
            version.version_id, criterion.kind, incoming=criterion.incoming
        )
        return criterion.counterpart_id in neighbours

    @staticmethod
    def _window(
        ordered: Sequence[KnowledgeVersion], request: KnowledgeQuery
    ) -> tuple[KnowledgeVersion, ...]:
        """Apply the offset and the limit.

        Args:
            ordered: The matches, already ordered.
            request: The query.

        Returns:
            The window.
        """
        start = request.offset
        stop = None if request.limit is None else start + request.limit
        return tuple(ordered[start:stop])

    def duplicate_groups(self) -> dict[str, tuple[str, ...]]:
        """Return statements grouped by what makes them duplicates.

        Returns:
            A mapping from :attr:`~aqrp.knowledge.item.KnowledgeVersion.duplicate_key`
            to the version identifiers sharing it, restricted to keys with more than
            one member and sorted throughout.

            **Nothing is merged and nothing is removed.** §9 requires that separate
            source references be preserved and forbids automatic merging of items
            that merely look similar; this reports what the base holds and leaves
            every decision to a person.
        """
        groups: dict[str, list[str]] = {}
        for version in self._versions.values():
            groups.setdefault(version.duplicate_key, []).append(version.version_id)
        return {
            key: tuple(sorted(members))
            for key, members in sorted(groups.items())
            if len(members) > 1
        }

    # ---- snapshot ----------------------------------------------------------

    def snapshot(self, version_ids: Sequence[str] | None = None) -> KnowledgeSnapshot:
        """Capture a knowledge state that can be reproduced exactly.

        Args:
            version_ids: The statements to capture; ``None`` captures everything
                held.

        Returns:
            The snapshot, carrying the statements, the items they name, every
            relation between captured nodes, and every collection whose members are
            all captured.

        Raises:
            SnapshotError: If a named statement is not held.
        """
        selected = self._select_for_snapshot(version_ids)
        captured = {version.version_id for version in selected}
        nodes = captured | {version.item_id for version in selected}
        relations = [
            relation
            for relation in self._graph.relations()
            if relation.source_id in nodes and relation.target_id in nodes
        ]
        collections = [
            collection
            for collection in self.list_collections()
            if set(collection.member_ids) <= captured
        ]
        return KnowledgeSnapshot.capture(
            versions=selected, relations=relations, collections=collections
        )

    def _select_for_snapshot(
        self, version_ids: Sequence[str] | None
    ) -> tuple[KnowledgeVersion, ...]:
        """Return the statements a snapshot request names.

        Args:
            version_ids: The requested identifiers, or ``None`` for everything.

        Returns:
            The statements, in identifier order.

        Raises:
            SnapshotError: If a named statement is not held. Refused rather than
                skipped: a snapshot that quietly omitted a requested statement
                would restore a state nobody asked for and would verify.
        """
        if version_ids is None:
            return self.list_versions()
        missing = sorted(set(version_ids) - set(self._versions))
        if missing:
            message = "a snapshot names knowledge versions this store does not hold"
            raise SnapshotError(message, context={"missing": missing})
        return tuple(self._versions[key] for key in sorted(set(version_ids)))

    def restore(self, snapshot: KnowledgeSnapshot) -> int:
        """Load a captured state, without changing any identity.

        Args:
            snapshot: The snapshot to load.

        Returns:
            How many statements were loaded.

        Raises:
            SnapshotError: If the snapshot's recorded digest does not match its
                contents.
            DuplicateKnowledgeError: If an identifier is already held by different
                content.

        Example:
            >>> from aqrp.knowledge.enums import KnowledgeType
            >>> source = InMemoryKnowledgeStore()
            >>> item = KnowledgeItem(knowledge_type=KnowledgeType.FACT, label="contract size")
            >>> stated = source.put_version(KnowledgeVersion(item=item, content={"size": 100000}))
            >>> taken = source.snapshot()
            >>> target = InMemoryKnowledgeStore()
            >>> target.restore(taken)
            1
            >>> target.get_version(stated.version_id).version_id == stated.version_id
            True
            >>> target.snapshot().snapshot_id == taken.snapshot_id
            True
        """
        snapshot.verify()
        for version in snapshot.versions():
            self.put_version(version)
        for relation in snapshot.relations():
            self.put_relation(relation)
        for collection in snapshot.collections():
            self.put_collection(collection)
        return len(snapshot.version_ids)


class FilesystemKnowledgeStore:
    """A knowledge base kept as a directory of canonical JSON documents.

    Four subdirectories - ``items``, ``versions``, ``relations``, ``collections`` -
    each holding one file per record, named by its identifier. The whole base is
    read into an :class:`InMemoryKnowledgeStore` on construction and every write
    goes to both, which keeps the two implementations behaviourally identical: all
    the rules live in one place and this class only adds bytes on disk.

    The layout is deliberately dull. A directory of sorted JSON diffs cleanly, is
    readable without this platform, survives a build that cannot import
    :mod:`aqrp`, and can be inspected by whoever is auditing the base with nothing
    but a text editor.

    Args:
        root: The directory to keep the base in. Created if it does not exist.
        cache_capacity: Passed to the in-process view's own cache.

    Raises:
        KnowledgeStorageError: If the directory cannot be created or read.
    """

    __slots__ = ("_memory", "_root")

    #: The four registers, and the directory each lives in.
    _REGISTERS = ("items", "versions", "relations", "collections")

    def __init__(self, root: Path, *, cache_capacity: int = DEFAULT_CACHE_CAPACITY) -> None:
        """Open or create a knowledge base on disk.

        Args:
            root: The directory.
            cache_capacity: The in-process view's cache ceiling.

        Raises:
            KnowledgeStorageError: If the directory cannot be created or read.
        """
        self._root = root
        self._memory = InMemoryKnowledgeStore(cache_capacity=cache_capacity)
        try:
            for register in FilesystemKnowledgeStore._REGISTERS:
                (root / register).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            message = "cannot create the knowledge base directory"
            raise KnowledgeStorageError(message, context={"root": str(root)}, cause=exc) from exc
        self._load()

    def _load(self) -> None:
        """Read every stored document into the in-process view.

        Raises:
            KnowledgeStorageError: If a document cannot be read.
        """
        for item in self._read("items"):
            self._memory.put_item(KnowledgeItem.from_dict(item))
        for version in self._read("versions"):
            self._memory.put_version(KnowledgeVersion.from_dict(version))
        for relation in self._read("relations"):
            self._memory.put_relation(KnowledgeRelation.from_dict(relation))
        for collection in self._read("collections"):
            self._memory.put_collection(KnowledgeCollection.from_dict(collection))

    def _read(self, register: str) -> list[dict[str, Any]]:
        """Return every document in one register, in filename order.

        Args:
            register: The subdirectory.

        Returns:
            The documents.

        Raises:
            KnowledgeStorageError: If one cannot be read or parsed.
        """
        directory = self._root / register
        documents: list[dict[str, Any]] = []
        for path in sorted(directory.glob("*.json")):
            try:
                parsed = load_json(path.read_text(encoding="utf-8"))
            except OSError as exc:
                message = "cannot read a stored knowledge document"
                raise KnowledgeStorageError(
                    message, context={"path": str(path)}, cause=exc
                ) from exc
            if not isinstance(parsed, dict):
                message = "a stored knowledge document is not a JSON object"
                raise KnowledgeStorageError(message, context={"path": str(path)})
            documents.append(parsed)
        return documents

    def _write(self, register: str, identifier: str, payload: dict[str, Any]) -> None:
        """Write one document.

        Args:
            register: The subdirectory.
            identifier: The record's identifier, used as the filename.
            payload: The canonical document.

        Raises:
            KnowledgeStorageError: If it cannot be written.
        """
        path = self._root / register / f"{identifier}.json"
        try:
            path.write_text(dump_json(payload), encoding="utf-8")
        except OSError as exc:
            message = "cannot write a knowledge document"
            raise KnowledgeStorageError(message, context={"path": str(path)}, cause=exc) from exc

    def put_item(self, item: KnowledgeItem) -> KnowledgeItem:
        """Record a logical item, on disk and in the view.

        Args:
            item: The item.

        Returns:
            The stored item.
        """
        stored = self._memory.put_item(item)
        self._write("items", stored.item_id, stored.to_dict())
        return stored

    def get_item(self, item_id: str) -> KnowledgeItem:
        """Return one item.

        Args:
            item_id: The ``ki-`` identifier.

        Returns:
            The stored item.
        """
        return self._memory.get_item(item_id)

    def list_items(self) -> tuple[KnowledgeItem, ...]:
        """Return every item, in identifier order."""
        return self._memory.list_items()

    def put_version(self, version: KnowledgeVersion) -> KnowledgeVersion:
        """Record one statement, on disk and in the view.

        Args:
            version: The statement.

        Returns:
            The stored statement.
        """
        stored = self._memory.put_version(version)
        self._write("items", stored.item.item_id, stored.item.to_dict())
        self._write("versions", stored.version_id, stored.to_dict())
        return stored

    def get_version(self, version_id: str) -> KnowledgeVersion:
        """Return one statement.

        Args:
            version_id: The ``kv-`` identifier.

        Returns:
            The stored statement.
        """
        return self._memory.get_version(version_id)

    def list_versions(self, item_id: str | None = None) -> tuple[KnowledgeVersion, ...]:
        """Return statements, in identifier order.

        Args:
            item_id: Restrict to one item.

        Returns:
            The matching statements.
        """
        return self._memory.list_versions(item_id)

    def latest_version(self, item_id: str) -> KnowledgeVersion:
        """Return the highest revision of one item.

        Args:
            item_id: The ``ki-`` identifier.

        Returns:
            The most recent statement.
        """
        return self._memory.latest_version(item_id)

    def put_relation(self, relation: KnowledgeRelation) -> KnowledgeRelation:
        """Record one edge, on disk and in the view.

        Args:
            relation: The edge.

        Returns:
            The stored edge.
        """
        stored = self._memory.put_relation(relation)
        self._write("relations", stored.relation_id, stored.to_dict())
        return stored

    def list_relations(self) -> tuple[KnowledgeRelation, ...]:
        """Return every edge, in identifier order."""
        return self._memory.list_relations()

    def put_collection(self, collection: KnowledgeCollection) -> KnowledgeCollection:
        """Record one grouping, on disk and in the view.

        Args:
            collection: The grouping.

        Returns:
            The stored grouping.
        """
        stored = self._memory.put_collection(collection)
        self._write("collections", stored.collection_id, stored.to_dict())
        return stored

    def get_collection(self, collection_id: str) -> KnowledgeCollection:
        """Return one grouping.

        Args:
            collection_id: The ``kc-`` identifier.

        Returns:
            The stored grouping.
        """
        return self._memory.get_collection(collection_id)

    def list_collections(self) -> tuple[KnowledgeCollection, ...]:
        """Return every grouping, in identifier order."""
        return self._memory.list_collections()

    def exists(self, identifier: str) -> bool:
        """Return whether any register holds an identifier.

        Args:
            identifier: The identifier.

        Returns:
            Whether it is held.
        """
        return self._memory.exists(identifier)

    def remove_draft(self, version_id: str) -> bool:
        """Remove one unasserted statement, from the view and from disk.

        Args:
            version_id: The ``kv-`` identifier.

        Returns:
            Whether anything was removed.

        Raises:
            ImmutableKnowledgeError: If the statement is not a removable draft.
            KnowledgeStorageError: If the file cannot be removed.
        """
        removed = self._memory.remove_draft(version_id)
        if removed:
            path = self._root / "versions" / f"{version_id}.json"
            try:
                path.unlink(missing_ok=True)
            except OSError as exc:
                message = "cannot remove a knowledge document"
                raise KnowledgeStorageError(
                    message, context={"path": str(path)}, cause=exc
                ) from exc
        return removed

    def query(self, request: KnowledgeQuery) -> KnowledgeResult:
        """Answer a structured question.

        Args:
            request: The query.

        Returns:
            The result, identical to what the in-memory store would return.
        """
        return self._memory.query(request)

    def conflicts(self) -> tuple[KnowledgeConflict, ...]:
        """Return every recorded contradiction, with both sides resolved."""
        return self._memory.conflicts()

    def duplicate_groups(self) -> dict[str, tuple[str, ...]]:
        """Return statements grouped by what makes them duplicates."""
        return self._memory.duplicate_groups()

    @property
    def graph(self) -> KnowledgeRelationGraph:
        """Return the relation graph, for traversal."""
        return self._memory.graph

    def snapshot(self, version_ids: Sequence[str] | None = None) -> KnowledgeSnapshot:
        """Capture a knowledge state that can be reproduced exactly.

        Args:
            version_ids: The statements to capture.

        Returns:
            The snapshot.
        """
        return self._memory.snapshot(version_ids)

    def restore(self, snapshot: KnowledgeSnapshot) -> int:
        """Load a captured state into the view and onto disk.

        Args:
            snapshot: The snapshot.

        Returns:
            How many statements were loaded.
        """
        snapshot.verify()
        for version in snapshot.versions():
            self.put_version(version)
        for relation in snapshot.relations():
            self.put_relation(relation)
        for collection in snapshot.collections():
            self.put_collection(collection)
        return len(snapshot.version_ids)


def _refuse_collision(
    held: dict[str, Any],
    candidate: dict[str, Any],
    *,
    identifier: str,
    kind: str,
) -> None:
    """Refuse two different records claiming one identifier.

    Args:
        held: The canonical form of what is stored.
        candidate: The canonical form of what is being stored.
        identifier: The identifier both claim.
        kind: What sort of record, for the message.

    Raises:
        DuplicateKnowledgeError: If the two differ. Storing identical content twice
            is a no-op by definition here, because identity is derived from
            content; two *different* records under one identifier is either a digest
            collision or - far more likely - an identifier somebody constructed by
            hand rather than derived.
    """
    if held != candidate:
        message = "that identifier is already held by different content"
        raise DuplicateKnowledgeError(message, context={"kind": kind, "identifier": identifier})


def register_versions(store: KnowledgeStore, versions: Iterable[KnowledgeVersion]) -> int:
    """Record several statements, returning how many were newly stored.

    A small convenience with one useful property: because identity is derived from
    content, re-recording statements the store already holds is a no-op, so this
    can be called with a whole batch after a partial failure without producing
    duplicates.

    Args:
        store: Where to record them.
        versions: The statements.

    Returns:
        How many were not already held.
    """
    added = 0
    for version in versions:
        if not store.exists(version.version_id):
            added += 1
        store.put_version(version)
    return added
