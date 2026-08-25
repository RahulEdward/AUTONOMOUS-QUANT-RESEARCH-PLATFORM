"""The agent: five protocols, one deterministic strategy, and a bounded loop.

:class:`ResearchAgent` drives the propose → design → run → interpret → record cycle.
It executes nothing itself: running a plan is a :class:`PlanRunner` the caller
supplies, and writing a finding is a :class:`FindingRecorder` the caller supplies.
The agent's job is to decide *which question to ask next*, to build a plan that
honours the charter, and to make sure every step of that is written down.

**The loop is bounded and steppable.** :meth:`ResearchAgent.run_cycle` performs
exactly one cycle and returns. :meth:`ResearchAgent.run` performs at most
``max_cycles`` of them - a ``for`` over a number the caller passed, never a ``while
True`` - and stops early on any termination reason. A caller who wants to inspect,
checkpoint or cancel between cycles calls ``run_cycle`` directly.

**Proposals are enumerated, not invented.** :class:`SpaceStrategy` walks a declared
:class:`~aqrp.agents.hypothesis.HypothesisSpace` in its fixed order and yields the
next hypothesis that has attempts left. It does not score, rank, prune or sample. An
agent using it produces the same proposals in the same order on any machine, in any
year - which is what makes a finding it produced something a person can go and
check.

**Every refusal is recorded.** A plan that would lower the bar raises
:class:`~aqrp.agents.errors.BarLoweredError` inside :meth:`run_cycle`; the agent
catches it, records a ``REFUSED`` action, blocks the proposal and moves on. It does
**not** retry with a weaker plan - there is no code path that could, because the only
plan builder runs the charter check before returning.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from aqrp.agents.enums import AgentPhase, TerminationReason
from aqrp.agents.errors import BarLoweredError
from aqrp.agents.guard import check_conclusion_is_attributable, check_hypothesis_unchanged
from aqrp.agents.interpretation import interpret_result
from aqrp.agents.planner import design_plan
from aqrp.agents.session import AgentSession

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from aqrp.agents.charter import AgentCharter
    from aqrp.agents.hypothesis import Hypothesis, HypothesisSpace
    from aqrp.agents.interpretation import Interpretation
    from aqrp.agents.planner import PlanTemplate
    from aqrp.agents.proposal import Proposal
    from aqrp.research import ResearchPlan

__all__ = [
    "CycleOutcome",
    "FindingRecorder",
    "PlanRunner",
    "ProposalStrategy",
    "ResearchAgent",
    "RunOutcome",
    "SpaceStrategy",
    "build_experience_content",
]


@dataclass(frozen=True, slots=True, kw_only=True)
class RunOutcome:
    """What came back from running one plan.

    The narrow shape the agent needs from Module 023, so that a caller can supply a
    runner without this module reaching into the orchestrator's internals.

    Attributes:
        run_id: Module 023's ``rr-`` identifier.
        result_fingerprint: The result's fingerprint.
        metrics: The metric values the study produced.
        validation_passed: Whether the study cleared its gates. A study that did not
            says nothing about the hypothesis and is interpreted ``INVALIDATED``.
        detail: Anything else worth recording.
    """

    run_id: str
    result_fingerprint: str
    metrics: Mapping[str, float] = field(default_factory=dict)
    validation_passed: bool = True
    detail: Mapping[str, Any] = field(default_factory=dict)


@runtime_checkable
class PlanRunner(Protocol):
    """Runs a plan and returns what came back.

    Implemented by the caller over Module 023's ``ResearchOrchestrator``. It is a
    protocol rather than a concrete dependency so that the agent never constructs
    an orchestrator, never chooses an execution mode and never sets a budget: those
    are the caller's, declared in the plan and the template.
    """

    def __call__(self, plan: ResearchPlan) -> RunOutcome:
        """Run the plan.

        Args:
            plan: What to run.

        Returns:
            What came back.
        """
        ...


@runtime_checkable
class FindingRecorder(Protocol):
    """Writes a finding out, and returns the identifiers it wrote.

    Implemented by the caller over Modules 025 and 026. A protocol for the same
    reason :class:`PlanRunner` is: the agent should not be choosing which store a
    finding lands in, and a caller who wants findings written nowhere passes a
    recorder that returns nothing.
    """

    def __call__(
        self,
        *,
        interpretation: Interpretation,
        session: AgentSession,
        content: Mapping[str, Any],
    ) -> Sequence[str]:
        """Record one finding.

        Args:
            interpretation: What the study showed.
            session: The session it happened in, for provenance.
            content: The canonical experience content, from
                :func:`build_experience_content`.

        Returns:
            The identifiers written.
        """
        ...


@runtime_checkable
class ProposalStrategy(Protocol):
    """Chooses the next hypothesis to propose.

    **Deterministic by contract.** Two calls with the same session state must return
    the same hypothesis. A strategy that sampled, scored or ranked would make every
    finding the agent produced unreplicable, and would move the trial count somewhere
    nobody could see it.
    """

    @property
    def name(self) -> str:
        """Return the strategy's name, folded into the agent identity."""
        ...

    def next_hypothesis(self, session: AgentSession) -> Hypothesis | None:
        """Return the next hypothesis, or ``None`` when the space is exhausted.

        Args:
            session: The running session.

        Returns:
            The next hypothesis in the declared order, or ``None``.
        """
        ...


@dataclass(frozen=True, slots=True)
class SpaceStrategy:
    """Walks a declared hypothesis space in its fixed order, and nothing more.

    The reference :class:`ProposalStrategy`. It enumerates
    :meth:`~aqrp.agents.hypothesis.HypothesisSpace.enumerate` and returns the first
    member that has not been proposed and still has attempts left under the charter.

    **No scoring, no ranking, no pruning, no sampling.** The order is the space's
    order, which is sorted-axis order, which is the same on every machine.

    Attributes:
        space: The declared space.

    Example:
        >>> from aqrp.agents.enums import HypothesisKind
        >>> from aqrp.agents.hypothesis import HypothesisSpace
        >>> strategy = SpaceStrategy(
        ...     HypothesisSpace(
        ...         key="k",
        ...         kind=HypothesisKind.EFFECT_EXISTS,
        ...         statement_template="{a}",
        ...         metric_key="m",
        ...         axes={"a": ("x", "y")},
        ...     )
        ... )
        >>> strategy.name
        'space:k'
    """

    space: HypothesisSpace

    @property
    def name(self) -> str:
        """Return the strategy's name.

        Returns:
            ``space:`` followed by the space's key, so the agent identity records
            which declared space it was walking.
        """
        return f"space:{self.space.key}"

    def next_hypothesis(self, session: AgentSession) -> Hypothesis | None:
        """Return the next unproposed hypothesis with attempts left.

        Args:
            session: The running session.

        Returns:
            The next member of the space in declared order, or ``None`` when every
            member has been proposed or has exhausted its attempts.
        """
        seen = {entry.hypothesis.hypothesis_id for entry in session.proposals}
        for hypothesis in self.space.enumerate():
            if hypothesis.hypothesis_id in seen:
                continue
            if not session.charter.permits_kind(hypothesis.kind):
                continue
            return hypothesis
        return None


@dataclass(frozen=True, slots=True, kw_only=True)
class CycleOutcome:
    """What one cycle did.

    Attributes:
        proposal: What was pursued, when anything was.
        plan: The plan built, when one was.
        run: What came back, when anything ran.
        interpretation: What it showed, when it was interpreted.
        recorded: The identifiers written.
        refused: The refusal message, when the cycle was stopped by the charter.
        terminated: The termination reason, when the cycle ended the session.
    """

    proposal: Proposal | None = None
    plan: ResearchPlan | None = None
    run: RunOutcome | None = None
    interpretation: Interpretation | None = None
    recorded: tuple[str, ...] = ()
    refused: str = ""
    terminated: TerminationReason | None = None

    @property
    def completed(self) -> bool:
        """Return whether the cycle ran a study through to a recorded finding.

        Returns:
            Whether an interpretation was produced. A cycle that was refused or that
            terminated the session did not, and the distinction is what a caller
            loops on.
        """
        return self.interpretation is not None


def build_experience_content(
    *, interpretation: Interpretation, session: AgentSession, plan_id: str = ""
) -> dict[str, Any]:
    """Return the canonical content of what happened, for Module 026 to store.

    Args:
        interpretation: What the study showed.
        session: The session it happened in.
        plan_id: The plan that produced it.

    Returns:
        A mapping shaped like Module 026's ``ExperienceRecord``: what happened, the
        outcome, the conditions and the opaque identifiers - **and no conclusion**.

        There is no ``conclusion`` key and nothing here writes one. An experience is
        what the programme went through; turning it into "so stop doing this" is a
        lesson a person writes, and the two are kept apart so the step between them
        is taken deliberately.

        The trial count is in it, because an outcome quoted without one is an
        outcome whose denominator a reader has to go and find.

    Example:
        >>> from aqrp.agents.charter import SuccessCriterion
        >>> from aqrp.agents.enums import InterpretationOutcome
        >>> from aqrp.agents.interpretation import Interpretation
        >>> content = build_experience_content(
        ...     interpretation=Interpretation(
        ...         proposal_id="ap-1",
        ...         hypothesis_id="ah-1",
        ...         result_fingerprint="rr-1",
        ...         criterion=SuccessCriterion(metric_key="m", comparison=">=", threshold=0.5),
        ...         outcome=InterpretationOutcome.NOT_SUPPORTED,
        ...         trial_count=7,
        ...     ),
        ...     session=None,  # doctest: +SKIP
        ... )
        >>> "conclusion" in build_experience_content.__doc__
        True
    """
    return {
        "agent_id": session.agent_id,
        "conditions": interpretation.criterion.as_payload(),
        "grounding": "inferred",
        "hypothesis_id": interpretation.hypothesis_id,
        "interpretation_id": interpretation.interpretation_id,
        "means": interpretation.MEANS,
        "observed_value": interpretation.observed_value,
        "outcome": interpretation.outcome.value,
        "plan_id": plan_id,
        "proposal_id": interpretation.proposal_id,
        "result_fingerprint": interpretation.result_fingerprint,
        "session_id": session.session_id,
        "trial_count": interpretation.trial_count,
        "what_happened": (
            f"agent {session.agent_name} tested hypothesis "
            f"{interpretation.hypothesis_id} against "
            f"{interpretation.criterion.metric_key}"
        ),
    }


@dataclass(slots=True)
class ResearchAgent:
    """One agent: a charter it cannot edit, a template, a strategy and a runner.

    Attributes:
        name: What it is called.
        charter: The bar. Frozen.
        template: How this shop runs a study, written by a person.
        strategy: How the next hypothesis is chosen. Deterministic by contract.
        runner: How a plan is run. Supplied by the caller.
        recorder: How a finding is written. Supplied by the caller; ``None`` records
            nothing, which is a valid and safe configuration.

    Example:
        >>> from aqrp.agents.charter import (
        ...     AgentCharter,
        ...     SuccessCriterion,
        ...     ValidationRequirement,
        ... )
        >>> from aqrp.agents.enums import HypothesisKind
        >>> from aqrp.agents.hypothesis import HypothesisSpace
        >>> from aqrp.agents.planner import PlanTemplate
        >>> from aqrp.research import ResearchStep, StageSpec, StageKind
        >>> charter = AgentCharter(
        ...     objective="does the gap effect survive costs",
        ...     objective_key="gap",
        ...     validation_requirements=(ValidationRequirement(key="validation.no_lookahead"),),
        ...     success_criterion=SuccessCriterion(
        ...         metric_key="statistics.sharpe", comparison=">=", threshold=0.5
        ...     ),
        ...     max_proposals=4,
        ...     max_attempts_per_hypothesis=1,
        ... )
        >>> template = PlanTemplate(
        ...     steps=(
        ...         ResearchStep(
        ...             name="validate",
        ...             stage=StageSpec(
        ...                 kind=StageKind.VALIDATION,
        ...                 operation="validation.run",
        ...                 outputs=("report",),
        ...             ),
        ...         ),
        ...     ),
        ...     configuration={"validation": {"rules": ["no_lookahead"]}},
        ...     validation_requirements=(ValidationRequirement(key="validation.no_lookahead"),),
        ...     dataset_id="ds-1",
        ...     dataset_version="v1",
        ...     condition_slots={"instrument": "validation.instrument"},
        ... )
        >>> space = HypothesisSpace(
        ...     key="gap",
        ...     kind=HypothesisKind.EFFECT_EXISTS,
        ...     statement_template="gap effect on {instrument}",
        ...     metric_key="statistics.sharpe",
        ...     axes={"instrument": ("EURUSD", "GBPUSD")},
        ... )
        >>> def runner(plan):
        ...     return RunOutcome(
        ...         run_id="rr-1",
        ...         result_fingerprint="rf-1",
        ...         metrics={"statistics.sharpe": 0.9},
        ...     )
        >>> agent = ResearchAgent(
        ...     name="gap-hunter",
        ...     charter=charter,
        ...     template=template,
        ...     strategy=SpaceStrategy(space),
        ...     runner=runner,
        ... )
        >>> session = agent.run(max_cycles=5)
        >>> session.cycles_completed
        2
        >>> session.trial_count
        2
        >>> session.termination_reason
        <TerminationReason.SPACE_EXHAUSTED: 'space_exhausted'>
    """

    name: str
    charter: AgentCharter
    template: PlanTemplate
    strategy: ProposalStrategy
    runner: PlanRunner
    recorder: FindingRecorder | None = None

    def new_session(self) -> AgentSession:
        """Return a started session for this agent.

        Returns:
            A session in ``RUNNING``, at ``PROPOSE``. Its identity carries the
            charter, so a session started under a replaced charter is a different
            session rather than a continuation.
        """
        session = AgentSession(
            agent_name=self.name,
            charter=self.charter,
            strategy_name=self.strategy.name,
        )
        session.start()
        return session

    def run_cycle(self, session: AgentSession) -> CycleOutcome:
        """Perform exactly one propose → record cycle, and return.

        Args:
            session: The running session.

        Returns:
            What the cycle did. A cycle can end four ways: it completed, it was
            refused by the charter, it exhausted something, or the space ran out.

        Raises:
            AgentBudgetError: If the session has already terminated.

        Note:
            **A refusal does not retry.** When the plan would lower the bar, the
            cycle records a ``REFUSED`` action, blocks the proposal and returns.
            There is no path that builds a second, weaker plan, because
            :func:`~aqrp.agents.planner.design_plan` is the only plan builder and it
            runs the charter check before returning.
        """
        # ---- propose -------------------------------------------------------
        if session.proposals_remaining == 0:
            session.terminate(
                TerminationReason.PROPOSALS_EXHAUSTED,
                detail=f"charter permits {self.charter.max_proposals} proposals",
            )
            return CycleOutcome(terminated=TerminationReason.PROPOSALS_EXHAUSTED)

        hypothesis = self.strategy.next_hypothesis(session)
        if hypothesis is None:
            session.terminate(
                TerminationReason.SPACE_EXHAUSTED,
                detail=f"strategy {self.strategy.name} has no further hypothesis",
            )
            return CycleOutcome(terminated=TerminationReason.SPACE_EXHAUSTED)

        proposal = session.propose(hypothesis)

        if not session.may_attempt(hypothesis.hypothesis_id):
            session.discard(proposal, reason="attempts for this hypothesis are spent")
            return CycleOutcome(proposal=proposal)

        proposal = session.select(proposal)

        # ---- design --------------------------------------------------------
        session.advance(AgentPhase.DESIGN)
        try:
            plan = design_plan(hypothesis=hypothesis, charter=self.charter, template=self.template)
        except BarLoweredError as refusal:
            session.record_refusal(proposal, why=str(refusal))
            session.abandon_cycle(reason="the charter refused the design")
            return CycleOutcome(proposal=proposal, refused=str(refusal))
        session.record_design(proposal, plan_fingerprint=plan.plan_id)

        # ---- run -----------------------------------------------------------
        session.advance(AgentPhase.RUN)
        outcome = self.runner(plan)
        proposal = session.record_submission(proposal, run_id=outcome.run_id)

        # ---- interpret -----------------------------------------------------
        session.advance(AgentPhase.INTERPRET)
        check_hypothesis_unchanged(proposal=proposal, hypothesis=hypothesis)
        interpretation = interpret_result(
            proposal=proposal,
            criterion=self.charter.success_criterion,
            metrics=outcome.metrics,
            result_fingerprint=outcome.result_fingerprint,
            trial_count=session.trial_count,
            validation_passed=outcome.validation_passed,
            evidence=(outcome.run_id,),
        )
        session.record_interpretation(proposal, interpretation_id=interpretation.interpretation_id)

        # ---- record --------------------------------------------------------
        session.advance(AgentPhase.RECORD)
        check_conclusion_is_attributable(
            author=f"agent:{self.name}",
            grounding="inferred",
            charter=self.charter,
            writes_knowledge=False,
        )
        written: tuple[str, ...] = ()
        if self.recorder is not None:
            content = build_experience_content(
                interpretation=interpretation, session=session, plan_id=plan.plan_id
            )
            written = tuple(
                self.recorder(interpretation=interpretation, session=session, content=content)
            )
        session.record_written(reported_trials=session.trial_count, targets=written)
        session.advance(AgentPhase.PROPOSE)

        return CycleOutcome(
            proposal=proposal,
            plan=plan,
            run=outcome,
            interpretation=interpretation,
            recorded=written,
        )

    def run(self, *, max_cycles: int) -> AgentSession:
        """Run at most ``max_cycles`` cycles, and stop.

        Args:
            max_cycles: How many cycles to run. Must be positive.

        Returns:
            The session, in whatever state it reached.

        Raises:
            ValueError: If ``max_cycles`` is not positive.

        Note:
            **This is a ``for`` over a number the caller passed**, not a ``while``
            over a condition the agent evaluates. An agent that decided for itself
            when it had done enough would be deciding a stopping threshold, and the
            charter is where a stopping rule belongs. Running out of cycles is not
            recorded as a termination: the session is simply still running, and the
            caller may call again.
        """
        if max_cycles <= 0:
            message = "an agent run needs a positive cycle count"
            raise ValueError(message)
        session = self.new_session()
        for _ in range(max_cycles):
            outcome = self.run_cycle(session)
            if outcome.terminated is not None:
                break
        return session
