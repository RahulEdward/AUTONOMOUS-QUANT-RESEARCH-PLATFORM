"""A robustness cache that cannot serve one baseline's fragility for another.

Testing a ten-million-bar result across ninety scenarios is real work, and a study
that re-runs the same analysis spends its afternoon doing it. So there is a cache.
What matters is what the cache is *keyed on*, because a robustness cache that
returns the wrong result is far worse than no cache at all: it produces a plausible
fragility table for the wrong strategy, and nothing downstream can tell.

**The key covers six things and all six are necessary.** The baseline's whole
fingerprint - which includes the source's identity, its version, the digest over
its measured columns, the strategy fingerprint and the dataset build - so a re-run
is never served the previous run's table and two results sharing an identifier but
holding different numbers are never confused. The robustness configuration,
including the thresholds, so a run under a minimum Sharpe of 0.5 is never served
the run under 0.8. The Module 019 configuration, so a table annualised at 252 is
never served the one produced at 8 760. The set of experiments, so an analysis
asking four questions is never served one that asked two. The check registry's
fingerprint, so a result produced under an older definition of a check invalidates.
And the engine version, so a change to how a degradation is decided invalidates
everything.

**There is no global cache.** A :class:`RobustnessCache` is constructed and handed
to an analyser, exactly as Module 019's performance cache, Module 018's report
cache and Module 017's dataset cache are. A module-level cache shared by every
caller in a process is a cache whose contents depend on what else the process
happened to do.

**It is bounded and evicts least-recently-used.** A robustness result holds ninety
scenarios each with nine metrics and their degradations, and a study over four
hundred baselines would otherwise grow without limit inside a long run.
"""

from __future__ import annotations

from collections import OrderedDict
from typing import TYPE_CHECKING, Any, Final

from aqrp.robustness.errors import RobustnessConfigError
from aqrp.robustness.identity import ROBUSTNESS_ENGINE_VERSION
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterable

    from aqrp.robustness.baseline import Baseline
    from aqrp.robustness.config import RobustnessConfig
    from aqrp.robustness.experiment import RobustnessExperiment
    from aqrp.robustness.result import RobustnessResult

__all__ = ["DEFAULT_CACHE_ENTRIES", "CacheStatistics", "RobustnessCache", "cache_key"]

#: How many results a cache holds by default. A robustness result is small
#: compared with the equity curves it describes, so the bound is on entries rather
#: than on bytes: fifty is a large study and a few megabytes.
DEFAULT_CACHE_ENTRIES: Final[int] = 50


def cache_key(
    baseline: Baseline,
    config: RobustnessConfig,
    experiments: Iterable[RobustnessExperiment],
    *,
    registry_fingerprint: str = "",
    engine_version: str = ROBUSTNESS_ENGINE_VERSION,
) -> str:
    """Return the cache key for one robustness analysis.

    Args:
        baseline: The immutable fixed point, whose fingerprint already covers the
            source identity, the source version, the column digest, the strategy
            and the dataset build.
        config: The policy, whose fingerprint already covers the metric set, the
            thresholds, the degradation forms and Module 019's conventions.
        experiments: The questions to be answered, in any order.
        registry_fingerprint: A digest over every registered check's definition, so
            a result produced under an older definition is never served to a run
            under the newer one.
        engine_version: This package's version.

    Returns:
        A hex digest.

    Example:
        >>> from aqrp.robustness.baseline import Baseline
        >>> from aqrp.robustness.config import RobustnessConfig
        >>> from aqrp.statistics.observations import SourceRef
        >>> base = Baseline(source=SourceRef(source_id="run-1", source_version="1"))
        >>> plain = cache_key(base, RobustnessConfig(), ())
        >>> plain == cache_key(base, RobustnessConfig(), ())
        True
        >>> other = Baseline(source=SourceRef(source_id="run-2", source_version="1"))
        >>> plain == cache_key(other, RobustnessConfig(), ())
        False
    """
    return hash_value(
        {
            "engine": engine_version,
            "baseline": baseline.fingerprint(),
            "config": config.fingerprint(),
            "statistics": config.statistics.fingerprint(),
            "experiments": sorted(item.fingerprint() for item in experiments),
            "registry": registry_fingerprint,
        }
    )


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
            hits: Lookups that found a result.
            misses: Lookups that did not.
            stores: Results written.
            evictions: Results dropped to stay within the bound.
            entries: How many results the cache currently holds.
        """
        self.hits = hits
        self.misses = misses
        self.stores = stores
        self.evictions = evictions
        self.entries = entries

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
            Every counter plus the hit rate.
        """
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


class RobustnessCache:
    """A bounded, least-recently-used store of robustness results.

    Example:
        >>> cache = RobustnessCache(max_entries=2)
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
            RobustnessConfigError: If the bound is not positive. A cache that can
                hold nothing is a cache whose every lookup misses, which is a
                configuration mistake rather than a design.
        """
        if max_entries <= 0:
            message = "a robustness cache must be able to hold at least one result"
            raise RobustnessConfigError(message, context={"max_entries": max_entries})
        self._max_entries = max_entries
        self._entries: OrderedDict[str, RobustnessResult] = OrderedDict()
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

    def get(self, key: str) -> RobustnessResult | None:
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

    def put(self, key: str, result: RobustnessResult) -> None:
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

    def invalidate_baseline(self, baseline_id: str) -> int:
        """Drop every result about one baseline, whatever its configuration.

        Args:
            baseline_id: The baseline's identifier.

        Returns:
            How many results were dropped. The operation a caller wants after
            re-running the source backtest: the key already covers the baseline's
            whole fingerprint, so this is belt to that braces rather than the
            mechanism that keeps the cache correct.
        """
        doomed = [
            key
            for key, result in self._entries.items()
            if result.identity.baseline_id == baseline_id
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
        return f"RobustnessCache(entries={len(self._entries)}, bound={self._max_entries})"
