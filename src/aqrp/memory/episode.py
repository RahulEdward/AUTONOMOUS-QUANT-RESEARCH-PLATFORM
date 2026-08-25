"""A bounded sequence of things that happened, in the order somebody said they did.

§7 of this module's contract draws the shape:

.. code-block:: text

    RESEARCH RUN
      -> DATASET USED
      -> EXPERIMENT
      -> RESULT
      -> OBSERVATION
      -> LESSON

:class:`MemoryEpisode` is that sequence. It carries an identity, ordered events,
start and end metadata, the participants and sources involved, the artefacts
produced, the conclusions the caller drew and the questions the caller left open.

**The identity does not include the events.** This is the one identity decision in
the module that needed thinking about. An episode accumulates events while it runs,
so an identifier derived from its membership would change on every append - and the
``episode_id`` recorded on a memory at the start of a run would point at an episode
that no longer existed by the end. The identity is therefore the label, the scope
and the caller's origin key, all of which are fixed when the episode opens; the
membership is fingerprinted separately by :attr:`MemoryEpisode.event_digest`, which
is what a snapshot captures and what a reader compares.

**Ordering is the caller's, and it is preserved deterministically.** Each event
carries an ``ordinal`` the caller declares, and events are held sorted by
``(ordinal, event_id)``. Nothing here sorts by a clock, and nothing relies on
insertion order surviving a storage layer - §7 requires the ordering to be
preserved and an ordering that lived only in a list would be lost by the first
backend that returned rows in a different order.

**Conclusions are supplied, never generated.** §7 says so, and there is no method
here that reads the events and produces a lesson, a summary or an outcome.
:attr:`MemoryEpisode.conclusion_ids` and :attr:`MemoryEpisode.open_question_ids`
are lists of memories somebody recorded. An episode that ended without a conclusion
has no conclusion, and that is a fact worth being able to see.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.memory.enums import EpisodeEventKind
from aqrp.memory.errors import MemorySpecError
from aqrp.memory.identity import (
    canonical_payload,
    content_digest,
    episode_identity,
    event_identity,
    normalise_label,
)
from aqrp.memory.scope import MemoryScope
from aqrp.memory.serialization import (
    check_known_keys,
    field_int,
    field_mapping,
    field_str,
    field_tuple,
    read_schema_version,
    require_non_negative,
    require_text,
    sorted_mapping,
    sorted_tuple,
    stamp,
    timestamp_from_text,
    timestamp_to_text,
)
from aqrp.memory.source import MemorySource
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence
    from datetime import datetime

__all__ = ["EpisodeEvent", "MemoryEpisode"]


@dataclass(frozen=True, slots=True, kw_only=True)
class EpisodeEvent:
    """One moment inside an episode.

    Attributes:
        episode_id: The episode this belongs to.
        kind: What happened.
        ordinal: Where in the sequence it happened, declared by the caller. Two
            events may share an ordinal - two datasets brought in at the same step
            is a normal thing to record - and the identifier breaks the tie, so the
            ordering stays total either way.
        reference_id: What the event is about, as an opaque string: a dataset, an
            experiment, a run, an artefact, a memory.
        detail: What the caller wrote about it.
        memory_ids: The memories recorded at this moment, as ``mv-`` identifiers.
        recorded_at: When it happened. Metadata: the ordering is the ordinal's job,
            and a clock that disagreed with the caller's sequence would silently
            reorder somebody's account of their own run.
        metadata: Structured metadata. Not in the identity.

    Raises:
        MemorySpecError: If the episode is not named, the ordinal is negative, or
            the metadata is not canonically serialisable.

    Example:
        >>> event = EpisodeEvent(
        ...     episode_id="me-1",
        ...     kind=EpisodeEventKind.DATASET_USED,
        ...     ordinal=1,
        ...     reference_id="ds-eurusd-m5",
        ... )
        >>> event.event_id.startswith("mo-")
        True
        >>> event.order[:2]
        (1, 'dataset_used')
    """

    episode_id: str
    kind: EpisodeEventKind
    ordinal: int = 0
    reference_id: str = ""
    detail: str = ""
    memory_ids: tuple[str, ...] = ()
    recorded_at: datetime | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse an event that cannot be placed.

        Raises:
            MemorySpecError: If the episode is not named, the ordinal is negative,
                or the metadata is not canonically serialisable.
        """
        object.__setattr__(
            self,
            "episode_id",
            require_text(self.episode_id, field="episode_id", subject="an episode event"),
        )
        require_non_negative(self.ordinal, field="ordinal", subject="an episode event")
        object.__setattr__(self, "memory_ids", sorted_tuple(self.memory_ids))
        canonical_payload(dict(self.metadata), field="event.metadata")

    @property
    def detail_fingerprint(self) -> str:
        """Return the digest of what the caller wrote about this moment."""
        return content_digest(
            {
                "detail": self.detail,
                "memories": list(self.memory_ids),
                "metadata": sorted_mapping(self.metadata),
            },
            field="event.detail",
        )

    @property
    def event_id(self) -> str:
        """Return the identifier of this moment.

        Returns:
            The identifier under the ``mo-`` prefix.
        """
        return event_identity(
            episode_id=self.episode_id,
            kind=self.kind.value,
            ordinal=self.ordinal,
            reference_id=self.reference_id,
            detail_fingerprint=self.detail_fingerprint,
        )

    @property
    def order(self) -> tuple[int, str, str]:
        """Return the total ordering key for this event.

        Returns:
            The declared ordinal, then the kind, then the identifier. Total by
            construction, so two processes reading one episode see the same
            sequence - which is the whole of what §7 asks for.
        """
        return (self.ordinal, self.kind.value, self.event_id)

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
        return stamp(
            {
                "episode_id": self.episode_id,
                "kind": self.kind.value,
                "ordinal": self.ordinal,
                "reference_id": self.reference_id,
                "detail": self.detail,
                "memory_ids": list(self.memory_ids),
                "recorded_at": (
                    timestamp_to_text(self.recorded_at) if self.recorded_at is not None else ""
                ),
                "metadata": sorted_mapping(self.metadata),
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> EpisodeEvent:
        """Rebuild an event from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed event.

        Raises:
            MemorySpecError: If the schema version is unsupported, a key is
                unknown, or the kind is not a member of the vocabulary.

        Example:
            >>> event = EpisodeEvent(episode_id="me-1", kind=EpisodeEventKind.NOTE)
            >>> EpisodeEvent.from_dict(event.to_dict()) == event
            True
        """
        read_schema_version(payload, record="episode_event")
        check_known_keys(
            payload,
            known=[
                "episode_id",
                "kind",
                "ordinal",
                "reference_id",
                "detail",
                "memory_ids",
                "recorded_at",
                "metadata",
            ],
            record="episode_event",
        )
        raw = field_str(payload, "kind")
        try:
            kind = EpisodeEventKind(raw)
        except ValueError as exc:
            message = "stored episode-event kind is not a member of the vocabulary"
            raise MemorySpecError(
                message,
                context={"value": raw, "known": [member.value for member in EpisodeEventKind]},
                cause=exc,
            ) from exc
        moment = field_str(payload, "recorded_at")
        return cls(
            episode_id=field_str(payload, "episode_id"),
            kind=kind,
            ordinal=field_int(payload, "ordinal"),
            reference_id=field_str(payload, "reference_id"),
            detail=field_str(payload, "detail"),
            memory_ids=field_tuple(payload, "memory_ids"),
            recorded_at=timestamp_from_text(moment, field="recorded_at") if moment else None,
            metadata=field_mapping(payload, "metadata"),
        )

    def describe(self) -> dict[str, Any]:
        """Return the event as a JSON-ready mapping, identifier included."""
        return {**self.to_dict(), "event_id": self.event_id}

    def __str__(self) -> str:
        """Return a compact human rendering."""
        about = f" {self.reference_id}" if self.reference_id else ""
        return f"{self.ordinal}. {self.kind.value}{about}"


@dataclass(frozen=True, slots=True, kw_only=True)
class MemoryEpisode:
    """A bounded sequence of events, and what somebody concluded from it.

    Attributes:
        label: The episode's human title. Normalised into the identity.
        scope: Where the episode ran.
        origin_key: The caller's own key for what produced it - a run identifier, a
            session identifier, a ticket. Opaque, never parsed, and in the identity
            so that two runs of the same nominal thing are two episodes.
        events: What happened, held sorted by :attr:`EpisodeEvent.order`.
        participants: Who and what took part, as sources.
        artifact_ids: What the episode produced, as opaque identifiers.
        conclusion_ids: The memories somebody recorded as this episode's
            conclusions. **Supplied, never generated** - §7 is explicit, and there
            is no method here that reads the events and produces one.
        open_question_ids: The questions left unresolved. Recorded separately from
            the conclusions because "we finished and did not settle this" is a
            different statement from "we concluded nothing".
        started_at: When it opened. Metadata.
        ended_at: When it closed, or ``None`` while it is open. Metadata.
        metadata: Structured metadata. Not in the identity.

    Raises:
        MemorySpecError: If the label is blank, an event belongs to a different
            episode, or the metadata is not canonically serialisable.

    Example:
        >>> from aqrp.memory.enums import MemoryScopeKind
        >>> episode = MemoryEpisode(
        ...     label="EURUSD walk-forward sweep",
        ...     scope=MemoryScope.of((MemoryScopeKind.RESEARCH, "fx-mr")),
        ...     origin_key="rr-118",
        ... )
        >>> episode.episode_id.startswith("me-")
        True
        >>> opened = episode.record(kind=EpisodeEventKind.EPISODE_STARTED, ordinal=0)
        >>> used = opened.record(kind=EpisodeEventKind.DATASET_USED, ordinal=1, reference_id="ds-1")
        >>> [event.kind.value for event in used.events]
        ['episode_started', 'dataset_used']
        >>> used.episode_id == episode.episode_id
        True
        >>> used.is_open
        True
    """

    label: str
    scope: MemoryScope = field(default_factory=MemoryScope.global_scope)
    origin_key: str = ""
    events: tuple[EpisodeEvent, ...] = ()
    participants: tuple[MemorySource, ...] = ()
    artifact_ids: tuple[str, ...] = ()
    conclusion_ids: tuple[str, ...] = ()
    open_question_ids: tuple[str, ...] = ()
    started_at: datetime | None = None
    ended_at: datetime | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse an episode that cannot be identified, and sort its events.

        Raises:
            MemorySpecError: If the label is blank, an event names a different
                episode, or the metadata is not canonically serialisable. The
                mismatched-event check is the substantive one: an event filed under
                the wrong episode is invisible in every listing of both.
        """
        object.__setattr__(
            self, "label", require_text(self.label, field="label", subject="an episode")
        )
        normalise_label(self.label)
        canonical_payload(dict(self.metadata), field="episode.metadata")
        object.__setattr__(self, "artifact_ids", sorted_tuple(self.artifact_ids))
        object.__setattr__(self, "conclusion_ids", sorted_tuple(self.conclusion_ids))
        object.__setattr__(self, "open_question_ids", sorted_tuple(self.open_question_ids))
        identifier = self.episode_id
        for event in self.events:
            if event.episode_id != identifier:
                message = "an episode holds only its own events"
                raise MemorySpecError(
                    message,
                    context={
                        "episode_id": identifier,
                        "event_id": event.event_id,
                        "event_episode_id": event.episode_id,
                    },
                )
        object.__setattr__(
            self, "events", tuple(sorted(self.events, key=lambda event: event.order))
        )

    @property
    def episode_id(self) -> str:
        """Return the identifier of this episode.

        Returns:
            The identifier under the ``me-`` prefix. Stable across every append,
            which is what lets a memory recorded at the start of a run name the
            episode it belongs to and still be right at the end.
        """
        return episode_identity(
            label=self.label, scope_path=self.scope.path, origin_key=self.origin_key
        )

    @property
    def is_open(self) -> bool:
        """Return whether the episode has not been closed."""
        return self.ended_at is None

    @property
    def event_ids(self) -> tuple[str, ...]:
        """Return every event identifier, in the episode's own order."""
        return tuple(event.event_id for event in self.events)

    @property
    def memory_ids(self) -> tuple[str, ...]:
        """Return every memory recorded during the episode, sorted."""
        return sorted_tuple(identifier for event in self.events for identifier in event.memory_ids)

    @property
    def event_digest(self) -> str:
        """Return the fingerprint of the episode's membership.

        Returns:
            The digest over the ordered event identifiers, the conclusions and the
            open questions. **Separate from the identity on purpose**: the identity
            has to survive an append and this has to change on one, and no single
            value can do both.

        Example:
            >>> episode = MemoryEpisode(label="sweep")
            >>> before = episode.event_digest
            >>> after = episode.record(kind=EpisodeEventKind.NOTE).event_digest
            >>> before == after
            False
        """
        return hash_value(
            {
                "events": list(self.event_ids),
                "conclusions": list(self.conclusion_ids),
                "questions": list(self.open_question_ids),
            }
        )

    def record(
        self,
        *,
        kind: EpisodeEventKind,
        ordinal: int | None = None,
        reference_id: str = "",
        detail: str = "",
        memory_ids: Sequence[str] = (),
        recorded_at: datetime | None = None,
    ) -> MemoryEpisode:
        """Return this episode with one more event in it.

        Args:
            kind: What happened.
            ordinal: Where in the sequence. Defaults to one past the highest
                ordinal already held, which is the common case; a caller
                reconstructing a run out of order passes it explicitly.
            reference_id: What the event is about.
            detail: What the caller wrote about it.
            memory_ids: The memories recorded at this moment.
            recorded_at: When it happened. Metadata only.

        Returns:
            A new episode with the same identifier and one more event. The original
            is untouched: an episode is a value, and a run that was appended to is a
            different value describing the same run.

        Example:
            >>> episode = MemoryEpisode(label="sweep")
            >>> episode.record(kind=EpisodeEventKind.NOTE).events[0].ordinal
            0
            >>> episode.record(kind=EpisodeEventKind.NOTE).record(
            ...     kind=EpisodeEventKind.RESULT_RECORDED
            ... ).events[1].ordinal
            1
        """
        position = ordinal if ordinal is not None else self._next_ordinal()
        event = EpisodeEvent(
            episode_id=self.episode_id,
            kind=kind,
            ordinal=position,
            reference_id=reference_id,
            detail=detail,
            memory_ids=tuple(memory_ids),
            recorded_at=recorded_at,
        )
        return self._with(events=(*self.events, event))

    def _next_ordinal(self) -> int:
        """Return one past the highest ordinal held, or zero when empty."""
        return max((event.ordinal for event in self.events), default=-1) + 1

    def conclude(
        self, *, conclusion_ids: Sequence[str] = (), open_question_ids: Sequence[str] = ()
    ) -> MemoryEpisode:
        """Return this episode with conclusions and open questions the caller supplied.

        **Nothing is generated here.** §7 says conclusions are supplied by the
        caller, and this method is the whole of the mechanism: it takes identifiers
        of memories somebody recorded and files them against the episode. There is
        no code path anywhere in this package that reads a sequence of events and
        produces a conclusion.

        Args:
            conclusion_ids: The memories recorded as conclusions.
            open_question_ids: The questions left unresolved.

        Returns:
            A new episode.

        Example:
            >>> episode = MemoryEpisode(label="sweep")
            >>> episode.conclude(conclusion_ids=["mv-1"]).conclusion_ids
            ('mv-1',)
        """
        return self._with(
            conclusion_ids=sorted_tuple([*self.conclusion_ids, *conclusion_ids]),
            open_question_ids=sorted_tuple([*self.open_question_ids, *open_question_ids]),
        )

    def close(self, *, ended_at: datetime) -> MemoryEpisode:
        """Return this episode marked as finished.

        Args:
            ended_at: When it closed. Passed in rather than read from a clock, so
                an episode reconstructed from a log closes when the log says it did.

        Returns:
            A new episode.

        Raises:
            MemorySpecError: If it is already closed. Closing twice would overwrite
                the first end time, and an episode whose end moved is one nobody can
                line up against the runs it contains.

        Example:
            >>> from datetime import UTC, datetime
            >>> episode = MemoryEpisode(label="sweep")
            >>> episode.close(ended_at=datetime(2026, 1, 1, tzinfo=UTC)).is_open
            False
        """
        if self.ended_at is not None:
            message = "an episode closes once; a second close would move a recorded ending"
            raise MemorySpecError(
                message,
                context={"episode_id": self.episode_id, "ended_at": self.ended_at.isoformat()},
            )
        return self._with(ended_at=ended_at)

    def _with(
        self,
        *,
        events: Sequence[EpisodeEvent] | None = None,
        conclusion_ids: Sequence[str] | None = None,
        open_question_ids: Sequence[str] | None = None,
        ended_at: datetime | None = None,
    ) -> MemoryEpisode:
        """Return a copy with the named parts replaced.

        Args:
            events: New events, or ``None`` to carry them forward.
            conclusion_ids: New conclusions, or ``None`` to carry them forward.
            open_question_ids: New open questions, or ``None`` to carry them
                forward.
            ended_at: A closing time, or ``None`` to carry the current one forward.

        Returns:
            The copy. The identity-bearing fields are never among the replaceable
            ones, which is why the identifier survives.
        """
        return MemoryEpisode(
            label=self.label,
            scope=self.scope,
            origin_key=self.origin_key,
            events=tuple(self.events if events is None else events),
            participants=self.participants,
            artifact_ids=self.artifact_ids,
            conclusion_ids=tuple(self.conclusion_ids if conclusion_ids is None else conclusion_ids),
            open_question_ids=tuple(
                self.open_question_ids if open_question_ids is None else open_question_ids
            ),
            started_at=self.started_at,
            ended_at=self.ended_at if ended_at is None else ended_at,
            metadata=self.metadata,
        )

    def __len__(self) -> int:
        """Return how many events the episode holds."""
        return len(self.events)

    def __iter__(self) -> Iterator[EpisodeEvent]:
        """Iterate the events in the episode's own order."""
        return iter(self.events)

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
        return stamp(
            {
                "label": self.label,
                "scope": self.scope.to_dict(),
                "origin_key": self.origin_key,
                "events": [event.to_dict() for event in self.events],
                "participants": [source.to_dict() for source in self.participants],
                "artifact_ids": list(self.artifact_ids),
                "conclusion_ids": list(self.conclusion_ids),
                "open_question_ids": list(self.open_question_ids),
                "started_at": (
                    timestamp_to_text(self.started_at) if self.started_at is not None else ""
                ),
                "ended_at": (timestamp_to_text(self.ended_at) if self.ended_at is not None else ""),
                "metadata": sorted_mapping(self.metadata),
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MemoryEpisode:
        """Rebuild an episode from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed episode.

        Raises:
            MemorySpecError: If the schema version is unsupported, a key is
                unknown, or a stored event is malformed.

        Example:
            >>> episode = MemoryEpisode(label="sweep").record(kind=EpisodeEventKind.NOTE)
            >>> MemoryEpisode.from_dict(episode.to_dict()) == episode
            True
        """
        read_schema_version(payload, record="episode")
        check_known_keys(
            payload,
            known=[
                "label",
                "scope",
                "origin_key",
                "events",
                "participants",
                "artifact_ids",
                "conclusion_ids",
                "open_question_ids",
                "started_at",
                "ended_at",
                "metadata",
            ],
            record="episode",
        )
        scope_payload = payload.get("scope")
        started = field_str(payload, "started_at")
        ended = field_str(payload, "ended_at")
        return cls(
            label=field_str(payload, "label"),
            scope=(
                MemoryScope.from_dict(scope_payload)
                if isinstance(scope_payload, dict)
                else MemoryScope.global_scope()
            ),
            origin_key=field_str(payload, "origin_key"),
            events=tuple(EpisodeEvent.from_dict(entry) for entry in _entries(payload, "events")),
            participants=tuple(
                MemorySource.from_dict(entry) for entry in _entries(payload, "participants")
            ),
            artifact_ids=field_tuple(payload, "artifact_ids"),
            conclusion_ids=field_tuple(payload, "conclusion_ids"),
            open_question_ids=field_tuple(payload, "open_question_ids"),
            started_at=timestamp_from_text(started, field="started_at") if started else None,
            ended_at=timestamp_from_text(ended, field="ended_at") if ended else None,
            metadata=field_mapping(payload, "metadata"),
        )

    def describe(self) -> dict[str, Any]:
        """Return the episode as a JSON-ready mapping, identifiers included."""
        return {
            **self.to_dict(),
            "episode_id": self.episode_id,
            "event_digest": self.event_digest,
            "event_ids": list(self.event_ids),
            "is_open": self.is_open,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        state = "open" if self.is_open else "closed"
        return f"{self.label} ({len(self.events)} events, {state})"


def _entries(payload: Mapping[str, Any], key: str) -> Iterable[Mapping[str, Any]]:
    """Return a stored sequence of documents, refusing anything else.

    Args:
        payload: The stored document.
        key: The field holding the sequence.

    Returns:
        The entries.

    Raises:
        MemorySpecError: If an entry is not a mapping.
    """
    collected: list[Mapping[str, Any]] = []
    for entry in payload.get(key) or ():
        if not isinstance(entry, dict):
            message = "a stored episode entry is not a JSON object"
            raise MemorySpecError(message, context={"field": key, "type": type(entry).__name__})
        collected.append(entry)
    return collected
