"""A validation cache that cannot serve one dataset's verdict for another.

Validating a large panel is a real cost - a session labelling, a grid difference,
several passes over every column - and a study that validates the same dataset
forty times spends its afternoon doing it. So there is a cache. What matters is
what the cache is *keyed on*, because a validation cache that returns the wrong
report is far worse than no cache at all: it says a dataset is sound, it is a
plausible-looking report, and nothing downstream can tell.

**The key covers four things and all four are necessary.** The dataset's identity
*and version*, so a vendor's restatement is never served the report produced
before it. The whole validation configuration, so a run under the strict profile
is never served the standard profile's answer. The rule-set digest, so a report
produced under an older definition of a check is never served to a run under the
newer one. And the engine version, so a change to how severities are promoted
invalidates everything.

**There is no global cache.** A :class:`ValidationCache` is constructed and handed
to a validator, exactly as Module 017's dataset cache is. A module-level cache
shared by every caller in a process is a cache whose contents depend on what else
the process happened to do.

**It is bounded and evicts least-recently-used.** A report over a corrupt panel
can hold thousands of findings, and a sweep over four hundred datasets would
otherwise grow without limit inside a long run.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from aqrp.utils.hashing import hash_value
from aqrp.validation.errors import ValidationConfigError
from aqrp.validation.identity import VALIDATION_ENGINE_VERSION

if TYPE_CHECKING:
    from aqrp.datasets.identity import DatasetIdentity
    from aqrp.validation.config import ValidationConfig
    from aqrp.validation.report import ValidationReport

__all__ = [
    "DEFAULT_CACHE_ENTRIES",
    "CacheStatistics",
    "ValidationCache",
    "cache_key",
]

#: How many reports a cache holds by default. A validation report is small
#: compared with the dataset it describes, so the bound is on entries rather than
#: on bytes: two hundred is a large sweep and a few megabytes.
DEFAULT_CACHE_ENTRIES: Final[int] = 200


def cache_key(
    dataset: DatasetIdentity,
    config: ValidationConfig,
    ruleset_fingerprint: str,
    *,
    scope: str = "",
) -> str:
    """Return the cache key for one validation run.

    Args:
        dataset: The identity of the dataset to be validated, including its
            build version - not the identifier alone, so that a restated source
            never reuses the report produced before the restatement.
        config: The configuration the run was asked for.
        ruleset_fingerprint: A digest over every rule's definition and version.
        scope: A description of the row window, for a partial validation. Empty
            for a whole-dataset run: a report over rows 0-999 must never be
            served to a caller asking about the whole dataset.

    Returns:
        A hex digest.

    Example:
        >>> from aqrp.datasets.identity import DatasetIdentity
        >>> from aqrp.validation.config import ValidationConfig
        >>> identity = DatasetIdentity(
        ...     dataset_id="ds-1",
        ...     dataset_version="1.0.0+aaaa",
        ...     spec_fingerprint="s",
        ...     schema_fingerprint="c",
        ...     source_fingerprint="o",
        ...     content_fingerprint="d",
        ... )
        >>> first = cache_key(identity, ValidationConfig.of("standard"), "rules")
        >>> second = cache_key(identity, ValidationConfig.of("strict"), "rules")
        >>> first == second
        False
    """
    return hash_value(
        {
            "engine": VALIDATION_ENGINE_VERSION,
            "dataset_id": dataset.dataset_id,
            "dataset_version": dataset.dataset_version,
            "config": config.fingerprint(),
            "rules": ruleset_fingerprint,
            "scope": scope,
        }
    )


@dataclass(frozen=True, slots=True)
class CacheStatistics:
    """What a cache has done.

    Attributes:
        hits: Lookups that found a report.
        misses: Lookups that did not.
        stores: Reports written.
        evictions: Reports dropped to stay within the bound.
        entries: How many reports the cache currently holds.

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
        """Return the share of lookups that found a report.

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


class ValidationCache:
    """A bounded, least-recently-used store of validation reports.

    Example:
        >>> cache = ValidationCache(max_entries=2)
        >>> len(cache)
        0
        >>> cache.get("nothing") is None
        True
    """

    def __init__(self, *, max_entries: int = DEFAULT_CACHE_ENTRIES) -> None:
        """Build a cache.

        Args:
            max_entries: How many reports to hold before evicting the least
                recently used.

        Raises:
            ValidationConfigError: If the bound is not positive. A cache that can
                hold nothing is a cache whose every lookup misses, which is a
                configuration mistake rather than a design.
        """
        if max_entries <= 0:
            message = "a validation cache must be able to hold at least one report"
            raise ValidationConfigError(message, context={"max_entries": max_entries})
        self._max_entries = max_entries
        self._entries: OrderedDict[str, ValidationReport] = OrderedDict()
        self._hits = 0
        self._misses = 0
        self._stores = 0
        self._evictions = 0

    def __len__(self) -> int:
        """Return how many reports the cache holds."""
        return len(self._entries)

    def __contains__(self, key: str) -> bool:
        """Return whether the cache holds a report under a key."""
        return key in self._entries

    def get(self, key: str) -> ValidationReport | None:
        """Return a cached report.

        Args:
            key: The key from :func:`cache_key`.

        Returns:
            The report, or ``None`` when nothing is stored under the key. A hit
            moves the entry to the most-recently-used end.
        """
        report = self._entries.get(key)
        if report is None:
            self._misses += 1
            return None
        self._entries.move_to_end(key)
        self._hits += 1
        return report

    def put(self, key: str, report: ValidationReport) -> None:
        """Store a report.

        Args:
            key: The key from :func:`cache_key`.
            report: The report to store.
        """
        if key in self._entries:
            self._entries.move_to_end(key)
        self._entries[key] = report
        self._stores += 1
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)
            self._evictions += 1

    def invalidate(self, key: str) -> bool:
        """Drop one report.

        Args:
            key: The key to drop.

        Returns:
            ``True`` when something was dropped.
        """
        return self._entries.pop(key, None) is not None

    def invalidate_dataset(self, dataset_id: str) -> int:
        """Drop every report about one dataset, whatever its build or profile.

        Args:
            dataset_id: The dataset's configuration-derived identifier.

        Returns:
            How many reports were dropped. The operation a caller wants after
            rebuilding a dataset: the key already covers the build version, so
            this is belt to that braces rather than the mechanism that keeps the
            cache correct.
        """
        doomed = [
            key for key, report in self._entries.items() if report.identity.dataset_id == dataset_id
        ]
        for key in doomed:
            del self._entries[key]
        return len(doomed)

    def clear(self) -> None:
        """Drop every report, leaving the statistics intact."""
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
