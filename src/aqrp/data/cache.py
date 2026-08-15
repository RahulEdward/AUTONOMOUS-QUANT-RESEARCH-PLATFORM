"""The load cache.

Loading the same file twice in one session is common: a notebook re-run, a
sweep whose trials all read the same instrument, a report regenerated after a
tweak. Parsing forty million rows again to get the same answer is pure waste.

**Keyed on the spec fingerprint, never on the path.** The same file read with a
different decimal separator is a different dataset, and a cache keyed on the
path alone would serve the earlier, wrong result after the mistake was
corrected - which is the worst kind of cache bug, because the correction
appears not to have worked.

**Bounded by bytes, not by entries.** A cache holding "the last ten loads" holds
whatever those ten happened to be, which is either nothing or forty gigabytes.
Bounding by the memory actually occupied is the only limit that means anything
when entries differ in size by four orders of magnitude.

**Eviction is least-recently-used.** The access pattern this cache exists for is
a sweep re-reading one instrument repeatedly, and LRU is exactly right for it.

Thread-safe: a parallel load has several workers consulting one cache.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from aqrp.core.errors import ValidationError

if TYPE_CHECKING:
    from collections.abc import Sequence

    from aqrp.data.profile import DatasetProfile
    from aqrp.data.spec import LoadSpec
    from aqrp.domain.chunks import BarChunk

__all__ = ["CacheEntry", "CacheStatistics", "ChunkCache"]

#: Default ceiling. 512 MiB holds roughly ten million bars, which covers a
#: decade of hourly data or a year of minute data - the working set of a
#: typical study - while leaving a workstation's memory to the study itself.
DEFAULT_CAPACITY_BYTES = 512 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class CacheEntry:
    """One cached load.

    Attributes:
        chunks: The bars, as the loader emitted them.
        profile: What the load measured.
        rows: Total bars.
        nbytes: Memory the chunks occupy.
        stored_at: When the entry was cached.
        source_mtime: The source's modification time when it was read.
        source_size: The source's size in bytes when it was read. Checked
            alongside the modification time because some filesystems store
            mtime to whole-second granularity, and a file rewritten within the
            same second as the cached read would otherwise be indistinguishable
            from the version that was cached.
    """

    chunks: list[BarChunk]
    profile: DatasetProfile
    rows: int
    nbytes: int
    stored_at: datetime
    source_mtime: float = 0.0
    source_size: int = 0

    def describe(self) -> dict[str, Any]:
        """Return the entry as a JSON-ready mapping."""
        return {
            "rows": self.rows,
            "chunks": len(self.chunks),
            "bytes": self.nbytes,
            "mib": round(self.nbytes / (1024 * 1024), 3),
            "stored_at": self.stored_at.isoformat(),
        }


@dataclass(slots=True)
class CacheStatistics:
    """What the cache has done.

    Attributes:
        hits: Lookups served.
        misses: Lookups that were not held.
        stores: Entries added.
        evictions: Entries dropped to stay within capacity.
        invalidations: Entries dropped because their source changed.
        bytes_held: Memory currently occupied.

    Example:
        >>> stats = CacheStatistics(hits=3, misses=1)
        >>> round(stats.hit_rate, 2)
        0.75
    """

    hits: int = 0
    misses: int = 0
    stores: int = 0
    evictions: int = 0
    invalidations: int = 0
    bytes_held: int = 0

    @property
    def hit_rate(self) -> float:
        """Return the share of lookups served, or ``0.0`` before any.

        Returns:
            A fraction. The number that says whether the cache is earning its
            memory: below about 0.2 it is holding data nobody asks for twice.
        """
        total = self.hits + self.misses
        return self.hits / total if total else 0.0

    def describe(self) -> dict[str, Any]:
        """Return the statistics as a JSON-ready mapping."""
        return {
            "hits": self.hits,
            "misses": self.misses,
            "hit_rate": round(self.hit_rate, 4),
            "stores": self.stores,
            "evictions": self.evictions,
            "invalidations": self.invalidations,
            "bytes_held": self.bytes_held,
            "mib_held": round(self.bytes_held / (1024 * 1024), 3),
        }


class ChunkCache:
    r"""An in-memory, byte-bounded, LRU cache of loaded bars.

    Args:
        capacity_bytes: Memory ceiling. An entry larger than the whole capacity
            is never stored - caching it would evict everything else to hold
            one item that will itself be evicted next.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.domain.chunks import BarChunk
        >>> from aqrp.data.profile import DatasetProfile
        >>> from aqrp.data.spec import resolve_spec
        >>> import tempfile
        >>> from pathlib import Path
        >>> with tempfile.TemporaryDirectory() as tmp:
        ...     path = Path(tmp) / "eurusd_h1.csv"
        ...     _ = path.write_text(
        ...         "Date,Open,High,Low,Close\n2026-08-03 00:00,1,2,0.5,1.5\n",
        ...         encoding="utf-8",
        ...     )
        ...     spec = resolve_spec(path)
        ...     cache = ChunkCache()
        ...     chunk = BarChunk.from_arrays(
        ...         [datetime(2026, 8, 3, tzinfo=UTC)], [1.0], [2.0], [0.5], [1.5]
        ...     )
        ...     _ = cache.put(spec, [chunk], DatasetProfile(rows=1))
        ...     entry = cache.get(spec)
        ...     entry.rows, cache.statistics.hits
        (1, 1)
    """

    __slots__ = ("_capacity", "_entries", "_lock", "_statistics")

    def __init__(self, capacity_bytes: int = DEFAULT_CAPACITY_BYTES) -> None:
        """Initialise an empty cache.

        Raises:
            ValidationError: If the capacity is not positive.
        """
        if capacity_bytes < 1:
            message = "cache capacity must be positive"
            raise ValidationError(message, context={"capacity_bytes": capacity_bytes})
        self._capacity = capacity_bytes
        self._entries: OrderedDict[str, CacheEntry] = OrderedDict()
        self._statistics = CacheStatistics()
        self._lock = threading.Lock()

    @property
    def capacity_bytes(self) -> int:
        """Return the memory ceiling."""
        return self._capacity

    @property
    def statistics(self) -> CacheStatistics:
        """Return what the cache has done."""
        return self._statistics

    def __len__(self) -> int:
        """Return how many entries are held."""
        with self._lock:
            return len(self._entries)

    def __contains__(self, spec: LoadSpec) -> bool:
        """Return whether a spec's load is held, without counting a lookup."""
        with self._lock:
            return spec.fingerprint() in self._entries

    def get(self, spec: LoadSpec) -> CacheEntry | None:
        """Return a cached load.

        Args:
            spec: The spec whose load is wanted.

        Returns:
            The entry, or ``None`` when not held or when the source changed
            since it was cached.

        A changed source **invalidates** rather than serving: a file rewritten
        in place between two loads is a different dataset, and serving the old
        one would make the correction appear not to have taken effect.
        """
        key = spec.fingerprint()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                self._statistics.misses += 1
                return None

            if self._source_changed(spec, entry):
                self._drop(key)
                self._statistics.invalidations += 1
                self._statistics.misses += 1
                return None

            self._entries.move_to_end(key)
            self._statistics.hits += 1
            return entry

    def put(self, spec: LoadSpec, chunks: Sequence[BarChunk], profile: DatasetProfile) -> bool:
        """Store a completed load.

        Args:
            spec: The spec that produced it.
            chunks: The bars.
            profile: What the load measured.

        Returns:
            ``True`` when stored, ``False`` when the entry is too large for the
            cache to hold. Reported rather than silently dropped, so a caller
            that expected caching can see that it did not happen.
        """
        nbytes = sum(chunk.nbytes for chunk in chunks)
        if nbytes > self._capacity:
            return False

        rows = sum(len(chunk) for chunk in chunks)
        try:
            status = spec.path.stat()
            mtime, size = status.st_mtime, status.st_size
        except OSError:
            mtime, size = 0.0, 0

        entry = CacheEntry(
            chunks=list(chunks),
            profile=profile,
            rows=rows,
            nbytes=nbytes,
            stored_at=datetime.now(tz=UTC),
            source_mtime=mtime,
            source_size=size,
        )

        key = spec.fingerprint()
        with self._lock:
            if key in self._entries:
                self._drop(key)
            self._entries[key] = entry
            self._statistics.bytes_held += nbytes
            self._statistics.stores += 1
            self._evict()
        return True

    def invalidate(self, spec: LoadSpec) -> bool:
        """Drop one entry.

        Args:
            spec: Whose entry to drop.

        Returns:
            ``True`` when one was held.
        """
        with self._lock:
            if spec.fingerprint() not in self._entries:
                return False
            self._drop(spec.fingerprint())
            self._statistics.invalidations += 1
            return True

    def clear(self) -> int:
        """Drop every entry.

        Returns:
            How many were dropped.
        """
        with self._lock:
            count = len(self._entries)
            self._entries.clear()
            self._statistics.bytes_held = 0
            return count

    def describe(self) -> dict[str, Any]:
        """Return the cache's state as a JSON-ready mapping.

        Returns:
            Capacity, occupancy and statistics, for ``aqrp doctor``.
        """
        with self._lock:
            entries = [entry.describe() for entry in self._entries.values()]
        return {
            "capacity_bytes": self._capacity,
            "capacity_mib": round(self._capacity / (1024 * 1024), 1),
            "entries": len(entries),
            "statistics": self._statistics.describe(),
            "held": entries,
        }

    # -- internals -------------------------------------------------------------

    def _drop(self, key: str) -> None:
        """Remove one entry and its byte count. Caller holds the lock.

        Args:
            key: The entry's key.
        """
        entry = self._entries.pop(key, None)
        if entry is not None:
            self._statistics.bytes_held -= entry.nbytes

    def _evict(self) -> None:
        """Evict least-recently-used entries until within capacity.

        Caller holds the lock.
        """
        while self._statistics.bytes_held > self._capacity and self._entries:
            oldest = next(iter(self._entries))
            self._drop(oldest)
            self._statistics.evictions += 1

    @staticmethod
    def _source_changed(spec: LoadSpec, entry: CacheEntry) -> bool:
        """Return whether a source has been modified since it was cached.

        Args:
            spec: The spec being looked up.
            entry: The held entry.

        Returns:
            ``True`` when the file's modification time or size moved.

        Both are compared **exactly**. A tolerance would look prudent and be
        wrong: the recorded time comes from a ``stat`` taken at read time, so
        an unchanged file compares equal to itself, while a second of slack is
        exactly wide enough to serve a rewritten file from the previous
        version - a stale series that would stay stale for the life of the
        process. The size catches the rewrite that a whole-second mtime hides.
        """
        if not entry.source_mtime and not entry.source_size:
            return False
        try:
            status = spec.path.stat()
        except OSError:
            return True
        return status.st_mtime != entry.source_mtime or status.st_size != entry.source_size
