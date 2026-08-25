"""The append-only record of everything an agent did, refusals included.

An autonomous loop is only as auditable as its worst-documented step, and the step
an agent has the most reason to leave undocumented is the one where it was stopped.
So :class:`ActionKind` has a ``REFUSED`` member, :class:`AgentActionLedger` has no
``remove``, and an agent that tried to lower its bar and was refused leaves an entry
saying exactly that.

Every action carries the **charter fingerprint it was taken under**. That is what
makes the ledger readable years later without the charter document: a reader who
finds two actions carrying different ``ac-`` identifiers knows the bar moved between
them, and knows it moved by replacement rather than by edit, because editing a
charter is not something this package can do.

Ordinals are contiguous and are part of each action's identity, so the ledger cannot
be compacted, deduplicated or reordered without every identifier after the change
moving with it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.agents.errors import AgentStateError
from aqrp.agents.identity import action_identity, canonical_payload, ordered_digest

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from aqrp.agents.enums import ActionKind, AgentPhase

__all__ = ["AgentAction", "AgentActionLedger"]


@dataclass(frozen=True, slots=True, kw_only=True)
class AgentAction:
    """One thing an agent did, at one position in its session.

    Attributes:
        session_id: The ``as-`` session.
        kind: What was done.
        phase: The phase it was done in.
        ordinal: Position in the ledger, from zero. Inside the identity.
        charter_id: The ``ac-`` bar it was taken under. Inside the identity, so an
            action cannot be re-read as having happened under a different bar.
        subject_id: What it was about - a proposal, a plan, a result.
        detail: Anything else worth recording. Must be canonically serialisable.
        actor: The agent's name.

    Raises:
        AgentError: If the detail is not canonically serialisable.

    Example:
        >>> from aqrp.agents.enums import ActionKind, AgentPhase
        >>> action = AgentAction(
        ...     session_id="as-1",
        ...     kind=ActionKind.PROPOSED,
        ...     phase=AgentPhase.PROPOSE,
        ...     ordinal=0,
        ...     charter_id="ac-1",
        ...     actor="agent:gap-hunter",
        ... )
        >>> action.action_id.startswith("aa-")
        True
    """

    session_id: str
    kind: ActionKind
    phase: AgentPhase
    ordinal: int
    charter_id: str
    subject_id: str = ""
    detail: Mapping[str, Any] = field(default_factory=dict)
    actor: str = ""

    def __post_init__(self) -> None:
        """Refuse a negative ordinal and an unserialisable detail.

        Raises:
            AgentStateError: If ``ordinal`` is negative.
        """
        if self.ordinal < 0:
            message = "an agent action cannot have a negative ordinal"
            raise AgentStateError(message, context={"ordinal": self.ordinal})
        canonical_payload(dict(self.detail), field="detail")

    @property
    def action_id(self) -> str:
        """Return this action's content-derived identifier.

        Returns:
            The identifier under the ``aa-`` prefix, with the ordinal and the
            charter folded in.
        """
        return action_identity(
            session_id=self.session_id,
            kind=self.kind.value,
            ordinal=self.ordinal,
            subject_id=self.subject_id,
            detail={**dict(self.detail), "charter": self.charter_id, "phase": self.phase.value},
        )

    def as_payload(self) -> dict[str, Any]:
        """Return the canonical mapping a document stores.

        Returns:
            Every field plus the identifier, keys sorted.
        """
        return {
            "action_id": self.action_id,
            "actor": self.actor,
            "charter_id": self.charter_id,
            "detail": dict(self.detail),
            "kind": self.kind.value,
            "ordinal": self.ordinal,
            "phase": self.phase.value,
            "session_id": self.session_id,
            "subject_id": self.subject_id,
        }


@dataclass(slots=True)
class AgentActionLedger:
    """Every action a session took, in order, with nothing removable.

    Append-only. No ``remove``, no ``compact``, no ``update``. The one thing this
    class can do is add an entry at the next ordinal, which is what makes its
    fingerprint a statement about a whole session rather than about whatever
    survived tidying.

    Attributes:
        session_id: The session these actions belong to.

    Example:
        >>> from aqrp.agents.enums import ActionKind, AgentPhase
        >>> ledger = AgentActionLedger(session_id="as-1")
        >>> _ = ledger.append(
        ...     kind=ActionKind.PROPOSED,
        ...     phase=AgentPhase.PROPOSE,
        ...     charter_id="ac-1",
        ...     actor="agent:x",
        ... )
        >>> _ = ledger.append(
        ...     kind=ActionKind.REFUSED,
        ...     phase=AgentPhase.DESIGN,
        ...     charter_id="ac-1",
        ...     actor="agent:x",
        ...     detail={"why": "plan omitted validation.no_lookahead"},
        ... )
        >>> len(ledger)
        2
        >>> ledger.count_of(ActionKind.REFUSED)
        1
    """

    session_id: str
    _entries: list[AgentAction] = field(default_factory=list, repr=False)

    def __len__(self) -> int:
        """Return how many actions the ledger holds.

        Returns:
            The count.
        """
        return len(self._entries)

    def __iter__(self) -> Iterator[AgentAction]:
        """Yield every action, in the order it happened.

        Returns:
            An iterator over a copy, so iterating while appending is safe.
        """
        return iter(tuple(self._entries))

    @property
    def entries(self) -> tuple[AgentAction, ...]:
        """Return every action, in order.

        Returns:
            A tuple, so a holder cannot alter the ledger.
        """
        return tuple(self._entries)

    @property
    def fingerprint(self) -> str:
        """Return a digest over the ledger, order included.

        Returns:
            The digest. Two sessions with the same actions in a different order did
            different things, and this distinguishes them.
        """
        return ordered_digest([entry.action_id for entry in self._entries])

    def append(
        self,
        *,
        kind: ActionKind,
        phase: AgentPhase,
        charter_id: str,
        actor: str = "",
        subject_id: str = "",
        detail: Mapping[str, Any] | None = None,
    ) -> AgentAction:
        """Record one action at the next ordinal.

        Args:
            kind: What was done.
            phase: The phase it happened in.
            charter_id: The bar it was taken under.
            actor: The agent's name.
            subject_id: What it was about.
            detail: Anything else.

        Returns:
            The recorded action.
        """
        action = AgentAction(
            session_id=self.session_id,
            kind=kind,
            phase=phase,
            ordinal=len(self._entries),
            charter_id=charter_id,
            subject_id=subject_id,
            detail=dict(detail or {}),
            actor=actor,
        )
        self._entries.append(action)
        return action

    def count_of(self, kind: ActionKind) -> int:
        """Return how many actions of a kind the ledger holds.

        Args:
            kind: The kind to count.

        Returns:
            The count. Reporting, not ranking.
        """
        return sum(1 for entry in self._entries if entry.kind is kind)

    def of_kind(self, kind: ActionKind) -> tuple[AgentAction, ...]:
        """Return every action of a kind, in order.

        Args:
            kind: The kind to select.

        Returns:
            The matching actions.
        """
        return tuple(entry for entry in self._entries if entry.kind is kind)

    def charters_seen(self) -> tuple[str, ...]:
        """Return every charter identifier this ledger's actions were taken under.

        Returns:
            The distinct ``ac-`` identifiers, in first-seen order.

            **More than one means the bar was replaced mid-session**, which a
            reader should be able to see without reconstructing anything. It cannot
            mean the bar was edited: editing is not something this package can do.
        """
        seen: list[str] = []
        for entry in self._entries:
            if entry.charter_id not in seen:
                seen.append(entry.charter_id)
        return tuple(seen)

    def as_payload(self) -> dict[str, Any]:
        """Return the canonical mapping a document stores.

        Returns:
            The session, the fingerprint and every entry in order.
        """
        return {
            "entries": [entry.as_payload() for entry in self._entries],
            "fingerprint": self.fingerprint,
            "session_id": self.session_id,
        }
