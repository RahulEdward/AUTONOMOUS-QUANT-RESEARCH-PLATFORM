"""A bounded, owned, version-aware cache for retrieval results.

§24 of this module's contract sets six conditions on any cache here, and
:class:`MemoryQueryCache` is written to meet each of them literally.

*Bounded.* A capacity is required at construction and the oldest entry is evicted
when it is reached. There is no unbounded mode and no default of "grow forever": a
memory store is long-lived, and a cache that grows with the number of distinct
questions asked is a leak with a schedule.

*Non-global and store-owned.* An instance is constructed by the store that uses it
and is reachable only through that store. **There is no module-level cache**, no
singleton, no decorator that memoises into process state and nothing keyed on a
global. A shared cache would mean two stores holding different memories could
answer each other's questions, which is the failure mode with no symptom.

*Deterministic.* The key is the query fingerprint - a digest of the whole
question - and the value is the list of version identifiers that answered it.
Nothing about the machine, the process or the clock reaches the key.

*Version-aware, and invalidated by memory changes.* The key also carries the
store's **content stamp**: a digest over every version identifier the store holds,
plus the ledger's own fingerprint. Writing anything changes the stamp, which
changes every key, which makes every cached answer unreachable. A cache that had to
be told to invalidate is a cache that will eventually not be told.

*Invalidated by policy or schema change.* The key carries the policy identifier,
the schema version and the engine version, so a reconfigured store never sees the
previous configuration's answers - §24's last condition, and the one a caller is
least likely to think of.

**Never a stale answer under a new snapshot identity.** That is §24's closing
sentence and it holds structurally: the stamp is inside the key rather than checked
beside it, so a stale entry is not merely rejected, it is unreachable, and cannot be
returned by a code path that forgot to check.

**The cache stores identifiers, not memories.** Returning a stored object would
hand a caller a reference into the cache. The records here are frozen, so this is
belt and braces - but the second reason stands on its own: identifiers are small,
and a cache of whole result sets over a large store is a copy of the store.
"""

from __future__ import annotations

from collections import OrderedDict
from typing import TYPE_CHECKING

from aqrp.memory.errors import MemorySpecError
from aqrp.memory.identity import MEMORY_ENGINE_VERSION, MEMORY_SCHEMA_VERSION
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

__all__ = ["MemoryQueryCache", "content_stamp"]


def content_stamp(
    version_ids: Iterable[str], *, ledger_fingerprint: str = "", policy_id: str = ""
) -> str:
    """Return a digest over everything a store holds and how it is configured.

    Args:
        version_ids: Every version identifier in the store.
        ledger_fingerprint: The ledger's own digest. Included so that a recall -
            which changes no version and yet is a real event - still moves the
            stamp: two stores holding identical memories that were reached by
            different histories are not interchangeable, and §22 says the ledger
            position is part of the state.
        policy_id: The store's policy identifier, so a reconfiguration invalidates
            every cached answer.

    Returns:
        The digest, over the sorted identifiers together with the ledger, the
        policy, and the schema and engine versions. Because every version
        identifier is content-derived, this changes whenever anything is added,
        revised, expired, retracted or restored - which is precisely when a cached
        answer stops being true.

    Example:
        >>> content_stamp(["mv-b", "mv-a"]) == content_stamp(["mv-a", "mv-b"])
        True
        >>> content_stamp(["mv-a"]) == content_stamp(["mv-a", "mv-b"])
        False
        >>> content_stamp(["mv-a"]) == content_stamp(["mv-a"], policy_id="mg-2")
        False
    """
    return hash_value(
        {
            "engine": MEMORY_ENGINE_VERSION,
            "schema": MEMORY_SCHEMA_VERSION,
            "versions": sorted(set(version_ids)),
            "ledger": ledger_fingerprint,
            "policy": policy_id,
        }
    )


class MemoryQueryCache:
    """A bounded map from a question to the identifiers that answered it.

    Example:
        >>> cache = MemoryQueryCache(capacity=2)
        >>> cache.put("q1", stamp="s1", version_ids=["mv-a"])
        >>> cache.get("q1", stamp="s1")
        ('mv-a',)
        >>> cache.get("q1", stamp="s2") is None
        True
        >>> cache.put("q2", stamp="s1", version_ids=["mv-b"])
        >>> cache.put("q3", stamp="s1", version_ids=["mv-c"])
        >>> cache.get("q1", stamp="s1") is None
        True
        >>> len(cache)
        2
    """

    __slots__ = ("_capacity", "_entries", "_hits", "_misses")

    def __init__(self, *, capacity: int) -> None:
        """Build an empty cache with a stated ceiling.

        Args:
            capacity: How many answers to remember. Must be positive, and has no
                default here - the store's :class:`~aqrp.memory.policy.MemoryPolicy`
                carries it, so the number is part of the configuration a snapshot
                records rather than a constant buried in a constructor.

        Raises:
            MemorySpecError: If the capacity is not positive. A zero-capacity cache
                that silently accepted writes would look like a cache and behave
                like a leak of effort.
        """
        if capacity <= 0:
            message = "a memory cache states a positive capacity; an unbounded cache is a leak"
            raise MemorySpecError(message, context={"capacity": capacity})
        self._capacity = capacity
        self._entries: OrderedDict[str, tuple[str, ...]] = OrderedDict()
        self._hits = 0
        self._misses = 0

    def __len__(self) -> int:
        """Return how many answers are held."""
        return len(self._entries)

    @property
    def capacity(self) -> int:
        """Return the ceiling this cache was built with."""
        return self._capacity

    @property
    def hits(self) -> int:
        """Return how many lookups were answered from the cache."""
        return self._hits

    @property
    def misses(self) -> int:
        """Return how many lookups were not."""
        return self._misses

    @staticmethod
    def _key(query_fingerprint: str, stamp: str) -> str:
        """Return the key one question has under one store state.

        Args:
            query_fingerprint: The digest of the question.
            stamp: The store's content stamp.

        Returns:
            The key. The stamp is inside it rather than checked beside it, so a
            stale entry is not merely rejected - it is unreachable.
        """
        return hash_value({"query": query_fingerprint, "stamp": stamp})

    def get(self, query_fingerprint: str, *, stamp: str) -> tuple[str, ...] | None:
        """Return a remembered answer, or ``None``.

        Args:
            query_fingerprint: The digest of the question.
            stamp: The store's current content stamp.

        Returns:
            The identifiers that answered the question when the store was in this
            state, or ``None``. Never a stale answer under a new state.
        """
        key = self._key(query_fingerprint, stamp)
        found = self._entries.get(key)
        if found is None:
            self._misses += 1
            return None
        self._entries.move_to_end(key)
        self._hits += 1
        return found

    def put(self, query_fingerprint: str, *, stamp: str, version_ids: Sequence[str]) -> None:
        """Remember an answer, evicting the oldest if the ceiling is reached.

        Args:
            query_fingerprint: The digest of the question.
            stamp: The store's content stamp at the time it was answered.
            version_ids: The identifiers that answered it, **in the query's own
                order**, which is what makes replaying the entry equivalent to
                re-running the query.
        """
        key = self._key(query_fingerprint, stamp)
        self._entries[key] = tuple(version_ids)
        self._entries.move_to_end(key)
        while len(self._entries) > self._capacity:
            self._entries.popitem(last=False)

    def clear(self) -> None:
        """Forget every remembered answer.

        Called by a store on every write. Strictly redundant - the content stamp
        already makes the old entries unreachable - and kept because "redundant"
        and "unnecessary" are different words: the stamp defends against a stale
        *read*, and this defends against a cache full of entries that can never be
        read again.
        """
        self._entries.clear()

    def describe(self) -> dict[str, int]:
        """Return the cache's counters, for diagnostics."""
        return {
            "capacity": self._capacity,
            "size": len(self._entries),
            "hits": self._hits,
            "misses": self._misses,
        }
