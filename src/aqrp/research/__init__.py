"""Module 023 - Research orchestration.

**Module 023 orchestrates research; it does not discover research.**

That sentence is the package. Everything below it is a consequence.

Scope
    Takes a formally declared :class:`~aqrp.research.plan.ResearchPlan` and executes
    it by calling the modules beneath it - the dataset engine, the data validator, the
    strategy framework, the backtest engine, the cost models, the portfolio, the
    statistics engine, the robustness engine, the optimiser and the recording layer -
    in a deterministic order, under a declared budget, with a complete record of what
    happened. It is the layer that makes "run this study" a single auditable
    operation rather than a script somebody wrote once.

What it does
    Validates a plan and refuses one that is not runnable. Orders the plan's steps
    into one canonical sequence and runs them, sequentially or up to a declared
    parallel width, with identical results either way. Enforces orchestration-level
    budgets. Isolates failures under a declared policy. Writes checkpoints and resumes
    from them without rerunning work whose inputs are unchanged. Records every
    artefact, every edge of lineage and every state transition. Assesses whether the
    study could be run again, and says so honestly when it could not.

What it does not do
    It does not generate a strategy. It does not generate, widen, expand or sample a
    parameter set. It does not mutate a candidate. It does not rank, score or select a
    result. It does not fit a model, run Bayesian optimisation, run evolutionary
    search or run reinforcement learning. It does not decide a profitability
    threshold. It does not alter a plan to improve a result. And it does not loop
    beyond the graph the plan declared - there is no autonomous research cycle here,
    only the stages somebody wrote down.

    Those refusals are enforced by :mod:`aqrp.research.guard`, which checks a plan
    before it runs, checks every call into Module 021 at the moment it is made, and
    checks this package's own public surface for a callable that claims a capability
    it must not have. ``aqrp research verify`` runs all three.

The one place a search may happen
    Module 021. A plan reaches it by declaring an ``optimization`` configuration
    section *and* an ``OPTIMIZATION`` stage; either without the other is refused.
    Module 021 is allowed to search because it records every candidate it proposed -
    the duplicates, the infeasible ones and the failures - and that count is what
    every multiple-testing correction above it needs. A search this layer performed
    would produce the same numbers with no honest trial count anywhere.

Boundary
    Layer: **application**.
    The top of the application layer. It may use every research package below it and
    nothing below may use it. It may not import :mod:`aqrp.ml`, :mod:`aqrp.knowledge`,
    :mod:`aqrp.memory` or :mod:`aqrp.agents`, nor any package owned by a module
    numbered after 023 - see the ``orchestration-executes-and-does-not-discover``
    boundary in ``architecture.yaml`` and
    ``docs/adr/0033-orchestration-executes-a-plan-and-does-not-discover-one.md``.

See ``docs/RESEARCH.md`` for the full account and ``docs/ROADMAP.md`` for this
module's dependencies, deliverables and completion criteria.
"""

from __future__ import annotations

from aqrp.research.adapters import (
    OPERATIONS,
    VOLATILE_PAYLOAD_KEYS,
    ResearchObjectStore,
    default_registry,
    stable_payload,
)
from aqrp.research.artifacts import ARTIFACT_KEY_PREFIX, ArtifactSet, StageArtifact
from aqrp.research.budget import BudgetConsumption, ResearchBudget, ResearchBudgetLedger
from aqrp.research.checkpoint import (
    Checkpoint,
    CheckpointStore,
    FilesystemCheckpointStore,
    InMemoryCheckpointStore,
    resumable_steps,
)
from aqrp.research.context import (
    CancellationToken,
    ResearchContext,
    StageContext,
    StageOutcome,
)
from aqrp.research.enums import (
    BudgetDimension,
    BudgetExhaustionPolicy,
    CancellationScope,
    DependencyKind,
    ExecutionMode,
    FailurePolicy,
    ResearchRunState,
    StageKind,
    StageState,
    StopCondition,
    TerminationReason,
)
from aqrp.research.errors import (
    BudgetExhaustedError,
    CheckpointError,
    CheckpointIncompatibleError,
    DependencyError,
    HiddenSearchError,
    ReproducibilityUnavailableError,
    ResearchError,
    ResearchPlanError,
    StageExecutionError,
    StageHandlerError,
    StateTransitionError,
)
from aqrp.research.executor import build_stage_executor, close_executor, run_wave
from aqrp.research.graph import StageGraph
from aqrp.research.guard import (
    FORBIDDEN_CAPABILITIES,
    FORBIDDEN_NAME_FRAGMENTS,
    SEARCH_MODULE,
    check_optimization_stage,
    check_plan,
    check_selection_is_external,
    sequence_is_plan_order,
    verify_no_search_surface,
)
from aqrp.research.handlers import StageHandler, StageRegistry
from aqrp.research.identity import (
    ORCHESTRATION_ENGINE_VERSION,
    PLAN_SCHEMA_VERSION,
    SUPPORTED_SCHEMA_VERSIONS,
    plan_identity,
    plan_version_identity,
    run_identity,
    stage_identity,
    step_identity,
)
from aqrp.research.lineage import ResearchLineage, StageLineageEdge
from aqrp.research.objective import ResearchObjective
from aqrp.research.orchestrator import ResearchOrchestrator
from aqrp.research.plan import CONFIGURATION_SECTIONS, REQUIRED_SECTIONS, ResearchPlan
from aqrp.research.policy import MAX_WORKER_WIDTH, ResearchPolicy
from aqrp.research.reproducibility import (
    REPRODUCIBILITY_NOTE,
    REQUIRED_COMPONENTS,
    ResearchReproducibility,
    assess_reproducibility,
)
from aqrp.research.result import ResearchManifest, ResearchResult, ResearchSummary
from aqrp.research.run import ResearchRun
from aqrp.research.seeds import SeedPolicy, derive_seed
from aqrp.research.stage import DependencySpec, StageResult, StageSpec
from aqrp.research.state import (
    RUN_TRANSITIONS,
    STAGE_TRANSITIONS,
    StateTransition,
    check_transition,
    permitted_run_transitions,
    permitted_stage_transitions,
)
from aqrp.research.step import BranchSpec, ResearchStep
from aqrp.research.stopping import Comparison, PlanCondition, StoppingSpec
from aqrp.research.tracking import ResearchRecorder, record_research_run
from aqrp.research.versions import ORCHESTRATED_MODULES, module_versions

__all__ = [
    "ARTIFACT_KEY_PREFIX",
    "CONFIGURATION_SECTIONS",
    "FORBIDDEN_CAPABILITIES",
    "FORBIDDEN_NAME_FRAGMENTS",
    "MAX_WORKER_WIDTH",
    "OPERATIONS",
    "ORCHESTRATED_MODULES",
    "ORCHESTRATION_ENGINE_VERSION",
    "PLAN_SCHEMA_VERSION",
    "REPRODUCIBILITY_NOTE",
    "REQUIRED_COMPONENTS",
    "REQUIRED_SECTIONS",
    "RUN_TRANSITIONS",
    "SEARCH_MODULE",
    "STAGE_TRANSITIONS",
    "SUPPORTED_SCHEMA_VERSIONS",
    "VOLATILE_PAYLOAD_KEYS",
    "ArtifactSet",
    "BranchSpec",
    "BudgetConsumption",
    "BudgetDimension",
    "BudgetExhaustedError",
    "BudgetExhaustionPolicy",
    "CancellationScope",
    "CancellationToken",
    "Checkpoint",
    "CheckpointError",
    "CheckpointIncompatibleError",
    "CheckpointStore",
    "Comparison",
    "DependencyError",
    "DependencyKind",
    "DependencySpec",
    "ExecutionMode",
    "FailurePolicy",
    "FilesystemCheckpointStore",
    "HiddenSearchError",
    "InMemoryCheckpointStore",
    "PlanCondition",
    "ReproducibilityUnavailableError",
    "ResearchBudget",
    "ResearchBudgetLedger",
    "ResearchContext",
    "ResearchError",
    "ResearchLineage",
    "ResearchManifest",
    "ResearchObjectStore",
    "ResearchObjective",
    "ResearchOrchestrator",
    "ResearchPlan",
    "ResearchPlanError",
    "ResearchPolicy",
    "ResearchRecorder",
    "ResearchReproducibility",
    "ResearchResult",
    "ResearchRun",
    "ResearchRunState",
    "ResearchStep",
    "ResearchSummary",
    "SeedPolicy",
    "StageArtifact",
    "StageContext",
    "StageExecutionError",
    "StageGraph",
    "StageHandler",
    "StageHandlerError",
    "StageKind",
    "StageLineageEdge",
    "StageOutcome",
    "StageRegistry",
    "StageResult",
    "StageSpec",
    "StageState",
    "StateTransition",
    "StateTransitionError",
    "StopCondition",
    "StoppingSpec",
    "TerminationReason",
    "assess_reproducibility",
    "build_stage_executor",
    "check_optimization_stage",
    "check_plan",
    "check_selection_is_external",
    "check_transition",
    "close_executor",
    "default_registry",
    "derive_seed",
    "module_versions",
    "permitted_run_transitions",
    "permitted_stage_transitions",
    "plan_identity",
    "plan_version_identity",
    "record_research_run",
    "resumable_steps",
    "run_identity",
    "run_wave",
    "sequence_is_plan_order",
    "stable_payload",
    "stage_identity",
    "step_identity",
    "verify_no_search_surface",
]
