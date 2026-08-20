"""The states a run may be in, and the only moves between them.

This is the smallest file in the module and the one that does the most work. Its
whole purpose is to make one thing impossible: a run that failed, or was refused,
or produced half its outputs, later reading as if it had completed.

**The table is total and it is data.** Every state names exactly what it may
become. ``CREATED`` may start, be cancelled, or be found invalid. ``RUNNING`` may
end in any of the five endings. The five endings name nothing at all, so a
terminal run is terminal - there is no ``reopen``, no ``force``, and no keyword
argument that turns one on.

**``COMPLETED`` is reachable from ``RUNNING`` and from nowhere else.** Not from
``FAILED`` after a retry, not from ``PARTIAL`` after the rest arrived, not from
``INVALID`` after the inputs were fixed. Each of those is a *new run*, with its own
identifier derived from its own attempt ordinal, and the archive holds both. That
is the difference between an archive that records what happened and one that
records what somebody would prefer had happened.

**Every ending but ``COMPLETED`` must carry a reason.** Enforced here, at the
transition, rather than checked later: an unexplained failure is indistinguishable
from a lost result, and by the time anybody notices, the person who knew is gone.

**Every transition is recorded, including the refused ones.** A refusal raises
:class:`~aqrp.experiments.errors.LifecycleTransitionError` and changes nothing; the
history holds only what actually happened, in order, each entry with its reason,
its actor and its timestamp.

**Timestamps are metadata.** They are on every transition and inside no
fingerprint, so two runs that moved through the same states a year apart have the
same lifecycle fingerprint.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final

from aqrp.experiments.enums import RunState
from aqrp.experiments.errors import ExperimentSpecError, LifecycleTransitionError
from aqrp.experiments.identity import canonical_payload
from aqrp.experiments.provenance import Actor
from aqrp.experiments.serialization import (
    field_mapping,
    field_str,
    sorted_mapping,
    stamp,
    timestamp_from_text,
    timestamp_to_text,
)
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

__all__ = ["TRANSITIONS", "LifecycleTransition", "RunLifecycle", "permitted_transitions"]

#: The complete transition table. A state absent from a value set cannot be
#: reached from that key, ever, by any code path in this package.
TRANSITIONS: Final[Mapping[RunState, frozenset[RunState]]] = {
    RunState.CREATED: frozenset({RunState.RUNNING, RunState.CANCELLED, RunState.INVALID}),
    RunState.RUNNING: frozenset(
        {
            RunState.COMPLETED,
            RunState.FAILED,
            RunState.INVALID,
            RunState.CANCELLED,
            RunState.PARTIAL,
        }
    ),
    RunState.COMPLETED: frozenset(),
    RunState.FAILED: frozenset(),
    RunState.INVALID: frozenset(),
    RunState.CANCELLED: frozenset(),
    RunState.PARTIAL: frozenset(),
}


def permitted_transitions(state: RunState) -> tuple[RunState, ...]:
    """Return the states a run in this state may move to.

    Args:
        state: The current state.

    Returns:
        The permitted destinations, in the vocabulary's declaration order so that
        two callers rendering them produce the same list. Empty for every terminal
        state.

    Example:
        >>> permitted_transitions(RunState.COMPLETED)
        ()
        >>> RunState.COMPLETED in permitted_transitions(RunState.FAILED)
        False
    """
    allowed = TRANSITIONS[state]
    return tuple(item for item in RunState if item in allowed)


@dataclass(frozen=True, slots=True, kw_only=True)
class LifecycleTransition:
    """One recorded move between states.

    Attributes:
        from_state: Where the run was.
        to_state: Where it went.
        reason: Why. Required for every ending but ``COMPLETED``.
        occurred_at: When, UTC. Metadata: excluded from :meth:`fingerprint` and
            from every identity derived from it.
        actor: Who or what caused it.
        metadata: Anything else structured worth keeping - an exit code, a
            scheduler job identifier, the stage that broke.

    Raises:
        ExperimentSpecError: If an ending that requires a reason has none.

    Example:
        >>> move = LifecycleTransition(
        ...     from_state=RunState.RUNNING, to_state=RunState.FAILED, reason="loader raised"
        ... )
        >>> str(move)
        'running -> failed: loader raised'
    """

    from_state: RunState
    to_state: RunState
    reason: str = ""
    occurred_at: datetime = field(default_factory=lambda: datetime.now(tz=UTC))
    actor: Actor = field(default_factory=Actor)
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Require an explanation for every ending but ``COMPLETED``.

        Raises:
            ExperimentSpecError: If the reason is missing where one is required, or
                the metadata is not canonically serialisable.
        """
        if self.to_state.requires_reason and not self.reason.strip():
            message = "a run that did not complete must record why"
            raise ExperimentSpecError(
                message,
                context={"to_state": self.to_state.value, "field": "reason"},
            )
        canonical_payload(dict(self.metadata), field="transition.metadata")

    def fingerprint(self) -> str:
        """Return the digest of this transition.

        Returns:
            A digest over the two states and the reason. The timestamp, the actor
            and the metadata are excluded: they describe the occasion, not the
            move, and a lifecycle that fingerprinted its clock could never be
            compared with another.
        """
        return hash_value(
            {
                "from": self.from_state.value,
                "to": self.to_state.value,
                "reason": self.reason,
            }
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
        return {
            "from_state": self.from_state.value,
            "to_state": self.to_state.value,
            "reason": self.reason,
            "occurred_at": timestamp_to_text(self.occurred_at),
            "actor": self.actor.to_dict(),
            "metadata": sorted_mapping(self.metadata),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> LifecycleTransition:
        """Rebuild a transition from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed transition.

        Raises:
            ExperimentSpecError: If a state is not a member of the vocabulary.
        """
        return cls(
            from_state=_state(field_str(payload, "from_state"), field="from_state"),
            to_state=_state(field_str(payload, "to_state"), field="to_state"),
            reason=field_str(payload, "reason"),
            occurred_at=timestamp_from_text(
                field_str(payload, "occurred_at", default=_EPOCH_TEXT),
                field="transition.occurred_at",
            ),
            actor=Actor.from_dict(field_mapping(payload, "actor")),
            metadata=field_mapping(payload, "metadata"),
        )

    def describe(self) -> dict[str, Any]:
        """Return the transition as a JSON-ready mapping."""
        return {**self.to_dict(), "fingerprint": self.fingerprint()}

    def __str__(self) -> str:
        """Return a compact human rendering."""
        suffix = f": {self.reason}" if self.reason else ""
        return f"{self.from_state.value} -> {self.to_state.value}{suffix}"


@dataclass(frozen=True, slots=True, kw_only=True)
class RunLifecycle:
    """A run's state and the complete history of how it got there.

    Immutable. Every move returns a new lifecycle carrying one more transition;
    the previous value is unchanged and still valid, which is what makes the
    history append-only by construction rather than by discipline.

    Attributes:
        state: Where the run is now.
        history: Every transition, oldest first.

    Example:
        >>> life = RunLifecycle()
        >>> life.state
        <RunState.CREATED: 'created'>
        >>> running = life.start()
        >>> done = running.complete()
        >>> done.state.is_complete, len(done.history)
        (True, 2)
        >>> life.state  # the original is untouched
        <RunState.CREATED: 'created'>
    """

    state: RunState = RunState.CREATED
    history: tuple[LifecycleTransition, ...] = ()

    @property
    def is_terminal(self) -> bool:
        """Return whether the run will not move again."""
        return self.state.is_terminal

    def permitted(self) -> tuple[RunState, ...]:
        """Return the states this run may move to now."""
        return permitted_transitions(self.state)

    def transition_to(
        self,
        state: RunState,
        *,
        reason: str = "",
        actor: Actor | None = None,
        metadata: Mapping[str, Any] | None = None,
        moment: datetime | None = None,
    ) -> RunLifecycle:
        """Move to a new state, recording the move.

        Args:
            state: The destination.
            reason: Why. Required for every ending but ``COMPLETED``.
            actor: Who or what caused it.
            metadata: Anything else structured worth keeping.
            moment: When, UTC. Defaults to now. Injectable so that a caller with a
                frozen clock records a stable timestamp - and note that it changes
                no identifier either way.

        Returns:
            A new lifecycle in the destination state, with one more transition in
            its history.

        Raises:
            LifecycleTransitionError: If the table does not permit the move. The
                exception carries what *is* permitted, which for a terminal state
                is nothing.
            ExperimentSpecError: If an ending that requires a reason has none.
        """
        if state not in TRANSITIONS[self.state]:
            message = "that lifecycle transition is not permitted"
            raise LifecycleTransitionError(
                message,
                context={
                    "from_state": self.state.value,
                    "to_state": state.value,
                    "permitted": [item.value for item in self.permitted()],
                    "terminal": self.state.is_terminal,
                },
            )
        move = LifecycleTransition(
            from_state=self.state,
            to_state=state,
            reason=reason,
            occurred_at=moment or datetime.now(tz=UTC),
            actor=actor or Actor(),
            metadata=dict(metadata or {}),
        )
        return RunLifecycle(state=state, history=(*self.history, move))

    def start(self, **kwargs: Any) -> RunLifecycle:
        """Move ``CREATED -> RUNNING``.

        Args:
            **kwargs: Passed to :meth:`transition_to`.

        Returns:
            The running lifecycle.
        """
        return self.transition_to(RunState.RUNNING, **kwargs)

    def complete(self, **kwargs: Any) -> RunLifecycle:
        """Move ``RUNNING -> COMPLETED``.

        Args:
            **kwargs: Passed to :meth:`transition_to`.

        Returns:
            The completed lifecycle. Reachable only from ``RUNNING``; calling this
            on a failed run raises rather than repairing anything.
        """
        return self.transition_to(RunState.COMPLETED, **kwargs)

    def fail(self, reason: str, **kwargs: Any) -> RunLifecycle:
        """Move to ``FAILED``, with the reason it broke.

        Args:
            reason: What went wrong.
            **kwargs: Passed to :meth:`transition_to`.

        Returns:
            The failed lifecycle.
        """
        return self.transition_to(RunState.FAILED, reason=reason, **kwargs)

    def invalidate(self, reason: str, **kwargs: Any) -> RunLifecycle:
        """Move to ``INVALID``, with the reason it was refused.

        Args:
            reason: Why the run could not be accepted.
            **kwargs: Passed to :meth:`transition_to`.

        Returns:
            The invalidated lifecycle.
        """
        return self.transition_to(RunState.INVALID, reason=reason, **kwargs)

    def cancel(self, reason: str, **kwargs: Any) -> RunLifecycle:
        """Move to ``CANCELLED``, with the reason it was stopped.

        Args:
            reason: Why it was stopped.
            **kwargs: Passed to :meth:`transition_to`.

        Returns:
            The cancelled lifecycle.
        """
        return self.transition_to(RunState.CANCELLED, reason=reason, **kwargs)

    def partial(self, reason: str, **kwargs: Any) -> RunLifecycle:
        """Move to ``PARTIAL``, with the reason something is missing.

        Args:
            reason: What is missing, and why.
            **kwargs: Passed to :meth:`transition_to`.

        Returns:
            The partial lifecycle. Terminal, deliberately: whatever the run
            produced is recorded, and it is not recorded as complete.
        """
        return self.transition_to(RunState.PARTIAL, reason=reason, **kwargs)

    def fingerprint(self) -> str:
        """Return the digest of this lifecycle.

        Returns:
            A digest over the state and every transition's fingerprint. No
            timestamp reaches it.
        """
        return hash_value(
            {
                "state": self.state.value,
                "history": [move.fingerprint() for move in self.history],
            }
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
        return stamp(
            {
                "state": self.state.value,
                "history": [move.to_dict() for move in self.history],
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> RunLifecycle:
        """Rebuild a lifecycle from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed lifecycle, with its history in the order stored.
            Nothing is re-validated here: a stored history containing an
            impossible move is reported by
            :func:`~aqrp.experiments.integrity.verify_lifecycle`, not silently
            dropped on read.

        Raises:
            ExperimentSpecError: If the schema version or a state is unknown.
        """
        from aqrp.experiments.serialization import read_schema_version  # noqa: PLC0415

        read_schema_version(payload, record="lifecycle")
        history: Iterable[Any] = payload.get("history") or ()
        return cls(
            state=_state(field_str(payload, "state", default=RunState.CREATED.value)),
            history=tuple(LifecycleTransition.from_dict(item) for item in history),
        )

    def describe(self) -> dict[str, Any]:
        """Return the lifecycle as a JSON-ready mapping."""
        return {
            "state": self.state.value,
            "is_terminal": self.is_terminal,
            "permitted": [item.value for item in self.permitted()],
            "history": [move.describe() for move in self.history],
            "fingerprint": self.fingerprint(),
        }

    def lines(self) -> tuple[str, ...]:
        """Return the history as lines, for a terminal."""
        return (
            f"state {self.state.value}",
            *(f"  {timestamp_to_text(move.occurred_at)} {move}" for move in self.history),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.state.value} after {len(self.history)} transition(s)"


#: Used when a stored transition carries no timestamp. See the note in
#: :mod:`aqrp.experiments.provenance` for why this is the epoch and not now.
_EPOCH_TEXT: Final[str] = "1970-01-01T00:00:00+00:00"


def _state(value: str, *, field: str = "state") -> RunState:
    """Return a run state from its stored name.

    Args:
        value: The stored name.
        field: The field name, for the error message.

    Returns:
        The state.

    Raises:
        ExperimentSpecError: If the name is not a member of the vocabulary.
    """
    try:
        return RunState(value)
    except ValueError as exc:
        message = "stored run state is not a member of the vocabulary"
        raise ExperimentSpecError(
            message,
            context={
                "field": field,
                "value": value,
                "known": [item.value for item in RunState],
            },
            cause=exc,
        ) from exc
