"""What the engine requires of the thing that measures a candidate.

One protocol, one method. A :class:`CandidateEvaluator` is handed a candidate, a
segment and the run's context, and returns what was measured. It does not decide
whether the candidate is feasible, does not read an objective, does not rank
anything and does not know that a selection policy exists - the engine does all four,
because the thing that measures and the thing that judges must be separable if the
judging is to be auditable.

**The seam exists so that the pipeline is replaceable and the engine is not.**
:class:`~aqrp.optimization.pipeline.BacktestEvaluator` is the implementation this
module ships: strategy, backtest, statistics, robustness, in that order, each step
delegated to the module that owns it. A caller with a different evaluation path - a
walk-forward harness of their own, a distributed runner, a stub for a dry run -
implements this protocol instead, and every other property of the run is unchanged:
the same candidate identities, the same budget enforcement, the same recording, the
same selection.

**An evaluator raises rather than returning a sentinel.** A failure is
:class:`~aqrp.optimization.errors.CandidateEvaluationError` with a stage, or
:class:`~aqrp.optimization.errors.EvaluationTimeoutError` when it ran out of time.
The engine catches both, records the candidate with its stage and classification,
and continues - unless the caller asked for fail-fast. An evaluator that returned an
empty measurement instead would produce a candidate that looks measured and has no
numbers, which is the one outcome the result model cannot express.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from aqrp.optimization.candidate import Candidate, SegmentMeasurement
    from aqrp.optimization.context import OptimizationContext
    from aqrp.optimization.evaluation import EvaluationSegment, EvaluationSpec

__all__ = ["CandidateEvaluator"]


@runtime_checkable
class CandidateEvaluator(Protocol):
    """Measures one candidate on one segment, and does nothing else.

    Implementations must be safe to call concurrently for different candidates: the
    engine may evaluate several at once, and it guarantees only that the *results*
    are reassembled in proposal order. An evaluator that accumulated state across
    calls would make a parallel run's numbers depend on its scheduling.
    """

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
            spec: The evaluation protocol, for the gate policies and the metric
                selection.
            context: The run's data, strategy factory and conventions.
            metrics: Which Module 019 metrics to measure, supplied by the engine
                from the objectives and the constraints. Identifiers only: an
                evaluator is told which numbers are wanted and never which way
                "better" runs, so a measurement cannot be shaped to an objective.

        Returns:
            What was measured, with the identifiers of the artefacts that produced
            it.

        Raises:
            CandidateEvaluationError: If the candidate could not be evaluated.
            EvaluationTimeoutError: If the evaluation exceeded the time it was given.
        """
        ...
