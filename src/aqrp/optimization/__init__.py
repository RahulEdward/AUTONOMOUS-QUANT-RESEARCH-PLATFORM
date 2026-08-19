"""Module 021 - Optimisation engine.

The controlled search layer above the evaluation stack. It is the first module in
the platform that is *allowed* to search, and everything in it exists to make sure a
search leaves a record::

    from aqrp.optimization import (
        BudgetSpec,
        ConstraintSpec,
        EvaluationSpec,
        ObjectiveSpec,
        OptimizationContext,
        OptimizationEngine,
        OptimizationRequest,
        OptimizationSpec,
        ParameterSpec,
        SearchSpace,
        SegmentData,
        SelectionPolicy,
    )

    space = SearchSpace(
        parameters=(
            ParameterSpec.integer("fast", low=5, high=20, step=5),
            ParameterSpec.integer("slow", low=30, high=60, step=10),
        )
    )

    spec = OptimizationSpec(
        space=space,
        searcher_id="grid",
        seed=20260819,
        evaluation=EvaluationSpec.train_validation_test(dataset_id="eurusd-m1", purge_bars=32),
        objectives=(ObjectiveSpec.maximise("sharpe", metric_id="risk.sharpe"),),
        constraints=(ConstraintSpec.at_least("trades", metric_id="trade.count", threshold=30.0),),
        budget=BudgetSpec(max_candidates=200, max_parallel=4),
        selection=SelectionPolicy.top_k(5, objective_id="sharpe"),
    )

    result = OptimizationEngine().optimize(
        OptimizationRequest(spec=spec, context=OptimizationContext(...))
    )

    result.candidates  # every candidate, including the failures
    result.selection  # what the declared policy chose, with the ranking keys
    result.statistics  # the trial count a multiple-testing correction needs
    result.termination  # why it stopped: exhausted, or out of budget
    result.notes  # the two standing limitations, on every document

**A search is only as trustworthy as its record**, and nine things are therefore
never implicit.

**The search space is declared, and it never widens.** A grid enumerates exactly the
domains it was given - no refinement pass, no zoom into a promising region, no
bisection between the two best points. A random search draws from exactly those
domains under a seed the caller supplied. Neither method can visit a configuration
nobody wrote down, and the recorded trial count is therefore the real one.

**The objective's direction is declared, never inferred.** Module 019 publishes a
``direction`` on every metric as renderer metadata; nothing here reads it. Turnover
is minimised in one study and maximised in another, and only the caller knows which.

**Constraints are evaluated apart from objectives.** A candidate is ``FEASIBLE`` or
``INFEASIBLE``, every violation carries its reason, and an infeasible candidate is
never selected however good its objective value is. There is no penalty coefficient
anywhere, because a penalty is a second objective nobody recorded.

**There is no proprietary score.** The only composite is a weighted sum of
direction-signed objective values under weights the caller supplied, with the
expression recorded term by term. No ``profit x Sharpe / drawdown``, and no place to
put one.

**No default policy picks a winner.** With no selection policy the engine returns
every feasible candidate and chooses nothing.

**The held-out segment is structurally out of reach.** An objective, a constraint or
an early-stopping threshold naming a ``TEST`` segment is refused when the
specification is built - before a single candidate exists - unless the caller wrote
down :attr:`~aqrp.optimization.enums.HeldOutAccess.ALLOWED`, which every result then
carries as a warning. Under the default policy such a segment is not even measured.

**A requested gate is never skipped.** A ``REQUIRED`` Module 018 validation policy
whose report is missing, or a ``REQUIRED`` Module 020 robustness policy with no
experiments, refuses the run at the start rather than mentioning it at the end.

**Nothing is discarded.** Duplicates, invalid configurations, evaluations that
raised, evaluations that timed out and infeasible candidates all appear in the
result with their reasons. A search that reported its winner and dropped the rest
would be publishing the one number selection bias acts on with the evidence removed.

**Nothing is re-modelled.** Every backtest comes from Module 013 through Module 016,
every cost from Module 014, every number from Module 019, every perturbation from
Module 020. There is no second metric definition, no second cost model and no second
implementation of anything here.

Two limitations are stated on every result rather than left in documentation. **No
multiple-testing correction is applied** - the trial count is recorded, and nothing
is adjusted on the strength of it. **No significance claim is made** anywhere, in any
form: a selected candidate's Sharpe ratio is the maximum over however many trials the
run recorded, and it is not an unbiased estimate of anything.

Boundary
    Layer: **application**.
    Depends on the kernel, utilities, the domain, configuration, observability, and -
    inside its own layer - on :mod:`aqrp.strategies` for the rule,
    :mod:`aqrp.engine`, :mod:`aqrp.execution` and :mod:`aqrp.portfolio` for the
    evaluation, :mod:`aqrp.datasets` for the split vocabulary and identities,
    :mod:`aqrp.validation` for the data gate, :mod:`aqrp.statistics` for every number
    and :mod:`aqrp.robustness` for the robustness gate. It may not import any module
    above it: ``ml``, ``experiments``, ``research``, ``knowledge``, ``memory`` or
    ``agents``, nor any package owned by a roadmap module numbered after 021.
    Declared in ``architecture.yaml`` under ``boundaries:`` and recorded in
    `ADR-0029 <../../../docs/adr/0029-optimisation-searches-and-records-every-candidate.md>`_.

    It also implements **no machine learning**: no surrogate model, no Bayesian
    optimisation, no reinforcement learning, no learned acquisition function. Those
    are models, models belong to Module 022, and the ask/tell searcher protocol is
    shaped so that they can be added there without this engine changing.

Submodules:
    budget: What a run may spend, and the only reasons it may stop early.
    cache: Measurements, keyed so one dataset version's backtest never serves another.
    candidate: One candidate, and everything that became of it.
    constraints: What a candidate must satisfy, evaluated apart from what it optimises.
    context: The live objects a run executes against.
    engine: Propose, evaluate, judge, record, select - the public entry point.
    enums: The closed vocabularies a run is described with.
    errors: The typed failures.
    evaluation: Which data a candidate is measured on, and which of it the search may see.
    identity: Which optimisation this was, derived from its inputs alone.
    objectives: What a search is asked to improve, with the direction always declared.
    parallel: Running evaluations at once without letting the schedule decide anything.
    pipeline: One candidate through Modules 016, 013, 019 and 020, nothing reimplemented.
    protocols: What the engine requires of the thing that measures a candidate.
    request: One specification and one context, with the gates checked before the start.
    result: Everything one run did, including the parts nobody wants to quote.
    searchers: Grid and random search, behind an ask/tell protocol.
    selection: How the winner - or the shortlist, or nothing - is chosen.
    space: What may vary, over which domain, under which condition.
    spec: One optimisation, completely specified, before anything runs.

See ``docs/OPTIMIZATION.md`` for the search-space model, the objective model, the
anti-overfitting controls, the multiple-testing metadata and the limitations.
"""

from __future__ import annotations

from aqrp.optimization.budget import BudgetLedger, BudgetSpec, StoppingSpec, StoppingThreshold
from aqrp.optimization.cache import DEFAULT_CACHE_ENTRIES, CacheStatistics, EvaluationCache
from aqrp.optimization.candidate import (
    Candidate,
    CandidateResult,
    FailureRecord,
    SegmentMeasurement,
)
from aqrp.optimization.constraints import (
    DEFAULT_TOLERANCE,
    ConstraintEvaluation,
    ConstraintSpec,
    compare,
)
from aqrp.optimization.context import OptimizationContext, SegmentData, options_fingerprint
from aqrp.optimization.engine import CARDINALITY_LIMIT, OptimizationEngine
from aqrp.optimization.enums import (
    CandidateStatus,
    ConditionOperator,
    ConstraintOperator,
    ErrorClass,
    EvaluationSource,
    FailureStage,
    GatePolicy,
    HeldOutAccess,
    ObjectiveDirection,
    ObjectiveStatus,
    ParameterKind,
    SearchFamily,
    SelectionKind,
    TerminationReason,
)
from aqrp.optimization.errors import (
    CandidateEvaluationError,
    EvaluationTimeoutError,
    GateUnsatisfiedError,
    HeldOutAccessError,
    OptimizationConfigError,
    OptimizationError,
    SearcherNotFoundError,
    SearchSpaceError,
)
from aqrp.optimization.evaluation import EvaluationSegment, EvaluationSpec
from aqrp.optimization.identity import (
    OPTIMIZATION_ENGINE_VERSION,
    OptimizationIdentity,
    candidate_id,
    derive_identity,
    evaluation_id,
)
from aqrp.optimization.objectives import (
    NO_COMPOSITE_NOTE,
    ObjectiveSpec,
    ObjectiveValue,
    ScalarScore,
    scalarise,
)
from aqrp.optimization.parallel import (
    EvaluationExecutor,
    SequentialExecutor,
    ThreadedExecutor,
    build_executor,
)
from aqrp.optimization.pipeline import BacktestEvaluator, evaluation_key, gates_fingerprint
from aqrp.optimization.protocols import CandidateEvaluator
from aqrp.optimization.request import OptimizationRequest
from aqrp.optimization.result import (
    DATA_SNOOPING_NOTE,
    HELD_OUT_NOTE,
    MULTIPLE_TESTING_NOTE,
    ExecutionMetadata,
    OptimizationResult,
    SearchStatistics,
)
from aqrp.optimization.searchers import (
    GRID_SEARCHER,
    RANDOM_SEARCHER,
    RNG_ALGORITHM,
    BaseSearcher,
    GridSearcher,
    RandomSearcher,
    Searcher,
    SearcherRegistry,
    SearcherSpec,
    all_searchers,
    default_registry,
)
from aqrp.optimization.selection import (
    RankedCandidate,
    Selection,
    SelectionPolicy,
    dominates,
    select,
)
from aqrp.optimization.space import (
    MAX_ENUMERATED_CONFIGURATIONS,
    Condition,
    Configuration,
    ParameterSpec,
    SearchSpace,
)
from aqrp.optimization.spec import OptimizationSpec

__all__ = [
    "CARDINALITY_LIMIT",
    "DATA_SNOOPING_NOTE",
    "DEFAULT_CACHE_ENTRIES",
    "DEFAULT_TOLERANCE",
    "GRID_SEARCHER",
    "HELD_OUT_NOTE",
    "MAX_ENUMERATED_CONFIGURATIONS",
    "MULTIPLE_TESTING_NOTE",
    "NO_COMPOSITE_NOTE",
    "OPTIMIZATION_ENGINE_VERSION",
    "RANDOM_SEARCHER",
    "RNG_ALGORITHM",
    "BacktestEvaluator",
    "BaseSearcher",
    "BudgetLedger",
    "BudgetSpec",
    "CacheStatistics",
    "Candidate",
    "CandidateEvaluationError",
    "CandidateEvaluator",
    "CandidateResult",
    "CandidateStatus",
    "Condition",
    "ConditionOperator",
    "Configuration",
    "ConstraintEvaluation",
    "ConstraintOperator",
    "ConstraintSpec",
    "ErrorClass",
    "EvaluationCache",
    "EvaluationExecutor",
    "EvaluationSegment",
    "EvaluationSource",
    "EvaluationSpec",
    "EvaluationTimeoutError",
    "ExecutionMetadata",
    "FailureRecord",
    "FailureStage",
    "GatePolicy",
    "GateUnsatisfiedError",
    "GridSearcher",
    "HeldOutAccess",
    "HeldOutAccessError",
    "ObjectiveDirection",
    "ObjectiveSpec",
    "ObjectiveStatus",
    "ObjectiveValue",
    "OptimizationConfigError",
    "OptimizationContext",
    "OptimizationEngine",
    "OptimizationError",
    "OptimizationIdentity",
    "OptimizationRequest",
    "OptimizationResult",
    "OptimizationSpec",
    "ParameterKind",
    "ParameterSpec",
    "RandomSearcher",
    "RankedCandidate",
    "ScalarScore",
    "SearchFamily",
    "SearchSpace",
    "SearchSpaceError",
    "SearchStatistics",
    "Searcher",
    "SearcherNotFoundError",
    "SearcherRegistry",
    "SearcherSpec",
    "SegmentData",
    "SegmentMeasurement",
    "Selection",
    "SelectionKind",
    "SelectionPolicy",
    "SequentialExecutor",
    "StoppingSpec",
    "StoppingThreshold",
    "TerminationReason",
    "ThreadedExecutor",
    "all_searchers",
    "build_executor",
    "candidate_id",
    "compare",
    "default_registry",
    "derive_identity",
    "dominates",
    "evaluation_id",
    "evaluation_key",
    "gates_fingerprint",
    "options_fingerprint",
    "scalarise",
    "select",
]
