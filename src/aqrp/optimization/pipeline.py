"""The evaluation pipeline: one candidate, four modules, nothing reimplemented.

    Configuration -> Strategy (016) -> Backtest (013/014/015) -> Statistics (019)
    -> Robustness (020) -> SegmentMeasurement

Every step is delegated. This module builds no equity curve, computes no metric,
models no cost, applies no perturbation and defines no threshold. It calls
:func:`~aqrp.strategies.integration.run_strategy`,
:func:`~aqrp.statistics.analyzer.analyse_backtest` and
:class:`~aqrp.robustness.analyzer.RobustnessAnalyzer`, in that order, and turns what
they return into the small record the optimiser keeps. If a number in an
optimisation result disagrees with the module that owns it, that is a bug here and
nowhere else - there is no second implementation to diverge.

**The evaluator never sees an objective.** Its signature carries the metric
identifiers to measure and nothing about what they are for: no direction, no
threshold, no weight, no selection policy. A component that could see which way
"better" runs is a component that could be written to produce it, and the same
argument Module 020 makes for keeping a perturbation away from a measurement applies
here to keeping a measurement away from an objective.

**One statistics configuration for the whole run.** Every candidate is measured
under the conventions on the context, and the configuration identifier is recorded
on every measurement. Candidates measured under different annualisation conventions
are not comparable, and a search that ranked them would be ranking the conventions.

**Robustness runs per candidate, from experiments the caller supplied.** This module
does not choose a perturbation - Module 020 forbids that, and so does this one. What
it does is count: how many scenarios failed, how many thresholds the caller declared
were breached. Counted, never scored, and never folded into an objective unless the
caller wrote a constraint that reads one.

**Timeouts are not enforced here.** Nothing in this pipeline can interrupt a running
backtest, so a per-candidate time limit would be a promise the architecture cannot
keep. The wall-clock budget is checked between candidates by the engine, and an
evaluator that genuinely can interrupt itself raises
:class:`~aqrp.optimization.errors.EvaluationTimeoutError`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from aqrp.core.errors import PlatformError
from aqrp.optimization.candidate import SegmentMeasurement
from aqrp.optimization.enums import ErrorClass, EvaluationSource, FailureStage, GatePolicy
from aqrp.optimization.errors import CandidateEvaluationError
from aqrp.optimization.identity import OPTIMIZATION_ENGINE_VERSION, evaluation_id
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from aqrp.engine.result import BacktestResult
    from aqrp.optimization.candidate import Candidate
    from aqrp.optimization.context import OptimizationContext
    from aqrp.optimization.evaluation import EvaluationSegment, EvaluationSpec
    from aqrp.robustness.result import RobustnessResult
    from aqrp.statistics.result import PerformanceResult
    from aqrp.strategies.integration import StrategyRun

__all__ = ["BacktestEvaluator", "evaluation_key", "gates_fingerprint"]


def gates_fingerprint(spec: EvaluationSpec) -> str:
    """Return the digest of the gate policies in force.

    Args:
        spec: The evaluation protocol.

    Returns:
        A hex digest over the validation policy, the robustness policy and the
        held-out access policy. It is part of every evaluation identity, so a
        measurement produced with the robustness gate off is never served to a run
        that asked for it on.
    """
    return hash_value(
        {
            "validation": str(spec.validation_policy),
            "robustness": str(spec.robustness_policy),
            "test_access": str(spec.test_access),
        }
    )


def evaluation_key(
    candidate: Candidate,
    segment: EvaluationSegment,
    spec: EvaluationSpec,
    context: OptimizationContext,
    *,
    engine_version: str = OPTIMIZATION_ENGINE_VERSION,
) -> str:
    """Return the evaluation identity of one candidate on one segment.

    Args:
        candidate: The candidate.
        segment: The segment it is measured on.
        spec: The evaluation protocol, for the gate policies.
        context: The run's context, for the statistics conventions, the execution
            configuration and the declared strategy identity.
        engine_version: This package's version.

    Returns:
        The identifier, which is also the cache key.

        The strategy component is the **declared** ``strategy_id@version`` from the
        context rather than the fingerprint of the object the factory returns, for
        one practical reason: a cache must be consulted *before* the work is done,
        and the produced strategy is not known until the factory has been called.
        The configuration is already in the candidate identity, and the factory is a
        function of it, so nothing is lost - and the fingerprint of what the factory
        actually produced is recorded on the measurement, where a factory that
        ignored its configuration becomes visible.
    """
    digest, _ = context.execution_digest(segment.segment_id)
    return evaluation_id(
        candidate.candidate_id,
        segment,
        strategy_fingerprint=f"{context.strategy_id}@{context.strategy_version}",
        statistics_config_id=context.statistics_config_id(),
        execution_fingerprint=digest,
        gates_fingerprint=gates_fingerprint(spec),
        engine_version=engine_version,
    )


class BacktestEvaluator:
    """Measures one candidate by running it through Modules 016, 013, 019 and 020.

    Example:
        >>> evaluator = BacktestEvaluator()
        >>> evaluator.engine_version
        '1.0.0'
    """

    __slots__ = ("engine_version",)

    def __init__(self, *, engine_version: str = OPTIMIZATION_ENGINE_VERSION) -> None:
        """Build an evaluator.

        Args:
            engine_version: This package's version, which reaches every evaluation
                identity and therefore every cache key.
        """
        self.engine_version = engine_version

    def measure(
        self,
        candidate: Candidate,
        segment: EvaluationSegment,
        spec: EvaluationSpec,
        context: OptimizationContext,
        *,
        metrics: tuple[str, ...] = (),
    ) -> SegmentMeasurement:
        """Measure one candidate on one evaluation segment.

        Args:
            candidate: The configuration to evaluate, with its identity.
            segment: Which segment to measure it on.
            spec: The evaluation protocol, for the gate policies.
            context: The run's data, strategy factory and conventions.
            metrics: Which Module 019 metrics to compute; every registered metric
                when empty. Supplied by the engine from the objectives and
                constraints, so that a run measures what it will read - and so that
                a constraint on a metric nobody computed is visibly unsatisfied
                rather than quietly satisfied.

        Returns:
            What was measured, with the identifiers of the artefacts that produced
            it, whatever the caller's gate policies asked for, and the warnings each
            module raised.

        Raises:
            CandidateEvaluationError: If the configuration could not be turned into a
                strategy, the backtest raised, the statistics raised or a required
                robustness analysis raised. The stage and the classification are in
                the exception's context, and the engine turns both into a recorded
                candidate rather than losing the run.
        """
        data = context.data_for(segment.segment_id)
        options = context.options_for(segment.segment_id)
        run = self._run(candidate, segment, context, options)
        performance = self._measure(candidate, segment, context, run.result, metrics)
        robustness = self._robustness(candidate, segment, spec, context, run)
        values, measured = self._values(performance, metrics)
        warnings = context.execution_digest(segment.segment_id)[1]
        return SegmentMeasurement(
            segment_id=segment.segment_id,
            role=str(segment.role),
            held_out=segment.is_held_out,
            evaluation_id=evaluation_key(
                candidate, segment, spec, context, engine_version=self.engine_version
            ),
            source=EvaluationSource.COMPUTED,
            values=values,
            measured=measured,
            run_id=run.result.manifest.fingerprint(),
            performance_id=performance.result_id,
            statistics_config_id=context.statistics_config_id(),
            strategy_fingerprint=self._strategy_fingerprint(run),
            validation_report_id="" if data.validation is None else data.validation.report_id,
            validation_status=("" if data.validation is None else str(data.validation.status)),
            robustness_result_id="" if robustness is None else robustness.result_id,
            robustness_failures=0 if robustness is None else self._robustness_failures(robustness),
            warnings=(
                *run.result.warnings,
                *performance.warnings,
                *warnings,
                *(() if robustness is None else _robustness_warnings(robustness)),
            ),
        )

    def _run(
        self,
        candidate: Candidate,
        segment: EvaluationSegment,
        context: OptimizationContext,
        options: dict[str, Any],
    ) -> StrategyRun:
        """Build the strategy and run the backtest.

        Args:
            candidate: The candidate.
            segment: The segment being measured.
            context: The run's context.
            options: The backtest options in force for this segment.

        Returns:
            The Module 016 run: the completed result and the runner that produced it.

        Raises:
            CandidateEvaluationError: If the factory refused the configuration, or
                the backtest raised. The two are separated by stage, because a
                configuration the strategy rejects is a specification problem and a
                backtest that raised is an evaluation problem.
        """
        from aqrp.strategies.integration import run_strategy  # noqa: PLC0415 - heavy import

        data = context.data_for(segment.segment_id)
        try:
            strategy = context.build(candidate.configuration)
        except Exception as error:
            raise _failure(
                candidate,
                segment,
                error,
                stage=FailureStage.STRATEGY,
                error_class=ErrorClass.SPECIFICATION,
            ) from error
        try:
            return run_strategy(strategy, data=data.bars, specs=data.specs, **options)
        except Exception as error:
            raise _failure(
                candidate,
                segment,
                error,
                stage=FailureStage.BACKTEST,
                error_class=ErrorClass.EVALUATION,
            ) from error

    def _measure(
        self,
        candidate: Candidate,
        segment: EvaluationSegment,
        context: OptimizationContext,
        result: BacktestResult,
        metrics: tuple[str, ...],
    ) -> PerformanceResult:
        """Measure the completed backtest with Module 019.

        Args:
            candidate: The candidate.
            segment: The segment being measured.
            context: The run's context.
            result: The completed backtest.
            metrics: Which metrics to compute.

        Returns:
            The performance record.

        Raises:
            CandidateEvaluationError: If the statistics raised.
        """
        from aqrp.statistics.analyzer import analyse_backtest  # noqa: PLC0415 - heavy import
        from aqrp.statistics.config import StatisticsConfig  # noqa: PLC0415 - heavy import

        config = context.statistics if context.statistics is not None else StatisticsConfig()
        try:
            return analyse_backtest(result, config=config, metrics=metrics)
        except PlatformError as error:
            raise _failure(
                candidate,
                segment,
                error,
                stage=FailureStage.STATISTICS,
                error_class=ErrorClass.EVALUATION,
            ) from error

    def _robustness(
        self,
        candidate: Candidate,
        segment: EvaluationSegment,
        spec: EvaluationSpec,
        context: OptimizationContext,
        run: StrategyRun,
    ) -> RobustnessResult | None:
        """Run the Module 020 analysis, when the protocol asks for one.

        Args:
            candidate: The candidate.
            segment: The segment being measured.
            spec: The evaluation protocol.
            context: The run's context.
            run: The completed backtest and its runner.

        Returns:
            The robustness result, or ``None`` when the gate is disabled or no
            experiment was supplied. The experiments are the caller's: this module
            does not invent a perturbation, exactly as Module 020 does not.

        Raises:
            CandidateEvaluationError: If the analysis raised. Under an ``OPTIONAL``
                policy the failure is still raised rather than swallowed - the engine
                records the candidate with its stage, which is the honest outcome; a
                gate that quietly produced nothing would be indistinguishable from
                one that passed.
        """
        if spec.robustness_policy is GatePolicy.DISABLED or not context.experiments:
            return None
        from aqrp.robustness.analyzer import RobustnessAnalyzer  # noqa: PLC0415 - heavy import
        from aqrp.robustness.baseline import Baseline  # noqa: PLC0415 - heavy import
        from aqrp.robustness.config import RobustnessConfig  # noqa: PLC0415 - heavy import
        from aqrp.robustness.context import RobustnessContext  # noqa: PLC0415 - heavy import

        config = context.robustness if context.robustness is not None else RobustnessConfig()
        data = context.data_for(segment.segment_id)
        try:
            baseline, observations = Baseline.from_backtest(
                run.result,
                strategy=run.runner.spec,
                validation=data.validation,
                dataset_id=segment.dataset_id,
                dataset_version=segment.dataset_version,
            )
            analysis = RobustnessContext.of(observations, config=config, baseline=baseline)
            return RobustnessAnalyzer(config).analyze(analysis, context.experiments)
        except PlatformError as error:
            raise _failure(
                candidate,
                segment,
                error,
                stage=FailureStage.ROBUSTNESS,
                error_class=ErrorClass.EVALUATION,
            ) from error

    @staticmethod
    def _robustness_failures(result: RobustnessResult) -> int:
        """Return how many robustness scenarios failed or breached a threshold.

        Args:
            result: The Module 020 analysis.

        Returns:
            The count. A count and not a score: Module 020 publishes no index and
            this module does not invent one on its behalf.
        """
        return len(result.failures) + len(result.threshold_failures())

    @staticmethod
    def _strategy_fingerprint(run: StrategyRun) -> str:
        """Return the strategy configuration's digest.

        Args:
            run: The completed run.

        Returns:
            The Module 016 identity fingerprint, or an empty string when the runner
            does not expose one.
        """
        spec = getattr(run.runner, "spec", None)
        identity = getattr(spec, "identity", None)
        fingerprint = getattr(identity, "fingerprint", None)
        return str(fingerprint()) if callable(fingerprint) else ""

    @staticmethod
    def _values(
        performance: PerformanceResult, metrics: tuple[str, ...]
    ) -> tuple[dict[str, float | None], tuple[str, ...]]:
        """Extract the metric values from a performance record.

        Args:
            performance: The Module 019 record.
            metrics: Which metrics were asked for; every computed one when empty.

        Returns:
            The values - ``None`` where a metric ran and has no value - and the
            identifiers the run actually computed. The second is not the first's key
            set: a metric that was asked for and not computed appears in neither, and
            the distinction is what makes an unsatisfied constraint on it honest.
        """
        computed = tuple(sorted(performance.values))
        wanted = metrics or computed
        values = {
            metric_id: performance.value_of(metric_id)
            for metric_id in wanted
            if metric_id in performance.values
        }
        return values, computed


def _robustness_warnings(result: RobustnessResult) -> tuple[str, ...]:
    """Return a one-line summary of what a robustness analysis could not do.

    Args:
        result: The Module 020 analysis.

    Returns:
        A warning naming the failed and skipped scenario counts, when there are any.
    """
    skipped, failed = len(result.skipped), len(result.failures)
    if not skipped and not failed:
        return ()
    return (
        f"robustness: {failed} scenario(s) failed and {skipped} were skipped for this candidate",
    )


def _failure(
    candidate: Candidate,
    segment: EvaluationSegment,
    error: BaseException,
    *,
    stage: FailureStage,
    error_class: ErrorClass,
) -> CandidateEvaluationError:
    """Wrap whatever went wrong, naming the candidate, the segment and the stage.

    Args:
        candidate: The candidate being evaluated.
        segment: The segment it was being measured on.
        error: What was raised.
        stage: Where in the pipeline it happened.
        error_class: What kind of failure it is.

    Returns:
        The wrapped failure, ready to raise. The original exception's type and
        message are in the context, because a recorded failure whose cause was
        discarded is a candidate nobody can fix.
    """
    message = "this candidate could not be evaluated"
    return CandidateEvaluationError(
        message,
        context={
            "candidate_id": candidate.candidate_id,
            "segment_id": segment.segment_id,
            "stage": str(stage),
            "error_class": str(error_class),
            "exception": type(error).__name__,
            "reason": str(error),
        },
    )
