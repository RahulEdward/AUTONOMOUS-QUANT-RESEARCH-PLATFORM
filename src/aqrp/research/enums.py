"""The closed vocabularies an orchestrated study is described in.

Ten enumerations. Each names a distinction somebody reading a finished run has to
be able to make from the record alone, months later, with nobody left to ask.

Five absences are as deliberate as the members.

**There is no ``BEST``, no ``WINNER`` and no ``PROMISING``.** Not in the stage
states, not in the stage kinds, not in the termination reasons. This module runs
what a plan wrote down and reports what happened; it never forms an opinion about
what the study found. A vocabulary that could express one would be filled in by
the first caller who wanted a leaderboard, and a leaderboard produced by the layer
that also chose what to run is indistinguishable from a search nobody recorded.

**There is no ``AUTO`` and no ``INFERRED``.** Every policy, every seed, every
retry count and every stopping condition is asserted by the plan. A default that
filled itself in would be a research configuration nobody wrote down.

**There is no ``RECOVERED``.** A stage that failed is ``FAILED``, permanently, and
a rerun is a new attempt with its own record. Silent recovery is the single most
damaging thing that can happen to an orchestrated study, because the artefact it
leaves behind is identical to one that never broke.

**``SKIPPED`` is not ``COMPLETED``.** A stage whose optional dependency was
unavailable produced nothing, and saying so is the whole point of running it under
a policy that permits the situation.

**``PARTIAL`` is terminal.** A run that finished some of its stages finished some
of its stages. Calling that ``COMPLETED`` puts an incomplete study into the
archive under the one label meaning nothing is missing.
"""

from __future__ import annotations

import enum

__all__ = [
    "BudgetDimension",
    "BudgetExhaustionPolicy",
    "CancellationScope",
    "DependencyKind",
    "ExecutionMode",
    "FailurePolicy",
    "ResearchRunState",
    "StageKind",
    "StageState",
    "StopCondition",
    "TerminationReason",
]


class ResearchRunState(enum.StrEnum):
    """Where one execution of a research plan stands.

    Eight states. The transition table in :mod:`aqrp.research.state` is total and
    every move through it is recorded, so the history of a run is a list of
    transitions rather than a final value somebody has to trust.
    """

    CREATED = "created"
    """The run exists and its plan is fixed. Nothing has been checked yet."""

    VALIDATING = "validating"
    """The plan is being checked - graph, declarations, budget, seeds. No stage
    has been launched, and none will be if this step refuses."""

    RUNNING = "running"
    """At least one stage has been launched."""

    PAUSED = "paused"
    """Stopped between stages at the caller's request, with a checkpoint written.
    Distinct from ``CANCELLED`` because a paused run is expected to resume and a
    cancelled one is not."""

    COMPLETED = "completed"
    """Every stage the plan declared reached a terminal state and none of them
    failed. Reachable only from ``RUNNING``, and from nothing else, ever."""

    FAILED = "failed"
    """A required stage failed, or the run itself could not proceed."""

    PARTIAL = "partial"
    """Ended with some stages completed and others failed, skipped or never
    launched. A terminal state in its own right: what completed is real, is
    recorded, and is not a completed study."""

    CANCELLED = "cancelled"
    """Stopped deliberately before a natural end. Completed stages keep their
    outputs; nothing is deleted."""

    @property
    def is_terminal(self) -> bool:
        """Return whether the run will not progress further.

        Returns:
            ``True`` for ``COMPLETED``, ``FAILED``, ``PARTIAL`` and ``CANCELLED``.
            ``PAUSED`` is *not* terminal - it is the one stopped state a run can
            leave.

        Example:
            >>> ResearchRunState.PARTIAL.is_terminal
            True
            >>> ResearchRunState.PAUSED.is_terminal
            False
        """
        return self in {
            ResearchRunState.COMPLETED,
            ResearchRunState.FAILED,
            ResearchRunState.PARTIAL,
            ResearchRunState.CANCELLED,
        }

    @property
    def requires_reason(self) -> bool:
        """Return whether entering this state must carry an explanation.

        Returns:
            ``True`` for every ending but ``COMPLETED``, and for ``PAUSED``. An
            unexplained stop is indistinguishable from a lost run once the process
            that made the decision has exited.
        """
        return self in {
            ResearchRunState.PAUSED,
            ResearchRunState.FAILED,
            ResearchRunState.PARTIAL,
            ResearchRunState.CANCELLED,
        }


class StageState(enum.StrEnum):
    """Where one stage of a run stands.

    Seven states, and the two that look alike are the important pair: ``SKIPPED``
    means the stage was never launched because the plan said it need not be, and
    ``FAILED`` means it was launched and broke. Collapsing them would hide the
    difference between a study that chose not to do something and one that could
    not.
    """

    PENDING = "pending"
    """Declared, with at least one dependency not yet satisfied."""

    READY = "ready"
    """Every required dependency has completed. Eligible to launch."""

    RUNNING = "running"
    """Launched and not yet finished."""

    COMPLETED = "completed"
    """Finished, having produced every output it declared. Reachable only from
    ``RUNNING``."""

    FAILED = "failed"
    """Launched and broke, or exhausted the retries the plan allowed it. The
    reason is recorded on the transition and never cleared."""

    SKIPPED = "skipped"
    """Never launched: a required dependency failed, an optional dependency was
    unavailable under a policy that permits it, a budget was exhausted before the
    stage could start, or the run ended first. The reason says which."""

    CANCELLED = "cancelled"
    """Launched and stopped by an external cancellation."""

    @property
    def is_terminal(self) -> bool:
        """Return whether the stage will not progress further.

        Returns:
            ``True`` for ``COMPLETED``, ``FAILED``, ``SKIPPED`` and ``CANCELLED``.
        """
        return self in {
            StageState.COMPLETED,
            StageState.FAILED,
            StageState.SKIPPED,
            StageState.CANCELLED,
        }

    @property
    def produced_outputs(self) -> bool:
        """Return whether downstream stages may read this stage's outputs.

        Returns:
            ``True`` only for ``COMPLETED``. A failed, skipped or cancelled stage
            has no outputs, and a dependent that read one anyway would be reading
            a value the plan never authorised.
        """
        return self is StageState.COMPLETED

    @property
    def requires_reason(self) -> bool:
        """Return whether entering this state must carry an explanation.

        Returns:
            ``True`` for ``FAILED``, ``SKIPPED`` and ``CANCELLED``.
        """
        return self in {StageState.FAILED, StageState.SKIPPED, StageState.CANCELLED}


class StageKind(enum.StrEnum):
    """Which module a stage hands its work to.

    A closed vocabulary rather than a free string, because the kind reaches the
    stage's identity and because each member carries a declaration requirement: a
    ``BACKTEST`` stage in a plan that declared no execution configuration is
    refused before anything runs. :data:`~aqrp.research.plan.REQUIRED_SECTIONS`
    holds the mapping.

    ``OPTIMIZATION`` is the member this module is most careful about. It is the
    only way Module 021 is ever reached, it is refused unless the plan declares an
    optimisation configuration explicitly, and nothing in this package constructs
    one. See :mod:`aqrp.research.guard`.
    """

    DATASET = "dataset"
    """Module 017 builds the dataset the plan named."""

    VALIDATION = "validation"
    """Module 018 judges whether that dataset can be trusted."""

    STRATEGY = "strategy"
    """Module 016 resolves the strategy the plan named, at the parameters the plan
    supplied. Resolution, never generation."""

    BACKTEST = "backtest"
    """Module 013 replays exactly one strategy over exactly one dataset."""

    EXECUTION = "execution"
    """Module 014 reports what the trading cost, under the declared models."""

    PORTFOLIO = "portfolio"
    """Module 015 reports the accounting and the risk state."""

    STATISTICS = "statistics"
    """Module 019 measures a completed result."""

    ROBUSTNESS = "robustness"
    """Module 020 applies the perturbations the plan declared."""

    OPTIMIZATION = "optimization"
    """Module 021 searches the space the plan declared. The only searching stage,
    and never reachable implicitly."""

    RECORD = "record"
    """Module 022 writes the research record."""

    CUSTOM = "custom"
    """A handler the caller registered. Honest about being an escape hatch: it
    must still declare its inputs, its outputs and its dependencies, and it is
    subject to every budget and every policy the others are."""

    @property
    def is_search(self) -> bool:
        """Return whether this kind is permitted to search a space.

        Returns:
            ``True`` only for ``OPTIMIZATION``. Consulted by
            :mod:`aqrp.research.guard`, which refuses a plan reaching Module 021
            through any other kind.

        Example:
            >>> StageKind.BACKTEST.is_search
            False
            >>> StageKind.OPTIMIZATION.is_search
            True
        """
        return self is StageKind.OPTIMIZATION


class DependencyKind(enum.StrEnum):
    """How badly a stage needs the one it depends on."""

    REQUIRED = "required"
    """The dependent cannot run without it. If the dependency does not complete,
    the dependent is ``SKIPPED`` with that as its reason - never attempted, and
    never failed for a reason of its own."""

    OPTIONAL = "optional"
    """The dependent can run without it, and is told the output is unavailable. A
    plan declaring an optional dependency is declaring that the stage has a
    defined behaviour when the input is missing; the handler is handed an explicit
    absence rather than a silently empty value."""


class FailurePolicy(enum.StrEnum):
    """What the run does with the stages that did not fail.

    A policy is declared by the plan and is never chosen by the orchestrator.
    Whichever is in force, one rule is not negotiable: no failure is ever converted
    into a success, and a completed stage is never invalidated by a later failure
    somewhere else in the graph.
    """

    FAIL_FAST = "fail_fast"
    """The first stage failure stops the run. Stages already running are handled
    according to :class:`BudgetExhaustionPolicy`; stages not yet launched are
    ``SKIPPED``. The run ends ``FAILED``, or ``PARTIAL`` if work had already
    completed - never ``COMPLETED``."""

    CONTINUE_INDEPENDENT = "continue_independent"
    """A failure blocks its dependents and nothing else. Any stage whose required
    dependencies still completed goes on running. The usual choice for a plan with
    several independent branches."""

    CONTINUE_OPTIONAL = "continue_optional"
    """As ``CONTINUE_INDEPENDENT``, and additionally a failed stage that every
    dependent declared *optional* does not block anything at all: dependents run
    and are told the output is unavailable. A stage some dependent declared
    ``REQUIRED`` still blocks that dependent."""


class ExecutionMode(enum.StrEnum):
    """How stages are scheduled in time.

    The mode changes *when* work happens and nothing else. Identities, stage
    ordering in the record, artefact identifiers and results are the same under
    both, and :mod:`aqrp.research.executor` is where that is enforced: results are
    reassembled in the plan's canonical order rather than in completion order.
    """

    SEQUENTIAL = "sequential"
    """One stage at a time, in canonical order. The reference implementation, and
    the thing a parallel run is compared against."""

    BOUNDED_PARALLEL = "bounded_parallel"
    """Independent stages run concurrently, up to a declared width. The width is
    required and finite: an unbounded pool would let a plan with a wide branch
    create as many threads as it had branches."""


class BudgetExhaustionPolicy(enum.StrEnum):
    """What happens to work already in flight when a budget runs out."""

    DRAIN = "drain"
    """Launch nothing new; let the running stages finish and record what they
    produced. The default in every plan that does not say otherwise, because
    discarding a backtest that has already been paid for buys nothing."""

    ABANDON = "abandon"
    """Launch nothing new and cancel what is running. The stages abandoned are
    recorded ``CANCELLED`` with the exhausted dimension as the reason; their
    partial work is not recorded as a result."""


class BudgetDimension(enum.StrEnum):
    """Which declared limit a run reached.

    Named rather than free text so that a scheduler can branch on it, and so that
    "why did this stop?" is answered by a value rather than by a sentence.
    """

    STAGES = "stages"
    """The number of stages launched."""

    BACKTESTS = "backtests"
    """The number of backtests the run reported consuming."""

    CANDIDATES = "candidates"
    """The number of optimisation candidates the run reported consuming. Counted
    here as well as inside Module 021 because a plan may invoke several searches,
    and the orchestrator is the only layer that sees the total."""

    WALL_CLOCK = "wall_clock"
    """Elapsed seconds. The one dimension measured from a clock, and the reason it
    can never reach an identity: two runs of one plan differ here and must still
    fingerprint identically."""

    ARTIFACTS = "artifacts"
    """The number of artefacts recorded."""

    RETRIES = "retries"
    """The total number of stage retries across the run."""

    COMPUTE = "compute"
    """Caller-defined compute units, reported by handlers. Optional: a plan that
    declares no compute budget never consults this."""


class StopCondition(enum.StrEnum):
    """Why a run is permitted to stop.

    Every member is either structural - the graph is finished, something required
    broke, somebody cancelled - or declared by the plan. There is deliberately no
    member for a Sharpe ratio, a win rate, a drawdown or a profit: a threshold on a
    result is a research decision, and the plan states it through
    :class:`~aqrp.research.stopping.PlanCondition` or it does not exist.
    """

    ALL_STAGES_COMPLETED = "all_stages_completed"
    """Every declared stage reached a terminal state."""

    BUDGET_EXHAUSTED = "budget_exhausted"
    """A declared budget dimension was reached."""

    REQUIRED_STAGE_FAILED = "required_stage_failed"
    """A stage failed under a policy that stops the run for it."""

    MAX_ITERATIONS = "max_iterations"
    """The plan declared a maximum number of scheduling iterations and the run
    reached it. A guard against a plan whose graph is large rather than a
    judgement about a result."""

    EXTERNAL_CANCELLATION = "external_cancellation"
    """A caller asked the run to stop."""

    PAUSE_REQUESTED = "pause_requested"
    """A caller asked the run to pause. A checkpoint is written and the run is
    resumable; nothing is discarded."""

    PLAN_CONDITION = "plan_condition"
    """A condition the plan wrote down was met. The orchestrator evaluates the
    comparison the plan supplied against a value a stage reported, and invents
    neither side of it."""


class TerminationReason(enum.StrEnum):
    """The single recorded answer to "why did this run end?".

    Distinct from :class:`StopCondition`, which says what was *checked*: this says
    what actually ended the run, exactly once, at the top of the result.
    """

    COMPLETED = "completed"
    """Everything the plan declared ran and completed."""

    BUDGET_EXHAUSTED = "budget_exhausted"
    """A budget dimension stopped further work. The dimension is recorded
    alongside."""

    STAGE_FAILED = "stage_failed"
    """A stage failure ended the run under the plan's failure policy."""

    PLAN_CONDITION_MET = "plan_condition_met"
    """A stopping condition the plan declared was satisfied."""

    MAX_ITERATIONS = "max_iterations"
    """The declared scheduling-iteration ceiling was reached."""

    CANCELLED = "cancelled"
    """A caller cancelled the run."""

    PAUSED = "paused"
    """A caller paused the run. The only non-terminal reason, present so that a
    checkpoint carries the same field a finished result does."""

    VALIDATION_REFUSED = "validation_refused"
    """The plan did not survive validation, so no stage was ever launched."""


class CancellationScope(enum.StrEnum):
    """How far a cancellation reaches."""

    PENDING_ONLY = "pending_only"
    """Stop launching new stages; let running stages finish. Completed outputs and
    in-flight work are both preserved."""

    RUNNING_TOO = "running_too"
    """Stop launching new stages and signal running ones to stop. Completed
    outputs are still preserved - cancellation never deletes an artefact."""
