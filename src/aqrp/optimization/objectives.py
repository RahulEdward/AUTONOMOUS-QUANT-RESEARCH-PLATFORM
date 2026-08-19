"""What a search is asked to improve, stated in full and never inferred.

An objective is a Module 019 metric, a **declared direction**, and the segment the
metric is read from. All three are supplied by the caller, and the second is the
one this module refuses hardest to guess.

**Direction is never inferred from a metric name.** Module 019 records a
``direction`` on every metric specification, and it says in its own docstring that
the field is metadata for a renderer and that nothing branches on it. Nothing
branches on it here either. Turnover is minimised in one study and maximised in
another; drawdown is minimised until somebody is sizing a hedge. A module that
decided from the identifier would be choosing the research question, and the
caller would have no way to say otherwise.

**There is no default objective.** No "profit", no "Sharpe", no composite. A
specification with no objective is legal and produces a run that evaluates
candidates, records everything and selects nothing - which is precisely what a
caller sweeping a space to see what it looks like should get.

**There is no proprietary score.** The only composite this module computes is a
weighted sum of direction-signed objective values under weights the caller
supplied, and it records the expression it evaluated in full, term by term, on the
result. There is no ``profit x Sharpe / drawdown`` here and no place to put one.

**An undefined metric is not a zero.** A Sharpe ratio over zero volatility, a
profit factor with no losing trade, a metric the run never computed: each becomes
an :class:`ObjectiveValue` with its own status and its reason, and a candidate
whose objective is undefined is not comparable and is never selected. Substituting
zero would rank the candidates that could not be measured above half the ones that
could.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from aqrp.optimization.enums import ObjectiveDirection, ObjectiveStatus
from aqrp.optimization.errors import OptimizationConfigError
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence

__all__ = [
    "NO_COMPOSITE_NOTE",
    "ObjectiveSpec",
    "ObjectiveValue",
    "ScalarScore",
    "scalarise",
]

#: Recorded on every result that carries a weighted objective. Stated on the
#: artefact rather than in documentation, because the number a weighted
#: scalarisation produces looks exactly like a measurement and is not one.
NO_COMPOSITE_NOTE: Final[str] = (
    "A weighted objective is an arithmetic combination of metrics under weights "
    "the caller supplied. It is not a measurement, it has no units, and it is "
    "comparable only between candidates of this run under these weights."
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ObjectiveSpec:
    """One thing a search is asked to improve.

    Attributes:
        objective_id: A stable identifier for this objective within the run. It is
            the key selection, ranking and early stopping refer to.
        metric_id: The Module 019 metric read, by its namespaced identifier.
        direction: Which way is better. Declared, never inferred.
        segment_id: The evaluation segment the metric is read from. Empty means the
            specification's declared selection segment - which is itself explicit,
            so nothing is hidden by the shorthand.
        weight: The weight under a weighted-objective policy. ``None`` unless the
            caller supplied one; a policy that needs weights refuses a run where any
            objective lacks one, rather than assuming equal weighting.
        priority: The rank under a lexicographic policy, lower first. ``None``
            unless the caller supplied one.
        name: A short human name.
        description: One sentence saying what the objective is for.

    Example:
        >>> objective = ObjectiveSpec.maximise("sharpe", metric_id="risk.sharpe")
        >>> objective.direction
        <ObjectiveDirection.MAXIMIZE: 'maximize'>
        >>> objective.signed(1.4)
        1.4
        >>> ObjectiveSpec.minimise("dd", metric_id="drawdown.maximum").signed(0.2)
        -0.2
    """

    objective_id: str
    metric_id: str
    direction: ObjectiveDirection
    segment_id: str = ""
    weight: float | None = None
    priority: int | None = None
    name: str = ""
    description: str = ""

    def __post_init__(self) -> None:
        """Validate the declaration.

        Raises:
            OptimizationConfigError: If the identifier or the metric is empty, the
                weight is not finite, or the priority is negative.
        """
        if not self.objective_id.strip():
            message = "an objective must carry a stable identifier"
            raise OptimizationConfigError(message, context={"metric_id": self.metric_id})
        if not self.metric_id.strip():
            message = "an objective must name the metric it reads"
            raise OptimizationConfigError(message, context={"objective_id": self.objective_id})
        if self.weight is not None and not math.isfinite(self.weight):
            message = "an objective weight must be finite"
            raise OptimizationConfigError(
                message, context={"objective_id": self.objective_id, "weight": self.weight}
            )
        if self.priority is not None and self.priority < 0:
            message = "an objective priority must not be negative"
            raise OptimizationConfigError(
                message, context={"objective_id": self.objective_id, "priority": self.priority}
            )

    @classmethod
    def maximise(
        cls,
        objective_id: str,
        *,
        metric_id: str,
        segment_id: str = "",
        weight: float | None = None,
        priority: int | None = None,
        name: str = "",
    ) -> ObjectiveSpec:
        """Declare an objective whose larger values are better.

        Args:
            objective_id: The stable identifier.
            metric_id: The Module 019 metric read.
            segment_id: The segment it is read from.
            weight: The weight under a weighted policy.
            priority: The rank under a lexicographic policy.
            name: A short human name.

        Returns:
            The declaration.
        """
        return cls(
            objective_id=objective_id,
            metric_id=metric_id,
            direction=ObjectiveDirection.MAXIMIZE,
            segment_id=segment_id,
            weight=weight,
            priority=priority,
            name=name,
        )

    @classmethod
    def minimise(
        cls,
        objective_id: str,
        *,
        metric_id: str,
        segment_id: str = "",
        weight: float | None = None,
        priority: int | None = None,
        name: str = "",
    ) -> ObjectiveSpec:
        """Declare an objective whose smaller values are better.

        Args:
            objective_id: The stable identifier.
            metric_id: The Module 019 metric read.
            segment_id: The segment it is read from.
            weight: The weight under a weighted policy.
            priority: The rank under a lexicographic policy.
            name: A short human name.

        Returns:
            The declaration.
        """
        return cls(
            objective_id=objective_id,
            metric_id=metric_id,
            direction=ObjectiveDirection.MINIMIZE,
            segment_id=segment_id,
            weight=weight,
            priority=priority,
            name=name,
        )

    def signed(self, value: float) -> float:
        """Return the value oriented so that larger is better.

        Args:
            value: The measured value.

        Returns:
            The value itself when the objective maximises, and its negation when it
            minimises. Every comparison in this package is made on the signed value,
            so there is exactly one place where the direction is applied.
        """
        return value if self.direction is ObjectiveDirection.MAXIMIZE else -value

    def read(
        self,
        values: Mapping[str, float | None],
        measured: Collection[str],
        *,
        segment_id: str = "",
    ) -> ObjectiveValue:
        """Read this objective off one segment's measurement.

        Args:
            values: Metric identifier to value, where ``None`` means the metric ran
                and has no value.
            measured: The metric identifiers the run actually computed.
            segment_id: The segment the measurement came from, recorded on the
                value.

        Returns:
            The objective's value, with its status: ``DEFINED`` when the metric
            holds a finite number, ``UNDEFINED`` when it ran and has none, and
            ``NOT_MEASURED`` when it was never computed. No status is filled with a
            zero, and none of the three is silently interchangeable.
        """
        resolved = segment_id or self.segment_id
        if self.metric_id not in measured:
            return ObjectiveValue(
                objective_id=self.objective_id,
                metric_id=self.metric_id,
                direction=self.direction,
                segment_id=resolved,
                status=ObjectiveStatus.NOT_MEASURED,
                reason="the run did not compute this metric",
            )
        found = values.get(self.metric_id)
        if found is None or not math.isfinite(found):
            return ObjectiveValue(
                objective_id=self.objective_id,
                metric_id=self.metric_id,
                direction=self.direction,
                segment_id=resolved,
                status=ObjectiveStatus.UNDEFINED,
                reason="the metric ran and has no finite value",
            )
        return ObjectiveValue(
            objective_id=self.objective_id,
            metric_id=self.metric_id,
            direction=self.direction,
            segment_id=resolved,
            value=found,
            status=ObjectiveStatus.DEFINED,
        )

    def fingerprint(self) -> str:
        """Return the digest identifying this objective.

        Returns:
            A hex digest over the identifier, the metric, the direction, the
            segment, the weight and the priority. The name and description are
            excluded.
        """
        return hash_value(
            {
                "objective_id": self.objective_id,
                "metric_id": self.metric_id,
                "direction": str(self.direction),
                "segment_id": self.segment_id,
                "weight": self.weight,
                "priority": self.priority,
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the declaration as a JSON-ready mapping."""
        return {
            "objective_id": self.objective_id,
            "metric_id": self.metric_id,
            "direction": str(self.direction),
            "segment_id": self.segment_id,
            "weight": self.weight,
            "priority": self.priority,
            "name": self.name,
            "description": self.description,
            "fingerprint": self.fingerprint(),
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        segment = f" on {self.segment_id}" if self.segment_id else ""
        return f"{self.direction.value} {self.metric_id}{segment}"


@dataclass(frozen=True, slots=True, kw_only=True)
class ObjectiveValue:
    """One objective's value for one candidate.

    Attributes:
        objective_id: Which objective.
        metric_id: Which metric it read.
        direction: Which way is better, carried on the value so that a row can be
            read without the specification beside it.
        segment_id: Which segment the metric came from.
        value: The measured number, or ``None`` when there is none.
        status: Whether the number is defined, undefined, unmeasured or never
            reached.
        reason: Why, when the status is not ``DEFINED``.

    Example:
        >>> value = ObjectiveValue(
        ...     objective_id="sharpe",
        ...     metric_id="risk.sharpe",
        ...     direction=ObjectiveDirection.MAXIMIZE,
        ...     value=1.5,
        ...     status=ObjectiveStatus.DEFINED,
        ... )
        >>> value.is_defined, value.signed_value
        (True, 1.5)
    """

    objective_id: str
    metric_id: str
    direction: ObjectiveDirection
    segment_id: str = ""
    value: float | None = None
    status: ObjectiveStatus = ObjectiveStatus.NOT_EVALUATED
    reason: str = ""

    @property
    def is_defined(self) -> bool:
        """Return whether the objective holds a comparable number."""
        return self.status is ObjectiveStatus.DEFINED and self.value is not None

    @property
    def signed_value(self) -> float | None:
        """Return the value oriented so that larger is better, when it has one."""
        if self.value is None or not self.is_defined:
            return None
        return self.value if self.direction is ObjectiveDirection.MAXIMIZE else -self.value

    def describe(self) -> dict[str, Any]:
        """Return the value as a JSON-ready mapping."""
        return {
            "objective_id": self.objective_id,
            "metric_id": self.metric_id,
            "direction": str(self.direction),
            "segment_id": self.segment_id,
            "value": self.value,
            "signed_value": self.signed_value,
            "status": str(self.status),
            "reason": self.reason,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        rendered = "-" if self.value is None else f"{self.value:.6g}"
        return f"{self.objective_id}={rendered} ({self.status.value})"


@dataclass(frozen=True, slots=True, kw_only=True)
class ScalarScore:
    """A weighted combination of objective values, and the expression that produced it.

    Attributes:
        value: The number, or ``None`` when any weighted objective is not defined -
            in which case the candidate is not comparable under this policy and is
            not ranked, rather than being ranked on a partial sum.
        expression: The arithmetic actually evaluated, term by term, as text.
        terms: One entry per objective: its identifier, its weight, its raw value
            and its direction-signed contribution.
        reason: Why the value is ``None``, when it is.

    Example:
        >>> score = ScalarScore(value=1.0, expression="1 x (+risk.sharpe=1.0)")
        >>> score.is_defined
        True
    """

    value: float | None = None
    expression: str = ""
    terms: tuple[dict[str, Any], ...] = ()
    reason: str = ""

    @property
    def is_defined(self) -> bool:
        """Return whether the score holds a number."""
        return self.value is not None

    def describe(self) -> dict[str, Any]:
        """Return the score as a JSON-ready mapping."""
        return {
            "value": self.value,
            "expression": self.expression,
            "terms": [dict(term) for term in self.terms],
            "reason": self.reason,
            "note": NO_COMPOSITE_NOTE,
        }


def scalarise(
    objectives: Sequence[ObjectiveSpec], values: Mapping[str, ObjectiveValue]
) -> ScalarScore:
    """Combine objective values under the weights the caller supplied.

    Args:
        objectives: The objectives, each of which must carry a weight.
        values: Objective identifier to the value measured for one candidate.

    Returns:
        The score and the expression that produced it. Every term is
        direction-signed first, so that minimising drawdown and maximising Sharpe
        can appear in one sum without either being quietly re-oriented; and the
        expression is recorded so that a reader can reproduce the arithmetic by
        hand.

        The value is ``None`` when any weighted objective is not defined for the
        candidate. A partial sum over the objectives that happened to be measurable
        would rank a candidate that could not be measured against ones that could.

    Raises:
        OptimizationConfigError: If any objective carries no weight. Refused rather
            than defaulted to equal weighting: weights are the whole content of a
            scalarised multi-objective search, and inventing them would be this
            module choosing the trade-off.

    Example:
        >>> sharpe = ObjectiveSpec.maximise("sharpe", metric_id="risk.sharpe", weight=1.0)
        >>> value = ObjectiveValue(
        ...     objective_id="sharpe",
        ...     metric_id="risk.sharpe",
        ...     direction=ObjectiveDirection.MAXIMIZE,
        ...     value=2.0,
        ...     status=ObjectiveStatus.DEFINED,
        ... )
        >>> scalarise((sharpe,), {"sharpe": value}).value
        2.0
    """
    missing = [item.objective_id for item in objectives if item.weight is None]
    if missing:
        message = "a weighted objective requires an explicit weight on every objective"
        raise OptimizationConfigError(message, context={"without_weight": sorted(missing)})
    total = 0.0
    terms: list[dict[str, Any]] = []
    rendered: list[str] = []
    for objective in objectives:
        weight = objective.weight or 0.0
        found = values.get(objective.objective_id)
        if found is None or not found.is_defined or found.signed_value is None:
            return ScalarScore(
                terms=tuple(terms),
                reason=(f"objective {objective.objective_id!r} is not defined for this candidate"),
            )
        contribution = weight * found.signed_value
        total += contribution
        terms.append(
            {
                "objective_id": objective.objective_id,
                "metric_id": objective.metric_id,
                "direction": str(objective.direction),
                "weight": weight,
                "value": found.value,
                "signed_value": found.signed_value,
                "contribution": contribution,
            }
        )
        sign = "+" if objective.direction is ObjectiveDirection.MAXIMIZE else "-"
        rendered.append(f"{weight:g} x ({sign}{objective.metric_id}={found.value:.6g})")
    return ScalarScore(value=total, expression=" + ".join(rendered), terms=tuple(terms))
