"""Module 027 - Autonomous research agents.

**Module 027 proposes research, and cannot lower the bar it was given.**

That sentence is the package. Everything below it is a consequence.

Scope
    The loop that makes the platform autonomous: propose a hypothesis from a
    declared space, design a study that honours the charter, run it through Module
    023, interpret the result against a criterion fixed before the run, record what
    happened, and choose what to ask next. Bounded by an immutable charter, stepped
    by the caller, and auditable at every step because every step is written down.

Why this module is different from the twenty-six before it
    Every boundary from ADR-0020 onward says the same thing - *this layer does the
    thing it is named for, and does not decide* - because something eventually has to
    decide, and the platform's bet is that the deciding happens in exactly one place
    where it can be named and audited. This is that place.

    That makes it the most dangerous module in the platform, and the danger is not
    that it imports too much. An autonomous research loop is, by construction,
    indistinguishable from a p-hacking machine unless five specific things are made
    impossible.

The five doors, and where each is nailed shut
    **Lowering the bar.** An agent that fails validation and then runs a slightly
    weaker study has optimised its way past the gate, and no individual step looks
    wrong. :class:`~aqrp.agents.charter.AgentCharter` is frozen and has no method
    that weakens it; :func:`~aqrp.agents.guard.check_plan_honours_charter` refuses a
    plan asking for less, and **refuses rather than clamps** - a weak request that
    was silently strengthened leaves a record showing the strong one was asked for.

    **Hidden search.** Proposing forty hypotheses and reporting three results is
    three studies of one trial where the truth is one study of forty.
    :class:`~aqrp.agents.proposal.ProposalLedger` is append-only and counts
    discarded proposals exactly as heavily as run ones, and
    :func:`~aqrp.agents.guard.check_trial_count_reported` is the last gate before a
    finding leaves the module.

    **Retrying until significant.** Bounded by the charter's
    ``max_attempts_per_hypothesis``, counted at submission rather than at success,
    and exhaustion is *recorded* as a termination reason rather than raised.

    **Post-hoc rewriting.** A hypothesis is fingerprinted under ``ah-`` **before**
    any result exists, with the metric inside the identity, and
    :func:`~aqrp.agents.guard.check_hypothesis_unchanged` refuses an interpretation
    against a fingerprint that moved.

    **Unattributable conclusions.** Memories are written ``ActorKind.AGENT`` and
    ``MemoryGrounding.INFERRED``. There is no path to ``OBSERVED``, because this
    module never supplies itself as a witness.

What it does not do
    It does not run a backtest, call the optimiser, fit a model or touch a dataset.
    It **cannot**: the boundary permits three application packages - ``research``,
    ``knowledge`` and ``memory`` - so everything it does must survive being written
    down as a :class:`~aqrp.research.ResearchPlan` first. An agent whose every action
    is a plan handed to the orchestrator inherits a plan fingerprint, a
    seven-dimension budget, a seed policy, a stage DAG and a lineage record for free.
    The audit trail is not something this module adds; it is something this module
    cannot avoid.

    It does not rank, score or select a best anything. It does not call a language
    model, embed anything, or sample without a declared seed. It does not generate or
    mutate a strategy, widen a parameter set, or decide a profitability threshold. It
    does not summarise, and it does not conclude on its own behalf: an interpretation
    is a comparison against a number somebody wrote down first.

    **And there is no ``while True``.** The loop is a state machine the caller steps,
    so a partially-run agent is a first-class object rather than a process somebody
    killed.

Determinism
    Proposals are enumerated from a declared, finite
    :class:`~aqrp.agents.hypothesis.HypothesisSpace` in sorted-axis order. Two runs
    of the same agent over the same stores under the same charter produce the same
    proposals in the same order, and the session identity carries no clock. An agent
    whose proposals cannot be reproduced is an agent whose research cannot be
    replicated, and the platform has spent twenty-six modules making replication the
    default.

Where a judgement belongs
    With the person who wrote the charter, with Module 021 for search, and with
    Module 019 for multiple-testing correction. This module supplies the trial count
    and applies no correction to it: an agent that both chose the trials and adjusted
    for them would be marking its own work.

Boundary
    Layer: **application**.
    Permitted: :mod:`aqrp.research`, :mod:`aqrp.knowledge`, :mod:`aqrp.memory`.
    Denied: every other application package, and Module 028+. See the
    ``an-agent-proposes-and-cannot-lower-the-bar`` boundary in ``architecture.yaml``
    and ``docs/adr/0038-an-agent-proposes-and-cannot-lower-the-bar.md``.

See ``docs/AGENTS.md`` for the full account and ``docs/ROADMAP.md`` for this
module's dependencies, deliverables and completion criteria.
"""

from __future__ import annotations

from aqrp.agents.action import AgentAction, AgentActionLedger
from aqrp.agents.agent import (
    CycleOutcome,
    FindingRecorder,
    PlanRunner,
    ProposalStrategy,
    ResearchAgent,
    RunOutcome,
    SpaceStrategy,
    build_experience_content,
)
from aqrp.agents.charter import AgentCharter, SuccessCriterion, ValidationRequirement
from aqrp.agents.enums import (
    ActionKind,
    AgentPhase,
    AgentRunState,
    EvidenceStrength,
    HypothesisKind,
    InterpretationOutcome,
    ProposalStatus,
    TerminationReason,
)
from aqrp.agents.errors import (
    AgentBudgetError,
    AgentError,
    AgentStateError,
    BarLoweredError,
    CharterError,
    ForbiddenCapabilityError,
    HiddenSearchError,
    HypothesisError,
    ProposalLedgerError,
)
from aqrp.agents.guard import (
    FORBIDDEN_CAPABILITIES,
    FORBIDDEN_NAME_FRAGMENTS,
    JUDGEMENT_LAYER,
    PERMITTED_NAMES,
    check_attempts_remaining,
    check_conclusion_is_attributable,
    check_evidence_strength_permitted,
    check_hypothesis_unchanged,
    check_plan_honours_charter,
    check_trial_count_reported,
    verify_no_inference_surface,
)
from aqrp.agents.hypothesis import Hypothesis, HypothesisSpace
from aqrp.agents.identity import (
    ACTION_ID_PREFIX,
    AGENT_ENGINE_VERSION,
    AGENT_ID_PREFIX,
    AGENT_SCHEMA_VERSION,
    CHARTER_ID_PREFIX,
    HYPOTHESIS_ID_PREFIX,
    INTERPRETATION_ID_PREFIX,
    PROPOSAL_ID_PREFIX,
    SESSION_ID_PREFIX,
    SUPPORTED_SCHEMA_VERSIONS,
    action_identity,
    agent_identity,
    charter_identity,
    hypothesis_identity,
    interpretation_identity,
    proposal_identity,
    session_identity,
)
from aqrp.agents.interpretation import Interpretation, interpret_result
from aqrp.agents.planner import PlanTemplate, design_plan, requirements_of
from aqrp.agents.proposal import Proposal, ProposalLedger
from aqrp.agents.session import AgentSession

__all__ = [
    "ACTION_ID_PREFIX",
    "AGENT_ENGINE_VERSION",
    "AGENT_ID_PREFIX",
    "AGENT_SCHEMA_VERSION",
    "CHARTER_ID_PREFIX",
    "FORBIDDEN_CAPABILITIES",
    "FORBIDDEN_NAME_FRAGMENTS",
    "HYPOTHESIS_ID_PREFIX",
    "INTERPRETATION_ID_PREFIX",
    "JUDGEMENT_LAYER",
    "PERMITTED_NAMES",
    "PROPOSAL_ID_PREFIX",
    "SESSION_ID_PREFIX",
    "SUPPORTED_SCHEMA_VERSIONS",
    "ActionKind",
    "AgentAction",
    "AgentActionLedger",
    "AgentBudgetError",
    "AgentCharter",
    "AgentError",
    "AgentPhase",
    "AgentRunState",
    "AgentSession",
    "AgentStateError",
    "BarLoweredError",
    "CharterError",
    "CycleOutcome",
    "EvidenceStrength",
    "FindingRecorder",
    "ForbiddenCapabilityError",
    "HiddenSearchError",
    "Hypothesis",
    "HypothesisError",
    "HypothesisKind",
    "HypothesisSpace",
    "Interpretation",
    "InterpretationOutcome",
    "PlanRunner",
    "PlanTemplate",
    "Proposal",
    "ProposalLedger",
    "ProposalLedgerError",
    "ProposalStatus",
    "ProposalStrategy",
    "ResearchAgent",
    "RunOutcome",
    "SpaceStrategy",
    "SuccessCriterion",
    "TerminationReason",
    "ValidationRequirement",
    "action_identity",
    "agent_identity",
    "build_experience_content",
    "charter_identity",
    "check_attempts_remaining",
    "check_conclusion_is_attributable",
    "check_evidence_strength_permitted",
    "check_hypothesis_unchanged",
    "check_plan_honours_charter",
    "check_trial_count_reported",
    "design_plan",
    "hypothesis_identity",
    "interpret_result",
    "interpretation_identity",
    "proposal_identity",
    "requirements_of",
    "session_identity",
    "verify_no_inference_surface",
]
