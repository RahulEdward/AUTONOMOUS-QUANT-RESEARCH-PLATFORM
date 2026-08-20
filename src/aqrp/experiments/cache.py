"""A bounded lookup cache that cannot change what the archive says.

Reading a record from a filesystem archive costs a file open, a decode and a
reconstruction, and an audit that walks a thousand-record lineage does it a
thousand times. So there is a cache, and four properties keep it from becoming a
liability.

**Bounded.** A fixed number of entries, least-recently-used eviction. An unbounded
cache in a long-lived process is a memory leak with a helpful name.

**Not global.** A cache is constructed and handed to a tracker, exactly as Modules
017, 019, 020 and 021 do it. A module-level cache shared by every caller in a
process is a cache whose contents depend on what else the process happened to do,
which would make a lookup's result depend on it too.

**Keyed by content identity.** The key is the record's derived identifier, which
is a digest of its content. Two different records cannot collide on one key
without colliding on their digests.

**Incapable of altering a record.** It stores immutable values and returns them
unchanged. There is no write-through, no invalidation policy and no way for a
cached value to reach storage - so a hit and a miss are indistinguishable in
everything except how long they took. Nothing in an experiment identity, an
artefact digest or a lineage traversal depends on whether the cache was warm.
"""

from __future__ import annotations

from collections import OrderedDict
from typing import TYPE_CHECKING, Any, Final

from aqrp.experiments.errors import ExperimentSpecError

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ["DEFAULT_CACHE_ENTRIES", "LookupCache"]

#: How many records a cache holds by default. A record is a handful of mappings
#: and identifiers, so the bound is on entries rather than bytes, and five hundred
#: covers the working set of an audit over a large study without pinning an archive
#: in memory.
DEFAULT_CACHE_ENTRIES: Final[int] = 500


class LookupCache[T]:
    """A bounded, least-recently-used cache of immutable records.

    Example:
        >>> cache: LookupCache[str] = LookupCache(max_entries=2)
        >>> cache.get_or_load("a", lambda: "first")
        'first'
        >>> cache.get_or_load("a", lambda: "second")  # served, loader not called
        'first'
        >>> cache.statistics()["hits"]
        1
    """

    __slots__ = ("_entries", "_evictions", "_hits", "_max_entries", "_misses")

    def __init__(self, *, max_entries: int = DEFAULT_CACHE_ENTRIES) -> None:
        """Build an empty cache.

        Args:
            max_entries: How many records to hold before evicting the least
                recently used.

        Raises:
            ExperimentSpecError: If the bound is not positive. A cache of size zero
                is not a cache, and one of size minus one is a mistake worth
                reporting where it is made.
        """
        if max_entries < 1:
            message = "a cache must be allowed at least one entry"
            raise ExperimentSpecError(message, context={"max_entries": max_entries})
        self._entries: OrderedDict[str, T] = OrderedDict()
        self._max_entries = max_entries
        self._hits = 0
        self._misses = 0
        self._evictions = 0

    def get_or_load(self, key: str, loader: Callable[[], T]) -> T:
        """Return a cached record, loading it if it is not held.

        Args:
            key: The record's derived identifier.
            loader: Called on a miss to produce the record. Its result is stored
                and returned unchanged - the cache never adapts, normalises or
                re-derives what it is given.

        Returns:
            The record.
        """
        if key in self._entries:
            self._hits += 1
            self._entries.move_to_end(key)
            return self._entries[key]
        self._misses += 1
        value = loader()
        self._entries[key] = value
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)
            self._evictions += 1
        return value

    def peek(self, key: str) -> T | None:
        """Return a held record without counting a hit or a miss.

        Args:
            key: The identifier.

        Returns:
            The record, or ``None``. Used by diagnostics, which must be able to
            look without changing what the statistics say.
        """
        return self._entries.get(key)

    def clear(self) -> None:
        """Drop every entry, keeping the counters.

        Clearing changes nothing an archive says; it only makes the next lookups
        slower. The counters survive so that a caller can see how a cache behaved
        across a whole session rather than since the last clear.
        """
        self._entries.clear()

    def statistics(self) -> dict[str, Any]:
        """Return what the cache has done.

        Returns:
            Hits, misses, evictions, current size and the bound. Reported so that a
            run which spent no time reading can be seen to have spent no time
            reading - never so that anything decides differently because of it.
        """
        total = self._hits + self._misses
        return {
            "hits": self._hits,
            "misses": self._misses,
            "evictions": self._evictions,
            "entries": len(self._entries),
            "max_entries": self._max_entries,
            "hit_rate": round(self._hits / total, 6) if total else 0.0,
        }

    def __len__(self) -> int:
        """Return how many records are held."""
        return len(self._entries)

    def __contains__(self, key: object) -> bool:
        """Return whether an identifier is held, without counting a lookup."""
        return key in self._entries

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"LookupCache(entries={len(self._entries)}, max_entries={self._max_entries})"
