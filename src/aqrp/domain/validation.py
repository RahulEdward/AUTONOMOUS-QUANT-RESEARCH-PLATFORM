"""Validation results: the records that decide whether a result is real.

Module 013 owns the statistical machinery. These models are what it produces,
and they are shaped by one principle: **a verdict must carry its evidence**. A
``ValidationStatus.PASSED`` with no supporting numbers is an assertion, not a
result, and six months later nobody can tell whether it was earned.

Four records, in increasing specificity:

:class:`ValidationResult`
    The generic verdict of one gate. Every scheme produces one.
:class:`WalkForwardResult`
    Out-of-sample performance across rolling windows, plus the degradation from
    in-sample to out-of-sample - the single most informative overfitting signal
    the platform computes.
:class:`MonteCarloResult`
    Where the observed statistic sits in a null distribution built by
    permutation or resampling.
:class:`BootstrapResult`
    A confidence interval around a statistic, so a point estimate is never
    quoted alone.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, ClassVar

from aqrp.core.clock import ensure_utc
from aqrp.core.errors import ValidationError
from aqrp.domain.base import DomainModel
from aqrp.domain.enums import ValidationStatus
from aqrp.domain.metrics import PerformanceMetrics

__all__ = [
    "BootstrapResult",
    "MonteCarloResult",
    "ValidationResult",
    "WalkForwardResult",
]

#: Conventional significance threshold. Carried on the model rather than
#: assumed, so a study that chose differently says so.
_DEFAULT_ALPHA = 0.05

#: Upper bound of a percentile, kept named so the range check reads clearly.
_MAX_PERCENTILE = 100.0


@dataclass(frozen=True, slots=True, kw_only=True)
class ValidationResult(DomainModel):
    """The verdict of one validation gate, with its evidence.

    Attributes:
        gate: Name of the gate that produced the verdict.
        status: The verdict.
        summary: One-sentence explanation. Mandatory for anything but a pass,
            because an unexplained rejection cannot be acted on.
        statistic: The value the gate measured.
        threshold: The value it was compared against.
        p_value: Significance, when the gate computed one.
        alpha: Significance threshold used.
        sample_size: Observations the verdict rests on.
        evaluated_at: When the gate ran, UTC.
        evidence: Supporting numbers. Excluded from equality.
        subject_id: What was judged - a strategy or optimisation identifier.

    Example:
        >>> result = ValidationResult(
        ...     gate="deflated_sharpe",
        ...     status=ValidationStatus.PASSED,
        ...     statistic=1.42,
        ...     threshold=1.0,
        ...     p_value=0.012,
        ...     sample_size=1250,
        ... )
        >>> result.is_significant
        True
        >>> result.is_acceptable
        True
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    gate: str
    status: ValidationStatus
    summary: str = ""
    statistic: float | None = None
    threshold: float | None = None
    p_value: float | None = None
    alpha: float = _DEFAULT_ALPHA
    sample_size: int = 0
    evaluated_at: datetime | None = None
    subject_id: str = ""
    evidence: dict[str, Any] = field(default_factory=dict, compare=False)

    def _normalise(self) -> None:
        """Canonicalise the gate name, the summary and the timestamp."""
        object.__setattr__(self, "gate", self.gate.strip().lower())
        object.__setattr__(self, "summary", " ".join(self.summary.split()))
        if self.evaluated_at is not None:
            object.__setattr__(self, "evaluated_at", ensure_utc(self.evaluated_at))

    def _validate(self) -> None:
        """Check the gate name, the bounded probabilities and the explanation.

        Raises:
            ValidationError: If the gate is unnamed, a probability falls outside
                ``[0, 1]``, the sample size is negative, or a non-passing
                verdict carries no summary. The last is the one that matters in
                practice: a rejection nobody can interpret gets overridden.
        """
        if not self.gate:
            message = "validation result must name its gate"
            raise ValidationError(message, context={"status": str(self.status)})
        for name, value in (("p_value", self.p_value), ("alpha", self.alpha)):
            if value is not None and not 0.0 <= value <= 1.0:
                message = "probability must lie in [0, 1]"
                raise ValidationError(
                    message, context={"gate": self.gate, "field": name, "value": value}
                )
        if self.sample_size < 0:
            message = "sample size cannot be negative"
            raise ValidationError(
                message, context={"gate": self.gate, "sample_size": self.sample_size}
            )
        if self.status is not ValidationStatus.PASSED and not self.summary:
            message = "a non-passing validation result must explain itself"
            raise ValidationError(message, context={"gate": self.gate, "status": str(self.status)})

    @property
    def is_acceptable(self) -> bool:
        """Return whether the subject may proceed past this gate."""
        return self.status.is_acceptable

    @property
    def is_significant(self) -> bool:
        """Return whether the measured p-value clears the threshold.

        Returns:
            ``True`` when a p-value was computed and is below ``alpha``. A gate
            that computed none returns ``False``: absence of a test is not
            evidence of significance.
        """
        return self.p_value is not None and self.p_value < self.alpha


@dataclass(frozen=True, slots=True, kw_only=True)
class WalkForwardResult(DomainModel):
    """Out-of-sample performance across rolling windows.

    Attributes:
        subject_id: What was tested.
        status: Overall verdict.
        folds: How many windows were evaluated.
        folds_passed: How many met the success criterion.
        in_sample: Aggregate in-sample performance.
        out_of_sample: Aggregate out-of-sample performance.
        fold_returns: Out-of-sample return of each fold, in order.
        embargo_periods: Bars discarded between train and test, to stop
            information leaking across the boundary through serial correlation.
        purged: Whether overlapping observations were purged from the training
            window.
        evaluated_at: When the analysis ran, UTC.
        summary: One-sentence explanation.

    Example:
        >>> result = WalkForwardResult(
        ...     subject_id="stg-1",
        ...     status=ValidationStatus.PASSED,
        ...     folds=8,
        ...     folds_passed=6,
        ...     in_sample=PerformanceMetrics(annualised_return=0.24, sharpe_ratio=2.1),
        ...     out_of_sample=PerformanceMetrics(annualised_return=0.15, sharpe_ratio=1.3),
        ...     embargo_periods=5,
        ...     purged=True,
        ... )
        >>> round(result.efficiency, 3)
        0.625
        >>> round(result.pass_rate, 2)
        0.75
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    subject_id: str
    status: ValidationStatus
    folds: int = 0
    folds_passed: int = 0
    in_sample: PerformanceMetrics | None = None
    out_of_sample: PerformanceMetrics | None = None
    fold_returns: tuple[float, ...] = ()
    embargo_periods: int = 0
    purged: bool = False
    evaluated_at: datetime | None = None
    summary: str = ""

    def _normalise(self) -> None:
        """Canonicalise the summary and the timestamp."""
        object.__setattr__(self, "summary", " ".join(self.summary.split()))
        if self.evaluated_at is not None:
            object.__setattr__(self, "evaluated_at", ensure_utc(self.evaluated_at))

    def _validate(self) -> None:
        """Check fold counts and the embargo.

        Raises:
            ValidationError: If a count is negative, more folds passed than
                were run, or the recorded fold returns do not match the fold
                count. The last catches a truncated analysis being reported as
                a complete one.
        """
        if not self.subject_id:
            message = "walk-forward result must identify its subject"
            raise ValidationError(message, context={"status": str(self.status)})
        for name, value in (
            ("folds", self.folds),
            ("folds_passed", self.folds_passed),
            ("embargo_periods", self.embargo_periods),
        ):
            if value < 0:
                message = "walk-forward counter cannot be negative"
                raise ValidationError(message, context={"field": name, "value": value})
        if self.folds_passed > self.folds:
            message = "more folds passed than were evaluated"
            raise ValidationError(
                message,
                context={
                    "subject_id": self.subject_id,
                    "folds": self.folds,
                    "passed": self.folds_passed,
                },
            )
        if self.fold_returns and len(self.fold_returns) != self.folds:
            message = "recorded fold returns do not match the fold count"
            raise ValidationError(
                message,
                context={
                    "subject_id": self.subject_id,
                    "folds": self.folds,
                    "returns": len(self.fold_returns),
                },
            )

    @property
    def pass_rate(self) -> float:
        """Return the fraction of folds that met the criterion."""
        if self.folds == 0:
            return 0.0
        return self.folds_passed / self.folds

    @property
    def efficiency(self) -> float:
        """Return out-of-sample return divided by in-sample return.

        This is the platform's headline overfitting signal. A value near ``1``
        means the rule generalised; a value near ``0`` means the in-sample
        result was fitted noise. Negative means the rule inverted out of
        sample, which is worse than useless.

        Returns:
            The ratio, or ``0.0`` when either side is missing or the in-sample
            return was not positive - in which case the ratio would be
            uninterpretable rather than merely unknown.
        """
        if self.in_sample is None or self.out_of_sample is None:
            return 0.0
        if self.in_sample.annualised_return <= 0:
            return 0.0
        return self.out_of_sample.annualised_return / self.in_sample.annualised_return

    @property
    def is_leak_controlled(self) -> bool:
        """Return whether the analysis guarded the train/test boundary.

        Returns:
            ``True`` when observations were purged and an embargo was applied.
            Financial series are serially correlated, so a split without both
            leaks information across the boundary and reports an out-of-sample
            result that is nothing of the kind.
        """
        return self.purged and self.embargo_periods > 0


@dataclass(frozen=True, slots=True, kw_only=True)
class MonteCarloResult(DomainModel):
    """Where an observed statistic sits in a simulated null distribution.

    Attributes:
        subject_id: What was tested.
        status: Verdict.
        statistic: Name of the statistic tested.
        observed: The observed value.
        simulations: How many null samples were drawn.
        p_value: Fraction of null samples at least as extreme as the observed.
        percentile: The observed value's percentile in the null distribution.
        null_mean: Mean of the null distribution.
        null_std: Standard deviation of the null distribution.
        method: How the null was generated - permutation, block bootstrap,
            random entry. Recorded because the choice changes what the p-value
            means.
        seed: Root seed, so the simulation is reproducible.
        evaluated_at: When the analysis ran, UTC.
        summary: One-sentence explanation.

    Example:
        >>> result = MonteCarloResult(
        ...     subject_id="stg-1",
        ...     status=ValidationStatus.PASSED,
        ...     statistic="sharpe_ratio",
        ...     observed=1.8,
        ...     simulations=10_000,
        ...     p_value=0.004,
        ...     null_mean=0.02,
        ...     null_std=0.55,
        ...     method="permutation",
        ... )
        >>> round(result.z_score, 2)
        3.24
        >>> result.is_significant
        True
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    subject_id: str
    status: ValidationStatus
    statistic: str
    observed: float = 0.0
    simulations: int = 0
    p_value: float = 1.0
    percentile: float = 0.0
    null_mean: float = 0.0
    null_std: float = 0.0
    method: str = "permutation"
    alpha: float = _DEFAULT_ALPHA
    seed: int = 0
    evaluated_at: datetime | None = None
    summary: str = ""

    def _normalise(self) -> None:
        """Canonicalise text fields and the timestamp."""
        object.__setattr__(self, "statistic", self.statistic.strip().lower())
        object.__setattr__(self, "method", self.method.strip().lower())
        object.__setattr__(self, "summary", " ".join(self.summary.split()))
        if self.evaluated_at is not None:
            object.__setattr__(self, "evaluated_at", ensure_utc(self.evaluated_at))

    def _validate(self) -> None:
        """Check the statistic name, the simulation count and the probabilities.

        Raises:
            ValidationError: If the statistic is unnamed, the simulation count
                or dispersion is negative, or a probability falls outside its
                range.
        """
        if not self.subject_id or not self.statistic:
            message = "Monte Carlo result must name its subject and statistic"
            raise ValidationError(
                message, context={"subject_id": self.subject_id, "statistic": self.statistic}
            )
        if self.simulations < 0:
            message = "simulation count cannot be negative"
            raise ValidationError(
                message, context={"subject_id": self.subject_id, "simulations": self.simulations}
            )
        if self.null_std < 0:
            message = "null standard deviation cannot be negative"
            raise ValidationError(
                message, context={"subject_id": self.subject_id, "null_std": self.null_std}
            )
        for name, value in (("p_value", self.p_value), ("alpha", self.alpha)):
            if not 0.0 <= value <= 1.0:
                message = "probability must lie in [0, 1]"
                raise ValidationError(message, context={"field": name, "value": value})
        if not 0.0 <= self.percentile <= _MAX_PERCENTILE:
            message = "percentile must lie in [0, 100]"
            raise ValidationError(
                message, context={"subject_id": self.subject_id, "percentile": self.percentile}
            )

    @property
    def z_score(self) -> float:
        """Return how many null standard deviations the observation sits at.

        Returns:
            The standardised distance, or ``0.0`` when the null had no
            dispersion - in which case a z-score is undefined rather than
            infinite.
        """
        if self.null_std <= 0:
            return 0.0
        return (self.observed - self.null_mean) / self.null_std

    @property
    def is_significant(self) -> bool:
        """Return whether the observation clears the significance threshold."""
        return self.p_value < self.alpha


@dataclass(frozen=True, slots=True, kw_only=True)
class BootstrapResult(DomainModel):
    """A confidence interval around a statistic.

    Recorded because a point estimate quoted alone invites a precision it does
    not have. A Sharpe ratio of 1.4 whose 95% interval spans ``[-0.1, 2.9]`` is
    not evidence of an edge, and the interval is the only thing that says so.

    Attributes:
        subject_id: What was measured.
        statistic: Name of the statistic.
        point_estimate: The observed value.
        lower_bound: Lower end of the interval.
        upper_bound: Upper end of the interval.
        confidence: Interval confidence level.
        resamples: How many bootstrap samples were drawn.
        block_size: Block length for a block bootstrap. ``1`` is an ordinary
            bootstrap, which is wrong for serially correlated returns - so the
            value is recorded rather than assumed.
        standard_error: Bootstrap standard error.
        seed: Root seed, so the resampling is reproducible.
        status: Verdict, when the interval was used as a gate.
        evaluated_at: When the analysis ran, UTC.
        summary: One-sentence explanation.

    Example:
        >>> result = BootstrapResult(
        ...     subject_id="stg-1",
        ...     statistic="sharpe_ratio",
        ...     point_estimate=1.4,
        ...     lower_bound=0.6,
        ...     upper_bound=2.1,
        ...     resamples=5000,
        ...     block_size=20,
        ... )
        >>> result.excludes_zero
        True
        >>> round(result.interval_width, 2)
        1.5
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    subject_id: str
    statistic: str
    point_estimate: float = 0.0
    lower_bound: float = 0.0
    upper_bound: float = 0.0
    confidence: float = 0.95
    resamples: int = 0
    block_size: int = 1
    standard_error: float = 0.0
    seed: int = 0
    status: ValidationStatus = ValidationStatus.NOT_RUN
    evaluated_at: datetime | None = None
    summary: str = ""

    def _normalise(self) -> None:
        """Canonicalise text fields and the timestamp."""
        object.__setattr__(self, "statistic", self.statistic.strip().lower())
        object.__setattr__(self, "summary", " ".join(self.summary.split()))
        if self.evaluated_at is not None:
            object.__setattr__(self, "evaluated_at", ensure_utc(self.evaluated_at))

    def _validate(self) -> None:
        """Check the interval, the confidence level and the resampling counts.

        Raises:
            ValidationError: If the bounds are inverted, the point estimate
                falls outside its own interval, a count is not positive, or the
                confidence level is out of range. An estimate outside its
                interval is always a computation error, and it would otherwise
                be reported as a confident result.
        """
        if not self.subject_id or not self.statistic:
            message = "bootstrap result must name its subject and statistic"
            raise ValidationError(
                message, context={"subject_id": self.subject_id, "statistic": self.statistic}
            )
        if self.upper_bound < self.lower_bound:
            message = "bootstrap interval bounds are inverted"
            raise ValidationError(
                message,
                context={
                    "subject_id": self.subject_id,
                    "lower": self.lower_bound,
                    "upper": self.upper_bound,
                },
            )
        if not self.lower_bound <= self.point_estimate <= self.upper_bound:
            message = "point estimate lies outside its own confidence interval"
            raise ValidationError(
                message,
                context={
                    "subject_id": self.subject_id,
                    "point_estimate": self.point_estimate,
                    "lower": self.lower_bound,
                    "upper": self.upper_bound,
                },
            )
        if not 0.0 < self.confidence < 1.0:
            message = "confidence level must lie in (0, 1)"
            raise ValidationError(
                message, context={"subject_id": self.subject_id, "confidence": self.confidence}
            )
        if self.resamples < 0 or self.block_size < 1:
            message = "bootstrap resample count and block size must be sensible"
            raise ValidationError(
                message,
                context={
                    "subject_id": self.subject_id,
                    "resamples": self.resamples,
                    "block_size": self.block_size,
                },
            )
        if self.standard_error < 0:
            message = "standard error cannot be negative"
            raise ValidationError(
                message,
                context={"subject_id": self.subject_id, "standard_error": self.standard_error},
            )

    @property
    def interval_width(self) -> float:
        """Return the width of the confidence interval."""
        return self.upper_bound - self.lower_bound

    @property
    def excludes_zero(self) -> bool:
        """Return whether the interval lies entirely on one side of zero.

        This is the honest statement of significance for a bootstrap: an
        interval containing zero means the statistic is not distinguishable
        from no effect, whatever the point estimate suggests.
        """
        return self.lower_bound > 0 or self.upper_bound < 0

    @property
    def is_block_bootstrap(self) -> bool:
        """Return whether serial correlation was accounted for.

        An ordinary bootstrap (``block_size == 1``) assumes independent
        observations, which financial returns are not; its intervals are
        therefore too narrow.
        """
        return self.block_size > 1
