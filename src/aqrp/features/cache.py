"""The feature cache: computed columns, keyed by what produced them.

A feature computed once and reused is the difference between a parameter sweep
that takes a minute and one that takes an hour: two hundred candidate strategies
over the same instrument share nearly all of their features, and the ones they
share are the expensive ones.

**The key is a fingerprint of the recipe and the input, never of the output.**
``spec.fingerprint() + context.fingerprint()`` identifies a column completely:
same factory, same parameters, same inputs, same bars. Keying on anything less -
the feature's name, say - would serve a 20-period z-score to a caller who asked
for a 60-period one, and the two are the same shape and both plausible.

**The cache is bounded in bytes, not in entries.** A hundred entries of a
thousand bars and a hundred entries of ten million bars are the same number and
four orders of magnitude apart in memory. :class:`FeatureCache` measures what it
holds and evicts least-recently-used entries until it fits, which is the same
choice :class:`aqrp.data.cache.ChunkCache` makes and for the same reason.

**Stored arrays are read-only.** A cached column handed to two callers, one of
which writes to it in place, corrupts the other in a way that is essentially
undiagnosable - the second caller's numbers are wrong and nothing in its own
code touched them.

**A miss is not an error.** :meth:`FeatureCache.get` returns ``None``, and every
caller is expected to compute. A cache that raised would make the fast path and
the correct path different code.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

import numpy as np

from aqrp.core.errors import ValidationError

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from aqrp.features.context import FeatureContext
    from aqrp.features.spec import FeatureSpec

__all__ = ["CacheStatistics", "FeatureCache", "cache_key"]

#: Default ceiling on what a cache holds. 256 MiB is about thirty columns of a
#: million bars, which covers a parameter sweep over one instrument and stops
#: well short of the point where caching features costs more than recomputing
#: them.
DEFAULT_CACHE_BYTES: Final[int] = 256 * 1024 * 1024


def cache_key(spec: FeatureSpec, context: FeatureContext) -> str:
    """Return the key a computed column is stored under.

    Args:
        spec: The specification that produced it.
        context: The input it was computed from.

    Returns:
        The two fingerprints joined. Both halves are necessary: the spec alone
        would serve one instrument's column for another's, and the context alone
        would serve any feature for any other.

    Example:
        >>> import numpy as np
        >>> from aqrp.domain.chunks import BarChunk
        >>> from aqrp.features.context import FeatureContext
        >>> from aqrp.features.spec import FeatureSpec
        >>> stamps = np.array(["2026-01-01"], dtype="datetime64[ns]")
        >>> chunk = BarChunk.from_arrays(stamps, [1.0], [1.0], [1.0], [1.0], [1.0])
        >>> key = cache_key(FeatureSpec.of("returns.log"), FeatureContext(chunk=chunk))
        >>> "/" in key
        True
    """
    return f"{spec.fingerprint()}/{context.fingerprint()}"


@dataclass(frozen=True, slots=True)
class CacheStatistics:
    """How a cache has behaved.

    Attributes:
        hits: Lookups that were served.
        misses: Lookups that were not.
        evictions: Entries dropped to stay within the byte ceiling.
        entries: How many are held now.
        bytes_held: How much they occupy.
        bytes_limit: The ceiling.

    Example:
        >>> stats = CacheStatistics(
        ...     hits=3, misses=1, evictions=0, entries=1, bytes_held=100, bytes_limit=1000
        ... )
        >>> stats.hit_rate
        0.75
    """

    hits: int
    misses: int
    evictions: int
    entries: int
    bytes_held: int
    bytes_limit: int

    @property
    def lookups(self) -> int:
        """Return how many lookups were made."""
        return self.hits + self.misses

    @property
    def hit_rate(self) -> float:
        """Return the share of lookups that were served.

        Returns:
            Zero when nothing has been looked up - rather than a division by
            zero, and rather than one, which would report a cache that has never
            been used as perfectly effective.
        """
        return self.hits / self.lookups if self.lookups else 0.0

    @property
    def utilisation(self) -> float:
        """Return how full the cache is, as a fraction of its ceiling."""
        return self.bytes_held / self.bytes_limit if self.bytes_limit else 0.0

    def summary(self) -> str:
        """Return a one-line human rendering.

        Returns:
            The line a report prints.
        """
        return (
            f"{self.entries} entry(ies), {self.bytes_held / 1024 / 1024:.1f} MiB of "
            f"{self.bytes_limit / 1024 / 1024:.0f} MiB; {self.hits} hit(s), "
            f"{self.misses} miss(es), {self.evictions} eviction(s)"
        )

    def describe(self) -> dict[str, Any]:
        """Return the statistics as a JSON-ready mapping.

        Returns:
            Every field, plus the derived rates.
        """
        return {
            "hits": self.hits,
            "misses": self.misses,
            "evictions": self.evictions,
            "entries": self.entries,
            "bytes_held": self.bytes_held,
            "bytes_limit": self.bytes_limit,
            "hit_rate": self.hit_rate,
            "utilisation": self.utilisation,
        }


class FeatureCache:
    """A byte-bounded, least-recently-used store of computed feature columns.

    Args:
        max_bytes: The ceiling on what the cache holds.

    Example:
        >>> import numpy as np
        >>> cache = FeatureCache(max_bytes=1024)
        >>> cache.get("k") is None
        True
        >>> cache.put("k", np.zeros(8))
        >>> cache.get("k").shape
        (8,)
        >>> cache.statistics().hits
        1
    """

    __slots__ = ("_bytes", "_entries", "_evictions", "_hits", "_max_bytes", "_misses")

    def __init__(self, max_bytes: int = DEFAULT_CACHE_BYTES) -> None:
        """Initialise an empty cache.

        Raises:
            ValidationError: If the ceiling is not positive. A zero-byte cache
                is expressed by not using one, and accepting it here would give
                every lookup the cost of a miss plus the cost of an eviction.
        """
        if max_bytes < 1:
            message = "a feature cache needs a positive byte ceiling"
            raise ValidationError(message, context={"max_bytes": max_bytes})
        self._max_bytes = max_bytes
        self._entries: OrderedDict[str, NDArray[np.float64]] = OrderedDict()
        self._bytes = 0
        self._hits = 0
        self._misses = 0
        self._evictions = 0

    def __len__(self) -> int:
        """Return how many entries the cache holds."""
        return len(self._entries)

    def __contains__(self, key: str) -> bool:
        """Return whether a key is held, without counting a lookup."""
        return key in self._entries

    @property
    def nbytes(self) -> int:
        """Return how much the held entries occupy."""
        return self._bytes

    def get(self, key: str) -> NDArray[np.float64] | None:
        """Return a cached column.

        Args:
            key: The key from :func:`cache_key`.

        Returns:
            The column, or ``None`` on a miss. ``None`` rather than an
            exception, so the fast path and the correct path are the same code.
        """
        found = self._entries.get(key)
        if found is None:
            self._misses += 1
            return None
        self._entries.move_to_end(key)
        self._hits += 1
        return found

    def put(self, key: str, values: NDArray[np.float64]) -> None:
        """Store a column, evicting as needed.

        Args:
            key: The key from :func:`cache_key`.
            values: The column.

        A column larger than the whole ceiling is *not* stored, and does not
        empty the cache trying. Admitting it would evict everything and then
        evict itself, which turns a cache into a guaranteed miss.
        """
        stored = np.asarray(values, dtype=np.float64)
        if stored.flags.writeable:
            stored = stored.view()
            stored.flags.writeable = False
        size = int(stored.nbytes)
        if size > self._max_bytes:
            return
        if key in self._entries:
            self._bytes -= int(self._entries[key].nbytes)
            del self._entries[key]
        self._entries[key] = stored
        self._bytes += size
        self._evict()

    def clear(self) -> None:
        """Drop every entry, keeping the counters.

        The counters survive because they describe the *cache's* behaviour over
        a run, and a study that clears between instruments still wants to know
        the hit rate for the run as a whole.
        """
        self._entries.clear()
        self._bytes = 0

    def statistics(self) -> CacheStatistics:
        """Return how the cache has behaved.

        Returns:
            The statistics.
        """
        return CacheStatistics(
            hits=self._hits,
            misses=self._misses,
            evictions=self._evictions,
            entries=len(self._entries),
            bytes_held=self._bytes,
            bytes_limit=self._max_bytes,
        )

    def _evict(self) -> None:
        """Drop least-recently-used entries until the cache fits."""
        while self._bytes > self._max_bytes and self._entries:
            _, dropped = self._entries.popitem(last=False)
            self._bytes -= int(dropped.nbytes)
            self._evictions += 1
