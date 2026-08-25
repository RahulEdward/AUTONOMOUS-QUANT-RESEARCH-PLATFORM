"""An append-only record of everything that ever happened to a memory.

§17 of this module's contract asks for ten lifecycle events, a deterministic
identity on each, the version before and after, a reason, provenance, a timestamp
as metadata only, and one rule: **never rewrite a historical ledger event**.

:class:`MemoryEvent` is one entry. :class:`MemoryLedger` is the sequence, and the
only thing it does is grow. There is no ``remove``, no ``update``, no ``replace``,
no ``truncate`` and no ``compact``. A ledger that could be edited is a ledger with
no evidential value at all: the single property it has is that nothing in it
changed after the fact, and a method that could change one entry would remove that
property from every entry, retrospectively.

**The position is in the identity, and that is deliberate.** Recalling the same
memory twice happened twice. If the position were left out, two identical
``RECALLED`` events would collapse to one identifier, and the ledger would
under-report how often a memory influenced a decision - which is the one number
§16 exists to make visible.

**A recall is a ledger event.** That is the unusual entry in the list and it is
the important one. §16's purpose is that nothing influences a later decision
invisibly, so reading a memory into an assembled context leaves a trace. It is the
only event kind that does not produce a new version, which
:attr:`~aqrp.memory.enums.MemoryEventKind.changes_version` states so that the
invariant can be asserted rather than remembered.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.memory.enums import MemoryEventKind
from aqrp.memory.errors import LedgerError, MemorySpecError
from aqrp.memory.identity import canonical_payload, ledger_event_identity
from aqrp.memory.provenance import MemoryProvenance
from aqrp.memory.serialization import (
    check_known_keys,
    field_int,
    field_mapping,
    field_str,
    read_schema_version,
    require_non_negative,
    require_text,
    sorted_mapping,
    stamp,
    timestamp_from_text,
    timestamp_to_text,
    utc_now,
)
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping
    from datetime import datetime

__all__ = ["MemoryEvent", "MemoryLedger"]


@dataclass(frozen=True, slots=True, kw_only=True)
class MemoryEvent:
    """One thing that happened to one memory.

    Attributes:
        kind: What happened.
        item_id: The logical memory it happened to.
        previous_version: The version before, where there was one.
        new_version: The version after, where the event produced one.
        reason: Why, where the caller said. Carried through from the transition
            that caused it, so the ledger and the version agree about the reason
            rather than each holding its own.
        provenance: Who or what caused the event.
        position: The event's place in the ledger, assigned on append.
        recorded_at: When it was appended. **Metadata only** - never in the
            identity, never in a snapshot's logical fingerprint, and never used for
            ordering, which is the position's job.
        metadata: Structured metadata. Not in the identity.

    Raises:
        MemorySpecError: If the memory is not named or the position is negative.
        LedgerError: If a ``RECALLED`` event claims to have changed a version.

    Example:
        >>> event = MemoryEvent(kind=MemoryEventKind.CREATED, item_id="mi-1", new_version="mv-1")
        >>> event.event_id.startswith("ml-")
        True
        >>> event.changes_version
        True
    """

    kind: MemoryEventKind
    item_id: str
    previous_version: str = ""
    new_version: str = ""
    reason: str = ""
    provenance: MemoryProvenance = field(default_factory=MemoryProvenance.unknown)
    position: int = 0
    recorded_at: datetime = field(default_factory=utc_now)
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse an event that could not have happened.

        Raises:
            MemorySpecError: If the memory is not named, the position is negative,
                or the metadata is not canonically serialisable.
            LedgerError: If a ``RECALLED`` event names a new version different from
                the one it read. A read that changed something is either a bug or a
                lie, and both are worth refusing at the point the record is built.
        """
        object.__setattr__(
            self, "item_id", require_text(self.item_id, field="item_id", subject="a ledger event")
        )
        require_non_negative(self.position, field="position", subject="a ledger event")
        canonical_payload(dict(self.metadata), field="event.metadata")
        if not self.kind.changes_version and self.previous_version and self.new_version:
            if self.previous_version == self.new_version:
                return
            message = "a recall does not change a version"
            raise LedgerError(
                message,
                context={
                    "kind": self.kind.value,
                    "previous_version": self.previous_version,
                    "new_version": self.new_version,
                },
            )

    @property
    def event_id(self) -> str:
        """Return the identifier of this event.

        Returns:
            The identifier under the ``ml-`` prefix.
        """
        return ledger_event_identity(
            kind=self.kind.value,
            item_id=self.item_id,
            previous_version=self.previous_version,
            new_version=self.new_version,
            reason=self.reason,
            provenance_fingerprint=self.provenance.fingerprint,
            position=self.position,
        )

    @property
    def changes_version(self) -> bool:
        """Return whether this kind of event produces a new version."""
        return self.kind.changes_version

    def at_position(self, position: int) -> MemoryEvent:
        """Return a copy placed at a given position in a ledger.

        Args:
            position: The place in the sequence.

        Returns:
            A copy. Used by :meth:`MemoryLedger.append` to place an event the
            caller built without knowing where it would land - which is the normal
            case, since the position is a property of the ledger rather than of the
            event.

        Raises:
            MemorySpecError: If the position is negative.
        """
        require_non_negative(position, field="position", subject="a ledger event")
        return MemoryEvent(
            kind=self.kind,
            item_id=self.item_id,
            previous_version=self.previous_version,
            new_version=self.new_version,
            reason=self.reason,
            provenance=self.provenance,
            position=position,
            recorded_at=self.recorded_at,
            metadata=self.metadata,
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
        return stamp(
            {
                "kind": self.kind.value,
                "item_id": self.item_id,
                "previous_version": self.previous_version,
                "new_version": self.new_version,
                "reason": self.reason,
                "provenance": self.provenance.to_dict(),
                "position": self.position,
                "recorded_at": timestamp_to_text(self.recorded_at),
                "metadata": sorted_mapping(self.metadata),
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MemoryEvent:
        """Rebuild an event from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed event.

        Raises:
            MemorySpecError: If the schema version is unsupported, a key is
                unknown, or the kind is not a member of the vocabulary.

        Example:
            >>> event = MemoryEvent(kind=MemoryEventKind.RECALLED, item_id="mi-1")
            >>> MemoryEvent.from_dict(event.to_dict()) == event
            True
        """
        read_schema_version(payload, record="ledger_event")
        check_known_keys(
            payload,
            known=[
                "kind",
                "item_id",
                "previous_version",
                "new_version",
                "reason",
                "provenance",
                "position",
                "recorded_at",
                "metadata",
            ],
            record="ledger_event",
        )
        raw = field_str(payload, "kind")
        try:
            kind = MemoryEventKind(raw)
        except ValueError as exc:
            message = "stored ledger-event kind is not a member of the vocabulary"
            raise MemorySpecError(
                message,
                context={"value": raw, "known": [member.value for member in MemoryEventKind]},
                cause=exc,
            ) from exc
        return cls(
            kind=kind,
            item_id=field_str(payload, "item_id"),
            previous_version=field_str(payload, "previous_version"),
            new_version=field_str(payload, "new_version"),
            reason=field_str(payload, "reason"),
            provenance=MemoryProvenance.from_dict(field_mapping(payload, "provenance")),
            position=field_int(payload, "position"),
            recorded_at=timestamp_from_text(field_str(payload, "recorded_at"), field="recorded_at"),
            metadata=field_mapping(payload, "metadata"),
        )

    def describe(self) -> dict[str, Any]:
        """Return the event as a JSON-ready mapping, identifier included."""
        return {**self.to_dict(), "event_id": self.event_id}

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.position}. {self.kind.value} {self.item_id}"


class MemoryLedger:
    """The append-only sequence of everything that happened to the memories in a store.

    Deliberately a mutable object rather than a frozen value, and deliberately with
    exactly one mutating method. A ledger that returned a new ledger on every
    append would make it a caller's responsibility to keep the latest one, and the
    failure mode of getting that wrong is an event that silently never happened.

    **There is no removal, no edit and no compaction.** Not because nobody needs
    one - a long-lived store's ledger grows without bound, and that is written down
    in ``docs/MEMORY.md`` as a limitation - but because the alternative is worse:
    the one property a ledger has is that nothing in it changed after the fact.

    Example:
        >>> ledger = MemoryLedger()
        >>> first = ledger.append(
        ...     MemoryEvent(kind=MemoryEventKind.CREATED, item_id="mi-1", new_version="mv-1")
        ... )
        >>> first.position
        0
        >>> second = ledger.append(MemoryEvent(kind=MemoryEventKind.RECALLED, item_id="mi-1"))
        >>> second.position
        1
        >>> len(ledger)
        2
        >>> [event.kind.value for event in ledger.events_for("mi-1")]
        ['created', 'recalled']
    """

    __slots__ = ("_events", "_seen")

    def __init__(self, events: Iterable[MemoryEvent] = ()) -> None:
        """Build a ledger, optionally from events already recorded.

        Args:
            events: Events to load, in the order they were appended. Used by a
                restore and by the filesystem store's load; a caller building a
                fresh ledger passes nothing.

        Raises:
            LedgerError: If the loaded events are not a contiguous sequence from
                zero. A gap means an event was lost, and a ledger with a hole in it
                cannot be told apart from one somebody edited.
        """
        self._events: list[MemoryEvent] = []
        self._seen: set[str] = set()
        for event in events:
            self._load(event)

    def _load(self, event: MemoryEvent) -> None:
        """Load one event at the position it was recorded at.

        Args:
            event: The event.

        Raises:
            LedgerError: If its position is not the next one.
        """
        if event.position != len(self._events):
            message = "a ledger is a contiguous sequence; this event is out of place"
            raise LedgerError(
                message,
                context={
                    "expected_position": len(self._events),
                    "found_position": event.position,
                    "event_id": event.event_id,
                },
            )
        self._events.append(event)
        self._seen.add(event.event_id)

    def append(self, event: MemoryEvent) -> MemoryEvent:
        """Record one event at the end of the ledger.

        Args:
            event: The event. Its ``position`` is replaced with the next one, so a
                caller never has to know how long the ledger is.

        Returns:
            The event as recorded, carrying its position and therefore its final
            identifier.

        Raises:
            LedgerError: If an event with the same identifier is already recorded.
                Since the position is in the identity, this can only happen if
                somebody constructed the identifier by hand.

        Example:
            >>> ledger = MemoryLedger()
            >>> ledger.append(MemoryEvent(kind=MemoryEventKind.CREATED, item_id="mi-1")).position
            0
        """
        placed = event.at_position(len(self._events))
        if placed.event_id in self._seen:
            message = "a ledger never records one event twice"
            raise LedgerError(
                message, context={"event_id": placed.event_id, "position": placed.position}
            )
        self._events.append(placed)
        self._seen.add(placed.event_id)
        return placed

    def record(
        self,
        *,
        kind: MemoryEventKind,
        item_id: str,
        previous_version: str = "",
        new_version: str = "",
        reason: str = "",
        provenance: MemoryProvenance | None = None,
    ) -> MemoryEvent:
        """Build and append an event in one step.

        Args:
            kind: What happened.
            item_id: The logical memory it happened to.
            previous_version: The version before.
            new_version: The version after.
            reason: Why.
            provenance: Who or what caused it.

        Returns:
            The recorded event.

        Example:
            >>> ledger = MemoryLedger()
            >>> ledger.record(kind=MemoryEventKind.PROMOTED, item_id="mi-2").kind
            <MemoryEventKind.PROMOTED: 'promoted'>
        """
        return self.append(
            MemoryEvent(
                kind=kind,
                item_id=item_id,
                previous_version=previous_version,
                new_version=new_version,
                reason=reason,
                provenance=provenance if provenance is not None else MemoryProvenance.unknown(),
            )
        )

    def __len__(self) -> int:
        """Return how many events are recorded."""
        return len(self._events)

    def __iter__(self) -> Iterator[MemoryEvent]:
        """Iterate the events in the order they were appended."""
        return iter(self._events)

    def __contains__(self, event_id: object) -> bool:
        """Return whether an event identifier is recorded."""
        return event_id in self._seen

    @property
    def position(self) -> int:
        """Return the ledger's length, which is where the next event will land.

        Returns:
            The count. Captured by a snapshot as its **ledger position** - §22 asks
            for it - so that a restored state can say not only what it held but how
            much had happened to it by then.
        """
        return len(self._events)

    def events(self) -> tuple[MemoryEvent, ...]:
        """Return every event, in order."""
        return tuple(self._events)

    def events_for(self, item_id: str) -> tuple[MemoryEvent, ...]:
        """Return every event about one memory, in order.

        Args:
            item_id: The logical memory.

        Returns:
            The events, oldest first. The lifecycle of one memory, which is what a
            reader asking "why is this in the state it is in?" actually wants.
        """
        return tuple(event for event in self._events if event.item_id == item_id)

    def events_of_kind(self, kind: MemoryEventKind) -> tuple[MemoryEvent, ...]:
        """Return every event of one kind, in order.

        Args:
            kind: The kind to collect.

        Returns:
            The events, oldest first.
        """
        return tuple(event for event in self._events if event.kind is kind)

    def recall_count(self, item_id: str) -> int:
        """Return how many times one memory has been recalled.

        Args:
            item_id: The logical memory.

        Returns:
            The number of ``RECALLED`` events. A count of a recorded fact, not a
            measure of usefulness: nothing in this package reads it, orders by it or
            lets a query see it, because a memory that is recalled often is a memory
            somebody kept asking for and not a memory that is more true.

        Example:
            >>> ledger = MemoryLedger()
            >>> _ = ledger.record(kind=MemoryEventKind.RECALLED, item_id="mi-1")
            >>> _ = ledger.record(kind=MemoryEventKind.RECALLED, item_id="mi-1")
            >>> ledger.recall_count("mi-1")
            2
        """
        return sum(
            1
            for event in self._events
            if event.item_id == item_id and event.kind is MemoryEventKind.RECALLED
        )

    def fingerprint(self) -> str:
        """Return the digest of the whole ledger.

        Returns:
            The digest over every event identifier, in order. In the snapshot's
            logical fingerprint, so two states that held the same memories but
            reached them by different histories fingerprint differently - which is
            correct, because they are not the same state.
        """
        return hash_value({"events": [event.event_id for event in self._events]})

    def to_list(self) -> list[dict[str, Any]]:
        """Return every event as canonical documents, in order."""
        return [event.to_dict() for event in self._events]

    @classmethod
    def from_list(cls, payload: Iterable[Mapping[str, Any]]) -> MemoryLedger:
        """Rebuild a ledger from stored documents.

        Args:
            payload: The documents, in order.

        Returns:
            The reconstructed ledger.

        Raises:
            LedgerError: If the positions are not contiguous from zero.
            MemorySpecError: If a document is malformed.

        Example:
            >>> ledger = MemoryLedger()
            >>> _ = ledger.record(kind=MemoryEventKind.CREATED, item_id="mi-1")
            >>> MemoryLedger.from_list(ledger.to_list()).fingerprint() == ledger.fingerprint()
            True
        """
        return cls(MemoryEvent.from_dict(entry) for entry in payload)

    def describe(self) -> dict[str, Any]:
        """Return the ledger's shape, for diagnostics."""
        counts: dict[str, int] = {}
        for event in self._events:
            counts[event.kind.value] = counts.get(event.kind.value, 0) + 1
        return {
            "position": self.position,
            "fingerprint": self.fingerprint(),
            "counts": {key: counts[key] for key in sorted(counts)},
        }
