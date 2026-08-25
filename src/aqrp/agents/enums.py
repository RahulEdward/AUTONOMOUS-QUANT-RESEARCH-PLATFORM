"""The closed vocabularies the agent layer runs on.

Eight of them. Every one is closed, and none has an ``OTHER``: a phase that does
not fit is a phase somebody has to name, and in a module whose whole purpose is
auditability a catch-all is a place for an unexplained step to hide.

**The two state machines are total.** :class:`AgentPhase` says where in the
propose → design → run → interpret → record cycle a session is;
:class:`AgentRunState` says whether the session is running at all. They are separate
for the same reason Module 023 separates run state from stage state: a session that
has terminated has no phase, and a phase that has completed does not imply the
session has.

**Nothing here is ordered by quality.** There is no severity, no priority and no
score. :class:`ProposalStatus` says what happened to a proposal, not how good it
was, and :class:`TerminationReason` says why a loop stopped, not whether stopping
was the right call.
"""

from __future__ import annotations

import enum

__all__ = [
    "ActionKind",
    "AgentPhase",
    "AgentRunState",
    "EvidenceStrength",
    "HypothesisKind",
    "InterpretationOutcome",
    "ProposalStatus",
    "TerminationReason",
]


class AgentPhase(enum.StrEnum):
    """Where in the research cycle a session currently stands.

    The five phases the roadmap names, in the order they run. A session moves
    ``PROPOSE`` → ``DESIGN`` → ``RUN`` → ``INTERPRET`` → ``RECORD`` and then back to
    ``PROPOSE``, and :meth:`can_precede` is the whole transition table.

    **There is no phase for "decide what to do next" that is not ``PROPOSE``.** The
    cycle deliberately has no branch: an agent that could skip from ``INTERPRET``
    straight to ``RUN`` would be re-running a study with the result already in hand,
    which is door three of ADR-0038.
    """

    PROPOSE = "propose"
    """Enumerate candidate hypotheses from the declared space and record every one
    of them, including the ones that will not be run."""

    DESIGN = "design"
    """Turn the chosen hypothesis into a :class:`~aqrp.research.ResearchPlan` that
    honours the charter. The phase where
    :func:`~aqrp.agents.guard.check_plan_honours_charter` runs."""

    RUN = "run"
    """Hand the plan to Module 023's orchestrator. This module executes nothing
    itself; the phase is named for what it delegates."""

    INTERPRET = "interpret"
    """Compare the result against the success criterion **the charter declared
    before the run**. No criterion is chosen here."""

    RECORD = "record"
    """Write what happened to memory, and - where the charter permits it - to the
    knowledge base, attributed to the agent and grounded as an inference."""

    def can_precede(self, other: AgentPhase) -> bool:
        """Return whether this phase may be followed by ``other``.

        Args:
            other: The proposed next phase.

        Returns:
            Whether the transition is in the table. The cycle is linear and wraps
            once from ``RECORD`` to ``PROPOSE``; every other pairing is refused by
            :class:`~aqrp.agents.errors.AgentStateError`.

        Example:
            >>> AgentPhase.PROPOSE.can_precede(AgentPhase.DESIGN)
            True
            >>> AgentPhase.INTERPRET.can_precede(AgentPhase.RUN)
            False
            >>> AgentPhase.RECORD.can_precede(AgentPhase.PROPOSE)
            True
        """
        order = (
            AgentPhase.PROPOSE,
            AgentPhase.DESIGN,
            AgentPhase.RUN,
            AgentPhase.INTERPRET,
            AgentPhase.RECORD,
        )
        index = order.index(self)
        if index + 1 < len(order):
            return other is order[index + 1]
        return other is AgentPhase.PROPOSE


class AgentRunState(enum.StrEnum):
    """Whether a session is running, and if not, how it ended.

    Six states. Shaped after Module 023's run states and carrying the same two
    guarantees: **``COMPLETED`` is reachable only from ``RUNNING``**, and **no
    terminal state is ever left**.
    """

    CREATED = "created"
    """Built, with a charter, and not yet started."""

    RUNNING = "running"
    """Stepping through the cycle."""

    COMPLETED = "completed"
    """Ran to the charter's stopping rule without incident. Terminal."""

    EXHAUSTED = "exhausted"
    """Ran out of proposals, attempts or wall clock. Terminal, and **not a
    failure**: this is what a session that did what it was funded to do looks
    like."""

    CANCELLED = "cancelled"
    """Stopped by a caller. Terminal, and every completed cycle before it is
    preserved."""

    FAILED = "failed"
    """Stopped by something that went wrong. Terminal, and carries the reason."""

    @property
    def is_terminal(self) -> bool:
        """Return whether the session has ended.

        Returns:
            ``True`` for ``COMPLETED``, ``EXHAUSTED``, ``CANCELLED`` and ``FAILED``.
            A terminal session refuses further work with
            :class:`~aqrp.agents.errors.AgentBudgetError` rather than quietly
            doing nothing.

        Example:
            >>> AgentRunState.EXHAUSTED.is_terminal
            True
            >>> AgentRunState.RUNNING.is_terminal
            False
        """
        return self in {
            AgentRunState.COMPLETED,
            AgentRunState.EXHAUSTED,
            AgentRunState.CANCELLED,
            AgentRunState.FAILED,
        }

    @property
    def needs_reason(self) -> bool:
        """Return whether reaching this state requires a recorded reason.

        Returns:
            ``True`` for every terminal state except ``COMPLETED``. The rule is
            Module 023's and the argument is the same: an ending nobody explained
            is indistinguishable later from an ending nobody noticed.

        Example:
            >>> AgentRunState.FAILED.needs_reason
            True
            >>> AgentRunState.COMPLETED.needs_reason
            False
        """
        return self.is_terminal and self is not AgentRunState.COMPLETED


class TerminationReason(enum.StrEnum):
    """Why a session stopped.

    Seven reasons, and **none of them is "found what it was looking for"**. A
    session stops because its declared stopping rule was met, its charter ran out,
    or somebody stopped it - never because a result was good enough, which would be
    the agent deciding a threshold it was not given.
    """

    STOPPING_RULE_MET = "stopping_rule_met"
    """The charter's declared stopping condition was satisfied. The condition came
    from the charter; this module evaluated it and did not choose it."""

    PROPOSALS_EXHAUSTED = "proposals_exhausted"
    """The charter's ``max_proposals`` was reached."""

    ATTEMPTS_EXHAUSTED = "attempts_exhausted"
    """A hypothesis reached ``max_attempts_per_hypothesis`` and no further
    hypothesis remained."""

    SPACE_EXHAUSTED = "space_exhausted"
    """The declared proposal space was enumerated completely. The ordinary end of a
    deterministic agent, and the one that says the space was the limit rather than
    the budget."""

    BUDGET_EXHAUSTED = "budget_exhausted"
    """Module 023 reported the research budget spent. Recorded here, raised
    nowhere."""

    CANCELLED = "cancelled"
    """A caller stopped it."""

    ERROR = "error"
    """Something went wrong, and the error is in the context."""


class HypothesisKind(enum.StrEnum):
    """What sort of claim a hypothesis makes.

    Five kinds, all of them statements a study can be designed against. There is no
    ``EXPLORATORY`` catch-all: an agent permitted to record "let us have a look at
    this" has recorded a hypothesis no result can contradict, and an unfalsifiable
    proposal that nonetheless consumes a trial is the cleanest possible way to
    under-report a search.
    """

    EFFECT_EXISTS = "effect_exists"
    """A stated effect is present under stated conditions."""

    EFFECT_ABSENT = "effect_absent"
    """A stated effect is not present under stated conditions. Worth its own kind
    because a study designed to find nothing is designed differently."""

    ROBUSTNESS = "robustness"
    """A previously observed effect survives a stated perturbation."""

    REPLICATION = "replication"
    """A previously recorded finding reproduces on stated new conditions."""

    COMPARISON = "comparison"
    """Two declared alternatives differ in a stated, measurable way. **Both
    alternatives are declared by the caller**; nothing here generates a third."""


class ProposalStatus(enum.StrEnum):
    """What happened to a proposal.

    Five statuses, and every one of them keeps the proposal in the ledger.
    ``DISCARDED`` in particular does **not** mean deleted: a proposal the agent
    generated and set aside still consumed a look at the data, still counts toward
    what was tried, and is exactly the entry an agent tidying its own record would
    want gone.
    """

    PROPOSED = "proposed"
    """Enumerated and recorded, not yet acted on."""

    SELECTED = "selected"
    """Chosen for this cycle, by the charter's declared selection order."""

    DISCARDED = "discarded"
    """Set aside without running, with a recorded reason. **Still counted.**"""

    RUN = "run"
    """A plan was built from it and executed."""

    BLOCKED = "blocked"
    """Could not be turned into a plan honouring the charter - which is what a
    proposal that would have required lowering the bar looks like in the record."""


class InterpretationOutcome(enum.StrEnum):
    """What a result showed, against the criterion the charter declared.

    Four outcomes. **``SUPPORTED`` does not mean "profitable" and does not mean
    "true".** It means the stated criterion, fixed before the run, was met on this
    study - which is the same warning Module 026's ``SuccessRecord`` carries and is
    repeated here because this is the module that writes it.
    """

    SUPPORTED = "supported"
    """The declared criterion was met."""

    NOT_SUPPORTED = "not_supported"
    """The declared criterion was not met. A first-class result, recorded as fully
    as a supported one."""

    INCONCLUSIVE = "inconclusive"
    """The study could not address the criterion - insufficient data, a stage that
    did not complete, a metric absent. **Not a licence to widen anything**: an
    inconclusive study followed by a weaker one is door one of ADR-0038."""

    INVALIDATED = "invalidated"
    """The study itself failed a validation gate, so its result says nothing about
    the hypothesis."""


class ActionKind(enum.StrEnum):
    """What an agent did, for the action ledger.

    Eight kinds. Every state-changing thing an agent can do has one, because an
    action without a kind is an action that does not appear in a summary.
    """

    PROPOSED = "proposed"
    """Recorded a candidate hypothesis."""

    SELECTED = "selected"
    """Chose a proposal to pursue."""

    DISCARDED = "discarded"
    """Set a proposal aside, with a reason."""

    DESIGNED = "designed"
    """Built a research plan, which passed the charter check."""

    REFUSED = "refused"
    """A plan was refused for asking less than the charter declares. **Recorded as
    an action**, because an agent that tried to lower the bar and was stopped is a
    thing a reader must be able to see."""

    SUBMITTED = "submitted"
    """Handed a plan to the orchestrator."""

    INTERPRETED = "interpreted"
    """Compared a result against the declared criterion."""

    RECORDED = "recorded"
    """Wrote to memory or knowledge."""


class EvidenceStrength(enum.StrEnum):
    """How much weight the **charter** permits an agent's conclusion to claim.

    Three labels, declared in the charter and never chosen by the agent. This is
    not a computed confidence and there is no arithmetic on it: the labels are
    ordered by nothing, compared by nothing, and exist so that a charter can say
    "this agent may record observations but may not assert knowledge" and have that
    enforced rather than hoped for.
    """

    MEMORY_ONLY = "memory_only"
    """The agent may write memory and **may not write knowledge at all**. The
    default, and the right setting for any agent nobody has watched yet."""

    PROVISIONAL = "provisional"
    """The agent may write knowledge at a provisional status, attributed to itself.
    A person still has to promote it."""

    ASSERTED = "asserted"
    """The agent may assert knowledge under its own name. **Still never
    ``VERIFIED``** - verification needs a witness, and an agent does not witness its
    own conclusions."""
