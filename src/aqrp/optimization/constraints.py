"""What a candidate must satisfy to be selectable, evaluated apart from what it optimises.

A constraint is a Module 019 metric, an operator, a threshold and the segment the
metric is read from. It answers one question about one candidate - does this hold?
- and it answers it **independently of every objective**.

That separation is the point. A search that folded its constraints into its
objective as a penalty would produce a ranking in which "a Sharpe ratio of 1.9 with
four trades" and "a Sharpe ratio of 1.1 with four hundred" could trade places
depending on a penalty coefficient nobody wrote down. Here a candidate is
``FEASIBLE`` or ``INFEASIBLE``, the objective values are recorded either way, and
an infeasible candidate is never selected however good its objective is.

**Every violation records its reason.** Not "infeasible" but "trade.count = 11 is
below the required 30, on segment ``train``". A study's most useful output is
frequently the shape of its infeasible region, and a boolean throws that away.

**An undefined metric is not a satisfied constraint.** A constraint on a Sharpe
ratio the run could not compute is ``INFEASIBLE`` with that as its reason - never
silently satisfied. The convenient alternative makes the candidates that could not
be measured the ones that pass, which is the same failure Module 020 refuses when
it marks a threshold on an unmeasurable metric ``UNDEFINED`` rather than met.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from aqrp.optimization.enums import ConstraintOperator
from aqrp.optimization.errors import OptimizationConfigError
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping

__all__ = ["DEFAULT_TOLERANCE", "ConstraintEvaluation", "ConstraintSpec", "compare"]

#: How close an ``EQUAL_TO`` comparison must be to count as equal. Declared rather
#: than exact, because a metric that passed through a floating-point division is
#: never exactly anything; and declared *here* rather than guessed per call, so that
#: two runs comparing the same value against the same threshold agree.
DEFAULT_TOLERANCE: Final[float] = 1e-9

#: One comparator per operator, so that a constraint, an early-stopping threshold
#: and anything added later compare a value with a threshold through exactly one
#: implementation. Two implementations of ">=" is one implementation too many:
#: they agree until a boundary case, and a boundary case is where a constraint
#: matters.
_COMPARATORS: Final[dict[ConstraintOperator, Callable[[float, float, float], bool]]] = {
    ConstraintOperator.AT_LEAST: lambda value, threshold, _: value >= threshold,
    ConstraintOperator.AT_MOST: lambda value, threshold, _: value <= threshold,
    ConstraintOperator.GREATER_THAN: lambda value, threshold, _: value > threshold,
    ConstraintOperator.LESS_THAN: lambda value, threshold, _: value < threshold,
    ConstraintOperator.EQUAL_TO: lambda value, threshold, tol: abs(value - threshold) <= tol,
    ConstraintOperator.NOT_EQUAL_TO: lambda value, threshold, tol: abs(value - threshold) > tol,
}


def compare(
    operator: ConstraintOperator,
    value: float,
    threshold: float,
    *,
    tolerance: float = DEFAULT_TOLERANCE,
) -> bool:
    """Return whether a measured value satisfies a comparison.

    Args:
        operator: How the comparison is made.
        value: The measured value.
        threshold: What it is compared against.
        tolerance: How close an equality comparison must be.

    Returns:
        Whether it holds.

    Example:
        >>> compare(ConstraintOperator.AT_LEAST, 1.5, 1.0)
        True
        >>> compare(ConstraintOperator.AT_MOST, 1.5, 1.0)
        False
    """
    return _COMPARATORS[operator](value, threshold, tolerance)


@dataclass(frozen=True, slots=True, kw_only=True)
class ConstraintSpec:
    """One condition a candidate must satisfy to be selectable.

    Attributes:
        constraint_id: A stable identifier for this constraint within the run.
        metric_id: The Module 019 metric read.
        operator: How the measured value is compared with the threshold.
        threshold: The value compared against.
        segment_id: The evaluation segment the metric is read from. Empty means the
            specification's declared selection segment.
        tolerance: How close an equality comparison must be.
        name: A short human name.
        description: One sentence saying why the constraint exists.

    Example:
        >>> rule = ConstraintSpec.at_least("min-sharpe", metric_id="risk.sharpe", threshold=1.0)
        >>> rule.check(1.4).satisfied
        True
        >>> rule.check(0.4).reason
        'risk.sharpe = 0.4 is not at_least 1'
        >>> rule.check(None).satisfied
        False
    """

    constraint_id: str
    metric_id: str
    operator: ConstraintOperator
    threshold: float
    segment_id: str = ""
    tolerance: float = DEFAULT_TOLERANCE
    name: str = ""
    description: str = ""

    def __post_init__(self) -> None:
        """Validate the declaration.

        Raises:
            OptimizationConfigError: If the identifier or the metric is empty, or
                the threshold or tolerance is not finite.
        """
        if not self.constraint_id.strip():
            message = "a constraint must carry a stable identifier"
            raise OptimizationConfigError(message, context={"metric_id": self.metric_id})
        if not self.metric_id.strip():
            message = "a constraint must name the metric it reads"
            raise OptimizationConfigError(message, context={"constraint_id": self.constraint_id})
        if not math.isfinite(self.threshold) or not math.isfinite(self.tolerance):
            message = "a constraint threshold and tolerance must be finite"
            raise OptimizationConfigError(
                message,
                context={
                    "constraint_id": self.constraint_id,
                    "threshold": self.threshold,
                    "tolerance": self.tolerance,
                },
            )

    @classmethod
    def at_least(
        cls, constraint_id: str, *, metric_id: str, threshold: float, segment_id: str = ""
    ) -> ConstraintSpec:
        """Declare a lower bound on a metric.

        Args:
            constraint_id: The stable identifier.
            metric_id: The Module 019 metric read.
            threshold: The smallest permitted value.
            segment_id: The segment it is read from.

        Returns:
            The declaration.
        """
        return cls(
            constraint_id=constraint_id,
            metric_id=metric_id,
            operator=ConstraintOperator.AT_LEAST,
            threshold=threshold,
            segment_id=segment_id,
        )

    @classmethod
    def at_most(
        cls, constraint_id: str, *, metric_id: str, threshold: float, segment_id: str = ""
    ) -> ConstraintSpec:
        """Declare an upper bound on a metric.

        Args:
            constraint_id: The stable identifier.
            metric_id: The Module 019 metric read.
            threshold: The largest permitted value.
            segment_id: The segment it is read from.

        Returns:
            The declaration.
        """
        return cls(
            constraint_id=constraint_id,
            metric_id=metric_id,
            operator=ConstraintOperator.AT_MOST,
            threshold=threshold,
            segment_id=segment_id,
        )

    def check(self, value: float | None, *, segment_id: str = "") -> ConstraintEvaluation:
        """Evaluate the constraint against one measured value.

        Args:
            value: The measured value, or ``None`` when the metric has none.
            segment_id: The segment the value came from, recorded on the outcome.

        Returns:
            The outcome, satisfied or not, always with a reason when it is not. A
            value of ``None`` is **not satisfied**: a constraint on a metric the run
            could not measure has not been met, and treating it as met would make
            the least measurable candidates the feasible ones.
        """
        resolved = segment_id or self.segment_id
        if value is None or not math.isfinite(value):
            return ConstraintEvaluation(
                constraint_id=self.constraint_id,
                metric_id=self.metric_id,
                operator=self.operator,
                threshold=self.threshold,
                segment_id=resolved,
                observed=None,
                satisfied=False,
                reason=f"{self.metric_id} has no finite value, so this constraint is not met",
            )
        satisfied = compare(self.operator, value, self.threshold, tolerance=self.tolerance)
        reason = (
            ""
            if satisfied
            else f"{self.metric_id} = {value:.6g} is not {self.operator.value} {self.threshold:g}"
        )
        return ConstraintEvaluation(
            constraint_id=self.constraint_id,
            metric_id=self.metric_id,
            operator=self.operator,
            threshold=self.threshold,
            segment_id=resolved,
            observed=value,
            satisfied=satisfied,
            reason=reason,
        )

    def evaluate(
        self,
        values: Mapping[str, float | None],
        measured: Collection[str],
        *,
        segment_id: str = "",
    ) -> ConstraintEvaluation:
        """Evaluate the constraint against one segment's measurement.

        Args:
            values: Metric identifier to value.
            measured: The metric identifiers the run actually computed.
            segment_id: The segment the measurement came from.

        Returns:
            The outcome. A metric the run never computed is reported as unmeasured
            and unsatisfied, with that as its reason - distinct from a metric that
            ran and has no value, because the two call for different fixes.
        """
        resolved = segment_id or self.segment_id
        if self.metric_id not in measured:
            return ConstraintEvaluation(
                constraint_id=self.constraint_id,
                metric_id=self.metric_id,
                operator=self.operator,
                threshold=self.threshold,
                segment_id=resolved,
                observed=None,
                satisfied=False,
                reason=f"the run did not compute {self.metric_id}, so this constraint is not met",
            )
        return self.check(values.get(self.metric_id), segment_id=resolved)

    def fingerprint(self) -> str:
        """Return the digest identifying this constraint.

        Returns:
            A hex digest over the identifier, the metric, the operator, the
            threshold, the segment and the tolerance.
        """
        return hash_value(
            {
                "constraint_id": self.constraint_id,
                "metric_id": self.metric_id,
                "operator": str(self.operator),
                "threshold": self.threshold,
                "segment_id": self.segment_id,
                "tolerance": self.tolerance,
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the declaration as a JSON-ready mapping."""
        return {
            "constraint_id": self.constraint_id,
            "metric_id": self.metric_id,
            "operator": str(self.operator),
            "threshold": self.threshold,
            "segment_id": self.segment_id,
            "tolerance": self.tolerance,
            "name": self.name,
            "description": self.description,
            "fingerprint": self.fingerprint(),
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        segment = f" on {self.segment_id}" if self.segment_id else ""
        return f"{self.metric_id} {self.operator.value} {self.threshold:g}{segment}"


@dataclass(frozen=True, slots=True, kw_only=True)
class ConstraintEvaluation:
    """What one constraint said about one candidate.

    Attributes:
        constraint_id: Which constraint.
        metric_id: Which metric it read.
        operator: How the comparison was made.
        threshold: What it was compared against.
        segment_id: Which segment the value came from.
        observed: The measured value, or ``None`` when there was none.
        satisfied: Whether the constraint holds.
        reason: Why it does not, when it does not. Always populated on a violation,
            because the shape of a study's infeasible region is frequently its most
            useful output and a boolean discards it.

    Example:
        >>> outcome = ConstraintEvaluation(
        ...     constraint_id="min-trades",
        ...     metric_id="trade.count",
        ...     operator=ConstraintOperator.AT_LEAST,
        ...     threshold=30.0,
        ...     observed=11.0,
        ...     satisfied=False,
        ...     reason="trade.count = 11 is not at_least 30",
        ... )
        >>> outcome.satisfied
        False
    """

    constraint_id: str
    metric_id: str
    operator: ConstraintOperator
    threshold: float
    segment_id: str = ""
    observed: float | None = None
    satisfied: bool = False
    reason: str = ""

    def describe(self) -> dict[str, Any]:
        """Return the outcome as a JSON-ready mapping."""
        return {
            "constraint_id": self.constraint_id,
            "metric_id": self.metric_id,
            "operator": str(self.operator),
            "threshold": self.threshold,
            "segment_id": self.segment_id,
            "observed": self.observed,
            "satisfied": self.satisfied,
            "reason": self.reason,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        verdict = "ok" if self.satisfied else f"violated: {self.reason}"
        return f"{self.constraint_id} {verdict}"
