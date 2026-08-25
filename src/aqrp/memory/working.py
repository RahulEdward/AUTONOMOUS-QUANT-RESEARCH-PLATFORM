"""The bounded set of what is in play right now.

§8 of this module's contract asks for a bounded working-memory layer supporting
insert, update, retrieve, expire, promote, demote, clear and snapshot, with
explicit capacity limits and deterministic eviction. Then it says the thing that
shapes the whole file:

    Do not allow an implicit "AI decides what to remember" policy.

So :class:`WorkingMemory` decides nothing. The eviction order is
:func:`~aqrp.memory.retention.eviction_key` - the caller's declared priority, then
the caller's declared sequence, then the version identifier as a tie-break - and it
is the same order the bounded retention kinds use, because two eviction rules would
eventually disagree about one memory and neither answer would be wrong.

**Nothing is dropped silently.** Every operation that removes a memory from the
working set *returns it*, as an ``EXPIRED`` version carrying the reason. §14 says an
expired memory becomes ``EXPIRED`` rather than disappearing, and a bounded set that
quietly discarded its overflow would be the one place in this module where that
stopped being true. :meth:`WorkingMemory.insert` returns both what it stored and
what it displaced, so a caller has the evicted record in hand and can persist it.

**Promote and demote are separate acts.** Not one ``set_priority`` that could go
either way: §17 asks for ``PROMOTED`` and ``DEMOTED`` as distinct ledger events, and
a single method would make the ledger say whichever the caller happened to intend.

**Working memory holds versions, not a second store.** It is a bounded view over
records that are otherwise ordinary
:class:`~aqrp.memory.item.MemoryVersion` values, and
:meth:`WorkingMemory.snapshot` produces the same
:class:`~aqrp.memory.snapshot.MemorySnapshot` a store does. There is no second
format and no second identity register.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from aqrp.memory.errors import MemoryNotFoundError, MemorySpecError
from aqrp.memory.policy import DEFAULT_WORKING_CAPACITY
from aqrp.memory.retention import RetentionDecision, RetentionState, eviction_key
from aqrp.memory.serialization import sorted_tuple
from aqrp.memory.snapshot import MemorySnapshot

if TYPE_CHECKING:
    from collections.abc import Iterator

    from aqrp.memory.enums import MemoryPriority
    from aqrp.memory.item import MemoryVersion

__all__ = ["WorkingMemory"]

#: The reason recorded on a memory evicted because the working set was full. Stated
#: as a constant so the expired record says the same thing every time and a reader
#: can filter on it.
EVICTION_REASON = "the bounded working set reached its capacity"


class WorkingMemory:
    """A bounded, deterministically evicting set of memories currently in play.

    Example:
        >>> from aqrp.memory.enums import MemoryPriority, MemoryStatus, MemoryType
        >>> from aqrp.memory.item import MemoryItem, MemoryVersion
        >>> working = WorkingMemory(capacity=2)
        >>> def scratch(name, sequence, priority=MemoryPriority.NORMAL):
        ...     item = MemoryItem(memory_type=MemoryType.WORKING, label=name)
        ...     return MemoryVersion(
        ...         item=item, sequence=sequence, priority=priority, status=MemoryStatus.ACTIVE
        ...     )
        >>> first, evicted = working.insert(scratch("first", 1, MemoryPriority.LOW))
        >>> evicted
        ()
        >>> _ = working.insert(scratch("second", 2))
        >>> _, displaced = working.insert(scratch("third", 3))
        >>> [version.item.label for version in displaced]
        ['first']
        >>> displaced[0].status
        <MemoryStatus.EXPIRED: 'expired'>
        >>> len(working)
        2
    """

    __slots__ = ("_capacity", "_held")

    def __init__(self, *, capacity: int = DEFAULT_WORKING_CAPACITY) -> None:
        """Build an empty working set with a stated ceiling.

        Args:
            capacity: How many memories it holds. Must be positive.

        Raises:
            MemorySpecError: If the capacity is not positive. §8 requires explicit
                capacity limits, and a zero-capacity set that accepted writes would
                expire everything it was handed while looking like a store.
        """
        if capacity <= 0:
            message = "a working set states a positive capacity; an unbounded one is not bounded"
            raise MemorySpecError(message, context={"capacity": capacity})
        self._capacity = capacity
        self._held: dict[str, MemoryVersion] = {}

    def __len__(self) -> int:
        """Return how many memories are held."""
        return len(self._held)

    def __iter__(self) -> Iterator[MemoryVersion]:
        """Iterate the held memories in eviction order, first to go first."""
        return iter(self.ordered())

    def __contains__(self, item_id: object) -> bool:
        """Return whether a logical memory is currently held."""
        return item_id in self._held

    @property
    def capacity(self) -> int:
        """Return the ceiling this set was built with."""
        return self._capacity

    @property
    def item_ids(self) -> tuple[str, ...]:
        """Return the logical memories held, sorted."""
        return sorted_tuple(self._held)

    def ordered(self) -> tuple[MemoryVersion, ...]:
        """Return the held memories in eviction order.

        Returns:
            The memories, the first to be evicted first. Total by construction, so
            two processes holding the same set evict the same memory.
        """
        return tuple(
            sorted(
                self._held.values(),
                key=lambda version: eviction_key(
                    priority=version.priority,
                    sequence=version.sequence,
                    version_id=version.version_id,
                ),
            )
        )

    def insert(self, version: MemoryVersion) -> tuple[MemoryVersion, tuple[MemoryVersion, ...]]:
        """Add a memory, evicting whatever the ordering says goes first.

        Args:
            version: The memory to hold. One version per logical memory: inserting
                a second recording of a memory already held replaces it, which is
                what :meth:`update` is for and what this does when given a
                successor.

        Returns:
            A pair of the stored memory and everything displaced by it, **as
            expired versions**. The evicted records are returned rather than
            dropped: §14 says an expired memory becomes ``EXPIRED``, and a caller
            holding them can persist them, which is the only reason a bounded set is
            safe to use for research at all.

        Example:
            >>> from aqrp.memory.enums import MemoryType
            >>> from aqrp.memory.item import MemoryItem, MemoryVersion
            >>> working = WorkingMemory(capacity=1)
            >>> item = MemoryItem(memory_type=MemoryType.WORKING, label="only")
            >>> stored, evicted = working.insert(MemoryVersion(item=item))
            >>> stored.item.label, evicted
            ('only', ())
        """
        self._held[version.item_id] = version
        return version, self._evict_to_capacity()

    def update(self, version: MemoryVersion) -> MemoryVersion:
        """Replace the held recording of a memory with a later one.

        Args:
            version: The successor.

        Returns:
            The stored memory.

        Raises:
            MemoryNotFoundError: If the memory is not held. Refused rather than
                inserted: a caller who meant to update something that is no longer
                in the working set has almost certainly lost track of an eviction,
                and silently inserting would hide that.

        Example:
            >>> from aqrp.memory.enums import MemoryType
            >>> from aqrp.memory.item import MemoryItem, MemoryVersion
            >>> working = WorkingMemory()
            >>> item = MemoryItem(memory_type=MemoryType.WORKING, label="hypothesis")
            >>> first, _ = working.insert(MemoryVersion(item=item))
            >>> later = first.revise(content={"note": "narrowed"}, reason="ran a fold")
            >>> working.update(later).revision
            1
        """
        if version.item_id not in self._held:
            message = "that memory is not in the working set"
            raise MemoryNotFoundError(
                message, context={"item_id": version.item_id, "held": len(self._held)}
            )
        self._held[version.item_id] = version
        return version

    def retrieve(self, item_id: str) -> MemoryVersion:
        """Return one held memory.

        Args:
            item_id: The logical memory.

        Returns:
            The held recording.

        Raises:
            MemoryNotFoundError: If it is not held.
        """
        found = self._held.get(item_id)
        if found is None:
            message = "that memory is not in the working set"
            raise MemoryNotFoundError(message, context={"item_id": item_id})
        return found

    def get(self, item_id: str) -> MemoryVersion | None:
        """Return one held memory, or ``None``.

        Args:
            item_id: The logical memory.

        Returns:
            The held recording, or ``None`` when it is not held. The non-raising
            form, for a caller asking whether something is still in play.
        """
        return self._held.get(item_id)

    def promote(
        self, item_id: str, *, priority: MemoryPriority, author: str = "", reason: str = ""
    ) -> MemoryVersion:
        """Raise a memory's declared priority so it is evicted later.

        Args:
            item_id: The logical memory.
            priority: The priority now declared.
            author: Who promoted it.
            reason: Why.

        Returns:
            The successor, held in place of its parent.

        Raises:
            MemoryNotFoundError: If the memory is not held.
            MemorySpecError: If the priority is not higher.

        Example:
            >>> from aqrp.memory.enums import MemoryPriority, MemoryType
            >>> from aqrp.memory.item import MemoryItem, MemoryVersion
            >>> working = WorkingMemory()
            >>> item = MemoryItem(memory_type=MemoryType.WORKING, label="lead")
            >>> _ = working.insert(MemoryVersion(item=item))
            >>> working.promote(item.item_id, priority=MemoryPriority.HIGH).priority
            <MemoryPriority.HIGH: 'high'>
        """
        held = self.retrieve(item_id)
        promoted = held.promote(priority=priority, author=author, reason=reason)
        self._held[item_id] = promoted
        return promoted

    def demote(
        self, item_id: str, *, priority: MemoryPriority, author: str = "", reason: str = ""
    ) -> MemoryVersion:
        """Lower a memory's declared priority so it is evicted sooner.

        Args:
            item_id: The logical memory.
            priority: The priority now declared.
            author: Who demoted it.
            reason: Why.

        Returns:
            The successor, held in place of its parent.

        Raises:
            MemoryNotFoundError: If the memory is not held.
            MemorySpecError: If the priority is not lower.
        """
        held = self.retrieve(item_id)
        demoted = held.demote(priority=priority, author=author, reason=reason)
        self._held[item_id] = demoted
        return demoted

    def expire(self, item_id: str, *, state: RetentionState, author: str = "") -> MemoryVersion:
        """Remove one memory from the set because its retention policy was met.

        Args:
            item_id: The logical memory.
            state: The world to evaluate the policy against.
            author: Who or what ran the sweep.

        Returns:
            The expired successor, no longer held. Returned rather than discarded so
            the caller can persist it.

        Raises:
            MemoryNotFoundError: If the memory is not held.
            MemorySpecError: If the policy says it has not expired. Recording an
                expiry that did not happen would put a false statement in the
                ledger.

        Example:
            >>> from datetime import UTC, datetime
            >>> from aqrp.memory.enums import MemoryType
            >>> from aqrp.memory.item import MemoryItem, MemoryVersion
            >>> from aqrp.memory.retention import MemoryRetentionPolicy
            >>> working = WorkingMemory()
            >>> item = MemoryItem(memory_type=MemoryType.WORKING, label="run note")
            >>> _ = working.insert(
            ...     MemoryVersion(item=item, retention=MemoryRetentionPolicy.for_run("rr-1"))
            ... )
            >>> state = RetentionState(at=datetime(2026, 1, 1, tzinfo=UTC), ended_runs=("rr-1",))
            >>> working.expire(item.item_id, state=state).status
            <MemoryStatus.EXPIRED: 'expired'>
            >>> len(working)
            0
        """
        held = self.retrieve(item_id)
        expired = held.expire(decision=held.evaluate_retention(state), author=author)
        del self._held[item_id]
        return expired

    def sweep(self, *, state: RetentionState, author: str = "") -> tuple[MemoryVersion, ...]:
        """Expire every held memory whose retention policy has been met.

        Args:
            state: The world to evaluate against.
            author: Who or what ran the sweep.

        Returns:
            The expired memories, sorted by identifier and no longer held. Nothing
            is dropped: the caller has them all.

        Example:
            >>> from datetime import UTC, datetime
            >>> working = WorkingMemory()
            >>> working.sweep(state=RetentionState(at=datetime(2026, 1, 1, tzinfo=UTC)))
            ()
        """
        expired: list[MemoryVersion] = []
        for version in list(self._held.values()):
            decision = version.evaluate_retention(state)
            if decision.expired:
                expired.append(version.expire(decision=decision, author=author))
                del self._held[version.item_id]
        return tuple(sorted(expired, key=lambda version: version.version_id))

    def clear(self, *, author: str = "") -> tuple[MemoryVersion, ...]:
        """Empty the set, returning everything it held as expired memories.

        Args:
            author: Who cleared it.

        Returns:
            Every held memory, expired and sorted by identifier. **Not discarded** -
            "clear" here means "take these out of play", and a working set that
            deleted its contents would lose the record of what a session had been
            thinking about, which is frequently the most useful thing about it.

        Example:
            >>> from aqrp.memory.enums import MemoryType
            >>> from aqrp.memory.item import MemoryItem, MemoryVersion
            >>> working = WorkingMemory()
            >>> item = MemoryItem(memory_type=MemoryType.WORKING, label="scratch")
            >>> _ = working.insert(MemoryVersion(item=item))
            >>> len(working.clear())
            1
            >>> len(working)
            0
        """
        cleared = [
            version.expire(
                decision=RetentionDecision(
                    expired=True,
                    reason="the working set was cleared",
                    policy_fingerprint=version.retention_fingerprint,
                ),
                author=author,
            )
            for version in self._held.values()
        ]
        self._held.clear()
        return tuple(sorted(cleared, key=lambda version: version.version_id))

    def snapshot(self) -> MemorySnapshot:
        """Capture what the set currently holds.

        Returns:
            A snapshot of the held memories, in the same format a store produces.
            §8 asks working memory to support snapshotting, and reusing one format
            is what stops a working-set capture and a store capture drifting into
            two things that have to be read differently.

        Example:
            >>> WorkingMemory().snapshot().version_ids
            ()
        """
        return MemorySnapshot.capture(versions=self.ordered())

    def _evict_to_capacity(self) -> tuple[MemoryVersion, ...]:
        """Remove memories until the set is within its ceiling.

        Returns:
            The evicted memories, expired and in the order they went.
        """
        evicted: list[MemoryVersion] = []
        while len(self._held) > self._capacity:
            going = self.ordered()[0]
            del self._held[going.item_id]
            evicted.append(
                going.expire(
                    decision=RetentionDecision(
                        expired=True,
                        reason=EVICTION_REASON,
                        policy_fingerprint=going.retention_fingerprint,
                    )
                )
            )
        return tuple(evicted)

    def describe(self) -> dict[str, object]:
        """Return the set's shape, for diagnostics."""
        return {
            "capacity": self._capacity,
            "held": len(self._held),
            "eviction_order": [version.version_id for version in self.ordered()],
        }
