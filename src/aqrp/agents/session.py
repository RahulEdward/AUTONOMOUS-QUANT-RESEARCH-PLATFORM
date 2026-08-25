"""The research loop, as a state machine the caller steps.

**There is no ``while True`` in this package.** :class:`AgentSession` advances one
phase per call to :meth:`AgentSession.advance`, and the caller decides whether to
call it again. That is the difference between an agent you can inspect between steps,
checkpoint, cancel at a known point and resume, and a process somebody has to kill.

The cycle is ``PROPOSE`` → ``DESIGN`` → ``RUN`` → ``INTERPRET`` → ``RECORD`` and back
to ``PROPOSE``. It has no branch: an agent that could skip from ``INTERPRET``
straight to ``RUN`` would be re-running a study with the result already in hand.

**Exhaustion is recorded, not raised.** Running out of proposals, attempts or space
moves the session to :attr:`~aqrp.agents.enums.AgentRunState.EXHAUSTED` with a
:class:`~aqrp.agents.enums.TerminationReason`, exactly as Module 023 records budget
exhaustion. A session that stopped because it had done what it was funded to do has
not failed, and a stack trace would say it had.

**Every ending but a completed one carries a reason**, and no terminal state is ever
left. Both rules are Module 023's, and they are here for the same argument: an
ending nobody explained is indistinguishable later from an ending nobody noticed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.agents.action import AgentActionLedger
from aqrp.agents.enums import (
    ActionKind,
    AgentPhase,
    AgentRunState,
    ProposalStatus,
    TerminationReason,
)
from aqrp.agents.errors import AgentBudgetError, AgentStateError
from aqrp.agents.guard import check_attempts_remaining, check_trial_count_reported
from aqrp.agents.identity import agent_identity, session_identity
from aqrp.agents.proposal import ProposalLedger

if TYPE_CHECKING:
    from collections.abc import Sequence

    from aqrp.agents.charter import AgentCharter
    from aqrp.agents.hypothesis import Hypothesis
    from aqrp.agents.proposal import Proposal

__all__ = ["AgentSession"]


@dataclass(slots=True)
class AgentSession:
    """One agent, one charter, one question, stepped one phase at a time.

    Attributes:
        agent_name: What the agent is called.
        charter: The bar it operates under. Frozen, and never edited here.
        strategy_name: The name of the proposal strategy in use, folded into the
            agent identity so two agents differing only in how they propose are two
            agents.

    Example:
        >>> from aqrp.agents.charter import (
        ...     AgentCharter,
        ...     SuccessCriterion,
        ...     ValidationRequirement,
        ... )
        >>> from aqrp.agents.enums import HypothesisKind
        >>> from aqrp.agents.hypothesis import Hypothesis
        >>> charter = AgentCharter(
        ...     objective="does the gap effect survive costs",
        ...     objective_key="gap",
        ...     validation_requirements=(ValidationRequirement(key="validation.no_lookahead"),),
        ...     success_criterion=SuccessCriterion(
        ...         metric_key="statistics.sharpe", comparison=">=", threshold=0.5
        ...     ),
        ...     max_proposals=3,
        ...     max_attempts_per_hypothesis=1,
        ... )
        >>> session = AgentSession(
        ...     agent_name="gap-hunter", charter=charter, strategy_name="enumerate"
        ... )
        >>> session.state
        <AgentRunState.CREATED: 'created'>
        >>> session.start()
        >>> session.phase
        <AgentPhase.PROPOSE: 'propose'>
        >>> proposal = session.propose(
        ...     Hypothesis(
        ...         kind=HypothesisKind.EFFECT_EXISTS,
        ...         statement="the gap effect survives costs",
        ...         metric_key="statistics.sharpe",
        ...     )
        ... )
        >>> session.trial_count
        1
    """

    agent_name: str
    charter: AgentCharter
    strategy_name: str = "enumerate"
    state: AgentRunState = AgentRunState.CREATED
    phase: AgentPhase = AgentPhase.PROPOSE
    termination_reason: TerminationReason | None = None
    termination_detail: str = ""
    cycles_completed: int = 0
    _proposals: ProposalLedger = field(init=False, repr=False)
    _actions: AgentActionLedger = field(init=False, repr=False)

    def __post_init__(self) -> None:
        """Build the two ledgers against this session's own identity."""
        self._proposals = ProposalLedger(session_id=self.session_id)
        self._actions = AgentActionLedger(session_id=self.session_id)

    # ---- identity ----------------------------------------------------------

    @property
    def agent_id(self) -> str:
        """Return this agent's identifier.

        Returns:
            The identifier under the ``ag-`` prefix, with the charter folded in - so
            "the same agent under a weaker charter" is not expressible.
        """
        return agent_identity(
            name=self.agent_name,
            charter_id=self.charter.charter_id,
            strategy=self.strategy_name,
        )

    @property
    def session_id(self) -> str:
        """Return this session's identifier.

        Returns:
            The identifier under the ``as-`` prefix. **No clock**: a session replayed
            from the same stores under the same charter carries the same identifier,
            which is what makes a replay comparable to the original rather than
            merely similar to it.
        """
        return session_identity(
            agent_id=self.agent_id,
            charter_id=self.charter.charter_id,
            objective_key=self.charter.objective_key,
        )

    # ---- ledgers -----------------------------------------------------------

    @property
    def proposals(self) -> ProposalLedger:
        """Return the proposal ledger.

        Returns:
            The ledger, which is append-only and counts discards.
        """
        return self._proposals

    @property
    def actions(self) -> AgentActionLedger:
        """Return the action ledger.

        Returns:
            The ledger, which is append-only and records refusals.
        """
        return self._actions

    @property
    def trial_count(self) -> int:
        """Return how many hypotheses this session has tried.

        Returns:
            The proposal ledger's count, **discards included**. The number that goes
            to whoever corrects for multiple testing.
        """
        return self._proposals.trial_count

    @property
    def proposals_remaining(self) -> int:
        """Return how many more proposals the charter permits.

        Returns:
            The charter's ``max_proposals`` less what has been proposed, floored at
            zero.
        """
        return max(0, self.charter.max_proposals - len(self._proposals))

    # ---- lifecycle ---------------------------------------------------------

    def start(self) -> None:
        """Move the session from ``CREATED`` to ``RUNNING``.

        Raises:
            AgentStateError: If the session is not ``CREATED``. Starting a running
                session twice, or restarting a terminated one, are both transitions
                the machine does not have - and the second is how a terminated
                session would quietly resume under a bar somebody had since
                replaced.
        """
        if self.state is not AgentRunState.CREATED:
            message = "only a created session can be started"
            raise AgentStateError(
                message, context={"state": self.state.value, "session_id": self.session_id}
            )
        self.state = AgentRunState.RUNNING
        self.phase = AgentPhase.PROPOSE

    def _require_running(self) -> None:
        """Refuse work on a session that is not running.

        Raises:
            AgentBudgetError: If the session has terminated.
            AgentStateError: If it has not been started.
        """
        if self.state.is_terminal:
            message = "a terminated session cannot do more work"
            raise AgentBudgetError(
                message,
                context={
                    "state": self.state.value,
                    "reason": self.termination_reason.value if self.termination_reason else "",
                    "session_id": self.session_id,
                },
            )
        if self.state is not AgentRunState.RUNNING:
            message = "the session has not been started"
            raise AgentStateError(
                message, context={"state": self.state.value, "session_id": self.session_id}
            )

    def advance(self, to: AgentPhase) -> None:
        """Move to the next phase of the cycle.

        Args:
            to: The phase to move to.

        Raises:
            AgentStateError: If the transition is not in
                :meth:`~aqrp.agents.enums.AgentPhase.can_precede`.
            AgentBudgetError: If the session has terminated.

        Note:
            Completing a cycle - moving from ``RECORD`` back to ``PROPOSE`` -
            increments :attr:`cycles_completed`.
        """
        self._require_running()
        if not self.phase.can_precede(to):
            message = "the agent cycle has no such transition"
            raise AgentStateError(
                message,
                context={
                    "from": self.phase.value,
                    "to": to.value,
                    "session_id": self.session_id,
                },
            )
        if self.phase is AgentPhase.RECORD and to is AgentPhase.PROPOSE:
            self.cycles_completed += 1
        self.phase = to

    def terminate(self, reason: TerminationReason, *, detail: str = "") -> None:
        """End the session, recording why.

        Args:
            reason: Why it stopped.
            detail: Anything else a reader needs.

        Raises:
            AgentStateError: If the session has already terminated. **No terminal
                state is ever left**, and that includes being re-terminated with a
                different reason - which would let a cancelled session be recorded
                afterwards as a completed one.
        """
        if self.state.is_terminal:
            message = "a terminated session cannot be terminated again"
            raise AgentStateError(
                message,
                context={
                    "state": self.state.value,
                    "existing_reason": self.termination_reason.value
                    if self.termination_reason
                    else "",
                    "proposed_reason": reason.value,
                },
            )
        mapping = {
            TerminationReason.STOPPING_RULE_MET: AgentRunState.COMPLETED,
            TerminationReason.PROPOSALS_EXHAUSTED: AgentRunState.EXHAUSTED,
            TerminationReason.ATTEMPTS_EXHAUSTED: AgentRunState.EXHAUSTED,
            TerminationReason.SPACE_EXHAUSTED: AgentRunState.EXHAUSTED,
            TerminationReason.BUDGET_EXHAUSTED: AgentRunState.EXHAUSTED,
            TerminationReason.CANCELLED: AgentRunState.CANCELLED,
            TerminationReason.ERROR: AgentRunState.FAILED,
        }
        self.state = mapping[reason]
        self.termination_reason = reason
        self.termination_detail = detail

    def abandon_cycle(self, *, reason: str) -> None:
        """Return to ``PROPOSE`` without completing the cycle.

        Args:
            reason: Why the cycle was abandoned. Required.

        Raises:
            AgentStateError: If the session is past ``DESIGN``, or if no reason is
                given.

        Note:
            **Permitted only from ``PROPOSE`` or ``DESIGN``** - that is, only before
            a plan was submitted. Once a study has been handed to the orchestrator
            it must be interpreted and recorded, and abandoning after that point is
            precisely how a loop comes to report only its favourable studies: every
            run is honest, every record is real, and the ones that went the wrong
            way are simply missing.

            The ordinary use is a design the charter refused. That cycle produced
            no result, so nothing is being hidden by returning to ``PROPOSE`` - and
            the refusal is already in the action ledger.
        """
        self._require_running()
        if not reason.strip():
            message = "abandoning a cycle needs a recorded reason"
            raise AgentStateError(message, context={"session_id": self.session_id})
        if self.phase not in {AgentPhase.PROPOSE, AgentPhase.DESIGN}:
            message = "a submitted study must be interpreted and recorded"
            raise AgentStateError(
                message,
                context={
                    "phase": self.phase.value,
                    "session_id": self.session_id,
                    "why": (
                        "abandoning after submission is how a loop reports only its "
                        "favourable studies"
                    ),
                },
            )
        self.phase = AgentPhase.PROPOSE

    def cancel(self, *, detail: str) -> None:
        """Stop the session at the caller's request.

        Args:
            detail: Why. Required - a cancellation nobody explained reads later as
                a crash.

        Raises:
            AgentStateError: If already terminated, or if no detail is given.
        """
        if not detail.strip():
            message = "cancelling a session needs a recorded reason"
            raise AgentStateError(message, context={"session_id": self.session_id})
        self.terminate(TerminationReason.CANCELLED, detail=detail)

    # ---- the cycle ---------------------------------------------------------

    def propose(self, hypothesis: Hypothesis) -> Proposal:
        """Record a proposed hypothesis.

        Args:
            hypothesis: What is proposed.

        Returns:
            The recorded proposal.

        Raises:
            AgentStateError: If the session is not in ``PROPOSE``, or the charter
                does not permit this hypothesis kind.
            AgentBudgetError: If the session has terminated.

        Note:
            Proposing beyond the charter's ``max_proposals`` does **not** raise. It
            terminates the session as ``PROPOSALS_EXHAUSTED`` and refuses the
            proposal - the caller checks :attr:`proposals_remaining` before calling,
            and a caller who did not gets a recorded ending rather than a traceback.
        """
        self._require_running()
        self._require_phase(AgentPhase.PROPOSE)
        if not self.charter.permits_kind(hypothesis.kind):
            message = "this charter does not permit that kind of hypothesis"
            raise AgentStateError(
                message,
                context={
                    "kind": hypothesis.kind.value,
                    "permitted": [k.value for k in self.charter.permitted_hypothesis_kinds],
                    "charter_id": self.charter.charter_id,
                },
            )
        if self.proposals_remaining == 0:
            self.terminate(
                TerminationReason.PROPOSALS_EXHAUSTED,
                detail=f"charter permits {self.charter.max_proposals} proposals",
            )
            message = "the charter's proposal limit is spent"
            raise AgentBudgetError(
                message,
                context={
                    "max_proposals": self.charter.max_proposals,
                    "session_id": self.session_id,
                },
            )
        proposal = self._proposals.append(hypothesis)
        self._record(ActionKind.PROPOSED, subject_id=proposal.proposal_id)
        return proposal

    def discard(self, proposal: Proposal, *, reason: str) -> Proposal:
        """Set a proposal aside without running it, and keep counting it.

        Args:
            proposal: What to discard.
            reason: Why. Required.

        Returns:
            The updated proposal.

        Note:
            **The trial count does not change.** A proposal the agent generated and
            set aside still consumed a look at the data. This method exists so that
            discarding is an explicit, reasoned, recorded act rather than the
            absence of one.
        """
        self._require_running()
        updated = self._proposals.update(
            proposal.proposal_id, ProposalStatus.DISCARDED, reason=reason
        )
        self._record(
            ActionKind.DISCARDED,
            subject_id=updated.proposal_id,
            detail={"reason": reason},
        )
        return updated

    def select(self, proposal: Proposal) -> Proposal:
        """Choose a proposal to pursue this cycle.

        Args:
            proposal: What to pursue.

        Returns:
            The updated proposal.

        Raises:
            AgentStateError: If the session is not in ``PROPOSE``.
        """
        self._require_running()
        self._require_phase(AgentPhase.PROPOSE)
        updated = self._proposals.update(proposal.proposal_id, ProposalStatus.SELECTED)
        self._record(ActionKind.SELECTED, subject_id=updated.proposal_id)
        return updated

    def record_design(self, proposal: Proposal, *, plan_fingerprint: str) -> None:
        """Record that a plan was built and passed the charter check.

        Args:
            proposal: What the plan is for.
            plan_fingerprint: The plan's identifier, from Module 023.

        Raises:
            AgentStateError: If the session is not in ``DESIGN``.

        Note:
            This is called **after** :func:`~aqrp.agents.guard.check_plan_honours_charter`
            has passed. The refusal path is :meth:`record_refusal`, which exists so
            that being stopped leaves a record.
        """
        self._require_running()
        self._require_phase(AgentPhase.DESIGN)
        self._record(
            ActionKind.DESIGNED,
            subject_id=proposal.proposal_id,
            detail={"plan_fingerprint": plan_fingerprint},
        )

    def record_refusal(self, proposal: Proposal, *, why: str) -> Proposal:
        """Record that a design was refused, and block the proposal.

        Args:
            proposal: What was being designed.
            why: The refusal, normally the message from a
                :class:`~aqrp.agents.errors.BarLoweredError`.

        Returns:
            The proposal, now ``BLOCKED``.

        Note:
            **An agent that tried to lower the bar and was stopped must be visible
            in the record.** This is the method that makes it so, and it is why
            :class:`~aqrp.agents.enums.ActionKind` has a ``REFUSED`` member at all.
        """
        self._require_running()
        updated = self._proposals.update(proposal.proposal_id, ProposalStatus.BLOCKED, reason=why)
        self._record(ActionKind.REFUSED, subject_id=updated.proposal_id, detail={"why": why})
        return updated

    def record_submission(self, proposal: Proposal, *, run_id: str) -> Proposal:
        """Record that a plan was handed to the orchestrator, and count the attempt.

        Args:
            proposal: What was submitted.
            run_id: Module 023's ``rr-`` run identifier.

        Returns:
            The updated proposal, with one more attempt recorded.

        Raises:
            AgentStateError: If the session is not in ``RUN``.

        Note:
            The attempt is counted **here**, at submission, rather than when a
            result arrives. A study that was submitted and crashed still consumed an
            attempt, and counting on success would let a loop retry indefinitely as
            long as it kept failing.
        """
        self._require_running()
        self._require_phase(AgentPhase.RUN)
        updated = self._proposals.update(
            proposal.proposal_id, ProposalStatus.RUN, record_attempt=True
        )
        self._record(
            ActionKind.SUBMITTED, subject_id=updated.proposal_id, detail={"run_id": run_id}
        )
        return updated

    def record_interpretation(self, proposal: Proposal, *, interpretation_id: str) -> None:
        """Record that a result was read against the declared criterion.

        Args:
            proposal: What was interpreted.
            interpretation_id: The ``ai-`` identifier.

        Raises:
            AgentStateError: If the session is not in ``INTERPRET``.
        """
        self._require_running()
        self._require_phase(AgentPhase.INTERPRET)
        self._record(
            ActionKind.INTERPRETED,
            subject_id=proposal.proposal_id,
            detail={"interpretation_id": interpretation_id},
        )

    def record_written(self, *, reported_trials: int, targets: Sequence[str]) -> None:
        """Record that findings were written out, with the trial count.

        Args:
            reported_trials: The trial count being reported alongside the finding.
            targets: What was written - memory version identifiers, knowledge item
                identifiers.

        Raises:
            HiddenSearchError: If the reported count is below what this session
                actually proposed. **The last gate before a finding leaves the
                module.**
            AgentStateError: If the session is not in ``RECORD``.
        """
        self._require_running()
        self._require_phase(AgentPhase.RECORD)
        check_trial_count_reported(reported=reported_trials, ledger=self._proposals)
        self._record(
            ActionKind.RECORDED,
            detail={"reported_trials": reported_trials, "targets": list(targets)},
        )

    def may_attempt(self, hypothesis_id: str) -> bool:
        """Return whether a hypothesis may be run again under the charter.

        Args:
            hypothesis_id: The ``ah-`` identifier.

        Returns:
            Whether attempts remain. Returns rather than raises, because running out
            is an ending rather than an error.
        """
        return check_attempts_remaining(
            hypothesis_id=hypothesis_id, ledger=self._proposals, charter=self.charter
        )

    # ---- internals ---------------------------------------------------------

    def _require_phase(self, expected: AgentPhase) -> None:
        """Refuse an action taken in the wrong phase.

        Args:
            expected: The phase this action belongs to.

        Raises:
            AgentStateError: If the session is elsewhere.
        """
        if self.phase is not expected:
            message = "that action belongs to a different phase of the cycle"
            raise AgentStateError(
                message,
                context={
                    "phase": self.phase.value,
                    "expected": expected.value,
                    "session_id": self.session_id,
                },
            )

    def _record(
        self,
        kind: ActionKind,
        *,
        subject_id: str = "",
        detail: dict[str, Any] | None = None,
    ) -> None:
        """Append one action to the ledger under the current charter and phase.

        Args:
            kind: What was done.
            subject_id: What it was about.
            detail: Anything else.
        """
        self._actions.append(
            kind=kind,
            phase=self.phase,
            charter_id=self.charter.charter_id,
            actor=self.agent_name,
            subject_id=subject_id,
            detail=detail or {},
        )

    def summary(self) -> dict[str, Any]:
        """Return a canonical summary of the session.

        Returns:
            Identities, state, the termination reason, the counts and both ledger
            fingerprints. **The trial count and the refusal count are both in it**,
            because a session that proposed forty and was refused nine times is a
            different object from one that proposed three and sailed through, and a
            summary that reported only the findings would make them look alike.
        """
        return {
            "action_fingerprint": self._actions.fingerprint,
            "agent_id": self.agent_id,
            "agent_name": self.agent_name,
            "charter_id": self.charter.charter_id,
            "charters_seen": list(self._actions.charters_seen()),
            "cycles_completed": self.cycles_completed,
            "objective": self.charter.objective,
            "phase": self.phase.value,
            "proposal_fingerprint": self._proposals.fingerprint,
            "refusals": self._actions.count_of(ActionKind.REFUSED),
            "session_id": self.session_id,
            "state": self.state.value,
            "termination_detail": self.termination_detail,
            "termination_reason": (
                self.termination_reason.value if self.termination_reason else ""
            ),
            "trial_count": self.trial_count,
        }
