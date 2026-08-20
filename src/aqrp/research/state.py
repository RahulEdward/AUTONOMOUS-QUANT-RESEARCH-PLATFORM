"""Which states a run and a stage may move between, and the record of every move.

Two total transition tables and one frozen transition record. Everything a run or a
stage does to its own state goes through :func:`check_transition`, which either
permits the move or raises with the permitted set in the error.

**The tables are total.** Every state names exactly what it may become, and the
terminal states name the empty tuple. There is no fall-through, no default and no
"anything is allowed from here", so a state that somebody adds without deciding what
it may become fails a lookup rather than quietly permitting everything.

**``COMPLETED`` is reachable only from ``RUNNING``.** For both tables. A stage that
was ``PENDING``, ``SKIPPED``, ``FAILED`` or ``CANCELLED`` can never become completed,
and neither can a run. This one rule is the whole defence against the most damaging
thing that can happen to an orchestrated study: work that broke, was re-recorded, and
now reads as though it worked. Every other invariant in this package is recoverable
by reading the record more carefully; this one is not, because the corrupted artefact
is byte-identical to a sound one.

**Nothing is reachable *from* a terminal state.** Not even to itself. A run that
ended cannot be re-ended, a stage that failed cannot fail again, and a retry is not a
transition at all - it is a new attempt with its own stage identity, which is why a
retried stage never overwrites the record of the attempt that failed.

**Every ending but ``COMPLETED`` carries a reason, and the requirement is enforced
here.** :func:`check_transition` refuses a move into a state whose
``requires_reason`` is set without one. An unexplained failure in a research archive
is indistinguishable from a lost result, and the distinction cannot be recovered
afterwards by anyone.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from aqrp.research.enums import ResearchRunState, StageState
from aqrp.research.errors import StateTransitionError
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = [
    "RUN_TRANSITIONS",
    "STAGE_TRANSITIONS",
    "StateTransition",
    "check_transition",
    "permitted_run_transitions",
    "permitted_stage_transitions",
]

#: What a run may become, from each state it can be in.
#:
#: ``CREATED`` goes only to ``VALIDATING`` or straight to ``FAILED`` - a run cannot
#: start without its plan having been checked. ``VALIDATING`` may refuse
#: (``FAILED``) or proceed, and may also be cancelled, because a caller who changed
#: their mind while a large plan was being checked should not have to wait for it.
#: ``PAUSED`` is the one stopped state with a way out.
RUN_TRANSITIONS: Final[Mapping[ResearchRunState, tuple[ResearchRunState, ...]]] = {
    ResearchRunState.CREATED: (
        ResearchRunState.VALIDATING,
        ResearchRunState.CANCELLED,
        ResearchRunState.FAILED,
    ),
    ResearchRunState.VALIDATING: (
        ResearchRunState.RUNNING,
        ResearchRunState.FAILED,
        ResearchRunState.CANCELLED,
    ),
    ResearchRunState.RUNNING: (
        ResearchRunState.PAUSED,
        ResearchRunState.COMPLETED,
        ResearchRunState.FAILED,
        ResearchRunState.PARTIAL,
        ResearchRunState.CANCELLED,
    ),
    ResearchRunState.PAUSED: (
        ResearchRunState.RUNNING,
        ResearchRunState.CANCELLED,
        ResearchRunState.PARTIAL,
    ),
    ResearchRunState.COMPLETED: (),
    ResearchRunState.FAILED: (),
    ResearchRunState.PARTIAL: (),
    ResearchRunState.CANCELLED: (),
}

#: What a stage may become, from each state it can be in.
#:
#: ``PENDING`` may go to ``READY`` when its dependencies complete, or straight to
#: ``SKIPPED`` when one of them does not. ``READY`` may still be skipped, because a
#: budget can run out between a stage becoming eligible and its being launched.
#: ``RUNNING`` may complete, fail or be cancelled, and may not be skipped: a stage
#: that has started has done work, and recording it as never launched would lose it.
STAGE_TRANSITIONS: Final[Mapping[StageState, tuple[StageState, ...]]] = {
    StageState.PENDING: (StageState.READY, StageState.SKIPPED, StageState.CANCELLED),
    StageState.READY: (StageState.RUNNING, StageState.SKIPPED, StageState.CANCELLED),
    StageState.RUNNING: (StageState.COMPLETED, StageState.FAILED, StageState.CANCELLED),
    StageState.COMPLETED: (),
    StageState.FAILED: (),
    StageState.SKIPPED: (),
    StageState.CANCELLED: (),
}


def permitted_run_transitions(state: ResearchRunState) -> tuple[ResearchRunState, ...]:
    """Return the states a run may move to.

    Args:
        state: Where the run is.

    Returns:
        The permitted destinations, empty for a terminal state.

    Example:
        >>> permitted_run_transitions(ResearchRunState.COMPLETED)
        ()
    """
    return RUN_TRANSITIONS[state]


def permitted_stage_transitions(state: StageState) -> tuple[StageState, ...]:
    """Return the states a stage may move to.

    Args:
        state: Where the stage is.

    Returns:
        The permitted destinations, empty for a terminal state.

    Example:
        >>> [item.value for item in permitted_stage_transitions(StageState.READY)]
        ['running', 'skipped', 'cancelled']
    """
    return STAGE_TRANSITIONS[state]


def check_transition(
    current: ResearchRunState | StageState,
    requested: ResearchRunState | StageState,
    *,
    reason: str = "",
    subject: str = "",
) -> None:
    """Refuse a transition the table does not permit.

    Args:
        current: Where the subject is.
        requested: Where it is being asked to go.
        reason: Why. Required when the destination's ``requires_reason`` is set.
        subject: What is moving - a run identifier, a step name - for the message.

    Raises:
        StateTransitionError: If the move is not in the table, if the two states are
            of different kinds, or if a destination that requires an explanation
            carries none.

    Example:
        >>> check_transition(StageState.READY, StageState.RUNNING)
        >>> check_transition(StageState.FAILED, StageState.COMPLETED)
        Traceback (most recent call last):
        ...
        aqrp.research.errors.StateTransitionError: a failed stage never becomes completed...
    """
    if isinstance(current, ResearchRunState) != isinstance(requested, ResearchRunState):
        message = "a run state and a stage state are not comparable"
        raise StateTransitionError(
            message,
            context={"current": str(current), "requested": str(requested), "subject": subject},
        )
    permitted: tuple[Any, ...] = (
        RUN_TRANSITIONS[current]
        if isinstance(current, ResearchRunState)
        else STAGE_TRANSITIONS[current]
    )
    if requested not in permitted:
        message = (
            "a failed stage never becomes completed, and no terminal state is ever left"
            if requested in {ResearchRunState.COMPLETED, StageState.COMPLETED}
            else "that transition is not in the table"
        )
        raise StateTransitionError(
            message,
            context={
                "current": current.value,
                "permitted": [item.value for item in permitted],
                "requested": requested.value,
                "subject": subject,
            },
        )
    if requested.requires_reason and not reason.strip():
        message = "a transition into this state must record why"
        raise StateTransitionError(
            message,
            context={"requested": requested.value, "subject": subject},
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class StateTransition:
    """One recorded move between states.

    Attributes:
        from_state: Where the subject was.
        to_state: Where it went.
        reason: Why, when the destination required an explanation.
        at: When, as an ISO-8601 instant. Metadata: recorded so a reader can see how
            long a run sat in a state, and excluded from :meth:`fingerprint` so that
            two identical runs on two machines produce identical histories.
        detail: Structured detail - the exhausted budget dimension, the step that
            failed, the condition that fired.

    Example:
        >>> move = StateTransition(
        ...     from_state=StageState.READY.value, to_state=StageState.RUNNING.value
        ... )
        >>> move.fingerprint() == move.fingerprint()
        True
    """

    from_state: str
    to_state: str
    reason: str = ""
    at: str = ""
    detail: Mapping[str, Any] | None = None

    def fingerprint(self) -> str:
        """Return the digest of the move, excluding the clock.

        Returns:
            The digest over the two states, the reason and the detail. The instant is
            excluded, because when a run happened is not part of what it did.
        """
        return hash_value(
            {
                "detail": dict(self.detail or {}),
                "from": self.from_state,
                "kind": "research-transition",
                "reason": self.reason,
                "to": self.to_state,
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view."""
        return {
            "at": self.at,
            "detail": dict(self.detail or {}),
            "from": self.from_state,
            "reason": self.reason,
            "to": self.to_state,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> StateTransition:
        """Rebuild a transition from its document.

        Args:
            payload: A document produced by :meth:`describe`.

        Returns:
            The transition.
        """
        return cls(
            from_state=str(payload.get("from", "")),
            to_state=str(payload.get("to", "")),
            reason=str(payload.get("reason", "")),
            at=str(payload.get("at", "")),
            detail=dict(payload.get("detail", {})),
        )

    def __str__(self) -> str:
        """Render the move as one operator-readable line."""
        suffix = f" - {self.reason}" if self.reason else ""
        stamp = f" @ {self.at}" if self.at else ""
        return f"{self.from_state} -> {self.to_state}{suffix}{stamp}"
