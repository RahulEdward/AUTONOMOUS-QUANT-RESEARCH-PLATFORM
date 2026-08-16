"""A dataset cache that cannot serve one configuration's answer to another.

Building a research dataset is expensive - a read, an adjustment, an alignment
and a whole feature graph - and a study that builds the same one forty times is
a study that spends its afternoon rebuilding it. So there is a cache. What
matters is what the cache is *keyed on*, because a dataset cache that returns
the wrong dataset is worse than no cache at all: the values are plausible, the
shapes are right, and nothing downstream can tell.

**The key covers the configuration, the source's contents and the engine.** The
specification's fingerprint - which already covers the universe, the coverage,
the alignment, the missing-data policy, the adjustment, every feature, every
indicator *and every indicator convention's version* - plus the live source's
own identity including its revision, plus this package's version. Change any of
them and the key changes; change nothing and it does not.

**The live source's identity is used, not the specification's.** A specification
names a source and may or may not know its revision; the source that answered
the read always does. Keying on the declaration would let a vendor's restatement
be served from a cache built before it, which is the one staleness no other
field can detect.

**There is no global cache.** A :class:`DatasetCache` is constructed and handed
to a build. A module-level cache shared by every caller in a process is a cache
whose contents depend on what else the process happened to do, which makes a
build's cost - and, when a key is imperfect, its *result* - depend on execution
order.

**It is bounded in bytes and in entries, and it evicts least-recently-used.** A
research dataset is hundreds of megabytes and a sweep builds many; an unbounded
cache turns a long study into an out-of-memory kill several hours in. A dataset
too large for the whole cache is *not stored* rather than causing everything
else to be evicted for it.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from aqrp.core.errors import ValidationError
from aqrp.datasets.identity import DATASET_ENGINE_VERSION
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from aqrp.datasets.dataset import Dataset
    from aqrp.datasets.source import SourceIdentity
    from aqrp.datasets.spec import DatasetSpec

__all__ = [
    "DEFAULT_CACHE_BYTES",
    "CacheStatistics",
    "DatasetCache",
    "cache_key",
]

#: How much a cache holds by default. 512 MiB is a few realistic research
#: datasets and a small fraction of a workstation, which is the right default
#: for something a caller opts into rather than configures.
DEFAULT_CACHE_BYTES: Final[int] = 512 * 1024 * 1024

#: How many datasets a cache holds by default, whatever their size. A second
#: bound because a thousand tiny datasets is as much bookkeeping as one large
#: one and neither limit alone catches both shapes.
DEFAULT_CACHE_ENTRIES: Final[int] = 64


def cache_key(spec: DatasetSpec, source: SourceIdentity) -> str:
    """Return the cache key for one dataset build.

    Args:
        spec: The specification.
        source: The identity of the source that will answer the reads - the
            live one, not the specification's declaration, so that a vendor's
            restatement changes the key.

    Returns:
        A hex digest.

    Raises:
        Nothing. A key is always computable: a source with no revision produces
        a key that is stable across restatements, which is a property of that
        source rather than a failure of this function - and
        :attr:`~aqrp.datasets.source.SourceIdentity.is_pinned` is what a caller
        checks when it needs to know.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.datasets.enums import MissingPolicy
        >>> from aqrp.datasets.source import SourceIdentity
        >>> from aqrp.datasets.spec import DatasetSpec, MissingDataSpec
        >>> spec = DatasetSpec(
        ...     name="demo",
        ...     universe=("EURUSD",),
        ...     timeframe="1d",
        ...     start=datetime(2020, 1, 1, tzinfo=UTC),
        ...     end=datetime(2021, 1, 1, tzinfo=UTC),
        ...     source=SourceIdentity(name="fixture"),
        ...     missing=MissingDataSpec(policy=MissingPolicy.PRESERVE),
        ... )
        >>> first = cache_key(spec, SourceIdentity(name="fixture", revision="a"))
        >>> second = cache_key(spec, SourceIdentity(name="fixture", revision="b"))
        >>> first == second
        False
    """
    return hash_value(
        {
            "engine": DATASET_ENGINE_VERSION,
            "spec": spec.fingerprint(),
            "source": source.fingerprint(),
        }
    )


@dataclass(frozen=True, slots=True)
class CacheStatistics:
    """What a cache has done, for a report and for a benchmark.

    Attributes:
        hits: Lookups served from the cache.
        misses: Lookups that had to be built.
        evictions: Entries removed to stay within a bound.
        rejections: Datasets too large to store at all.
        entries: How many datasets are held now.
        bytes_held: What they occupy.

    Example:
        >>> statistics = CacheStatistics(hits=3, misses=1, entries=1, bytes_held=1024)
        >>> round(statistics.hit_rate, 2)
        0.75
    """

    hits: int = 0
    misses: int = 0
    evictions: int = 0
    rejections: int = 0
    entries: int = 0
    bytes_held: int = 0

    @property
    def hit_rate(self) -> float:
        """Return the share of lookups that were served."""
        total = self.hits + self.misses
        return self.hits / total if total else 0.0

    def describe(self) -> dict[str, Any]:
        """Return the statistics as a JSON-ready mapping."""
        return {
            "hits": self.hits,
            "misses": self.misses,
            "evictions": self.evictions,
            "rejections": self.rejections,
            "entries": self.entries,
            "bytes_held": self.bytes_held,
            "hit_rate": self.hit_rate,
        }


class DatasetCache:
    """A bounded, least-recently-used store of built datasets.

    Args:
        max_bytes: How much the cache may hold.
        max_entries: How many datasets it may hold.

    Example:
        >>> cache = DatasetCache(max_bytes=1024 * 1024)
        >>> cache.get("missing") is None
        True
        >>> cache.statistics().misses
        1
    """

    __slots__ = (
        "_entries",
        "_evictions",
        "_hits",
        "_max_bytes",
        "_max_entries",
        "_misses",
        "_rejections",
    )

    def __init__(
        self,
        max_bytes: int = DEFAULT_CACHE_BYTES,
        max_entries: int = DEFAULT_CACHE_ENTRIES,
    ) -> None:
        """Initialise an empty cache.

        Raises:
            ValidationError: If either bound is not positive. A zero-byte cache
                would accept every put and hold nothing, which reports hits of
                zero and costs a digest on every lookup - a cache that is
                switched off should be ``None``, not empty.
        """
        if max_bytes < 1:
            message = "a dataset cache must be allowed at least one byte"
            raise ValidationError(message, context={"max_bytes": max_bytes})
        if max_entries < 1:
            message = "a dataset cache must be allowed at least one entry"
            raise ValidationError(message, context={"max_entries": max_entries})
        self._max_bytes = max_bytes
        self._max_entries = max_entries
        self._entries: OrderedDict[str, Dataset] = OrderedDict()
        self._hits = 0
        self._misses = 0
        self._evictions = 0
        self._rejections = 0

    def __len__(self) -> int:
        """Return how many datasets are held."""
        return len(self._entries)

    def __contains__(self, key: str) -> bool:
        """Return whether a key is held, without counting a hit or a miss."""
        return key in self._entries

    @property
    def bytes_held(self) -> int:
        """Return what the held datasets occupy, in bytes."""
        return sum(dataset.nbytes for dataset in self._entries.values())

    def get(self, key: str) -> Dataset | None:
        """Return a cached dataset.

        Args:
            key: The key from :func:`cache_key`.

        Returns:
            The dataset, or ``None`` when it is not held. A hit moves the entry
            to the most-recently-used end.
        """
        dataset = self._entries.get(key)
        if dataset is None:
            self._misses += 1
            return None
        self._entries.move_to_end(key)
        self._hits += 1
        return dataset

    def put(self, key: str, dataset: Dataset) -> None:
        """Store a dataset, evicting to stay within the bounds.

        Args:
            key: The key from :func:`cache_key`.
            dataset: The dataset.

        A dataset larger than the whole cache is counted as a rejection and not
        stored. Storing it would evict everything else for something that must
        itself be evicted on the next put, which is a cache that does nothing
        but thrash.
        """
        if dataset.nbytes > self._max_bytes:
            self._rejections += 1
            return
        self._entries[key] = dataset
        self._entries.move_to_end(key)
        while len(self._entries) > self._max_entries or self.bytes_held > self._max_bytes:
            self._entries.popitem(last=False)
            self._evictions += 1

    def invalidate(self, key: str) -> bool:
        """Remove one entry.

        Args:
            key: The key.

        Returns:
            ``True`` when something was removed. Idempotent: removing an entry
            that is already absent is the outcome the caller asked for.
        """
        return self._entries.pop(key, None) is not None

    def invalidate_dataset(self, dataset_id: str) -> int:
        """Remove every build of one dataset.

        Args:
            dataset_id: The configuration-derived identifier.

        Returns:
            How many entries were removed. The operation a caller needs after a
            source is known to have been restated: the configuration is
            unchanged, so the identifier is the only handle on the stale
            entries.
        """
        doomed = [
            key
            for key, dataset in self._entries.items()
            if dataset.identity.dataset_id == dataset_id
        ]
        for key in doomed:
            del self._entries[key]
        return len(doomed)

    def clear(self) -> None:
        """Remove every entry, leaving the counters intact.

        The counters survive because they describe what the cache *did*, and a
        report that reset them on every clear would understate the work.
        """
        self._entries.clear()

    def statistics(self) -> CacheStatistics:
        """Return what the cache has done.

        Returns:
            The counters and the current occupancy.
        """
        return CacheStatistics(
            hits=self._hits,
            misses=self._misses,
            evictions=self._evictions,
            rejections=self._rejections,
            entries=len(self._entries),
            bytes_held=self.bytes_held,
        )
