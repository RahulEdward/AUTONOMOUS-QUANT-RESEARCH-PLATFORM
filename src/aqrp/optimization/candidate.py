"""One candidate, and everything that became of it.

A candidate is a resolved configuration with an identity. A candidate *result* is
that identity plus what happened: what was measured on each segment, what each
objective read, what each constraint said, and - when something went wrong - where,
why and of what kind.

**Nothing is dropped.** A duplicate, a configuration the strategy refused, an
evaluation that raised, a candidate that ran out of time and a candidate that broke
every constraint all produce a :class:`CandidateResult` and all of them appear in
the run's record. The trial count that a multiple-testing correction needs is the
number of things that were tried, and a search that quietly discarded the failures
would report a smaller, flattering one.

**A held-out measurement is marked, everywhere.** Under a ``REPORT_ONLY``
test-access policy a candidate carries measurements from a held-out segment, and
every one of them has ``held_out`` set - on the measurement, in ``describe()`` and
in the JSON. There is no path by which such a value reaches an objective, a
constraint or a selection, because the specification refused to name it in one.

**The measurement is a summary, not a copy.** A :class:`SegmentMeasurement` holds
metric values, the identifiers of the artefacts that produced them - the backtest
run, the Module 019 performance record, the Module 018 report, the Module 020
analysis - and nothing else. A study of four hundred candidates that retained four
hundred full results would not fit in memory, and the identifiers are what make the
full artefacts recoverable by a later module that stores them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.optimization.enums import CandidateStatus, ErrorClass, EvaluationSource, FailureStage
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from aqrp.optimization.constraints import ConstraintEvaluation
    from aqrp.optimization.objectives import ObjectiveValue, ScalarScore
    from aqrp.optimization.space import Configuration

__all__ = ["Candidate", "CandidateResult", "FailureRecord", "SegmentMeasurement"]


@dataclass(frozen=True, slots=True, kw_only=True)
class Candidate:
    """One configuration a search proposed.

    Attributes:
        candidate_id: The deterministic identifier, prefixed ``cd-``. Derived from
            the search space, the resolved configuration and the engine version, and
            from nothing else - so the same configuration proposed by a grid and by
            a random search is one candidate with one identifier, and a cache can
            recognise it.
        index: Its position in the generation sequence, from zero. Recorded because
            the order a search proposed things in is part of what it did.
        configuration: The resolved point in the space.
        searcher_id: Which searcher proposed it.
        space_id: Which space it came from.
        source: Whatever the searcher recorded about how it arrived at this
            candidate - a grid's coordinates, a random searcher's draw index. JSON
            scalars only, so it survives serialisation.

    Example:
        >>> from aqrp.optimization.space import ParameterSpec, SearchSpace
        >>> space = SearchSpace(parameters=(ParameterSpec.integer("n", low=1, high=3, step=1),))
        >>> candidate = Candidate(
        ...     candidate_id="cd-1",
        ...     index=0,
        ...     configuration=space.resolve({"n": 2}),
        ...     searcher_id="grid",
        ...     space_id=space.space_id,
        ... )
        >>> candidate.configuration["n"]
        2
    """

    candidate_id: str
    index: int
    configuration: Configuration
    searcher_id: str = ""
    space_id: str = ""
    source: dict[str, Any] = field(default_factory=dict)

    def fingerprint(self) -> str:
        """Return the digest of the configuration this candidate carries.

        Returns:
            The configuration's fingerprint. The index and the searcher are excluded
            deliberately: two searches that reached the same configuration reached
            the same configuration, and a cache that thought otherwise would run it
            twice.
        """
        return self.configuration.fingerprint()

    def describe(self) -> dict[str, Any]:
        """Return the candidate as a JSON-ready mapping."""
        return {
            "candidate_id": self.candidate_id,
            "index": self.index,
            "searcher_id": self.searcher_id,
            "space_id": self.space_id,
            "configuration": self.configuration.describe(),
            "source": dict(self.source),
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.candidate_id} [{self.index}] {self.configuration}"


@dataclass(frozen=True, slots=True, kw_only=True)
class SegmentMeasurement:
    """What one candidate measured on one evaluation segment.

    Attributes:
        segment_id: Which segment.
        role: What the segment is for, as a string, so a row reads without the
            protocol beside it.
        held_out: Whether the segment is held out. Carried on every measurement, and
            on every serialisation of it, so that a reported test figure can never be
            mistaken for the number a search optimised.
        evaluation_id: The deterministic identifier of this evaluation, prefixed
            ``ev-``. The cache key, and the join a later module stores against.
        source: Whether the numbers were computed or served from a cache.
        values: Metric identifier to value, where ``None`` means the metric ran and
            has no value.
        measured: The metric identifiers the run actually computed, sorted.
        run_id: The Module 013 backtest's identifier, when it recorded one.
        performance_id: The Module 019 performance record's identifier.
        statistics_config_id: The Module 019 configuration every number was measured
            under. Two candidates measured under different conventions are not
            comparable, and this is how a reader can tell.
        strategy_fingerprint: The Module 016 identity of the strategy the caller's
            factory actually produced for this configuration. Recorded beside the
            evaluation identity rather than inside it, so that a factory which
            ignored the configuration - and produced one strategy for four hundred
            candidates - is visible in the record.
        validation_report_id: The Module 018 report that certified the segment's
            dataset, empty when the gate was disabled or no report was supplied.
        validation_status: The report's status, as a string.
        robustness_result_id: The Module 020 analysis for this candidate, empty when
            the gate was disabled.
        robustness_failures: How many robustness scenarios failed or breached a
            threshold. Counted, never scored.
        warnings: What the evaluation had to assume or could not do.

    Example:
        >>> measurement = SegmentMeasurement(
        ...     segment_id="train",
        ...     role="train",
        ...     values={"risk.sharpe": 1.2},
        ...     measured=("risk.sharpe",),
        ... )
        >>> measurement.value_of("risk.sharpe")
        1.2
        >>> measurement.value_of("risk.sortino") is None
        True
    """

    segment_id: str
    role: str = ""
    held_out: bool = False
    evaluation_id: str = ""
    source: EvaluationSource = EvaluationSource.COMPUTED
    values: dict[str, float | None] = field(default_factory=dict)
    measured: tuple[str, ...] = ()
    run_id: str = ""
    performance_id: str = ""
    statistics_config_id: str = ""
    strategy_fingerprint: str = ""
    validation_report_id: str = ""
    validation_status: str = ""
    robustness_result_id: str = ""
    robustness_failures: int = 0
    warnings: tuple[str, ...] = ()

    def value_of(self, metric_id: str) -> float | None:
        """Return one metric's value.

        Args:
            metric_id: The identifier.

        Returns:
            The number, or ``None`` when the metric was not computed or has no
            value. A caller that must tell those apart reads :attr:`measured`.
        """
        return self.values.get(metric_id)

    def describe(self) -> dict[str, Any]:
        """Return the measurement as a JSON-ready mapping."""
        return {
            "segment_id": self.segment_id,
            "role": self.role,
            "held_out": self.held_out,
            "evaluation_id": self.evaluation_id,
            "source": str(self.source),
            "values": dict(self.values),
            "measured": list(self.measured),
            "run_id": self.run_id,
            "performance_id": self.performance_id,
            "statistics_config_id": self.statistics_config_id,
            "strategy_fingerprint": self.strategy_fingerprint,
            "validation_report_id": self.validation_report_id,
            "validation_status": self.validation_status,
            "robustness_result_id": self.robustness_result_id,
            "robustness_failures": self.robustness_failures,
            "warnings": list(self.warnings),
        }

    def fingerprint(self) -> str:
        """Return the digest of what was measured here.

        Returns:
            A hex digest over the segment, the values and the artefact identifiers.
            The source is excluded, so a cached measurement and a recomputed one
            fingerprint alike - which is the property that makes a cache safe to
            turn on.
        """
        return hash_value(
            {
                "segment_id": self.segment_id,
                "values": dict(sorted(self.values.items())),
                "measured": list(self.measured),
                "performance_id": self.performance_id,
                "strategy_fingerprint": self.strategy_fingerprint,
                "robustness_result_id": self.robustness_result_id,
            }
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        held = " [held out]" if self.held_out else ""
        return f"{self.segment_id}{held}: {len(self.values)} metric(s)"


@dataclass(frozen=True, slots=True, kw_only=True)
class FailureRecord:
    """Why one candidate did not produce a measurement.

    Attributes:
        stage: Where in the pipeline it stopped.
        error_class: What kind of failure it was.
        reason: The message, in full.
        exception: The exception's class name, when there was one.
        segment_id: Which segment it failed on, when it failed on one.
        context: Whatever structured context the failure carried.

    Example:
        >>> record = FailureRecord(
        ...     stage=FailureStage.BACKTEST,
        ...     error_class=ErrorClass.EVALUATION,
        ...     reason="the strategy raised on bar 41",
        ... )
        >>> record.stage
        <FailureStage.BACKTEST: 'backtest'>
    """

    stage: FailureStage
    error_class: ErrorClass
    reason: str
    exception: str = ""
    segment_id: str = ""
    context: dict[str, Any] = field(default_factory=dict)

    def describe(self) -> dict[str, Any]:
        """Return the failure as a JSON-ready mapping."""
        return {
            "stage": str(self.stage),
            "error_class": str(self.error_class),
            "reason": self.reason,
            "exception": self.exception,
            "segment_id": self.segment_id,
            "context": dict(self.context),
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.stage.value}/{self.error_class.value}: {self.reason}"


@dataclass(frozen=True, slots=True, kw_only=True)
class CandidateResult:
    """Everything one candidate produced, including nothing.

    Attributes:
        candidate: What was proposed.
        status: What became of it.
        measurements: One per evaluated segment, in the protocol's order.
        objectives: One per declared objective, each with its own status.
        constraints: One per declared constraint, each with its reason when it does
            not hold.
        score: The weighted score, when the run declared a weighted objective.
        failure: Why it failed, when it did.
        warnings: What the evaluation had to assume.
        duration_seconds: How long it took. Reported and excluded from every
            fingerprint, for the reason Module 019 excludes its own timings.

    Example:
        >>> from aqrp.optimization.space import ParameterSpec, SearchSpace
        >>> space = SearchSpace(parameters=(ParameterSpec.integer("n", low=1, high=3, step=1),))
        >>> result = CandidateResult(
        ...     candidate=Candidate(
        ...         candidate_id="cd-1", index=0, configuration=space.resolve({"n": 2})
        ...     ),
        ...     status=CandidateStatus.SUCCESS,
        ... )
        >>> result.is_feasible, result.candidate_id
        (True, 'cd-1')
    """

    candidate: Candidate
    status: CandidateStatus
    measurements: tuple[SegmentMeasurement, ...] = ()
    objectives: tuple[ObjectiveValue, ...] = ()
    constraints: tuple[ConstraintEvaluation, ...] = ()
    score: ScalarScore | None = None
    failure: FailureRecord | None = None
    warnings: tuple[str, ...] = ()
    duration_seconds: float = 0.0

    @property
    def candidate_id(self) -> str:
        """Return the candidate's identifier."""
        return self.candidate.candidate_id

    @property
    def index(self) -> int:
        """Return the candidate's position in the generation sequence."""
        return self.candidate.index

    @property
    def is_feasible(self) -> bool:
        """Return whether the candidate may be selected.

        Returns:
            ``True`` only for :attr:`~aqrp.optimization.enums.CandidateStatus.SUCCESS`.
            An infeasible, invalid, failed, timed-out or skipped candidate is never
            selectable, whatever its objective values happen to be.
        """
        return self.status is CandidateStatus.SUCCESS

    @property
    def is_evaluated(self) -> bool:
        """Return whether the candidate produced a complete measurement."""
        return self.status in {CandidateStatus.SUCCESS, CandidateStatus.INFEASIBLE}

    @property
    def has_failed(self) -> bool:
        """Return whether the candidate failed rather than merely being infeasible."""
        return self.status in {
            CandidateStatus.ERROR,
            CandidateStatus.TIMEOUT,
            CandidateStatus.INVALID,
        }

    def objective(self, objective_id: str) -> ObjectiveValue | None:
        """Return one objective's value.

        Args:
            objective_id: The identifier.

        Returns:
            The value, or ``None`` when the run declared no such objective.
        """
        for item in self.objectives:
            if item.objective_id == objective_id:
                return item
        return None

    def objective_values(self) -> dict[str, float | None]:
        """Return objective identifier to measured value, for every objective."""
        return {item.objective_id: item.value for item in self.objectives}

    def violations(self) -> tuple[ConstraintEvaluation, ...]:
        """Return the constraints that do not hold, in declaration order."""
        return tuple(item for item in self.constraints if not item.satisfied)

    def measurement(self, segment_id: str) -> SegmentMeasurement | None:
        """Return one segment's measurement.

        Args:
            segment_id: The identifier.

        Returns:
            The measurement, or ``None`` when the segment was not measured.
        """
        for item in self.measurements:
            if item.segment_id == segment_id:
                return item
        return None

    def held_out_measurements(self) -> tuple[SegmentMeasurement, ...]:
        """Return the measurements taken on held-out segments, if any."""
        return tuple(item for item in self.measurements if item.held_out)

    def fingerprint(self) -> str:
        """Return the digest of this result.

        Returns:
            A hex digest over the candidate, the status, every measurement, every
            objective value and every constraint outcome. The duration is excluded.
        """
        return hash_value(
            {
                "candidate": self.candidate.fingerprint(),
                "status": str(self.status),
                "measurements": [item.fingerprint() for item in self.measurements],
                "objectives": [item.describe() for item in self.objectives],
                "constraints": [item.describe() for item in self.constraints],
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the result as a JSON-ready mapping."""
        return {
            "candidate": self.candidate.describe(),
            "status": str(self.status),
            "feasible": self.is_feasible,
            "measurements": [item.describe() for item in self.measurements],
            "objectives": [item.describe() for item in self.objectives],
            "constraints": [item.describe() for item in self.constraints],
            "violations": [item.constraint_id for item in self.violations()],
            "score": None if self.score is None else self.score.describe(),
            "failure": None if self.failure is None else self.failure.describe(),
            "warnings": list(self.warnings),
            "duration_seconds": round(self.duration_seconds, 6),
            "fingerprint": self.fingerprint(),
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        rendered = ", ".join(str(item) for item in self.objectives)
        tail = f" | {rendered}" if rendered else ""
        return f"{self.candidate_id} {self.status.value}{tail}"
