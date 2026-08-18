"""A performance cache that cannot serve one result's statistics for another.

Measuring a ten-million-bar equity curve across a hundred and thirty-seven metrics
is real work, and a study that measures the same result forty times spends its
afternoon doing it. So there is a cache. What matters is what the cache is *keyed
on*, because a performance cache that returns the wrong numbers is far worse than
no cache at all: it produces a plausible Sharpe ratio for the wrong strategy, and
nothing downstream can tell.

**The key covers six things and all six are necessary.** The source's identity
*and* version, so a re-run is never served the previous run's numbers. A digest
over the measured columns, so two results that share an identifier but hold
different numbers are never confused - which is the one failure an identifier
alone cannot prevent. The whole configuration, so a run annualised at 252 is never
served the numbers produced at 8 760. The metric-set digest, so a result produced
under an older definition of a metric is never served to a run under the newer one.
The benchmark, so a comparison against one index is never served for another. And
the engine version, so a change to how an undefined value is decided invalidates
everything.

**There is no global cache.** A :class:`PerformanceCache` is constructed and handed
to an analyser, exactly as Module 018's report cache and Module 017's dataset cache
are. A module-level cache shared by every caller in a process is a cache whose
contents depend on what else the process happened to do.

**It is bounded and evicts least-recently-used.** A performance result holds a
hundred and thirty-seven values plus its breakdowns, and a sweep over four hundred
results would otherwise grow without limit inside a long run.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from aqrp.statistics.errors import StatisticsConfigError
from aqrp.statistics.identity import STATISTICS_ENGINE_VERSION, metric_set_id
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterable

    from aqrp.statistics.benchmark import BenchmarkSeries
    from aqrp.statistics.config import StatisticsConfig
    from aqrp.statistics.observations import SourceRef
    from aqrp.statistics.result import PerformanceResult
    from aqrp.statistics.spec import MetricSpec

__all__ = [
    "DEFAULT_CACHE_ENTRIES",
    "CacheStatistics",
    "PerformanceCache",
    "cache_key",
]

#: How many results a cache holds by default. A performance result is small
#: compared with the equity curve it describes, so the bound is on entries rather
#: than on bytes: two hundred is a large sweep and a few megabytes.
DEFAULT_CACHE_ENTRIES: Final[int] = 200


def cache_key(
    source: SourceRef,
    source_digest: str,
    config: StatisticsConfig,
    specs: Iterable[MetricSpec],
    *,
    benchmark: BenchmarkSeries | None = None,
    scope: str = "",
) -> str:
    """Return the cache key for one statistics run.

    Args:
        source: Which result is to be measured, including its version.
        source_digest: A digest over the measured columns.
        config: The conventions the run was asked for.
        specs: The specifications of the metrics selected.
        benchmark: The benchmark, when one was supplied.
        scope: A description of the grouping or window, for a partial measurement.
            Empty for a whole-result run: statistics over one instrument must never
            be served to a caller asking about the book.

    Returns:
        A hex digest.

    Example:
        >>> from aqrp.statistics.config import StatisticsConfig
        >>> from aqrp.statistics.observations import SourceRef
        >>> from aqrp.statistics.policies import AnnualisationPolicy
        >>> reference = SourceRef(source_id="run-1", source_version="1")
        >>> plain = cache_key(reference, "dig", StatisticsConfig(), ())
        >>> annual = cache_key(
        ...     reference,
        ...     "dig",
        ...     StatisticsConfig().with_annualisation(AnnualisationPolicy.trading_days()),
        ...     (),
        ... )
        >>> plain == annual
        False
    """
    return hash_value(
        {
            "engine": STATISTICS_ENGINE_VERSION,
            "source_id": source.source_id,
            "source_version": source.source_version,
            "source_digest": source_digest,
            "config": config.fingerprint(),
            "metrics": metric_set_id(specs),
            "benchmark": benchmark.fingerprint() if benchmark is not None else "",
            "scope": scope,
        }
    )


@dataclass(frozen=True, slots=True)
class CacheStatistics:
    """What a cache has done.

    Attributes:
        hits: Lookups that found a result.
        misses: Lookups that did not.
        stores: Results written.
        evictions: Results dropped to stay within the bound.
        entries: How many results the cache currently holds.

    Example:
        >>> CacheStatistics(hits=3, misses=1).hit_rate
        0.75
    """

    hits: int = 0
    misses: int = 0
    stores: int = 0
    evictions: int = 0
    entries: int = 0

    @property
    def hit_rate(self) -> float:
        """Return the share of lookups that found a result.

        Returns:
            The hit rate, or ``0.0`` when nothing has been looked up.
        """
        total = self.hits + self.misses
        return self.hits / total if total else 0.0

    def describe(self) -> dict[str, Any]:
        """Return the statistics as a JSON-ready mapping.

        Returns:
            Every field plus the hit rate.
        """
        return {
            "hits": self.hits,
            "misses": self.misses,
            "stores": self.stores,
            "evictions": self.evictions,
            "entries": self.entries,
            "hit_rate": round(self.hit_rate, 6),
        }


class PerformanceCache:
    """A bounded, least-recently-used store of performance results.

    Example:
        >>> cache = PerformanceCache(max_entries=2)
        >>> len(cache)
        0
        >>> cache.get("nothing") is None
        True
    """

    def __init__(self, *, max_entries: int = DEFAULT_CACHE_ENTRIES) -> None:
        """Build a cache.

        Args:
            max_entries: How many results to hold before evicting the least
                recently used.

        Raises:
            StatisticsConfigError: If the bound is not positive. A cache that can
                hold nothing is a cache whose every lookup misses, which is a
                configuration mistake rather than a design.
        """
        if max_entries <= 0:
            message = "a performance cache must be able to hold at least one result"
            raise StatisticsConfigError(message, context={"max_entries": max_entries})
        self._max_entries = max_entries
        self._entries: OrderedDict[str, PerformanceResult] = OrderedDict()
        self._hits = 0
        self._misses = 0
        self._stores = 0
        self._evictions = 0

    def __len__(self) -> int:
        """Return how many results the cache holds."""
        return len(self._entries)

    def __contains__(self, key: str) -> bool:
        """Return whether the cache holds a result under a key."""
        return key in self._entries

    def get(self, key: str) -> PerformanceResult | None:
        """Return a cached result.

        Args:
            key: The key from :func:`cache_key`.

        Returns:
            The result, or ``None`` when nothing is stored under the key. A hit
            moves the entry to the most-recently-used end.
        """
        found = self._entries.get(key)
        if found is None:
            self._misses += 1
            return None
        self._entries.move_to_end(key)
        self._hits += 1
        return found

    def put(self, key: str, result: PerformanceResult) -> None:
        """Store a result.

        Args:
            key: The key from :func:`cache_key`.
            result: The result to store.
        """
        if key in self._entries:
            self._entries.move_to_end(key)
        self._entries[key] = result
        self._stores += 1
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)
            self._evictions += 1

    def invalidate(self, key: str) -> bool:
        """Drop one result.

        Args:
            key: The key to drop.

        Returns:
            ``True`` when something was dropped.
        """
        return self._entries.pop(key, None) is not None

    def invalidate_source(self, source_id: str) -> int:
        """Drop every result about one source, whatever its configuration.

        Args:
            source_id: The source's identifier.

        Returns:
            How many results were dropped. The operation a caller wants after
            re-running a backtest: the key already covers the version and the
            column digest, so this is belt to that braces rather than the
            mechanism that keeps the cache correct.
        """
        doomed = [
            key for key, result in self._entries.items() if result.identity.source_id == source_id
        ]
        for key in doomed:
            del self._entries[key]
        return len(doomed)

    def clear(self) -> None:
        """Drop every result, leaving the statistics intact."""
        self._entries.clear()

    def statistics(self) -> CacheStatistics:
        """Return what the cache has done.

        Returns:
            The counters and the current size.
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
        return f"PerformanceCache(entries={len(self._entries)}, bound={self._max_entries})"
