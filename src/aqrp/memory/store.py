"""Where memory lives, and the four rules that make it worth trusting.

:class:`MemoryStore` is a Protocol. Two implementations ship:

* :class:`InProcessMemoryStore` - the reference store. Dictionaries, an episode
  register, a ledger, an index and a bounded cache.
* :class:`FilesystemMemoryStore` - the durable one. §9 asks that persistent memory
  survive a process restart, and this is how: a directory of canonical JSON, one
  file per record, named by its identifier. It reads the whole store into an
  in-process view on construction and every write goes to both, which keeps the two
  implementations from drifting - all the rules live in one place and the
  filesystem store only adds bytes on disk.

**No external database.** A memory layer that required a server to be running would
be one that stopped recording whenever the server was down, and the run whose
context was lost because the database was unavailable is exactly the run that most
needed it. The Protocol exists so a different backend can be added without a caller
changing.

**Four invariants.**

1. Identity is content-derived, so storing the same recording twice is a no-op;
   different content under a held identifier raises
   :class:`~aqrp.memory.errors.DuplicateMemoryError` rather than overwriting.
2. Nothing is updated in place. There is no ``update`` and no ``upsert``; a change
   is a successor produced by :class:`~aqrp.memory.item.MemoryVersion`.
3. **The only removal is** :meth:`~InProcessMemoryStore.remove_draft`, which
   accepts a ``DRAFT`` and refuses one anything references. Every other status is
   history - including ``EXPIRED``, which §14 requires to be visible rather than
   gone.
4. Listings are ordered by identifier, never by insertion.

**Every write leaves a ledger event, and so does every recall.** §17 asks for the
first and §16 asks for the second: reading a memory into a context is how a memory
influences a decision, and one that left no trace would be hidden memory - the
thing §16 exists to prevent. :meth:`~InProcessMemoryStore.query` therefore takes a
``recall`` flag, defaulting to ``False`` so that browsing a store is not recorded as
a recall, and :meth:`~InProcessMemoryStore.recall` is the form that records.

**Nothing here decides.** The store evaluates the filter the caller supplied, in the
order the caller declared, over the window the caller stated. It does not rank, does
not compute relevance, does not widen a scope unasked and does not choose what to
keep: expiry runs from a policy and a state the caller passes in.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from aqrp.memory.cache import MemoryQueryCache, content_stamp
from aqrp.memory.conflicts import MemoryConflict, collect_conflicts
from aqrp.memory.enums import MemoryEventKind, MemoryStatus
from aqrp.memory.episode import MemoryEpisode
from aqrp.memory.errors import (
    DuplicateMemoryError,
    ImmutableMemoryError,
    MemoryNotFoundError,
    MemorySnapshotError,
    MemoryStorageError,
)
from aqrp.memory.guard import check_grounding
from aqrp.memory.index import MemoryIndex
from aqrp.memory.item import MemoryItem, MemoryVersion
from aqrp.memory.ledger import MemoryEvent, MemoryLedger
from aqrp.memory.policy import MemoryPolicy
from aqrp.memory.query import MemoryQuery, MemoryResult, apply_order, latest_by_item
from aqrp.memory.retention import (
    BoundedCandidate,
    RetentionState,
    plan_bounded_expiry,
)
from aqrp.memory.serialization import sorted_tuple
from aqrp.memory.snapshot import MemorySnapshot
from aqrp.utils.serialization import dump_json, load_json

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence
    from pathlib import Path

    from aqrp.memory.retention import MemoryRetentionPolicy

__all__ = [
    "FilesystemMemoryStore",
    "InProcessMemoryStore",
    "MemoryStore",
    "register_versions",
]


@runtime_checkable
class MemoryStore(Protocol):
    """The durable home of a memory state.

    Four registers - memories, recordings, episodes and the ledger - plus retrieval,
    snapshot and restore. Everything a caller needs and nothing that would let a
    caller edit history.
    """

    def put_item(self, item: MemoryItem) -> MemoryItem:
        """Record a logical memory.

        Args:
            item: The memory.

        Returns:
            The stored memory; the existing one when the content matches.

        Raises:
            DuplicateMemoryError: If the identifier is held by different content.
        """
        ...

    def get_item(self, item_id: str) -> MemoryItem:
        """Return one logical memory.

        Args:
            item_id: The ``mi-`` identifier.

        Returns:
            The stored memory.

        Raises:
            MemoryNotFoundError: If it is not held.
        """
        ...

    def list_items(self) -> tuple[MemoryItem, ...]:
        """Return every logical memory, in identifier order."""
        ...

    def put_version(self, version: MemoryVersion) -> MemoryVersion:
        """Record one immutable recording.

        Args:
            version: The recording.

        Returns:
            The stored recording; the existing one when the content matches.

        Raises:
            DuplicateMemoryError: If the identifier is held by different content.
            GroundingError: If the recording claims ``OBSERVED`` with no witness.
        """
        ...

    def get_version(self, version_id: str) -> MemoryVersion:
        """Return one recording.

        Args:
            version_id: The ``mv-`` identifier.

        Returns:
            The stored recording.

        Raises:
            MemoryNotFoundError: If it is not held.
        """
        ...

    def list_versions(self, item_id: str | None = None) -> tuple[MemoryVersion, ...]:
        """Return recordings, in identifier order.

        Args:
            item_id: Restrict to one logical memory, or ``None`` for all.

        Returns:
            The recordings.
        """
        ...

    def latest_version(self, item_id: str) -> MemoryVersion:
        """Return the highest revision of one memory.

        Args:
            item_id: The ``mi-`` identifier.

        Returns:
            The latest recording.

        Raises:
            MemoryNotFoundError: If the memory is not held.
        """
        ...

    def put_episode(self, episode: MemoryEpisode) -> MemoryEpisode:
        """Record or replace an episode.

        Args:
            episode: The episode.

        Returns:
            The stored episode.
        """
        ...

    def get_episode(self, episode_id: str) -> MemoryEpisode:
        """Return one episode.

        Args:
            episode_id: The ``me-`` identifier.

        Returns:
            The stored episode.

        Raises:
            MemoryNotFoundError: If it is not held.
        """
        ...

    def list_episodes(self) -> tuple[MemoryEpisode, ...]:
        """Return every episode, in identifier order."""
        ...

    def exists(self, identifier: str) -> bool:
        """Return whether any register holds an identifier.

        Args:
            identifier: Any identifier this module mints.

        Returns:
            Whether it is held.
        """
        ...

    def query(self, request: MemoryQuery) -> MemoryResult:
        """Answer a question, without recording a recall.

        Args:
            request: The question.

        Returns:
            The result, in the query's declared order.
        """
        ...

    def recall(self, request: MemoryQuery, *, reason: str = "") -> MemoryResult:
        """Answer a question and record that the memories were recalled.

        Args:
            request: The question.
            reason: What the memories were recalled for.

        Returns:
            The result, identical to what :meth:`query` returns.
        """
        ...

    def snapshot(self, version_ids: Sequence[str] | None = None) -> MemorySnapshot:
        """Capture a state that can be reproduced exactly.

        Args:
            version_ids: The recordings to capture; ``None`` captures everything.

        Returns:
            The snapshot.

        Raises:
            MemorySnapshotError: If a named recording is not held.
        """
        ...

    def restore(self, snapshot: MemorySnapshot) -> int:
        """Load a captured state, without changing any identity.

        Args:
            snapshot: The snapshot.

        Returns:
            How many recordings were loaded.

        Raises:
            MemorySnapshotError: If the snapshot does not describe what it carries.
        """
        ...


class InProcessMemoryStore:
    """The reference store: three registers, a ledger, an index and a bounded cache.

    Satisfies :class:`MemoryStore` in full. Used directly wherever durability is not
    needed, and used by :class:`FilesystemMemoryStore` as its in-process view -
    which is what keeps the two implementations from drifting apart, since all the
    logic lives here and the filesystem store only adds reading and writing.

    Example:
        >>> from aqrp.memory.enums import MemoryType
        >>> store = InProcessMemoryStore()
        >>> item = MemoryItem(memory_type=MemoryType.FAILURE, label="split leaked labels")
        >>> recorded = store.put_version(MemoryVersion(item=item, content={"folds": 5}))
        >>> store.get_version(recorded.version_id) == recorded
        True
        >>> _ = store.put_version(recorded)
        >>> len(store.list_versions())
        1
        >>> revised = recorded.revise(content={"folds": 8}, reason="recounted")
        >>> _ = store.put_version(revised)
        >>> store.latest_version(item.item_id).revision
        1
        >>> [event.kind.value for event in store.ledger]
        ['created', 'updated']
    """

    __slots__ = ("_cache", "_episodes", "_index", "_items", "_ledger", "_policy", "_versions")

    def __init__(self, *, policy: MemoryPolicy | None = None) -> None:
        """Build an empty store.

        Args:
            policy: The configuration to run under. Its identifier reaches the
                cache key and the snapshot fingerprint, so a reconfigured store
                never reads the previous configuration's answers and never claims
                the previous configuration's state.
        """
        self._policy = policy if policy is not None else MemoryPolicy()
        self._items: dict[str, MemoryItem] = {}
        self._versions: dict[str, MemoryVersion] = {}
        self._episodes: dict[str, MemoryEpisode] = {}
        self._ledger = MemoryLedger()
        self._cache = MemoryQueryCache(capacity=self._policy.cache_capacity)
        self._index: MemoryIndex | None = None

    @property
    def policy(self) -> MemoryPolicy:
        """Return the configuration this store runs under."""
        return self._policy

    @property
    def ledger(self) -> MemoryLedger:
        """Return the append-only ledger.

        Returns:
            The ledger. Exposed for reading; it has no removal or edit, so handing
            it out is not handing out the ability to rewrite history.
        """
        return self._ledger

    # ---- logical memories --------------------------------------------------

    def put_item(self, item: MemoryItem) -> MemoryItem:
        """Record a logical memory.

        Args:
            item: The memory.

        Returns:
            The stored memory.

        Raises:
            DuplicateMemoryError: If the identifier is held by different content.
        """
        held = self._items.get(item.item_id)
        if held is not None:
            _refuse_collision(held.to_dict(), item.to_dict(), identifier=item.item_id, kind="item")
            return held
        self._items[item.item_id] = item
        self._invalidate()
        return item

    def get_item(self, item_id: str) -> MemoryItem:
        """Return one logical memory.

        Args:
            item_id: The ``mi-`` identifier.

        Returns:
            The stored memory.

        Raises:
            MemoryNotFoundError: If it is not held.
        """
        found = self._items.get(item_id)
        if found is None:
            message = "no memory is held under that identifier"
            raise MemoryNotFoundError(message, context={"item_id": item_id})
        return found

    def list_items(self) -> tuple[MemoryItem, ...]:
        """Return every logical memory, in identifier order."""
        return tuple(self._items[key] for key in sorted(self._items))

    # ---- recordings --------------------------------------------------------

    def put_version(self, version: MemoryVersion) -> MemoryVersion:
        """Record one immutable recording, checking its grounding and its ledger event.

        The logical memory is recorded alongside it if it is new, so a caller never
        has to remember to store the item first and the store can never hold a
        recording whose memory is missing.

        Args:
            version: The recording.

        Returns:
            The stored recording; the existing one when the content matches.

        Raises:
            DuplicateMemoryError: If the identifier is held by different content.
            GroundingError: If the recording claims ``OBSERVED`` without an author
                and a source. §2's rule, checked on every write rather than trusted
                to the caller.
        """
        parent = self._versions.get(version.parent_version) if version.parent_version else None
        check_grounding(
            previous=parent.grounding if parent is not None else None,
            proposed=version.grounding,
            author=version.author,
            source_ids=version.provenance.source_ids,
        )
        held = self._versions.get(version.version_id)
        if held is not None:
            _refuse_collision(
                held.to_dict(), version.to_dict(), identifier=version.version_id, kind="version"
            )
            return held
        self.put_item(version.item)
        self._versions[version.version_id] = version
        self._ledger.record(
            kind=_event_for(version, parent),
            item_id=version.item_id,
            previous_version=version.parent_version,
            new_version=version.version_id,
            reason=str(version.metadata.get("reason", "")),
            provenance=version.provenance,
        )
        self._invalidate()
        return version

    def get_version(self, version_id: str) -> MemoryVersion:
        """Return one recording.

        Args:
            version_id: The ``mv-`` identifier.

        Returns:
            The stored recording.

        Raises:
            MemoryNotFoundError: If it is not held.
        """
        found = self._versions.get(version_id)
        if found is None:
            message = "no memory version is held under that identifier"
            raise MemoryNotFoundError(message, context={"version_id": version_id})
        return found

    def list_versions(self, item_id: str | None = None) -> tuple[MemoryVersion, ...]:
        """Return recordings, in identifier order.

        Args:
            item_id: Restrict to one logical memory, or ``None`` for all.

        Returns:
            The recordings. Ordered by identifier and never by insertion, so two
            processes listing one store list it the same way.
        """
        selected = [
            self._versions[key]
            for key in sorted(self._versions)
            if item_id is None or self._versions[key].item_id == item_id
        ]
        return tuple(selected)

    def latest_version(self, item_id: str) -> MemoryVersion:
        """Return the highest revision of one memory.

        Args:
            item_id: The ``mi-`` identifier.

        Returns:
            The latest recording, with ties broken by version identifier.

        Raises:
            MemoryNotFoundError: If the memory has no recordings.
        """
        held = self.list_versions(item_id)
        if not held:
            message = "no recording of that memory is held"
            raise MemoryNotFoundError(message, context={"item_id": item_id})
        return max(held, key=lambda version: (version.revision, version.version_id))

    def history(self, item_id: str) -> tuple[MemoryVersion, ...]:
        """Return every recording of one memory, oldest first.

        Args:
            item_id: The ``mi-`` identifier.

        Returns:
            The recordings ordered by revision then identifier - the sequence of
            what was believed and when it changed, which is what §18 preserves and
            what a reader tracing a decision actually needs.
        """
        return tuple(
            sorted(
                self.list_versions(item_id),
                key=lambda version: (version.revision, version.version_id),
            )
        )

    # ---- episodes ----------------------------------------------------------

    def put_episode(self, episode: MemoryEpisode) -> MemoryEpisode:
        """Record or replace an episode.

        Args:
            episode: The episode.

        Returns:
            The stored episode.

        Note:
            Unlike a recording, an episode **is** replaced by a later value with the
            same identifier. That is not an exception to the immutability rule but
            the consequence of the identity decision recorded in
            :func:`~aqrp.memory.identity.episode_identity`: an episode's identity is
            fixed when it opens and its membership grows, so appending an event
            produces a new value for the same episode. The events themselves are
            immutable and content-identified, and the ledger records the memories
            that were written during it, so nothing about what happened is lost when
            the episode value is replaced.
        """
        self._episodes[episode.episode_id] = episode
        self._invalidate()
        return episode

    def get_episode(self, episode_id: str) -> MemoryEpisode:
        """Return one episode.

        Args:
            episode_id: The ``me-`` identifier.

        Returns:
            The stored episode.

        Raises:
            MemoryNotFoundError: If it is not held.
        """
        found = self._episodes.get(episode_id)
        if found is None:
            message = "no episode is held under that identifier"
            raise MemoryNotFoundError(message, context={"episode_id": episode_id})
        return found

    def list_episodes(self) -> tuple[MemoryEpisode, ...]:
        """Return every episode, in identifier order."""
        return tuple(self._episodes[key] for key in sorted(self._episodes))

    # ---- removal -----------------------------------------------------------

    def exists(self, identifier: str) -> bool:
        """Return whether any register holds an identifier.

        Args:
            identifier: Any identifier this module mints.

        Returns:
            Whether it is held.
        """
        return (
            identifier in self._items
            or identifier in self._versions
            or identifier in self._episodes
            or identifier in self._ledger
        )

    def remove_draft(self, version_id: str) -> bool:
        """Remove a draft recording nothing references.

        The **only** removal in the module. Every other status is history: an
        ``ACTIVE`` memory was asserted, an ``EXPIRED`` one records that a policy was
        met, a ``RETRACTED`` one records that somebody withdrew it, and an
        ``ARCHIVED`` one records what was true of something that is gone.

        Args:
            version_id: The ``mv-`` identifier.

        Returns:
            ``True`` when it was removed, ``False`` when it was not held.

        Raises:
            ImmutableMemoryError: If the recording is not a ``DRAFT``, or anything
                references it. A removal that broke a reference would leave a
                dangling link somebody would find years later with no way to know
                what it had pointed at.

        Example:
            >>> from aqrp.memory.enums import MemoryType
            >>> store = InProcessMemoryStore()
            >>> item = MemoryItem(memory_type=MemoryType.WORKING, label="scratch")
            >>> draft = store.put_version(MemoryVersion(item=item))
            >>> store.remove_draft(draft.version_id)
            True
            >>> store.remove_draft(draft.version_id)
            False
        """
        held = self._versions.get(version_id)
        if held is None:
            return False
        if held.status is not MemoryStatus.DRAFT:
            message = "only a draft may be removed; every other status is history"
            raise ImmutableMemoryError(
                message, context={"version_id": version_id, "status": held.status.value}
            )
        self._refuse_removal_of_referenced(version_id)
        del self._versions[version_id]
        self._invalidate()
        return True

    def _refuse_removal_of_referenced(self, version_id: str) -> None:
        """Refuse to remove a recording something points at.

        Args:
            version_id: The candidate for removal.

        Raises:
            ImmutableMemoryError: If another recording references it, or an episode
                names it as a conclusion or an open question.
        """
        referring = sorted(
            other.version_id
            for other in self._versions.values()
            if other.version_id != version_id
            and version_id in {reference.target_id for reference in other.references}
        )
        cited = sorted(
            episode.episode_id
            for episode in self._episodes.values()
            if version_id in set(episode.conclusion_ids) | set(episode.open_question_ids)
        )
        if referring or cited:
            message = "that draft is referenced; removing it would leave a dangling link"
            raise ImmutableMemoryError(
                message,
                context={
                    "version_id": version_id,
                    "referenced_by": referring,
                    "cited_by_episodes": cited,
                },
            )

    # ---- retrieval ---------------------------------------------------------

    def _invalidate(self) -> None:
        """Drop the index and the cache after a write.

        The cache's content stamp already makes its old entries unreachable, so
        clearing it is redundant - and kept, because "redundant" and "unnecessary"
        are different words. The index is rebuilt lazily on the next query.
        """
        self._index = None
        self._cache.clear()

    @property
    def index(self) -> MemoryIndex:
        """Return the index, rebuilding it if a write invalidated it.

        Returns:
            The index. Rebuilt from scratch rather than updated incrementally: an
            index that drifted from the store would narrow a query to a candidate
            set that no longer contained the answer, and the symptom would be a
            missing memory rather than an error.
        """
        if self._index is None:
            self._index = MemoryIndex.build(self._versions.values())
        return self._index

    @property
    def content_stamp(self) -> str:
        """Return the digest of everything held, for the cache key."""
        return content_stamp(
            self._versions,
            ledger_fingerprint=self._ledger.fingerprint(),
            policy_id=self._policy.policy_id,
        )

    def query(self, request: MemoryQuery) -> MemoryResult:
        """Answer a question, in the order the caller declared.

        Args:
            request: The question.

        Returns:
            The result. ``matched`` counts what satisfied the filter **before** the
            window was applied, so a caller can tell a complete answer from a slice.

            A query answered through the index and one answered by scanning return
            identical lists: the index returns a superset and the filter is then
            evaluated in full against every candidate.

        Example:
            >>> from aqrp.memory.enums import MemoryType
            >>> from aqrp.memory.query import MemoryFilter, MemoryQuery
            >>> store = InProcessMemoryStore()
            >>> item = MemoryItem(memory_type=MemoryType.LESSON, label="costs dominate")
            >>> _ = store.put_version(MemoryVersion(item=item, tags=("fx",)))
            >>> found = store.query(MemoryQuery(selector=MemoryFilter(tags_any=("fx",))))
            >>> len(found), found.matched
            (1, 1)
        """
        return self._answer(request, recall=False)

    def recall(self, request: MemoryQuery, *, reason: str = "") -> MemoryResult:
        """Answer a question **and record that the memories were recalled**.

        The form to use when the answer is going to influence something. §16's whole
        purpose is that nothing influences a later decision invisibly, so every
        returned recording gets a ``RECALLED`` ledger event naming why it was asked
        for.

        Args:
            request: The question.
            reason: What the memories were recalled for.

        Returns:
            The result, identical to what :meth:`query` would return.

        Example:
            >>> from aqrp.memory.enums import MemoryType
            >>> from aqrp.memory.query import MemoryQuery
            >>> store = InProcessMemoryStore()
            >>> item = MemoryItem(memory_type=MemoryType.CONTEXT, label="venue hours")
            >>> _ = store.put_version(MemoryVersion(item=item))
            >>> _ = store.recall(MemoryQuery(), reason="assembling a context")
            >>> [event.kind.value for event in store.ledger][-1]
            'recalled'
        """
        return self._answer(request, recall=True, reason=reason)

    def _answer(self, request: MemoryQuery, *, recall: bool, reason: str = "") -> MemoryResult:
        """Evaluate a question, optionally recording a recall.

        Args:
            request: The question.
            recall: Whether to record a ``RECALLED`` event per returned recording.
            reason: What they were recalled for.

        Returns:
            The result.
        """
        stamp = self.content_stamp
        fingerprint = request.fingerprint
        cached = self._cache.get(fingerprint, stamp=stamp)
        if cached is not None:
            versions = tuple(self._versions[key] for key in cached if key in self._versions)
            matched = len(cached)
        else:
            matching = self._evaluate(request)
            matched = len(matching)
            ordered = apply_order(matching, order_by=request.order_by, direction=request.direction)
            versions = self._window(ordered, limit=request.limit, offset=request.offset)
            self._cache.put(
                fingerprint,
                stamp=stamp,
                version_ids=[version.version_id for version in versions],
            )
        if recall:
            for version in versions:
                self._ledger.record(
                    kind=MemoryEventKind.RECALLED,
                    item_id=version.item_id,
                    previous_version=version.version_id,
                    new_version=version.version_id,
                    reason=reason,
                )
        return MemoryResult(versions=versions, matched=matched, query_fingerprint=fingerprint)

    def _evaluate(self, request: MemoryQuery) -> list[MemoryVersion]:
        """Return every recording satisfying a filter, unordered.

        Args:
            request: The question.

        Returns:
            The matching recordings.
        """
        candidates = self.index.candidates(request.selector)
        pool = (
            [self._versions[key] for key in sorted(candidates) if key in self._versions]
            if candidates is not None
            else [self._versions[key] for key in sorted(self._versions)]
        )
        matching = [version for version in pool if request.selector.matches(version)]
        if request.latest_only:
            return list(latest_by_item(matching))
        return matching

    @staticmethod
    def _window(
        versions: Sequence[MemoryVersion], *, limit: int | None, offset: int
    ) -> tuple[MemoryVersion, ...]:
        """Return the slice a query asked for.

        Args:
            versions: The ordered recordings.
            limit: How many to return, or ``None`` for all.
            offset: How many to skip.

        Returns:
            The window.
        """
        start = offset
        end = None if limit is None else start + limit
        return tuple(versions[start:end])

    def duplicate_groups(self) -> dict[str, tuple[str, ...]]:
        """Return the recordings that are explicitly identical, grouped.

        Returns:
            A mapping from duplicate key to the recordings sharing it, only where
            there is more than one, and sorted throughout.

            **Nothing is merged and nothing is removed.** This reports what the
            store holds; :meth:`~aqrp.memory.consolidation.MemoryConsolidator.merge`
            is where a caller acts on it, and only after saying so.
        """
        groups: dict[str, list[str]] = {}
        for version in self._versions.values():
            groups.setdefault(version.duplicate_key, []).append(version.version_id)
        return {
            key: tuple(sorted(members))
            for key, members in sorted(groups.items())
            if len(members) > 1
        }

    def conflicts(self) -> tuple[MemoryConflict, ...]:
        """Return every disagreement somebody recorded.

        Returns:
            The conflicts, materialised from the ``CONTRADICTS`` references the
            recordings carry. Enumeration, never inference: two memories that
            disagree in their words and that nobody linked are not here.
        """
        return collect_conflicts(self._versions.values())

    def dangling_references(self) -> dict[str, tuple[str, ...]]:
        """Return references pointing at memories this store does not hold.

        Returns:
            A mapping from recording identifier to the targets it names that are
            absent, sorted throughout. Only memory-kind references are checked:
            everything else points outside this module, and §20's opaque-identifier
            rule means nothing here can resolve one.

            **Reported, never refused at write time.** A recorder streaming an
            episode writes memories that reference each other in whatever order the
            run produced them, and refusing the first would make the store unusable
            for the thing it exists for. The cost is written down in
            ``docs/MEMORY.md``.
        """
        found: dict[str, tuple[str, ...]] = {}
        for version in self._versions.values():
            missing = sorted_tuple(
                reference.target_id
                for reference in version.references
                if reference.target_id.startswith("mv-")
                and reference.target_id not in self._versions
            )
            if missing:
                found[version.version_id] = missing
        return {key: found[key] for key in sorted(found)}

    # ---- retention ---------------------------------------------------------

    def expire(self, state: RetentionState, *, author: str = "") -> tuple[MemoryVersion, ...]:
        """Expire every current recording whose retention policy has been met.

        Args:
            state: The world to evaluate against, supplied by the caller. Nothing
                here reads a clock, so a sweep replayed against the same state
                expires exactly the same recordings.
            author: Who or what ran the sweep.

        Returns:
            The ``EXPIRED`` successors, stored and sorted by identifier. The
            originals are untouched and still readable - §14 requires the memory to
            become ``EXPIRED``, not to disappear.

        Example:
            >>> from datetime import UTC, datetime
            >>> from aqrp.memory.enums import MemoryStatus, MemoryType
            >>> from aqrp.memory.retention import MemoryRetentionPolicy
            >>> store = InProcessMemoryStore()
            >>> item = MemoryItem(memory_type=MemoryType.WORKING, label="run note")
            >>> live = store.put_version(
            ...     MemoryVersion(
            ...         item=item,
            ...         status=MemoryStatus.ACTIVE,
            ...         retention=MemoryRetentionPolicy.for_run("rr-1"),
            ...     )
            ... )
            >>> state = RetentionState(at=datetime(2026, 1, 1, tzinfo=UTC), ended_runs=("rr-1",))
            >>> expired = store.expire(state)
            >>> [version.status.value for version in expired]
            ['expired']
            >>> store.get_version(live.version_id).status
            <MemoryStatus.ACTIVE: 'active'>
        """
        widened = self._with_bounded_plan(state)
        expired: list[MemoryVersion] = []
        for version in list(self._versions.values()):
            if version.status in {MemoryStatus.EXPIRED, MemoryStatus.RETRACTED}:
                continue
            decision = version.evaluate_retention(widened)
            if not decision.expired:
                continue
            successor = version.expire(decision=decision, author=author)
            expired.append(self.put_version(successor))
        return tuple(sorted(expired, key=lambda version: version.version_id))

    def _with_bounded_plan(self, state: RetentionState) -> RetentionState:
        """Return the state with the bounded groups worked out.

        Args:
            state: The caller's state.

        Returns:
            The same state plus the recordings that fall outside a bounded-count or
            bounded-size policy, computed by
            :func:`~aqrp.memory.retention.plan_bounded_expiry` so the rule lives in
            one place. A caller who worked them out themselves has them respected:
            what they supplied is kept and this adds to it.
        """
        groups: dict[str, list[BoundedCandidate]] = {}
        policies: dict[str, MemoryRetentionPolicy] = {}
        for version in self._versions.values():
            if not version.retention.kind.needs_bound:
                continue
            if version.retention.kind.value == "ttl":
                continue
            key = version.retention.fingerprint
            policies[key] = version.retention
            groups.setdefault(key, []).append(
                BoundedCandidate(
                    version_id=version.version_id,
                    priority=version.priority,
                    sequence=version.sequence,
                    size_bytes=version.content_size_bytes,
                )
            )
        outside = list(state.over_bound)
        for key, members in groups.items():
            outside.extend(plan_bounded_expiry(policies[key], members))
        return RetentionState(
            at=state.at,
            ended_sessions=state.ended_sessions,
            ended_runs=state.ended_runs,
            over_bound=sorted_tuple(outside),
        )

    # ---- snapshot ----------------------------------------------------------

    def snapshot(self, version_ids: Sequence[str] | None = None) -> MemorySnapshot:
        """Capture a state that can be reproduced exactly.

        Args:
            version_ids: The recordings to capture; ``None`` captures everything
                held, along with every episode and the whole ledger.

        Returns:
            The snapshot.

        Raises:
            MemorySnapshotError: If a named recording is not held. Refused rather
                than skipped: a snapshot that quietly omitted a requested recording
                would restore a state nobody asked for and would then verify.
        """
        selected = self._select_for_snapshot(version_ids)
        captured = {version.episode_id for version in selected} - {""}
        episodes = [episode for episode in self.list_episodes() if episode.episode_id in captured]
        return MemorySnapshot.capture(
            versions=selected,
            episodes=episodes if version_ids is not None else self.list_episodes(),
            ledger=self._ledger,
            policy_id=self._policy.policy_id,
        )

    def _select_for_snapshot(self, version_ids: Sequence[str] | None) -> tuple[MemoryVersion, ...]:
        """Return the recordings a snapshot request names.

        Args:
            version_ids: The requested identifiers, or ``None`` for everything.

        Returns:
            The recordings, in identifier order.

        Raises:
            MemorySnapshotError: If a named recording is not held.
        """
        if version_ids is None:
            return self.list_versions()
        missing = sorted(set(version_ids) - set(self._versions))
        if missing:
            message = "a snapshot names recordings this store does not hold"
            raise MemorySnapshotError(message, context={"missing": missing})
        return tuple(self._versions[key] for key in sorted(set(version_ids)))

    def restore(self, snapshot: MemorySnapshot) -> int:
        """Load a captured state, without changing any identity.

        Args:
            snapshot: The snapshot to load.

        Returns:
            How many recordings were loaded.

        Raises:
            MemorySnapshotError: If the snapshot does not describe what it carries.
            DuplicateMemoryError: If an identifier is already held by different
                content.

        Note:
            A restore replaces this store's ledger with the captured one rather
            than appending to it. A restored state is the state that was captured,
            history included; appending would produce a ledger describing a
            sequence of events that never happened in that order.

        Example:
            >>> from aqrp.memory.enums import MemoryType
            >>> source = InProcessMemoryStore()
            >>> item = MemoryItem(memory_type=MemoryType.SEMANTIC, label="contract size")
            >>> recorded = source.put_version(MemoryVersion(item=item, content={"size": 100000}))
            >>> taken = source.snapshot()
            >>> target = InProcessMemoryStore()
            >>> target.restore(taken)
            1
            >>> target.get_version(recorded.version_id).version_id == recorded.version_id
            True
            >>> target.snapshot().snapshot_id == taken.snapshot_id
            True
        """
        snapshot.verify()
        for item in snapshot.items():
            self.put_item(item)
        for version in snapshot.versions():
            held = self._versions.get(version.version_id)
            if held is not None:
                _refuse_collision(
                    held.to_dict(),
                    version.to_dict(),
                    identifier=version.version_id,
                    kind="version",
                )
                continue
            self._versions[version.version_id] = version
        for episode in snapshot.episodes():
            self._episodes[episode.episode_id] = episode
        self._ledger = snapshot.ledger()
        self._invalidate()
        return len(snapshot.version_ids)

    def describe(self) -> dict[str, Any]:
        """Return the store's shape, for diagnostics."""
        return {
            "items": len(self._items),
            "versions": len(self._versions),
            "episodes": len(self._episodes),
            "ledger_position": self._ledger.position,
            "policy_id": self._policy.policy_id,
            "cache": self._cache.describe(),
        }


class FilesystemMemoryStore:
    """A memory state kept as a directory of canonical JSON documents.

    Four subdirectories - ``items``, ``versions``, ``episodes``, ``ledger`` - each
    holding one file per record, named by its identifier. The whole state is read
    into an :class:`InProcessMemoryStore` on construction and every write goes to
    both, which keeps the two implementations behaviourally identical: all the rules
    live in one place and this class only adds bytes on disk.

    This is §9's "persistent memory should survive process restarts", and the layout
    is deliberately dull. A directory of sorted JSON diffs cleanly, is readable
    without this platform, survives a build that cannot import :mod:`aqrp`, and can
    be inspected by whoever is auditing the store with nothing but a text editor.

    Args:
        root: The directory to keep the state in. Created if it does not exist.
        policy: The configuration to run under.

    Raises:
        MemoryStorageError: If the directory cannot be created or read.
    """

    __slots__ = ("_memory", "_root")

    #: The four registers, and the directory each lives in.
    _REGISTERS = ("items", "versions", "episodes", "ledger")

    def __init__(self, root: Path, *, policy: MemoryPolicy | None = None) -> None:
        """Open or create a memory state on disk.

        Args:
            root: The directory.
            policy: The configuration to run under.

        Raises:
            MemoryStorageError: If the directory cannot be created or read.
        """
        self._root = root
        self._memory = InProcessMemoryStore(policy=policy)
        try:
            for register in FilesystemMemoryStore._REGISTERS:
                (root / register).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            message = "cannot create the memory directory"
            raise MemoryStorageError(message, context={"root": str(root)}, cause=exc) from exc
        self._load()

    @property
    def policy(self) -> MemoryPolicy:
        """Return the configuration this store runs under."""
        return self._memory.policy

    @property
    def ledger(self) -> MemoryLedger:
        """Return the append-only ledger."""
        return self._memory.ledger

    def _load(self) -> None:
        """Read every stored document into the in-process view.

        Raises:
            MemoryStorageError: If a document cannot be read.
            LedgerError: If the stored ledger is not contiguous.
        """
        for item in self._read("items"):
            self._memory.put_item(MemoryItem.from_dict(item))
        loaded = [MemoryVersion.from_dict(document) for document in self._read("versions")]
        register_versions(self._memory, loaded)
        for episode in self._read("episodes"):
            self._memory.put_episode(MemoryEpisode.from_dict(episode))
        events = sorted(
            (MemoryEvent.from_dict(document) for document in self._read("ledger")),
            key=lambda event: event.position,
        )
        if events:
            # The ledger is replaced rather than appended to: loading writes the
            # events the disk holds, and the in-process store has just recorded a
            # `created` event for every version it loaded. Keeping both would double
            # every event on every restart.
            self._memory.restore(
                MemorySnapshot.capture(
                    versions=self._memory.list_versions(),
                    episodes=self._memory.list_episodes(),
                    ledger=MemoryLedger(events),
                    policy_id=self.policy.policy_id,
                )
            )

    def _read(self, register: str) -> list[dict[str, Any]]:
        """Return every document in one register, in filename order.

        Args:
            register: The subdirectory.

        Returns:
            The documents.

        Raises:
            MemoryStorageError: If one cannot be read or parsed.
        """
        directory = self._root / register
        documents: list[dict[str, Any]] = []
        for path in sorted(directory.glob("*.json")):
            try:
                parsed = load_json(path.read_text(encoding="utf-8"))
            except OSError as exc:
                message = "cannot read a stored memory document"
                raise MemoryStorageError(message, context={"path": str(path)}, cause=exc) from exc
            if not isinstance(parsed, dict):
                message = "a stored memory document is not a JSON object"
                raise MemoryStorageError(message, context={"path": str(path)})
            documents.append(parsed)
        return documents

    def _write(self, register: str, identifier: str, payload: dict[str, Any]) -> None:
        """Write one document.

        Args:
            register: The subdirectory.
            identifier: The record's identifier, used as the filename.
            payload: The canonical document.

        Raises:
            MemoryStorageError: If it cannot be written.
        """
        path = self._root / register / f"{identifier}.json"
        try:
            path.write_text(dump_json(payload), encoding="utf-8")
        except OSError as exc:
            message = "cannot write a memory document"
            raise MemoryStorageError(message, context={"path": str(path)}, cause=exc) from exc

    def _flush_ledger(self) -> None:
        """Write every ledger event that is not already on disk.

        Note:
            Written per event rather than as one file, so a partially written ledger
            is a ledger missing its most recent entries rather than one that cannot
            be read at all.
        """
        for event in self._memory.ledger:
            self._write("ledger", f"{event.position:012d}-{event.event_id}", event.to_dict())

    def put_item(self, item: MemoryItem) -> MemoryItem:
        """Record a logical memory, on disk and in the view.

        Args:
            item: The memory.

        Returns:
            The stored memory.
        """
        stored = self._memory.put_item(item)
        self._write("items", stored.item_id, stored.to_dict())
        return stored

    def get_item(self, item_id: str) -> MemoryItem:
        """Return one logical memory.

        Args:
            item_id: The ``mi-`` identifier.

        Returns:
            The stored memory.

        Raises:
            MemoryNotFoundError: If it is not held.
        """
        return self._memory.get_item(item_id)

    def list_items(self) -> tuple[MemoryItem, ...]:
        """Return every logical memory, in identifier order."""
        return self._memory.list_items()

    def put_version(self, version: MemoryVersion) -> MemoryVersion:
        """Record one recording, on disk and in the view.

        Args:
            version: The recording.

        Returns:
            The stored recording.
        """
        stored = self._memory.put_version(version)
        self._write("items", stored.item_id, stored.item.to_dict())
        self._write("versions", stored.version_id, stored.to_dict())
        self._flush_ledger()
        return stored

    def get_version(self, version_id: str) -> MemoryVersion:
        """Return one recording.

        Args:
            version_id: The ``mv-`` identifier.

        Returns:
            The stored recording.

        Raises:
            MemoryNotFoundError: If it is not held.
        """
        return self._memory.get_version(version_id)

    def list_versions(self, item_id: str | None = None) -> tuple[MemoryVersion, ...]:
        """Return recordings, in identifier order.

        Args:
            item_id: Restrict to one logical memory, or ``None`` for all.

        Returns:
            The recordings.
        """
        return self._memory.list_versions(item_id)

    def latest_version(self, item_id: str) -> MemoryVersion:
        """Return the highest revision of one memory.

        Args:
            item_id: The ``mi-`` identifier.

        Returns:
            The latest recording.

        Raises:
            MemoryNotFoundError: If the memory has no recordings.
        """
        return self._memory.latest_version(item_id)

    def history(self, item_id: str) -> tuple[MemoryVersion, ...]:
        """Return every recording of one memory, oldest first.

        Args:
            item_id: The ``mi-`` identifier.

        Returns:
            The recordings.
        """
        return self._memory.history(item_id)

    def put_episode(self, episode: MemoryEpisode) -> MemoryEpisode:
        """Record or replace an episode, on disk and in the view.

        Args:
            episode: The episode.

        Returns:
            The stored episode.
        """
        stored = self._memory.put_episode(episode)
        self._write("episodes", stored.episode_id, stored.to_dict())
        return stored

    def get_episode(self, episode_id: str) -> MemoryEpisode:
        """Return one episode.

        Args:
            episode_id: The ``me-`` identifier.

        Returns:
            The stored episode.

        Raises:
            MemoryNotFoundError: If it is not held.
        """
        return self._memory.get_episode(episode_id)

    def list_episodes(self) -> tuple[MemoryEpisode, ...]:
        """Return every episode, in identifier order."""
        return self._memory.list_episodes()

    def exists(self, identifier: str) -> bool:
        """Return whether any register holds an identifier.

        Args:
            identifier: Any identifier this module mints.

        Returns:
            Whether it is held.
        """
        return self._memory.exists(identifier)

    def remove_draft(self, version_id: str) -> bool:
        """Remove a draft recording nothing references, from disk and the view.

        Args:
            version_id: The ``mv-`` identifier.

        Returns:
            ``True`` when it was removed.

        Raises:
            ImmutableMemoryError: If it is not a draft or something references it.
            MemoryStorageError: If the file cannot be removed.
        """
        removed = self._memory.remove_draft(version_id)
        if removed:
            path = self._root / "versions" / f"{version_id}.json"
            try:
                path.unlink(missing_ok=True)
            except OSError as exc:
                message = "cannot remove a memory document"
                raise MemoryStorageError(message, context={"path": str(path)}, cause=exc) from exc
        return removed

    def query(self, request: MemoryQuery) -> MemoryResult:
        """Answer a question, without recording a recall.

        Args:
            request: The question.

        Returns:
            The result.
        """
        return self._memory.query(request)

    def recall(self, request: MemoryQuery, *, reason: str = "") -> MemoryResult:
        """Answer a question and record that the memories were recalled.

        Args:
            request: The question.
            reason: What they were recalled for.

        Returns:
            The result.
        """
        found = self._memory.recall(request, reason=reason)
        self._flush_ledger()
        return found

    def expire(self, state: RetentionState, *, author: str = "") -> tuple[MemoryVersion, ...]:
        """Expire every recording whose retention policy has been met.

        Args:
            state: The world to evaluate against.
            author: Who or what ran the sweep.

        Returns:
            The expired successors.
        """
        expired = self._memory.expire(state, author=author)
        for version in expired:
            self._write("versions", version.version_id, version.to_dict())
        self._flush_ledger()
        return expired

    def conflicts(self) -> tuple[MemoryConflict, ...]:
        """Return every disagreement somebody recorded."""
        return self._memory.conflicts()

    def duplicate_groups(self) -> dict[str, tuple[str, ...]]:
        """Return the recordings that are explicitly identical, grouped."""
        return self._memory.duplicate_groups()

    def dangling_references(self) -> dict[str, tuple[str, ...]]:
        """Return references pointing at memories this store does not hold."""
        return self._memory.dangling_references()

    def snapshot(self, version_ids: Sequence[str] | None = None) -> MemorySnapshot:
        """Capture a state that can be reproduced exactly.

        Args:
            version_ids: The recordings to capture; ``None`` captures everything.

        Returns:
            The snapshot.

        Raises:
            MemorySnapshotError: If a named recording is not held.
        """
        return self._memory.snapshot(version_ids)

    def restore(self, snapshot: MemorySnapshot) -> int:
        """Load a captured state, writing every record to disk.

        Args:
            snapshot: The snapshot.

        Returns:
            How many recordings were loaded.

        Raises:
            MemorySnapshotError: If the snapshot does not describe what it carries.
        """
        loaded = self._memory.restore(snapshot)
        for item in self._memory.list_items():
            self._write("items", item.item_id, item.to_dict())
        for version in self._memory.list_versions():
            self._write("versions", version.version_id, version.to_dict())
        for episode in self._memory.list_episodes():
            self._write("episodes", episode.episode_id, episode.to_dict())
        self._flush_ledger()
        return loaded

    def describe(self) -> dict[str, Any]:
        """Return the store's shape, for diagnostics."""
        return {**self._memory.describe(), "root": str(self._root)}


def _event_for(version: MemoryVersion, parent: MemoryVersion | None) -> MemoryEventKind:
    """Return the ledger event one write should record.

    Args:
        version: The recording being stored.
        parent: The version it follows, where the store holds one.

    Returns:
        The event kind, derived from the transition rather than from a caller's
        say-so: a version whose status is ``EXPIRED`` records an ``EXPIRED`` event
        whatever anybody meant, and a first recording records ``CREATED``. Priority
        changes are read from the parent, which is the only way to tell a promotion
        from a demotion after the fact.
    """
    if parent is None:
        return MemoryEventKind.CREATED
    if version.status is not parent.status:
        return {
            MemoryStatus.EXPIRED: MemoryEventKind.EXPIRED,
            MemoryStatus.RETRACTED: MemoryEventKind.RETRACTED,
            MemoryStatus.SUPERSEDED: MemoryEventKind.SUPERSEDED,
            MemoryStatus.CONSOLIDATED: MemoryEventKind.CONSOLIDATED,
            MemoryStatus.ARCHIVED: MemoryEventKind.ARCHIVED,
        }.get(version.status, MemoryEventKind.UPDATED)
    if version.priority.rank > parent.priority.rank:
        return MemoryEventKind.PROMOTED
    if version.priority.rank < parent.priority.rank:
        return MemoryEventKind.DEMOTED
    return MemoryEventKind.UPDATED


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
        identifier: The identifier they share.
        kind: The register, for the error message.

    Raises:
        DuplicateMemoryError: If the two differ. Identical content is a no-op:
            identifiers here are content-derived, so a repeat store is a repeat by
            definition and refusing it would make an idempotent write an error.
    """
    if held == candidate:
        return
    message = "that identifier is already held by different content"
    raise DuplicateMemoryError(message, context={"kind": kind, "identifier": identifier})


def register_versions(store: MemoryStore, versions: Iterable[MemoryVersion]) -> int:
    """Store recordings in an order that satisfies their parent links.

    Args:
        store: The store to write into.
        versions: The recordings.

    Returns:
        How many were stored.

    Note:
        Recordings are written parents-first, by revision then identifier, so that
        a store checking a grounding change against its parent sees the parent. A
        loader that wrote them in identifier order would check some transitions
        against nothing, which is not wrong but is less than the store can do.

    Example:
        >>> from aqrp.memory.enums import MemoryType
        >>> store = InProcessMemoryStore()
        >>> item = MemoryItem(memory_type=MemoryType.WORKING, label="scratch")
        >>> first = MemoryVersion(item=item)
        >>> second = first.revise(content={"x": 1}, reason="found something")
        >>> register_versions(store, [second, first])
        2
    """
    ordered = sorted(versions, key=lambda version: (version.revision, version.version_id))
    for version in ordered:
        store.put_version(version)
    return len(ordered)
