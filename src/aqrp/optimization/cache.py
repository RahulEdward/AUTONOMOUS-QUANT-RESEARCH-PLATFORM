"""An evaluation cache that cannot serve one dataset's backtest for another.

Evaluating four hundred candidates over ten million bars is real work, and a study
that re-runs a configuration it has already run spends its afternoon doing it again.
So there is a cache. What matters is what the cache is *keyed on*, because an
optimisation cache that returns the wrong measurement is far worse than no cache at
all: it produces a plausible objective value for the wrong configuration, and every
selection above it is then wrong in a way nothing downstream can detect.

**The key is the evaluation identity, and it covers eight things.** The candidate -
which is the search space and the resolved parameters, and nothing else. The
evaluation segment - which carries the dataset identity, the **dataset version**, the
fold and the purge and embargo widths. The strategy's own fingerprint. The Module 019
statistics configuration. The Module 013/014/015 execution configuration. The Module
018 and Module 020 gate policies. And the engine version. Each is there because
changing it changes the numbers; nothing that changes the numbers is outside it.

**A dataset rebuild invalidates everything about it.** The dataset version is inside
the segment's fingerprint and therefore inside the key, so a re-built dataset can
never be served an evaluation from the build before it. This is the single most
important property of the key, because a rebuild that changed one bar changes every
metric and changes nothing else a cache could notice.

**There is no global cache.** An :class:`EvaluationCache` is constructed and handed
to an engine, exactly as Module 020's robustness cache, Module 019's performance
cache and Module 017's dataset cache are. A module-level cache shared by every caller
in a process is a cache whose contents depend on what else the process happened to
do - which makes a run's result depend on it too.

**A cache hit is recorded, not hidden.** Every measurement carries whether it was
computed or served, so a run that spent no time at all can be seen to have spent no
time at all.
"""

from __future__ import annotations

from collections import OrderedDict
from typing import TYPE_CHECKING, Any, Final

from aqrp.optimization.errors import OptimizationConfigError

if TYPE_CHECKING:
    from aqrp.optimization.candidate import SegmentMeasurement

__all__ = ["DEFAULT_CACHE_ENTRIES", "CacheStatistics", "EvaluationCache"]

#: How many measurements a cache holds by default. A measurement is a handful of
#: numbers and a few identifiers - far smaller than the equity curve it describes -
#: so the bound is on entries rather than on bytes, and two thousand covers a large
#: study across several segments.
DEFAULT_CACHE_ENTRIES: Final[int] = 2_000


class CacheStatistics:
    """What a cache has done.

    Example:
        >>> CacheStatistics(hits=3, misses=1).hit_rate
        0.75
    """

    __slots__ = ("entries", "evictions", "hits", "misses", "stores")

    def __init__(
        self,
        *,
        hits: int = 0,
        misses: int = 0,
        stores: int = 0,
        evictions: int = 0,
        entries: int = 0,
    ) -> None:
        """Record the counters.

        Args:
            hits: Lookups that found a measurement.
            misses: Lookups that did not.
            stores: Measurements written.
            evictions: Measurements dropped to stay within the bound.
            entries: How many the cache currently holds.
        """
        self.hits = hits
        self.misses = misses
        self.stores = stores
        self.evictions = evictions
        self.entries = entries

    @property
    def hit_rate(self) -> float:
        """Return the share of lookups that found a measurement.

        Returns:
            The hit rate, or ``0.0`` when nothing has been looked up.
        """
        total = self.hits + self.misses
        return self.hits / total if total else 0.0

    def describe(self) -> dict[str, Any]:
        """Return the statistics as a JSON-ready mapping."""
        return {
            "hits": self.hits,
            "misses": self.misses,
            "stores": self.stores,
            "evictions": self.evictions,
            "entries": self.entries,
            "hit_rate": round(self.hit_rate, 6),
        }

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"CacheStatistics(hits={self.hits}, misses={self.misses}, entries={self.entries})"


class EvaluationCache:
    """A bounded, least-recently-used store of candidate measurements.

    Keyed on the evaluation identity from
    :func:`~aqrp.optimization.identity.evaluation_id`, which already covers the
    candidate, the segment, the dataset version, the strategy, the statistics
    conventions, the execution configuration, the gates and the engine version.

    Example:
        >>> cache = EvaluationCache(max_entries=2)
        >>> len(cache)
        0
        >>> cache.get("ev-nothing") is None
        True
    """

    __slots__ = ("_entries", "_evictions", "_hits", "_max_entries", "_misses", "_stores")

    def __init__(self, *, max_entries: int = DEFAULT_CACHE_ENTRIES) -> None:
        """Build a cache.

        Args:
            max_entries: How many measurements to hold before evicting the least
                recently used.

        Raises:
            OptimizationConfigError: If the bound is not positive. A cache that can
                hold nothing is a cache whose every lookup misses, which is a
                configuration mistake rather than a design.
        """
        if max_entries <= 0:
            message = "an evaluation cache must be able to hold at least one measurement"
            raise OptimizationConfigError(message, context={"max_entries": max_entries})
        self._max_entries = max_entries
        self._entries: OrderedDict[str, SegmentMeasurement] = OrderedDict()
        self._hits = 0
        self._misses = 0
        self._stores = 0
        self._evictions = 0

    def __len__(self) -> int:
        """Return how many measurements the cache holds."""
        return len(self._entries)

    def __contains__(self, key: str) -> bool:
        """Return whether the cache holds a measurement under a key."""
        return key in self._entries

    def get(self, key: str) -> SegmentMeasurement | None:
        """Return a cached measurement.

        Args:
            key: The evaluation identity.

        Returns:
            The measurement, or ``None`` when nothing is stored under the key. A hit
            moves the entry to the most-recently-used end.
        """
        found = self._entries.get(key)
        if found is None:
            self._misses += 1
            return None
        self._entries.move_to_end(key)
        self._hits += 1
        return found

    def put(self, key: str, measurement: SegmentMeasurement) -> None:
        """Store a measurement.

        Args:
            key: The evaluation identity.
            measurement: What was measured.
        """
        if key in self._entries:
            self._entries.move_to_end(key)
        self._entries[key] = measurement
        self._stores += 1
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)
            self._evictions += 1

    def invalidate(self, key: str) -> bool:
        """Drop one measurement.

        Args:
            key: The evaluation identity.

        Returns:
            ``True`` when something was dropped.
        """
        return self._entries.pop(key, None) is not None

    def invalidate_segment(self, segment_id: str) -> int:
        """Drop every measurement taken on one segment.

        Args:
            segment_id: The segment's identifier.

        Returns:
            How many measurements were dropped. What a caller wants after rebuilding
            a dataset - though the key already covers the dataset version, so this is
            belt to that braces rather than the mechanism that keeps the cache
            correct.
        """
        doomed = [key for key, value in self._entries.items() if value.segment_id == segment_id]
        for key in doomed:
            del self._entries[key]
        return len(doomed)

    def clear(self) -> None:
        """Drop every measurement, leaving the statistics intact."""
        self._entries.clear()

    def statistics(self) -> CacheStatistics:
        """Return what the cache has done.

        Returns:
            The counters and the current size, which the run records so that a study
            whose numbers came mostly from a cache can be seen to have.
        """
        return CacheStatistics(
            hits=self._hits,
            misses=self._misses,
            stores=self._stores,
            evictions=self._evictions,
            entries=len(self._entries),
        )

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"EvaluationCache(entries={len(self._entries)}, bound={self._max_entries})"
