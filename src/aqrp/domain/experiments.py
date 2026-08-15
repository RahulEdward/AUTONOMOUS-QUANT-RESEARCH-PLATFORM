"""Experiments, optimisation jobs and checkpoints.

An :class:`Experiment` is a *research question*; an :class:`ExperimentResult` is
one answer to it, carrying the reproducibility envelope that makes the answer
re-derivable. Keeping them apart is what allows the platform to record that a
question was asked and produced nothing - which is the majority of what a
research programme learns, and the part usually thrown away.

:class:`OptimizationJob` and :class:`OptimizationResult` describe a search over a
parameter space. The job records the method and the space's dimensionality, and
the result records *every* evaluation count, not just the winner - because the
number of things tried is the input to the correction that decides whether the
winner means anything.

:class:`Checkpoint` lets a long run resume. A twelve-hour sweep that cannot
resume is a twelve-hour sweep that gets restarted from the beginning.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, ClassVar, Self

from aqrp.core.clock import ensure_utc
from aqrp.core.errors import ValidationError
from aqrp.core.identifiers import content_id
from aqrp.domain.base import DomainModel
from aqrp.domain.enums import ExperimentStatus, OptimizationMethod
from aqrp.domain.metrics import PerformanceMetrics

__all__ = [
    "Checkpoint",
    "Experiment",
    "ExperimentResult",
    "OptimizationJob",
    "OptimizationResult",
]


@dataclass(frozen=True, slots=True, kw_only=True)
class Experiment(DomainModel):
    """A research question and the context needed to answer it.

    Attributes:
        experiment_id: Stable identifier.
        name: Short human-readable name.
        hypothesis: What is being claimed and tested. Mandatory: an experiment
            without a stated hypothesis cannot be falsified, and a search
            without a hypothesis is data dredging with extra steps.
        status: Where the experiment stands.
        created_at: When it was registered, UTC.
        started_at: When work began, UTC.
        finished_at: When it reached a terminal status, UTC.
        parameters: The study's own configuration. Excluded from equality;
            identity is carried by ``parameter_digest``.
        parameter_digest: Content digest of ``parameters``.
        strategy_id: The strategy specification under test, when there is one.
        dataset_id: The dataset the experiment reads.
        tags: Free-form labels for retrieval.
        owner: Who or what initiated it - a person, or an agent identifier.
        description: Longer explanation for reports.
        metadata: Free-form annotations; excluded from equality.

    Example:
        >>> from datetime import UTC, datetime
        >>> experiment = Experiment(
        ...     experiment_id="exp-1",
        ...     name="RSI reversion on majors",
        ...     hypothesis="RSI(14) below 30 predicts a positive 5-bar return in FX majors.",
        ...     created_at=datetime(2026, 8, 3, tzinfo=UTC),
        ... )
        >>> experiment.status
        <ExperimentStatus.CREATED: 'created'>
        >>> experiment.is_open
        True
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    experiment_id: str
    name: str
    hypothesis: str
    status: ExperimentStatus = ExperimentStatus.CREATED
    created_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    parameters: dict[str, Any] = field(default_factory=dict, compare=False)
    parameter_digest: str = ""
    strategy_id: str = ""
    dataset_id: str = ""
    tags: tuple[str, ...] = ()
    owner: str = ""
    description: str = ""
    metadata: dict[str, str] = field(default_factory=dict, compare=False)

    def _normalise(self) -> None:
        """Canonicalise text fields, timestamps and the parameter digest."""
        object.__setattr__(self, "name", self.name.strip())
        object.__setattr__(self, "hypothesis", " ".join(self.hypothesis.split()))
        for name in ("created_at", "started_at", "finished_at"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, ensure_utc(value))
        if not self.parameter_digest:
            object.__setattr__(self, "parameter_digest", _digest(self.parameters, prefix="exp"))

    def _validate(self) -> None:
        """Check the identity, the hypothesis and the lifecycle timestamps.

        Raises:
            ValidationError: If the identifier, name or hypothesis is empty,
                the timestamps are out of order, or a terminal experiment has
                no finish time. The last matters because an experiment archive
                whose durations cannot be computed cannot be used to budget the
                next study.
        """
        if not self.experiment_id:
            message = "experiment identifier must not be empty"
            raise ValidationError(message, context={"name": self.name})
        if not self.name:
            message = "experiment name must not be empty"
            raise ValidationError(message, context={"experiment_id": self.experiment_id})
        if not self.hypothesis:
            message = "an experiment must state a falsifiable hypothesis"
            raise ValidationError(message, context={"experiment_id": self.experiment_id})

        _check_order(
            self.created_at, self.started_at, "created_at", "started_at", self.experiment_id
        )
        _check_order(
            self.started_at, self.finished_at, "started_at", "finished_at", self.experiment_id
        )

        if self.status.is_terminal and self.started_at is not None and self.finished_at is None:
            message = "a terminal experiment that started must record when it finished"
            raise ValidationError(
                message,
                context={"experiment_id": self.experiment_id, "status": str(self.status)},
            )

    @property
    def is_open(self) -> bool:
        """Return whether the experiment may still progress."""
        return not self.status.is_terminal

    @property
    def duration(self) -> timedelta | None:
        """Return how long the experiment ran, when both bounds are known."""
        if self.started_at is None or self.finished_at is None:
            return None
        return self.finished_at - self.started_at


@dataclass(frozen=True, slots=True, kw_only=True)
class ExperimentResult(DomainModel):
    """One run's outcome, with everything needed to reproduce it.

    The reproducibility fields are not optional decoration: a result whose
    configuration fingerprint, seed, code version and dataset fingerprint are
    not all recorded cannot be re-derived, and the platform treats it as
    unusable rather than as evidence.

    Attributes:
        run_id: The execution this result came from.
        experiment_id: The question it answers.
        status: Terminal status of the run.
        started_at: When the run began, UTC.
        finished_at: When it ended, UTC.
        config_fingerprint: Digest of the reproducibility-relevant configuration.
        seed: Root seed every generator was derived from.
        code_version: Platform version, plus a source revision when available.
        dataset_fingerprint: Digest of the input data.
        performance: Headline performance, when the run produced any.
        metrics: Additional flat measurements, keyed by name. Excluded from
            equality; identity is carried by ``metrics_digest``.
        metrics_digest: Content digest of ``metrics``.
        artifact_ids: Identifiers of stored outputs - reports, charts, models.
        failure_reason: Why the run failed, when it did.
        notes: Free-text observations for the research narrative.

    Example:
        >>> result = ExperimentResult(
        ...     run_id="run-1",
        ...     experiment_id="exp-1",
        ...     status=ExperimentStatus.COMPLETED,
        ...     config_fingerprint="a1b2",
        ...     seed=42,
        ...     code_version="0.2.0",
        ... )
        >>> result.is_reproducible
        True
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    run_id: str
    experiment_id: str
    status: ExperimentStatus
    started_at: datetime | None = None
    finished_at: datetime | None = None
    config_fingerprint: str = ""
    seed: int = 0
    code_version: str = ""
    dataset_fingerprint: str = ""
    performance: PerformanceMetrics | None = None
    metrics: dict[str, float] = field(default_factory=dict, compare=False)
    metrics_digest: str = ""
    artifact_ids: tuple[str, ...] = ()
    failure_reason: str = ""
    notes: str = ""

    def _normalise(self) -> None:
        """Convert timestamps to UTC and digest the metric mapping."""
        for name in ("started_at", "finished_at"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, ensure_utc(value))
        if not self.metrics_digest:
            object.__setattr__(self, "metrics_digest", _digest(self.metrics, prefix="mtr"))

    def _validate(self) -> None:
        """Check identity, ordering, the seed and the failure contract.

        Raises:
            ValidationError: If an identifier is empty, the seed is negative,
                the timestamps are out of order, the status is not terminal, or
                a failed run records no reason. An unexplained failure in a
                research archive is indistinguishable from a lost result.
        """
        if not self.run_id or not self.experiment_id:
            message = "experiment result must identify its run and its experiment"
            raise ValidationError(
                message, context={"run_id": self.run_id, "experiment_id": self.experiment_id}
            )
        if not self.status.is_terminal:
            message = "an experiment result records a terminal status only"
            raise ValidationError(
                message, context={"run_id": self.run_id, "status": str(self.status)}
            )
        if self.seed < 0:
            message = "seed cannot be negative"
            raise ValidationError(message, context={"run_id": self.run_id, "seed": self.seed})
        if self.status is ExperimentStatus.FAILED and not self.failure_reason:
            message = "a failed run must record why it failed"
            raise ValidationError(message, context={"run_id": self.run_id})

        _check_order(self.started_at, self.finished_at, "started_at", "finished_at", self.run_id)

    @property
    def is_reproducible(self) -> bool:
        """Return whether the envelope is complete enough to re-derive the run.

        Returns:
            ``True`` only when the configuration fingerprint and the code
            version are both recorded. Without either, a re-run cannot be shown
            to have used the same inputs, and the result is evidence of nothing.
        """
        return bool(self.config_fingerprint and self.code_version)

    @property
    def duration(self) -> timedelta | None:
        """Return how long the run took, when both bounds are known."""
        if self.started_at is None or self.finished_at is None:
            return None
        return self.finished_at - self.started_at


@dataclass(frozen=True, slots=True, kw_only=True)
class OptimizationJob(DomainModel):
    """A search over a parameter space.

    Attributes:
        job_id: Stable identifier; derived from content when omitted.
        experiment_id: The question the search serves.
        method: How the space is searched.
        template_id: The strategy template being explored.
        objective: What is maximised, named so a report can state it.
        maximise: Whether the objective is maximised or minimised.
        search_space: The space definition. Excluded from equality; identity is
            carried by ``search_space_digest``.
        search_space_digest: Content digest of ``search_space``.
        dimensionality: How many parameters are free. Recorded separately from
            the space because it is the figure a multiple-testing correction
            consumes.
        max_evaluations: Budget for the search.
        seed: Root seed, so the search is reproducible.
        status: Where the job stands.
        created_at: When it was registered, UTC.

    Example:
        >>> job = OptimizationJob(
        ...     experiment_id="exp-1",
        ...     method=OptimizationMethod.RANDOM,
        ...     objective="sharpe_ratio",
        ...     dimensionality=4,
        ...     max_evaluations=500,
        ... )
        >>> job.job_id.startswith("opt-")
        True
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    experiment_id: str
    method: OptimizationMethod
    objective: str
    maximise: bool = True
    template_id: str = ""
    search_space: dict[str, Any] = field(default_factory=dict, compare=False)
    search_space_digest: str = ""
    dimensionality: int = 0
    max_evaluations: int = 0
    seed: int = 0
    status: ExperimentStatus = ExperimentStatus.CREATED
    job_id: str = ""
    created_at: datetime | None = None

    def _normalise(self) -> None:
        """Canonicalise the objective, digest the space and derive the identity."""
        object.__setattr__(self, "objective", self.objective.strip())
        if self.created_at is not None:
            object.__setattr__(self, "created_at", ensure_utc(self.created_at))
        if not self.search_space_digest:
            object.__setattr__(
                self, "search_space_digest", _digest(self.search_space, prefix="spc")
            )
        if not self.job_id:
            object.__setattr__(
                self,
                "job_id",
                content_id(
                    {
                        "experiment_id": self.experiment_id,
                        "method": str(self.method),
                        "objective": self.objective,
                        "template_id": self.template_id,
                        "search_space": self.search_space_digest,
                        "seed": self.seed,
                    },
                    prefix="opt",
                ),
            )

    def _validate(self) -> None:
        """Check the objective, the budget and the dimensionality.

        Raises:
            ValidationError: If the objective is unnamed, or a count is
                negative. An unnamed objective produces a result nobody can
                interpret six months later.
        """
        if not self.experiment_id:
            message = "optimisation job must identify its experiment"
            raise ValidationError(message, context={"method": str(self.method)})
        if not self.objective:
            message = "optimisation job must name its objective"
            raise ValidationError(message, context={"experiment_id": self.experiment_id})
        for name, value in (
            ("dimensionality", self.dimensionality),
            ("max_evaluations", self.max_evaluations),
            ("seed", self.seed),
        ):
            if value < 0:
                message = "optimisation job counter cannot be negative"
                raise ValidationError(message, context={"field": name, "value": value})


@dataclass(frozen=True, slots=True, kw_only=True)
class OptimizationResult(DomainModel):
    """The outcome of a search, including how much was tried.

    Attributes:
        job_id: The search this settles.
        status: Terminal status.
        best_parameters: The winning parameter set. Excluded from equality;
            identity is carried by ``best_parameters_digest``.
        best_parameters_digest: Content digest of ``best_parameters``.
        best_objective_value: The winner's objective value.
        evaluations: How many parameter sets were evaluated.
        dimensionality: How many parameters were free.
        started_at: When the search began, UTC.
        finished_at: When it ended, UTC.
        strategy_id: Identifier of the strategy the winner instantiates.
        failure_reason: Why the search failed, when it did.

    Example:
        >>> result = OptimizationResult(
        ...     job_id="opt-1",
        ...     status=ExperimentStatus.COMPLETED,
        ...     best_objective_value=1.83,
        ...     evaluations=500,
        ...     dimensionality=4,
        ... )
        >>> result.effective_trials
        500
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    job_id: str
    status: ExperimentStatus
    best_parameters: dict[str, Any] = field(default_factory=dict, compare=False)
    best_parameters_digest: str = ""
    best_objective_value: float = 0.0
    evaluations: int = 0
    dimensionality: int = 0
    started_at: datetime | None = None
    finished_at: datetime | None = None
    strategy_id: str = ""
    failure_reason: str = ""

    def _normalise(self) -> None:
        """Convert timestamps to UTC and digest the winning parameters."""
        for name in ("started_at", "finished_at"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, ensure_utc(value))
        if not self.best_parameters_digest:
            object.__setattr__(
                self, "best_parameters_digest", _digest(self.best_parameters, prefix="bst")
            )

    def _validate(self) -> None:
        """Check identity, counts, ordering and the failure contract.

        Raises:
            ValidationError: If the job is unidentified, a count is negative,
                the status is not terminal, or a failed search records no
                reason.
        """
        if not self.job_id:
            message = "optimisation result must identify its job"
            raise ValidationError(message, context={"status": str(self.status)})
        if not self.status.is_terminal:
            message = "an optimisation result records a terminal status only"
            raise ValidationError(
                message, context={"job_id": self.job_id, "status": str(self.status)}
            )
        for name, value in (
            ("evaluations", self.evaluations),
            ("dimensionality", self.dimensionality),
        ):
            if value < 0:
                message = "optimisation counter cannot be negative"
                raise ValidationError(message, context={"field": name, "value": value})
        if self.status is ExperimentStatus.FAILED and not self.failure_reason:
            message = "a failed optimisation must record why"
            raise ValidationError(message, context={"job_id": self.job_id})

        _check_order(self.started_at, self.finished_at, "started_at", "finished_at", self.job_id)

    @property
    def effective_trials(self) -> int:
        """Return the trial count a multiple-testing correction should use.

        Returns:
            The number of evaluations. This is the honest figure for grid and
            random search; model-guided methods reuse information across trials
            and their effective count is higher, which Module 014 estimates
            per method. Reporting the raw count here rather than ``1`` is the
            conservative default.
        """
        return self.evaluations

    @property
    def duration(self) -> timedelta | None:
        """Return how long the search took, when both bounds are known."""
        if self.started_at is None or self.finished_at is None:
            return None
        return self.finished_at - self.started_at


@dataclass(frozen=True, slots=True, kw_only=True)
class Checkpoint(DomainModel):
    """A resumable point in a long-running run.

    Attributes:
        checkpoint_id: Stable identifier.
        run_id: The run this belongs to.
        sequence: Monotonically increasing index within the run.
        created_at: When the checkpoint was taken, UTC.
        progress: Fraction of the run completed, in ``[0, 1]``.
        state_digest: Digest of the stored state, so a restored checkpoint can
            be verified rather than trusted.
        artifact_key: Where the state itself is stored.
        state: Small inline state. Excluded from equality; large state belongs
            in the blob store behind ``artifact_key``.
        notes: Free text.

    Example:
        >>> from datetime import UTC, datetime
        >>> checkpoint = Checkpoint(
        ...     checkpoint_id="ckpt-1",
        ...     run_id="run-1",
        ...     sequence=3,
        ...     created_at=datetime(2026, 8, 3, tzinfo=UTC),
        ...     progress=0.25,
        ... )
        >>> checkpoint.is_complete
        False
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    checkpoint_id: str
    run_id: str
    sequence: int = 0
    created_at: datetime | None = None
    progress: float = 0.0
    state_digest: str = ""
    artifact_key: str = ""
    state: dict[str, Any] = field(default_factory=dict, compare=False)
    notes: str = ""

    def _normalise(self) -> None:
        """Convert the timestamp to UTC and digest any inline state."""
        if self.created_at is not None:
            object.__setattr__(self, "created_at", ensure_utc(self.created_at))
        if not self.state_digest and self.state:
            object.__setattr__(self, "state_digest", _digest(self.state, prefix="ckp"))

    def _validate(self) -> None:
        """Check identity, sequence and progress.

        Raises:
            ValidationError: If an identifier is empty, the sequence is
                negative, or progress falls outside ``[0, 1]``.
        """
        if not self.checkpoint_id or not self.run_id:
            message = "checkpoint must identify itself and its run"
            raise ValidationError(
                message,
                context={"checkpoint_id": self.checkpoint_id, "run_id": self.run_id},
            )
        if self.sequence < 0:
            message = "checkpoint sequence cannot be negative"
            raise ValidationError(
                message, context={"checkpoint_id": self.checkpoint_id, "sequence": self.sequence}
            )
        if not 0.0 <= self.progress <= 1.0:
            message = "checkpoint progress must lie in [0, 1]"
            raise ValidationError(
                message, context={"checkpoint_id": self.checkpoint_id, "progress": self.progress}
            )

    @property
    def is_complete(self) -> bool:
        """Return whether the checkpoint marks a finished run."""
        return self.progress >= 1.0

    @classmethod
    def initial(cls, run_id: str, *, created_at: datetime | None = None) -> Self:
        """Build the first checkpoint of a run.

        Args:
            run_id: The run being checkpointed.
            created_at: When the run started.

        Returns:
            A zero-progress checkpoint at sequence ``0``.
        """
        return cls(
            checkpoint_id=f"{run_id}-ckpt-0",
            run_id=run_id,
            sequence=0,
            created_at=created_at,
        )


def _digest(payload: dict[str, Any], *, prefix: str) -> str:
    """Return a content digest of a mapping.

    Args:
        payload: The mapping to digest.
        prefix: Short marker identifying what was digested.

    Returns:
        A stable identifier, or an empty string when the mapping is empty.
    """
    if not payload:
        return ""
    return content_id(dict(sorted(payload.items())), prefix=prefix)


def _check_order(
    earlier: datetime | None,
    later: datetime | None,
    earlier_name: str,
    later_name: str,
    identifier: str,
) -> None:
    """Verify that two optional timestamps are in order.

    Args:
        earlier: The timestamp expected to come first.
        later: The timestamp expected to come second.
        earlier_name: Field name of the first, for error context.
        later_name: Field name of the second.
        identifier: The record being validated.

    Raises:
        ValidationError: If both are present and out of order. Out-of-order
            timestamps produce negative durations, which silently corrupt every
            statistic derived from them.
    """
    if earlier is None or later is None:
        return
    if later < earlier:
        message = "timestamps are out of order"
        raise ValidationError(
            message,
            context={
                "identifier": identifier,
                earlier_name: earlier.isoformat(),
                later_name: later.isoformat(),
            },
        )
