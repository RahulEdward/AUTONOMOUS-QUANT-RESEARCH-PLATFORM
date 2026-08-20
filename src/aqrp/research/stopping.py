"""When a run is permitted to stop, and the one way a measured value may say so.

Four of the six things that can stop a run are structural, and this module does not
model them: the graph finished, a required stage failed, a budget ran out, somebody
cancelled. The scheduler observes each of those directly.

What this module holds is the fifth: a :class:`PlanCondition`, which is how a plan
writes down a stopping rule that reads a *number*.

**Every part of a plan condition comes from the plan.** The stage it reads, the
metric key within that stage's reported metrics, the comparison, and the value
compared against - all four are supplied by the caller. The orchestrator's entire
contribution is to look the number up and apply the operator. It does not know what
a Sharpe ratio is, does not know which direction is better, does not know that
``max_drawdown`` is a thing one would want small, and has no defaults for any of
them. That ignorance is the point: a threshold this layer could have supplied is a
research decision nobody recorded, and a run that stopped because "the strategy was
good enough" by a standard the code chose is unauditable.

**A condition reads what a stage reported, never a result it opened.** Metrics
arrive in :class:`~aqrp.research.stage.StageResult.metrics` because a handler put
them there. This module never reaches into a backtest result, a performance result
or a robustness report to find a number that was not offered - it cannot, because
the orchestrator does not compute metrics, and a layer that could open a result to
find a value could choose which value to find.

**Meeting a condition ends the run; it does not label the result.** The termination
reason becomes ``PLAN_CONDITION_MET`` and the condition that fired is named. Nothing
is marked successful, promising or best, and the stages that had not run are
``SKIPPED`` with the condition as their reason.
"""

from __future__ import annotations

import enum
import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.research.errors import ResearchPlanError
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from aqrp.research.stage import StageResult

__all__ = ["Comparison", "PlanCondition", "StoppingSpec"]


class Comparison(enum.StrEnum):
    """The operators a plan may write into a stopping condition.

    Six, and no more. There is no ``IS_BEST``, no ``EXCEEDS_OTHERS`` and no
    ``IMPROVES_ON``: every one of those compares one stage's number with another's,
    which is ranking, which belongs to Module 021 where the trial count is recorded
    alongside it.
    """

    GREATER_THAN = "gt"
    """The observed value is strictly greater than the declared one."""

    GREATER_OR_EQUAL = "ge"
    """The observed value is greater than or equal to the declared one."""

    LESS_THAN = "lt"
    """The observed value is strictly less than the declared one."""

    LESS_OR_EQUAL = "le"
    """The observed value is less than or equal to the declared one."""

    EQUAL = "eq"
    """The observed value equals the declared one, within
    :data:`~math.isclose`'s default tolerance. Comparing floats for exact equality
    across two machines is a bug waiting for a different processor."""

    NOT_EQUAL = "ne"
    """The observed value differs from the declared one."""

    def holds(self, observed: float, declared: float) -> bool:
        """Return whether the comparison is satisfied.

        Args:
            observed: The value a stage reported.
            declared: The value the plan wrote down.

        Returns:
            Whether the operator holds between them.

        Example:
            >>> Comparison.GREATER_THAN.holds(1.5, 1.0)
            True
            >>> Comparison.EQUAL.holds(0.1 + 0.2, 0.3)
            True
        """
        if self is Comparison.GREATER_THAN:
            return observed > declared
        if self is Comparison.GREATER_OR_EQUAL:
            return observed >= declared
        if self is Comparison.LESS_THAN:
            return observed < declared
        if self is Comparison.LESS_OR_EQUAL:
            return observed <= declared
        if self is Comparison.EQUAL:
            return math.isclose(observed, declared)
        return not math.isclose(observed, declared)


@dataclass(frozen=True, slots=True, kw_only=True)
class PlanCondition:
    """One stopping rule a plan wrote down.

    Attributes:
        name: What to call it in the record. Required, because "the run stopped
            because a condition was met" is not an explanation.
        step: The step whose reported metrics are read.
        metric: The key within that step's metrics.
        comparison: The operator the plan chose.
        value: The value the plan chose to compare against.
        rationale: Why the plan's author set it there, in their words. Recorded and
            never interpreted - and worth writing, because a threshold with no
            stated reason is the one most likely to have been chosen after seeing a
            result.

    Raises:
        ResearchPlanError: If the name, step or metric is blank, or the declared
            value is not finite.

    Example:
        >>> condition = PlanCondition(
        ...     name="enough-folds",
        ...     step="walk-forward",
        ...     metric="folds_completed",
        ...     comparison=Comparison.GREATER_OR_EQUAL,
        ...     value=8,
        ... )
        >>> condition.met({"folds_completed": 8.0})
        True
        >>> condition.met({"folds_completed": 3.0})
        False
        >>> condition.met({})
        False
    """

    name: str
    step: str
    metric: str
    comparison: Comparison
    value: float
    rationale: str = ""

    def __post_init__(self) -> None:
        """Validate the condition where it is written.

        Raises:
            ResearchPlanError: If a required field is blank or the value is not
                finite.
        """
        for field_name, text in (("name", self.name), ("step", self.step), ("metric", self.metric)):
            if not text.strip():
                message = f"a stopping condition must name its {field_name}"
                raise ResearchPlanError(message, context={"field": field_name})
        if not math.isfinite(self.value):
            message = "a stopping threshold must be a finite number"
            raise ResearchPlanError(message, context={"condition": self.name})

    def met(self, metrics: Mapping[str, float]) -> bool:
        """Return whether the condition holds against a stage's reported metrics.

        Args:
            metrics: What the stage reported.

        Returns:
            ``False`` when the metric is absent. An absent number is not a met
            condition and is not an error either: a stage that reported nothing
            simply has not triggered the rule, and raising would turn a plan's
            optional instrumentation into a run-ending failure.
        """
        observed = metrics.get(self.metric)
        if observed is None:
            return False
        return self.comparison.holds(float(observed), self.value)

    def identity_payload(self) -> dict[str, Any]:
        """Return the canonical payload the plan version covers."""
        return {
            "comparison": self.comparison.value,
            "metric": self.metric,
            "name": self.name,
            "rationale": self.rationale,
            "step": self.step,
            "value": self.value,
        }

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view."""
        return self.identity_payload()

    def __str__(self) -> str:
        """Render the condition as one operator-readable line."""
        return f"{self.name}: {self.step}.{self.metric} {self.comparison.value} {self.value:g}"


@dataclass(frozen=True, slots=True, kw_only=True)
class StoppingSpec:
    """Every stopping rule a plan declared.

    Attributes:
        conditions: The plan's machine-evaluated conditions, in declared order. The
            first one that holds ends the run, and "first" means first in the plan's
            own order - never the strongest, the most recent or the one that fired
            by the widest margin, because choosing between conditions on how well
            they were met would be a ranking.
        max_iterations: A ceiling on scheduling passes. Duplicated from
            :class:`~aqrp.research.policy.ResearchPolicy` so a plan can state it
            here where the other stopping rules are; when both are set, the tighter
            wins.

    Raises:
        ResearchPlanError: If two conditions share a name, or if the iteration
            ceiling is declared and not positive.

    Example:
        >>> spec = StoppingSpec()
        >>> spec.is_declared
        False
    """

    conditions: tuple[PlanCondition, ...] = ()
    max_iterations: int | None = None

    def __post_init__(self) -> None:
        """Validate the declaration where it is written.

        Raises:
            ResearchPlanError: If a condition name is repeated or the ceiling is
                not positive.
        """
        names = [condition.name for condition in self.conditions]
        if len(set(names)) != len(names):
            message = "each stopping condition needs its own name"
            raise ResearchPlanError(message, context={"conditions": names})
        if self.max_iterations is not None and self.max_iterations < 1:
            message = "a declared iteration ceiling must be positive"
            raise ResearchPlanError(
                message, context={"field": "max_iterations", "value": self.max_iterations}
            )

    @property
    def is_declared(self) -> bool:
        """Return whether the plan declared any stopping rule of its own."""
        return bool(self.conditions) or self.max_iterations is not None

    @property
    def referenced_steps(self) -> tuple[str, ...]:
        """Return the step names the conditions read, without duplicates.

        Returns:
            The names, in first-declared order. Checked against the plan's steps
            when the plan is validated: a condition reading a step that does not
            exist would never fire, silently.
        """
        seen: list[str] = []
        for condition in self.conditions:
            if condition.step not in seen:
                seen.append(condition.step)
        return tuple(seen)

    def first_met(self, results: Sequence[StageResult]) -> PlanCondition | None:
        """Return the first declared condition that holds, if any.

        Args:
            results: The stage results so far.

        Returns:
            The condition, or ``None``. Conditions are tested in the plan's declared
            order and the first that holds wins; only ``COMPLETED`` stages are read,
            because a metric reported by a stage that failed is a number from work
            that did not finish.
        """
        metrics = {result.step: result.metrics for result in results if result.succeeded}
        for condition in self.conditions:
            reported = metrics.get(condition.step)
            if reported is not None and condition.met(reported):
                return condition
        return None

    def identity_payload(self) -> list[dict[str, Any]]:
        """Return the canonical payload the plan version covers."""
        return [condition.identity_payload() for condition in self.conditions]

    def fingerprint(self) -> str:
        """Return the digest of the declaration."""
        return hash_value(
            {
                "conditions": self.identity_payload(),
                "kind": "research-stopping",
                "max_iterations": self.max_iterations,
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view."""
        return {
            "conditions": [condition.describe() for condition in self.conditions],
            "declared": self.is_declared,
            "fingerprint": self.fingerprint(),
            "max_iterations": self.max_iterations,
            "note": (
                "every threshold here was supplied by the plan; this module holds no "
                "default Sharpe, win-rate, drawdown or profit condition of its own"
            ),
        }

    def __str__(self) -> str:
        """Render the specification as one operator-readable line."""
        if not self.is_declared:
            return "stopping: structural only (graph, budget, failure, cancellation)"
        return f"stopping: {len(self.conditions)} plan condition(s)"
