"""Inverted maps that narrow a search, and never answer one.

:class:`MemoryIndex` holds a handful of postings lists - by type, grounding,
status, priority, scope path, episode, tag, author, source and session or run - and
:meth:`MemoryIndex.candidates` returns a **superset** of the answer, or ``None``
when it cannot narrow at all.

That is the whole design, and the word *superset* is the important one. The filter
is then evaluated in full against every candidate, so a query answered with the
index and one answered by scanning the store return identical results in identical
order. An index that could decide would be a second implementation of matching, and
the two would eventually disagree about a record nobody was looking at.

**Only the closed vocabularies and exact identifiers are indexed.** The time
window, the text criterion, ``tags_all`` and the reference criterion are not, and
they are evaluated per candidate. Indexing them would mean either an incomplete
index or a second matching rule, and both cost more than the scan they save on a
research archive of any realistic size.

**Nothing here scores.** There is no posting-list length heuristic that picks the
"most selective" field, because a heuristic is a choice, and a choice that changed
which candidates were considered would be a choice that changed the answer. The
candidate set is the intersection of every indexable constraint, computed the same
way every time.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from aqrp.memory.serialization import sorted_tuple
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterable

    from aqrp.memory.item import MemoryVersion
    from aqrp.memory.query import MemoryFilter

__all__ = ["MemoryIndex"]


class MemoryIndex:
    """Postings lists over the fields a filter can narrow on.

    Example:
        >>> from aqrp.memory.enums import MemoryType
        >>> from aqrp.memory.item import MemoryItem, MemoryVersion
        >>> from aqrp.memory.query import MemoryFilter
        >>> item = MemoryItem(memory_type=MemoryType.LESSON, label="costs dominate")
        >>> version = MemoryVersion(item=item, tags=("fx",))
        >>> index = MemoryIndex.build([version])
        >>> index.size
        1
        >>> index.candidates(MemoryFilter(memory_types=(MemoryType.LESSON,))) == {
        ...     version.version_id
        ... }
        True
        >>> index.candidates(MemoryFilter()) is None
        True
    """

    __slots__ = (
        "_by_author",
        "_by_episode",
        "_by_grounding",
        "_by_item",
        "_by_priority",
        "_by_run",
        "_by_scope",
        "_by_session",
        "_by_source",
        "_by_source_reference",
        "_by_status",
        "_by_tag",
        "_by_type",
        "_version_ids",
    )

    def __init__(self) -> None:
        """Build an empty index."""
        self._by_type: dict[str, set[str]] = {}
        self._by_grounding: dict[str, set[str]] = {}
        self._by_status: dict[str, set[str]] = {}
        self._by_priority: dict[str, set[str]] = {}
        self._by_scope: dict[str, set[str]] = {}
        self._by_episode: dict[str, set[str]] = {}
        self._by_tag: dict[str, set[str]] = {}
        self._by_author: dict[str, set[str]] = {}
        self._by_item: dict[str, set[str]] = {}
        self._by_source: dict[str, set[str]] = {}
        self._by_source_reference: dict[str, set[str]] = {}
        self._by_session: dict[str, set[str]] = {}
        self._by_run: dict[str, set[str]] = {}
        self._version_ids: set[str] = set()

    @classmethod
    def build(cls, versions: Iterable[MemoryVersion]) -> MemoryIndex:
        """Build an index over a set of recordings.

        Args:
            versions: Everything to index.

        Returns:
            The index. Rebuilt from scratch by the store on every write rather than
            updated incrementally: an index that drifted from the store it indexes
            would narrow a query to a candidate set that no longer contained the
            answer, and the symptom would be a missing memory rather than an error.
        """
        index = cls()
        for version in versions:
            index._add(version)
        return index

    def _add(self, version: MemoryVersion) -> None:
        """Record one recording in every posting list it belongs to.

        Args:
            version: The stored recording.
        """
        identifier = version.version_id
        self._version_ids.add(identifier)
        self._by_type.setdefault(version.memory_type.value, set()).add(identifier)
        self._by_grounding.setdefault(version.grounding.value, set()).add(identifier)
        self._by_status.setdefault(version.status.value, set()).add(identifier)
        self._by_priority.setdefault(version.priority.value, set()).add(identifier)
        self._by_scope.setdefault(version.scope.path, set()).add(identifier)
        self._by_episode.setdefault(version.episode_id, set()).add(identifier)
        self._by_item.setdefault(version.item_id, set()).add(identifier)
        self._by_author.setdefault(version.author, set()).add(identifier)
        for tag in version.tags:
            self._by_tag.setdefault(tag, set()).add(identifier)
        provenance = version.provenance
        for source_id in provenance.source_ids:
            self._by_source.setdefault(source_id, set()).add(identifier)
        for reference_id in provenance.source_reference_ids:
            self._by_source_reference.setdefault(reference_id, set()).add(identifier)
        self._by_session.setdefault(provenance.session_id, set()).add(identifier)
        self._by_run.setdefault(provenance.run_id, set()).add(identifier)

    @property
    def size(self) -> int:
        """Return how many recordings are indexed."""
        return len(self._version_ids)

    @property
    def version_ids(self) -> tuple[str, ...]:
        """Return every indexed identifier, sorted."""
        return sorted_tuple(self._version_ids)

    def by_tag(self, tag: str) -> tuple[str, ...]:
        """Return every recording carrying one tag, sorted.

        Args:
            tag: The tag.

        Returns:
            The identifiers.
        """
        return sorted_tuple(self._by_tag.get(tag, set()))

    def by_type(self, memory_type: str) -> tuple[str, ...]:
        """Return every recording of one kind, sorted.

        Args:
            memory_type: The kind, as its stored value.

        Returns:
            The identifiers.
        """
        return sorted_tuple(self._by_type.get(memory_type, set()))

    def by_scope(self, scope_path: str) -> tuple[str, ...]:
        """Return every recording in one exact scope, sorted.

        Args:
            scope_path: The rendered scope path.

        Returns:
            The identifiers. **Exact**, never widened: the index answers what it
            holds and the filter decides whether a caller asked to look upward.
        """
        return sorted_tuple(self._by_scope.get(scope_path, set()))

    def by_episode(self, episode_id: str) -> tuple[str, ...]:
        """Return every recording made during one episode, sorted.

        Args:
            episode_id: The episode.

        Returns:
            The identifiers.
        """
        return sorted_tuple(self._by_episode.get(episode_id, set()))

    def candidates(self, selector: MemoryFilter) -> set[str] | None:
        """Return a superset of the recordings a filter could match.

        Args:
            selector: The filter.

        Returns:
            The candidate identifiers, or ``None`` when nothing here can narrow -
            which is the honest answer for an empty filter, or one constraining
            only fields this index does not hold. A caller receiving ``None``
            evaluates against everything, which is what it would have had to do
            anyway.

            **Never the answer.** Every returned candidate is still evaluated in
            full against the filter, so a query answered through this index and one
            answered by scanning return the same list.
        """
        narrowed: set[str] | None = None
        postings: list[set[str]] = []
        _collect(postings, self._by_item, selector.item_ids)
        _collect(postings, self._by_type, [member.value for member in selector.memory_types])
        _collect(postings, self._by_grounding, [member.value for member in selector.groundings])
        _collect(postings, self._by_status, [member.value for member in selector.statuses])
        _collect(postings, self._by_priority, [member.value for member in selector.priorities])
        _collect(postings, self._by_episode, selector.episode_ids)
        _collect(postings, self._by_tag, selector.tags_any)
        _collect(postings, self._by_author, selector.authors)
        _collect(postings, self._by_source, selector.source_ids)
        _collect(postings, self._by_source_reference, selector.source_reference_ids)
        _collect(postings, self._by_session, selector.session_ids)
        _collect(postings, self._by_run, selector.run_ids)
        if selector.version_ids:
            postings.append(set(selector.version_ids) & self._version_ids)
        # A scope narrows only when the caller asked for the exact scope. Widening
        # is a prefix question the postings cannot answer, and a wrong superset here
        # would silently drop matches rather than fail.
        if (
            selector.scope is not None
            and not selector.include_ancestors
            and not selector.include_descendants
        ):
            postings.append(set(self._by_scope.get(selector.scope.path, set())))
        for posting in postings:
            narrowed = posting if narrowed is None else narrowed & posting
        return narrowed

    def fingerprint(self) -> str:
        """Return the digest of what is indexed.

        Returns:
            The digest over the sorted identifiers, so a caller can tell whether two
            indexes cover the same set.
        """
        return hash_value({"versions": list(self.version_ids)})

    def describe(self) -> dict[str, int]:
        """Return the index's shape, for diagnostics."""
        return {
            "versions": len(self._version_ids),
            "types": len(self._by_type),
            "scopes": len(self._by_scope),
            "episodes": len(self._by_episode),
            "tags": len(self._by_tag),
            "sources": len(self._by_source),
        }


def _collect(postings: list[set[str]], table: dict[str, set[str]], values: Iterable[str]) -> None:
    """Add the union of one field's postings to the list to intersect.

    Args:
        postings: The accumulator.
        table: The posting list for one field.
        values: The values the filter permits for that field.

    Note:
        Values within a field combine with **OR** and fields combine with **AND**,
        which is why this appends one union per field and the caller intersects the
        result. An empty value list adds nothing, because an unset field is not a
        constraint.
    """
    wanted = list(values)
    if not wanted:
        return
    found: set[str] = set()
    for value in wanted:
        found |= table.get(value, set())
    postings.append(found)
