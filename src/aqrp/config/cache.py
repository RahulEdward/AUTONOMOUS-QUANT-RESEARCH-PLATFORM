"""Configuration caching.

Resolving configuration reads several files, merges seven layers, validates a
model tree and computes a fingerprint. That is cheap once and wasteful when a
process does it repeatedly - a CLI that loads configuration in three commands, a
worker pool where every process re-reads the same files, a notebook that
rebuilds the platform after each edit.

The cache is keyed on what would actually change the answer: the profile, the
configuration directory, the override set, and the **modification time and size
of every file consulted**. Keying on file state rather than on time-to-live is
the important choice: a time-based cache serves a stale answer for however long
its window is, and the whole reason to read configuration is to know what is
currently true.

A file appearing or disappearing changes the key too, because "absent" is part
of the answer - a profile overlay that has just been created must invalidate the
entry that was computed without it.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from aqrp.config.loader import LoadedConfig

__all__ = ["CacheKey", "CacheStatistics", "ConfigCache"]


@dataclass(frozen=True, slots=True)
class CacheKey:
    """Everything that determines the outcome of a configuration load.

    Attributes:
        profile: The profile requested.
        config_dir: The configuration directory consulted.
        overrides_digest: Digest of the runtime override mapping.
        files_digest: Digest of every consulted file's path, existence,
            modification time and size.
    """

    profile: str
    config_dir: str
    overrides_digest: str
    files_digest: str

    @classmethod
    def build(
        cls,
        *,
        profile: str,
        config_dir: Path,
        overrides: Mapping[str, Any],
        files: Iterable[Path],
    ) -> CacheKey:
        """Compute the key for a prospective load.

        Args:
            profile: The profile requested.
            config_dir: The configuration directory.
            overrides: Runtime overrides.
            files: Every file the load would consult, present or not.

        Returns:
            The key.
        """
        return cls(
            profile=profile,
            config_dir=str(config_dir),
            overrides_digest=hash_value(dict(sorted(overrides.items()))),
            files_digest=hash_value(_file_states(files)),
        )


def _file_states(files: Iterable[Path]) -> list[dict[str, Any]]:
    """Describe the current state of each file.

    Args:
        files: The files to describe.

    Returns:
        One mapping per file, sorted by path so the digest is stable. A missing
        file is described with ``exists: False`` rather than omitted, so its
        later appearance changes the digest.
    """
    described: list[dict[str, Any]] = []
    for path in sorted({Path(item) for item in files}, key=str):
        try:
            stat = path.stat()
        except OSError:
            described.append({"path": str(path), "exists": False})
        else:
            described.append(
                {
                    "path": str(path),
                    "exists": True,
                    "mtime_ns": stat.st_mtime_ns,
                    "size": stat.st_size,
                }
            )
    return described


@dataclass(frozen=True, slots=True)
class CacheStatistics:
    """How the cache has performed.

    Attributes:
        hits: Loads served from the cache.
        misses: Loads that had to be computed.
        invalidations: Entries discarded because a file changed.
        size: Entries currently held.
    """

    hits: int = 0
    misses: int = 0
    invalidations: int = 0
    size: int = 0

    @property
    def hit_rate(self) -> float:
        """Return the fraction of lookups served from the cache.

        Returns:
            The fraction, or ``0.0`` before any lookup - which is the honest
            reading, since no rate has been observed yet.
        """
        total = self.hits + self.misses
        if total == 0:
            return 0.0
        return self.hits / total


class ConfigCache:
    """Caches loaded configurations, keyed on the state of their inputs.

    Thread-safe: a worker pool may build several applications concurrently, and
    each will consult the same files.

    Example:
        >>> cache = ConfigCache()
        >>> cache.statistics().size
        0
        >>> cache.clear()
        >>> cache.statistics().hits
        0
    """

    def __init__(self, *, max_entries: int = 16, enabled: bool = True) -> None:
        """Initialise the cache.

        Args:
            max_entries: How many distinct configurations to retain. Small by
                design: a process runs one or two profiles, and an unbounded
                cache of validated model trees is a slow memory leak in a
                long-lived worker.
            enabled: When ``False`` every lookup misses. Used by the
                ``benchmark`` profile, where a cache hit would measure the
                cache rather than the work.
        """
        self._entries: dict[CacheKey, LoadedConfig] = {}
        self._order: list[CacheKey] = []
        self._max_entries = max(1, max_entries)
        self._enabled = enabled
        self._hits = 0
        self._misses = 0
        self._invalidations = 0
        self._lock = threading.RLock()

    @property
    def enabled(self) -> bool:
        """Return whether the cache serves entries."""
        return self._enabled

    def get(self, key: CacheKey) -> LoadedConfig | None:
        """Return a cached configuration, if the inputs are unchanged.

        Args:
            key: The key computed for this load.

        Returns:
            The cached configuration, or ``None`` on a miss.
        """
        if not self._enabled:
            with self._lock:
                self._misses += 1
            return None
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                self._misses += 1
                return None
            self._hits += 1
            # Refresh recency so the eviction order reflects use, not insertion.
            self._order.remove(key)
            self._order.append(key)
            return entry

    def put(self, key: CacheKey, loaded: LoadedConfig) -> None:
        """Store a loaded configuration.

        Args:
            key: The key it was computed under.
            loaded: The configuration to retain.
        """
        if not self._enabled:
            return
        with self._lock:
            if key in self._entries:
                self._order.remove(key)
            elif len(self._entries) >= self._max_entries:
                evicted = self._order.pop(0)
                del self._entries[evicted]
                self._invalidations += 1
            self._entries[key] = loaded
            self._order.append(key)

    def invalidate(self, key: CacheKey) -> bool:
        """Discard one entry.

        Args:
            key: The entry to remove.

        Returns:
            ``True`` when an entry was removed.
        """
        with self._lock:
            if key not in self._entries:
                return False
            del self._entries[key]
            self._order.remove(key)
            self._invalidations += 1
            return True

    def clear(self) -> None:
        """Discard every entry.

        Called by the manager on an explicit reload, and between test cases.
        """
        with self._lock:
            self._invalidations += len(self._entries)
            self._entries.clear()
            self._order.clear()

    def statistics(self) -> CacheStatistics:
        """Return the cache's performance so far.

        Returns:
            A snapshot. Reported by ``aqrp doctor`` so an operator can see
            whether a long-lived process is re-reading configuration it already
            has - which usually means something is rebuilding the platform in a
            loop.
        """
        with self._lock:
            return CacheStatistics(
                hits=self._hits,
                misses=self._misses,
                invalidations=self._invalidations,
                size=len(self._entries),
            )

    def __len__(self) -> int:
        """Return the number of entries held."""
        with self._lock:
            return len(self._entries)

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        stats = self.statistics()
        return (
            f"ConfigCache(enabled={self._enabled}, size={stats.size}, "
            f"hits={stats.hits}, misses={stats.misses})"
        )
