"""The engine: propose, evaluate, judge, record, select - in that order and no other.

Everything the module promises is enforced in one loop, and the order of the loop is
the whole design.

    ask the searcher -> deduplicate -> evaluate -> read objectives -> check
    constraints -> record -> tell the searcher -> check the budget

**The searcher proposes and the engine judges.** A searcher never sees an objective,
a constraint or a metric; the engine reads all three off the measurements. That is
what makes the record trustworthy: the thing that chose what to try could not know
what "good" meant.

**Every proposal is recorded.** A duplicate becomes a ``SKIPPED`` candidate saying so.
A configuration the strategy refuses becomes ``INVALID``. An evaluation that raises
becomes ``ERROR`` with its stage and classification. One that runs out of time becomes
``TIMEOUT``. A complete measurement that breaks a constraint becomes ``INFEASIBLE``
with the reason. Only a complete measurement that satisfies every constraint is
``SUCCESS``. Nothing is dropped, because the trial count is the input to every
correction a later module will apply.

**The budget binds before the searcher is asked and after every result.** A run never
exceeds a bound it was given, and the reason it stopped is recorded even when nothing
unusual happened - "the search finished" and "the search ran out of budget" produce
identical candidate tables and opposite conclusions.

**Parallelism changes when work happens and nothing else.** Results are reassembled
in proposal order before anything reads them, so the candidate table, the searcher's
``tell``, the ranking and the selection are byte-identical at any width.

**Selection happens once, at the end, under the declared policy.** With no policy the
engine returns every feasible candidate and chooses no winner.
"""

from __future__ import annotations

import time
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Final

from aqrp.__about__ import __version__
from aqrp.optimization.budget import BudgetLedger
from aqrp.optimization.candidate import Candidate, CandidateResult, FailureRecord
from aqrp.optimization.enums import (
    CandidateStatus,
    ErrorClass,
    EvaluationSource,
    FailureStage,
    GatePolicy,
    HeldOutAccess,
    ObjectiveStatus,
    SearchFamily,
    SelectionKind,
    TerminationReason,
)
from aqrp.optimization.errors import CandidateEvaluationError, EvaluationTimeoutError
from aqrp.optimization.identity import OPTIMIZATION_ENGINE_VERSION, candidate_id
from aqrp.optimization.objectives import ObjectiveValue, scalarise
from aqrp.optimization.parallel import build_executor
from aqrp.optimization.pipeline import BacktestEvaluator, evaluation_key
from aqrp.optimization.result import (
    DATA_SNOOPING_NOTE,
    HELD_OUT_NOTE,
    MULTIPLE_TESTING_NOTE,
    ExecutionMetadata,
    OptimizationResult,
    SearchStatistics,
)
from aqrp.optimization.searchers import default_registry
from aqrp.optimization.selection import select

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from aqrp.optimization.cache import EvaluationCache
    from aqrp.optimization.candidate import SegmentMeasurement
    from aqrp.optimization.constraints import ConstraintEvaluation
    from aqrp.optimization.evaluation import EvaluationSegment
    from aqrp.optimization.protocols import CandidateEvaluator
    from aqrp.optimization.request import OptimizationRequest
    from aqrp.optimization.searchers import Searcher, SearcherRegistry, SearcherSpec
    from aqrp.optimization.space import Configuration
    from aqrp.optimization.spec import OptimizationSpec
    from aqrp.statistics.spec import MetricSpec

__all__ = ["CARDINALITY_LIMIT", "OptimizationEngine"]

#: How many configurations the engine will count before reporting the space's
#: cardinality as unknown. Counting means enumerating, and a run should not spend a
#: minute counting a grid it is about to sample two hundred points from. ``None`` is
#: reported rather than an estimate, because a coverage figure gets quoted as exact.
CARDINALITY_LIMIT: Final[int] = 10_000


class OptimizationEngine:
    """Runs one optimisation and records everything it did.

    Example:
        >>> engine = OptimizationEngine()
        >>> [item.searcher_id for item in engine.available_searchers()]
        ['grid', 'random']
        >>> engine.engine_version
        '1.0.0'
    """

    __slots__ = ("_clock", "cache", "engine_version", "evaluator", "registry")

    def __init__(
        self,
        *,
        evaluator: CandidateEvaluator | None = None,
        registry: SearcherRegistry | None = None,
        cache: EvaluationCache | None = None,
        clock: Callable[[], float] = time.monotonic,
        engine_version: str = OPTIMIZATION_ENGINE_VERSION,
    ) -> None:
        """Build an engine.

        Args:
            evaluator: What measures a candidate;
                :class:`~aqrp.optimization.pipeline.BacktestEvaluator` when omitted.
            registry: The searchers to draw on; the two built-in ones when omitted.
                Passed in rather than discovered, so that a searcher registered by
                one caller cannot change what another caller in the same process
                searches with.
            cache: An optional evaluation cache. Not global and not created by
                default: a cache a caller did not ask for is a cache whose contents
                depend on execution order.
            clock: The monotonic clock the wall-clock budget reads. Injected so a
                caller can make that bound deterministic; nothing it returns reaches
                an identity.
            engine_version: This package's version, which reaches every identity.
        """
        self.evaluator: CandidateEvaluator = (
            evaluator if evaluator is not None else BacktestEvaluator(engine_version=engine_version)
        )
        self.registry: SearcherRegistry = registry if registry is not None else default_registry()
        self.cache = cache
        self._clock = clock
        self.engine_version = engine_version

    def available_searchers(self) -> tuple[SearcherSpec, ...]:
        """Return the declaration of every searcher this engine can use.

        Returns:
            The specifications, in identifier order - what each method does and what
            it cannot tell you. What ``aqrp optimize list-searchers`` renders.
        """
        return self.registry.specs()

    def available_objectives(self) -> tuple[MetricSpec, ...]:
        """Return every Module 019 metric an objective or a constraint may name.

        Returns:
            The metric specifications, in identifier order. Each carries a
            ``direction`` field that this module **does not read**: it is renderer
            metadata, and an objective's direction is always declared by the caller.
        """
        from aqrp.statistics.catalogue import default_registry as metrics  # noqa: PLC0415

        return metrics().specs()

    def optimize(self, request: OptimizationRequest) -> OptimizationResult:
        """Run one optimisation from end to end.

        Args:
            request: The specification and the context it runs against.

        Returns:
            The whole record: every candidate, the selection, the search statistics,
            the termination reason, the warnings and the standing limitations.

        Raises:
            GateUnsatisfiedError: If a declared gate cannot be honoured, or a segment
                the protocol declares has no data. Raised before the first candidate.
            SearcherNotFoundError: If the specification names a searcher nothing
                registers.
            OptimizationConfigError: If the searcher refuses the run - a stochastic
                method with no candidate budget, for instance.
        """
        started = time.perf_counter()
        request.check_gates()
        spec = request.spec
        searcher = self.registry.require(spec.searcher_id)
        searcher.start(
            spec.space, seed=spec.seed, budget=spec.budget, options=spec.searcher_options
        )
        ledger = BudgetLedger(spec.budget, spec.stopping, clock=self._clock)
        results, termination = self._search(request, searcher, ledger)
        return self._finish(
            request,
            results,
            ledger,
            termination,
            searcher=searcher,
            duration_ms=(time.perf_counter() - started) * 1000.0,
        )

    def evaluate_candidate(
        self, request: OptimizationRequest, configuration: Configuration
    ) -> CandidateResult:
        """Evaluate one configuration under a run's specification, without searching.

        Args:
            request: The specification and the context.
            configuration: The resolved point in the space.

        Returns:
            The candidate result: its measurements, its objective values, its
            constraint outcomes and its status - the same record a candidate produced
            inside a search would carry, with the same identity.
        """
        candidate = Candidate(
            candidate_id=candidate_id(configuration, engine_version=self.engine_version),
            index=0,
            configuration=configuration,
            searcher_id=request.spec.searcher_id,
            space_id=request.spec.space.space_id,
            source={"origin": "evaluate_candidate"},
        )
        return self._evaluate(candidate, request)

    # ------------------------------------------------------------------ the loop

    def _search(
        self, request: OptimizationRequest, searcher: Searcher, ledger: BudgetLedger
    ) -> tuple[list[CandidateResult], TerminationReason]:
        """Propose, evaluate and record until a bound binds or the searcher is done.

        Args:
            request: The specification and the context.
            searcher: The started searcher.
            ledger: The budget counters.

        Returns:
            Every candidate result in generation order, and why the run stopped.
        """
        spec = request.spec
        executor = build_executor(spec.budget.max_parallel)
        results: list[CandidateResult] = []
        seen: set[str] = set()
        termination = TerminationReason.SEARCH_EXHAUSTED
        try:
            while True:
                reason = ledger.may_generate()
                if reason is not None:
                    termination = reason
                    break
                proposals = searcher.ask(ledger.batch_size())
                if not proposals:
                    termination = TerminationReason.SEARCH_EXHAUSTED
                    break
                ledger.record_generated(len(proposals))
                batch, skipped = self._prepare(proposals, request, seen, len(results))
                results.extend(skipped)
                outcomes = executor.run(lambda item: self._evaluate(item, request), batch)
                evaluated, stop = self._record(batch, outcomes, ledger)
                results.extend(evaluated)
                searcher.tell(tuple(evaluated))
                if stop is not None:
                    termination = stop
                    break
                if searcher.is_exhausted:
                    termination = TerminationReason.SEARCH_EXHAUSTED
                    break
        finally:
            closer = getattr(executor, "close", None)
            if callable(closer):
                closer()
        return results, termination

    def _prepare(
        self,
        proposals: Sequence[Configuration],
        request: OptimizationRequest,
        seen: set[str],
        offset: int,
    ) -> tuple[list[Candidate], list[CandidateResult]]:
        """Turn proposals into candidates, recording the duplicates as skipped.

        Args:
            proposals: What the searcher offered, in proposal order.
            request: The specification and the context.
            seen: The candidate identifiers already proposed, updated in place.
            offset: How many candidates have already been recorded, so that the
                generation index is continuous across batches.

        Returns:
            The candidates to evaluate, and a skipped result for each duplicate. A
            duplicate is recorded rather than silently dropped: a grid that proposed
            one twice and a random search that redrew one are different facts about a
            search, and both belong in the record.
        """
        batch: list[Candidate] = []
        skipped: list[CandidateResult] = []
        for position, configuration in enumerate(proposals):
            identifier = candidate_id(configuration, engine_version=self.engine_version)
            candidate = Candidate(
                candidate_id=identifier,
                index=offset + position,
                configuration=configuration,
                searcher_id=request.spec.searcher_id,
                space_id=request.spec.space.space_id,
            )
            if identifier in seen:
                skipped.append(
                    CandidateResult(
                        candidate=candidate,
                        status=CandidateStatus.SKIPPED,
                        failure=FailureRecord(
                            stage=FailureStage.GENERATION,
                            error_class=ErrorClass.SPECIFICATION,
                            reason="this configuration was already proposed in this run",
                        ),
                    )
                )
                continue
            seen.add(identifier)
            batch.append(candidate)
        return batch, skipped

    @staticmethod
    def _record(
        batch: Sequence[Candidate],
        outcomes: Sequence[CandidateResult | BaseException],
        ledger: BudgetLedger,
    ) -> tuple[list[CandidateResult], TerminationReason | None]:
        """Fold a batch's outcomes into results, in proposal order.

        Args:
            batch: The candidates, in proposal order.
            outcomes: What each produced, in the same order.
            ledger: The budget counters.

        Returns:
            The results and the first stopping reason any of them triggered. The
            whole batch is recorded even when the first result ends the run: work
            that was done is evidence, and discarding it would understate the trial
            count.
        """
        results: list[CandidateResult] = []
        stop: TerminationReason | None = None
        for candidate, outcome in zip(batch, outcomes, strict=True):
            result = (
                outcome if isinstance(outcome, CandidateResult) else _unexpected(candidate, outcome)
            )
            results.append(result)
            ledger.record_result(result.status)
            reason = ledger.after_result(result.status, result.objective_values())
            if stop is None:
                stop = reason
        return results, stop

    # ------------------------------------------------------------ one candidate

    def _evaluate(self, candidate: Candidate, request: OptimizationRequest) -> CandidateResult:
        """Measure one candidate on every segment, then judge it.

        Args:
            candidate: What to evaluate.
            request: The specification and the context.

        Returns:
            The result. A failure at any stage becomes a recorded candidate with its
            stage, its classification and its reason rather than an exception - the
            engine's caller asked for a search, and one candidate meeting an
            unexpected shape must not discard the other three hundred and ninety-nine.
        """
        spec = request.spec
        started = time.perf_counter()
        measurements: list[SegmentMeasurement] = []
        try:
            measurements.extend(
                self._measure(candidate, segment, request)
                for segment in spec.evaluation.measured_segments()
            )
        except EvaluationTimeoutError as error:
            return _failed(candidate, error, status=CandidateStatus.TIMEOUT)
        except CandidateEvaluationError as error:
            return _failed(candidate, error, status=_status_of(error))
        objectives = _objectives(spec, measurements)
        constraints = _constraints(spec, measurements)
        feasible = all(item.satisfied for item in constraints)
        score = (
            scalarise(spec.objectives, {item.objective_id: item for item in objectives})
            if spec.selection.kind is SelectionKind.WEIGHTED_OBJECTIVE
            else None
        )
        return CandidateResult(
            candidate=candidate,
            status=CandidateStatus.SUCCESS if feasible else CandidateStatus.INFEASIBLE,
            measurements=tuple(measurements),
            objectives=objectives,
            constraints=constraints,
            score=score,
            warnings=tuple(warning for item in measurements for warning in item.warnings),
            duration_seconds=time.perf_counter() - started,
        )

    def _measure(
        self,
        candidate: Candidate,
        segment: EvaluationSegment,
        request: OptimizationRequest,
    ) -> SegmentMeasurement:
        """Measure one candidate on one segment, through the cache when there is one.

        Args:
            candidate: What to evaluate.
            segment: Which segment to measure it on.
            request: The specification and the context.

        Returns:
            The measurement, marked as computed or served from the cache. The key is
            the evaluation identity, which covers the candidate, the dataset version,
            the strategy, the statistics conventions, the execution configuration,
            the gates and the engine version - so a measurement is never reused
            across a change to any of them.
        """
        spec, context = request.spec, request.context
        cache = context.cache if context.cache is not None else self.cache
        key = evaluation_key(
            candidate, segment, spec.evaluation, context, engine_version=self.engine_version
        )
        if cache is not None:
            found = cache.get(key)
            if found is not None:
                return replace(found, source=EvaluationSource.CACHE)
        measurement = self.evaluator.measure(
            candidate,
            segment,
            spec.evaluation,
            context,
            metrics=spec.metric_ids(),
        )
        if cache is not None:
            cache.put(key, measurement)
        return measurement

    # ---------------------------------------------------------------- finishing

    def _finish(
        self,
        request: OptimizationRequest,
        results: Sequence[CandidateResult],
        ledger: BudgetLedger,
        termination: TerminationReason,
        *,
        searcher: Searcher,
        duration_ms: float,
    ) -> OptimizationResult:
        """Select, count and assemble the record.

        Args:
            request: The specification and the context.
            results: Every candidate result, in generation order.
            ledger: The budget counters.
            termination: Why the run stopped.
            searcher: The searcher that proposed the candidates.
            duration_ms: How long the run took.

        Returns:
            The optimisation result.
        """
        spec = request.spec
        selection = select(spec.selection, spec.objectives, results)
        statistics = _statistics(spec, results, ledger, termination)
        described = getattr(searcher, "describe", None)
        cache = request.context.cache if request.context.cache is not None else self.cache
        return OptimizationResult(
            identity=request.identity(engine_version=self.engine_version),
            spec=spec,
            candidates=tuple(results),
            selection=selection,
            statistics=statistics,
            termination=termination,
            warnings=_warnings(request, termination, searcher),
            notes=_notes(spec),
            execution=ExecutionMetadata(
                duration_ms=duration_ms,
                parallel_width=spec.budget.max_parallel,
                cache={} if cache is None else cache.statistics().describe(),
                engine_version=self.engine_version,
                searcher=described() if callable(described) else searcher.spec.describe(),
                platform_version=__version__,
            ),
        )

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return (
            f"OptimizationEngine(searchers={list(self.registry.ids())}, "
            f"cache={self.cache is not None})"
        )


def _objectives(
    spec: OptimizationSpec, measurements: Sequence[SegmentMeasurement]
) -> tuple[ObjectiveValue, ...]:
    """Read every declared objective off the measurements.

    Args:
        spec: The run's specification.
        measurements: What the candidate measured, one per segment.

    Returns:
        One value per objective, in declaration order, each with its own status. An
        objective whose segment was not measured is ``NOT_EVALUATED`` rather than
        absent, so the row count is the same for every candidate.
    """
    by_segment = {item.segment_id: item for item in measurements}
    values: list[ObjectiveValue] = []
    for objective in spec.objectives:
        segment = spec.evaluation.resolve(objective.segment_id)
        measurement = by_segment.get(segment.segment_id)
        if measurement is None:
            values.append(
                ObjectiveValue(
                    objective_id=objective.objective_id,
                    metric_id=objective.metric_id,
                    direction=objective.direction,
                    segment_id=segment.segment_id,
                    status=ObjectiveStatus.NOT_EVALUATED,
                    reason="this segment was not measured for this candidate",
                )
            )
            continue
        values.append(
            objective.read(measurement.values, measurement.measured, segment_id=segment.segment_id)
        )
    return tuple(values)


def _constraints(
    spec: OptimizationSpec, measurements: Sequence[SegmentMeasurement]
) -> tuple[ConstraintEvaluation, ...]:
    """Evaluate every declared constraint against the measurements.

    Args:
        spec: The run's specification.
        measurements: What the candidate measured, one per segment.

    Returns:
        One outcome per constraint, in declaration order. A constraint whose segment
        was not measured is **not satisfied**, with that as its reason: a candidate
        that could not be checked has not passed the check.
    """
    by_segment = {item.segment_id: item for item in measurements}
    outcomes: list[ConstraintEvaluation] = []
    for constraint in spec.constraints:
        segment = spec.evaluation.resolve(constraint.segment_id)
        measurement = by_segment.get(segment.segment_id)
        if measurement is None:
            outcomes.append(constraint.check(None, segment_id=segment.segment_id))
            continue
        outcomes.append(
            constraint.evaluate(
                measurement.values, measurement.measured, segment_id=segment.segment_id
            )
        )
    return tuple(outcomes)


def _statistics(
    spec: OptimizationSpec,
    results: Sequence[CandidateResult],
    ledger: BudgetLedger,
    termination: TerminationReason,
) -> SearchStatistics:
    """Count what the search did.

    Args:
        spec: The run's specification.
        results: Every candidate result.
        ledger: The budget counters.
        termination: Why the run stopped. Recorded on the result rather than here,
            and read here only to leave the counts alone - a truncated search counts
            exactly what it did.

    Returns:
        The statistics a multiple-testing correction needs, none of them derived
        from the values the search produced.
    """
    del termination
    measurements = [item for result in results for item in result.measurements]
    return SearchStatistics(
        generated=ledger.generated,
        evaluated=ledger.evaluated,
        distinct=len({item.candidate_id for item in results}),
        successes=sum(1 for item in results if item.status is CandidateStatus.SUCCESS),
        infeasible=sum(1 for item in results if item.status is CandidateStatus.INFEASIBLE),
        failed=sum(1 for item in results if item.has_failed),
        skipped=sum(1 for item in results if item.status is CandidateStatus.SKIPPED),
        duplicates=sum(
            1
            for item in results
            if item.status is CandidateStatus.SKIPPED
            and item.failure is not None
            and item.failure.stage is FailureStage.GENERATION
        ),
        objective_evaluations=sum(len(item.objectives) for item in results),
        constraint_evaluations=sum(len(item.constraints) for item in results),
        cache_hits=sum(1 for item in measurements if item.source is EvaluationSource.CACHE),
        segments_measured=len(measurements),
        held_out_measured=sum(1 for item in measurements if item.held_out),
        space_cardinality=spec.space.cardinality(limit=CARDINALITY_LIMIT),
        seed=spec.seed,
        searcher_id=spec.searcher_id,
        validation_policy=str(spec.evaluation.validation_policy),
        robustness_policy=str(spec.evaluation.robustness_policy),
        test_access=str(spec.evaluation.test_access),
    )


def _warnings(
    request: OptimizationRequest, termination: TerminationReason, searcher: Searcher
) -> tuple[str, ...]:
    """Return everything about the run a reader must be told without asking.

    Args:
        request: The specification and the context.
        termination: Why the run stopped.
        searcher: The searcher that proposed the candidates.

    Returns:
        The warnings, in a fixed order so two identical runs produce identical
        records.
    """
    spec = request.spec
    found: list[str] = []
    if spec.evaluation.test_access is HeldOutAccess.ALLOWED:
        found.append(
            "this run was permitted to select against a held-out segment; any figure "
            "reported from it is in-sample with respect to this search"
        )
    if spec.evaluation.validation_policy is GatePolicy.DISABLED:
        found.append("no Module 018 data-validation gate was applied to this run")
    if spec.evaluation.robustness_policy is GatePolicy.DISABLED:
        found.append("no Module 020 robustness gate was applied to this run")
    if (
        searcher.spec.family is SearchFamily.ENUMERATIVE
        and termination is not TerminationReason.SEARCH_EXHAUSTED
    ):
        found.append(
            f"the enumeration stopped early ({termination.value}); this run did not "
            "cover the declared domain and its coverage figure is partial"
        )
    if not spec.objectives:
        found.append("no objective was declared; this run measured and selected nothing")
    found.extend(request.context.warnings())
    return tuple(found)


def _notes(spec: OptimizationSpec) -> tuple[str, ...]:
    """Return the standing limitations embedded in every result document.

    Args:
        spec: The run's specification.

    Returns:
        The multiple-testing note, the data-snooping note, and the held-out note when
        the protocol declares a held-out segment.
    """
    notes = [MULTIPLE_TESTING_NOTE, DATA_SNOOPING_NOTE]
    if spec.evaluation.held_out_segments():
        notes.append(HELD_OUT_NOTE)
    return tuple(notes)


def _status_of(error: CandidateEvaluationError) -> CandidateStatus:
    """Return the status a failed evaluation implies.

    Args:
        error: The failure, whose context carries the stage and classification the
            pipeline recorded.

    Returns:
        ``INVALID`` when the configuration itself could not be turned into a run -
        a specification problem no amount of re-running fixes - and ``ERROR``
        otherwise.
    """
    context = error.context or {}
    if context.get("error_class") == str(ErrorClass.SPECIFICATION):
        return CandidateStatus.INVALID
    return CandidateStatus.ERROR


def _failed(
    candidate: Candidate, error: CandidateEvaluationError, *, status: CandidateStatus
) -> CandidateResult:
    """Turn a raised evaluation into a recorded candidate.

    Args:
        candidate: What was being evaluated.
        error: What was raised, with the stage and classification in its context.
        status: The status the failure implies.

    Returns:
        The result: no measurement, no objective value, and a failure record naming
        the stage, the classification, the original exception and the reason.
    """
    context: dict[str, Any] = dict(error.context or {})
    return CandidateResult(
        candidate=candidate,
        status=status,
        failure=FailureRecord(
            stage=_stage_of(context),
            error_class=_class_of(context),
            reason=str(context.get("reason", "")) or str(error),
            exception=str(context.get("exception", type(error).__name__)),
            segment_id=str(context.get("segment_id", "")),
            context=context,
        ),
    )


def _unexpected(candidate: Candidate, error: BaseException) -> CandidateResult:
    """Turn an exception the pipeline did not classify into a recorded candidate.

    Args:
        candidate: What was being evaluated.
        error: What was raised.

    Returns:
        The result, classified ``UNKNOWN`` rather than assigned to the nearest
        plausible class. An engine that guessed would make its own taxonomy
        untrustworthy.
    """
    if isinstance(error, EvaluationTimeoutError):
        return _failed(candidate, error, status=CandidateStatus.TIMEOUT)
    if isinstance(error, CandidateEvaluationError):
        return _failed(candidate, error, status=_status_of(error))
    return CandidateResult(
        candidate=candidate,
        status=CandidateStatus.ERROR,
        failure=FailureRecord(
            stage=FailureStage.OBJECTIVE,
            error_class=ErrorClass.UNKNOWN,
            reason=str(error),
            exception=type(error).__name__,
        ),
    )


def _stage_of(context: dict[str, Any]) -> FailureStage:
    """Return the stage a failure context names.

    Args:
        context: The exception's context.

    Returns:
        The stage, or ``BACKTEST`` when the context names none - which happens only
        for an evaluator that did not follow the convention, and is recorded as the
        stage where an unlabelled failure most plausibly happened.
    """
    named = str(context.get("stage", ""))
    for stage in FailureStage:
        if named == str(stage):
            return stage
    return FailureStage.BACKTEST


def _class_of(context: dict[str, Any]) -> ErrorClass:
    """Return the classification a failure context names.

    Args:
        context: The exception's context.

    Returns:
        The classification, or ``UNKNOWN`` when the context names none.
    """
    named = str(context.get("error_class", ""))
    for kind in ErrorClass:
        if named == str(kind):
            return kind
    return ErrorClass.UNKNOWN
