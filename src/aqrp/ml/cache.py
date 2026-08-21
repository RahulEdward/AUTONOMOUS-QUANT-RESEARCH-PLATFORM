"""Not fitting the same model twice, and never serving one model for another.

A bounded, per-caller cache from a fit identity to a fit result. It follows the
platform's existing convention — the same shape as
:class:`~aqrp.validation.cache.ValidationCache` and
:class:`~aqrp.optimization.cache.EvaluationCache` — for the same reason those two do:
a global cache is shared state that outlives the thing that created it, and a cache
whose key is not derived from content will eventually serve the wrong answer.

**The key is the fit identity, and the fit identity is enough.** It already covers the
model specification, the transform pipeline, the ordered feature schema, the target,
the dataset identity **and version**, the split identity, the seed and the engine
version. A cache hit therefore cannot cross a dataset version, a model configuration, a
preprocessing change or a build — not because this module checks each of those, but
because a change to any of them produces a different key.

That is worth stating precisely, because the usual cache bug is subtler than a wrong
answer: a dataset rebuilt with one bar corrected keeps its identity, changes its
version, and a cache keyed on identity alone would serve the model fitted on the old
bars forever, with nothing in the artefact to say so.

**Bounded, and evicting least-recently-used.** An unbounded cache in a long-running
process is a memory leak with a pleasant name.

**Ownership is explicit.** A cache is constructed and passed in. Nothing in this package
creates one for a caller, and there is no module-level instance.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from aqrp.ml.result import FitResult

__all__ = ["DEFAULT_CACHE_ENTRIES", "CacheStatistics", "FitCache"]

#: How many results a cache holds before evicting the least recently used. Small,
#: because a fit result carries an artefact and an artefact carries every fitted
#: parameter — a tree's node list is not small.
DEFAULT_CACHE_ENTRIES: Final[int] = 64


@dataclass(frozen=True, slots=True, kw_only=True)
class CacheStatistics:
    """How a cache has been used.

    Attributes:
        hits: Lookups that found an entry.
        misses: Lookups that did not.
        evictions: Entries dropped to stay within the ceiling.
        entries: How many are held now.

    Example:
        >>> CacheStatistics(hits=3, misses=1).hit_rate
        0.75
        >>> CacheStatistics().hit_rate
        0.0
    """

    hits: int = 0
    misses: int = 0
    evictions: int = 0
    entries: int = 0

    @property
    def lookups(self) -> int:
        """Return how many lookups were made."""
        return self.hits + self.misses

    @property
    def hit_rate(self) -> float:
        """Return the fraction of lookups that hit, or ``0.0`` when there were none."""
        return self.hits / self.lookups if self.lookups else 0.0

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view."""
        return {
            "entries": self.entries,
            "evictions": self.evictions,
            "hit_rate": round(self.hit_rate, 6),
            "hits": self.hits,
            "lookups": self.lookups,
            "misses": self.misses,
        }

    def __str__(self) -> str:
        """Render the statistics as one operator-readable line."""
        return (
            f"{self.hits} hit(s), {self.misses} miss(es), "
            f"{self.hit_rate:.1%} hit rate, {self.entries} entry(ies)"
        )


class FitCache:
    """A bounded, least-recently-used cache from a fit identity to a fit result.

    Example:
        >>> cache = FitCache(max_entries=2)
        >>> cache.get("ft-1") is None
        True
        >>> cache.statistics().misses
        1
        >>> len(cache)
        0
    """

    __slots__ = ("_entries", "_evictions", "_hits", "_max_entries", "_misses")

    def __init__(self, *, max_entries: int = DEFAULT_CACHE_ENTRIES) -> None:
        """Build a cache.

        Args:
            max_entries: How many results to hold. Must be positive: a cache of zero
                entries is a cache that misses every time and costs a lookup to say so,
                and a caller who wants that passes no cache at all.

        Raises:
            ValueError: If the ceiling is not positive.
        """
        if max_entries < 1:
            message = "a cache holds at least one entry; pass no cache to disable it"
            raise ValueError(message)
        self._max_entries = max_entries
        self._entries: OrderedDict[str, FitResult] = OrderedDict()
        self._hits = 0
        self._misses = 0
        self._evictions = 0

    def get(self, fit_id: str) -> FitResult | None:
        """Return a stored result, or ``None``.

        Args:
            fit_id: The fit identity, which is the whole key — see this module's
                docstring for why nothing else is needed.

        Returns:
            The result, marked most recently used, or ``None``.
        """
        result = self._entries.get(fit_id)
        if result is None:
            self._misses += 1
            return None
        self._entries.move_to_end(fit_id)
        self._hits += 1
        return result

    def put(self, fit_id: str, result: FitResult) -> None:
        """Store a result, evicting the least recently used if the cache is full.

        Args:
            fit_id: The fit identity.
            result: The result.
        """
        if fit_id in self._entries:
            self._entries.move_to_end(fit_id)
        self._entries[fit_id] = result
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)
            self._evictions += 1

    def invalidate(self, fit_id: str) -> bool:
        """Drop one entry.

        Args:
            fit_id: The fit identity.

        Returns:
            Whether an entry was dropped.
        """
        return self._entries.pop(fit_id, None) is not None

    def invalidate_dataset(self, dataset_id: str) -> int:
        """Drop every entry fitted on one dataset.

        Args:
            dataset_id: The Module 017 identity.

        Returns:
            How many entries were dropped. A convenience for a caller who has rebuilt a
            dataset and wants the models fitted on it gone — even though a rebuild
            changes the dataset *version* and therefore the key, so the old entries
            would never be served anyway. Dropping them frees the memory.
        """
        doomed = [
            key
            for key, result in self._entries.items()
            if result.artifact is not None and result.artifact.dataset_id == dataset_id
        ]
        for key in doomed:
            del self._entries[key]
        return len(doomed)

    def clear(self) -> None:
        """Drop every entry, leaving the statistics intact."""
        self._entries.clear()

    def statistics(self) -> CacheStatistics:
        """Return how the cache has been used."""
        return CacheStatistics(
            hits=self._hits,
            misses=self._misses,
            evictions=self._evictions,
            entries=len(self._entries),
        )

    def __contains__(self, fit_id: object) -> bool:
        """Return whether an entry is held, without counting a lookup."""
        return fit_id in self._entries

    def __len__(self) -> int:
        """Return how many entries are held."""
        return len(self._entries)

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"FitCache({len(self._entries)}/{self._max_entries} entry(ies))"
