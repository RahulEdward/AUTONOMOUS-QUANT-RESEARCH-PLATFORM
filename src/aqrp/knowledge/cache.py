"""A bounded, owned, version-keyed cache for query results.

§19 of this module's contract sets five conditions on any cache here, and
:class:`KnowledgeQueryCache` is written to meet each of them literally.

*Bounded.* A capacity is required at construction and the oldest entry is evicted
when it is reached. There is no unbounded mode and no default of "grow forever": a
knowledge base is long-lived, and a cache that grows with the number of distinct
questions asked is a memory leak with a schedule.

*Explicitly owned.* An instance is constructed by the store that uses it and is
reachable only through that store. **There is no module-level cache**, no
singleton, no decorator that memoises into process state and nothing keyed on a
global. A shared cache would mean two stores holding different knowledge could
answer each other's questions, which is the failure mode with no symptom.

*Deterministic.* The key is the query fingerprint - a digest of the whole
question - and the value is the list of version identifiers that answered it.
Nothing about the machine, the process or the clock reaches the key.

*Invalidated by knowledge version.* The key also carries the store's *content
stamp*: a digest over every version identifier the store holds. Writing anything
changes the stamp, which changes every key, which makes every cached answer
unreachable. A cache that had to be told to invalidate is a cache that will
eventually not be told.

*Invalidated by schema change.* The key carries the schema version and the engine
version too, so a build that reads knowledge differently never sees the previous
build's answers.

**The cache stores identifiers, not statements.** Returning a stored object would
hand a caller a reference into the cache, and a mutable one would let a caller
change what the next reader sees. The records here are frozen, so this is belt and
braces - but the second reason stands on its own: identifiers are small, and a
cache of whole result sets over a large base is a copy of the base.
"""

from __future__ import annotations

from collections import OrderedDict
from typing import TYPE_CHECKING, Final

from aqrp.knowledge.errors import KnowledgeSpecError
from aqrp.knowledge.identity import KNOWLEDGE_ENGINE_VERSION, KNOWLEDGE_SCHEMA_VERSION
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

__all__ = ["DEFAULT_CACHE_CAPACITY", "KnowledgeQueryCache", "content_stamp"]

#: How many distinct questions one store's cache remembers. Small on purpose: the
#: cache exists to make a repeated question cheap within one session, not to be a
#: second copy of the base.
DEFAULT_CACHE_CAPACITY: Final[int] = 128


def content_stamp(version_ids: Iterable[str]) -> str:
    """Return a digest over everything a store holds.

    Args:
        version_ids: Every version identifier in the store.

    Returns:
        The digest, over the sorted identifiers together with the schema and engine
        versions. Because every version identifier is content-derived, this changes
        whenever anything is added, revised, retracted or restored - which is
        precisely when a cached answer stops being true.

    Example:
        >>> content_stamp(["kv-b", "kv-a"]) == content_stamp(["kv-a", "kv-b"])
        True
        >>> content_stamp(["kv-a"]) == content_stamp(["kv-a", "kv-b"])
        False
    """
    return hash_value(
        {
            "engine": KNOWLEDGE_ENGINE_VERSION,
            "schema": KNOWLEDGE_SCHEMA_VERSION,
            "versions": sorted(set(version_ids)),
        }
    )


class KnowledgeQueryCache:
    """A bounded map from a question to the identifiers that answered it.

    Example:
        >>> cache = KnowledgeQueryCache(capacity=2)
        >>> cache.put("q1", stamp="s1", version_ids=["kv-a"])
        >>> cache.get("q1", stamp="s1")
        ('kv-a',)
        >>> cache.get("q1", stamp="s2") is None
        True
        >>> cache.put("q2", stamp="s1", version_ids=["kv-b"])
        >>> cache.put("q3", stamp="s1", version_ids=["kv-c"])
        >>> cache.get("q1", stamp="s1") is None
        True
        >>> len(cache)
        2
    """

    __slots__ = ("_capacity", "_entries", "_hits", "_misses")

    def __init__(self, *, capacity: int = DEFAULT_CACHE_CAPACITY) -> None:
        """Build an empty cache with a stated ceiling.

        Args:
            capacity: How many answers to remember. Must be positive.

        Raises:
            KnowledgeSpecError: If the capacity is not positive. A zero-capacity
                cache that silently accepted writes would look like a cache and
                behave like a leak of effort.
        """
        if capacity <= 0:
            message = "a knowledge cache states a positive capacity; an unbounded cache is a leak"
            raise KnowledgeSpecError(message, context={"capacity": capacity})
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
            stale entry is not merely rejected - it is unreachable, and cannot be
            returned by a code path that forgot to check.
        """
        return hash_value({"query": query_fingerprint, "stamp": stamp})

    def get(self, query_fingerprint: str, *, stamp: str) -> tuple[str, ...] | None:
        """Return a remembered answer, or ``None``.

        Args:
            query_fingerprint: The digest of the question.
            stamp: The store's current content stamp.

        Returns:
            The identifiers that answered the question when the store was in this
            state, or ``None``. Never a stale answer under a new state: the stamp is
            part of the key.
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
