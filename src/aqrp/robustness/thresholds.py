"""Explicit pass/fail rules, and what happened when they were applied.

**There is no default threshold anywhere in this module.** Not a minimum Sharpe
ratio, not a maximum drawdown, not a maximum tolerable degradation. A caller who
supplies none gets a robustness result with numbers in it and no verdict, and that
is the intended output: there is no Sharpe ratio that is good for every strategy
at every horizon in every currency, and a published default would be quoted as
though there were.

When a caller does supply thresholds, four things are recorded for every one of
them: the rule, the scenario it judged, the value it observed, and the outcome.
That is what makes a threshold auditable. A robustness report saying "passed" is
worth nothing; one saying "``risk.sharpe >= 0.5``; scenario ``slippage x2``
observed 0.31; failed" is worth something, because a reader can disagree with the
threshold as well as with the strategy.

**A rule that cannot be evaluated is never a pass.** A threshold on a metric the
scenario could not measure produces :attr:`ThresholdOutcome.UNDEFINED` with the
reason attached. This is the single most important behaviour in the module: the
convenient alternative - treating an unmeasurable metric as satisfying its
threshold - makes the most fragile scenarios the ones that pass, because a
scenario that destroyed the trade ledger is exactly the one whose profit factor
cannot be computed.

**A rule may judge a value or a degradation.** ``risk.sharpe >= 0.5`` is a rule
about the scenario's own number; ``risk.sharpe percentage >= -0.30`` is a rule
about how far it moved from the baseline. Both are useful and they are different
claims, so :attr:`ThresholdRule.form` says which, and a rule about a degradation
is undefined wherever the degradation is.
"""

from __future__ import annotations

import enum
import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.robustness.enums import DegradationForm, ThresholdOperator
from aqrp.robustness.errors import RobustnessConfigError
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from aqrp.robustness.degradation import Degradation

__all__ = ["ThresholdEvaluation", "ThresholdOutcome", "ThresholdRule"]


class ThresholdOutcome(enum.StrEnum):
    """What became of one threshold rule on one scenario."""

    PASSED = "passed"
    """The observed value satisfied the rule."""

    FAILED = "failed"
    """The observed value did not satisfy the rule."""

    UNDEFINED = "undefined"
    """There was no value to judge. Never counted as a pass."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ThresholdRule:
    """One explicit pass/fail rule, fully declared.

    Attributes:
        metric_id: The Module 019 metric identifier the rule judges. Named by its
            stable identifier rather than by a display name, so a stored rule
            still means what it meant.
        operator: The comparison to perform.
        bound: The value to compare against.
        form: Which quantity is judged. ``None`` judges the scenario's own value;
            a :class:`~aqrp.robustness.enums.DegradationForm` judges how far the
            value moved from its reference.
        scenarios: Restrict the rule to the named scenario identifiers. Empty
            applies it to every evaluated scenario, which is the usual case - a
            rule that applied only to the scenarios somebody chose after seeing
            the numbers is not a rule.
        label: A human-readable name, for a report.

    Example:
        >>> rule = ThresholdRule.at_least("risk.sharpe", 0.5)
        >>> rule.describe()["expression"]
        'risk.sharpe at_least 0.5'
        >>> rule.satisfied_by(0.7), rule.satisfied_by(0.3)
        (True, False)
        >>> drop = ThresholdRule.at_least("risk.sharpe", -0.3, form=DegradationForm.PERCENTAGE)
        >>> drop.judges_degradation
        True
    """

    metric_id: str
    operator: ThresholdOperator
    bound: float
    form: DegradationForm | None = None
    scenarios: tuple[str, ...] = ()
    label: str = ""

    def __post_init__(self) -> None:
        """Normalise the scenario selection and refuse a rule that cannot resolve.

        Raises:
            RobustnessConfigError: If the metric identifier is empty or the bound
                is not finite. Raised at construction, because a rule reaches the
                configuration's identity and one that cannot be evaluated would
                produce a report claiming to have judged something against a bound
                that is not a number.
        """
        if not self.metric_id.strip():
            message = "a threshold rule must name the metric it judges"
            raise RobustnessConfigError(message, context={"bound": self.bound})
        if not math.isfinite(self.bound):
            message = "a threshold bound must be finite"
            raise RobustnessConfigError(
                message, context={"metric_id": self.metric_id, "bound": self.bound}
            )
        object.__setattr__(self, "scenarios", tuple(sorted(set(self.scenarios))))

    @classmethod
    def at_least(cls, metric_id: str, bound: float, **overrides: Any) -> ThresholdRule:
        """Build a rule requiring the value to be at or above a bound.

        Args:
            metric_id: The metric identifier.
            bound: The floor.
            **overrides: ``form``, ``scenarios`` or ``label``.

        Returns:
            The rule.
        """
        return cls(
            metric_id=metric_id, operator=ThresholdOperator.AT_LEAST, bound=bound, **overrides
        )

    @classmethod
    def at_most(cls, metric_id: str, bound: float, **overrides: Any) -> ThresholdRule:
        """Build a rule requiring the value to be at or below a bound.

        Args:
            metric_id: The metric identifier.
            bound: The ceiling.
            **overrides: ``form``, ``scenarios`` or ``label``.

        Returns:
            The rule.
        """
        return cls(
            metric_id=metric_id, operator=ThresholdOperator.AT_MOST, bound=bound, **overrides
        )

    @property
    def judges_degradation(self) -> bool:
        """Return whether the rule judges a movement rather than a level."""
        return self.form is not None

    @property
    def rule_id(self) -> str:
        """Return the rule's deterministic identifier.

        Returns:
            A hex digest over every field except the label, so two rules that
            judge the same thing the same way share it however they were named.
        """
        return hash_value(
            {
                "metric_id": self.metric_id,
                "operator": self.operator.value,
                "bound": self.bound,
                "form": self.form.value if self.form else "",
                "scenarios": list(self.scenarios),
            }
        )

    def applies_to(self, scenario: str) -> bool:
        """Return whether the rule judges one scenario.

        Args:
            scenario: The scenario identifier.

        Returns:
            ``True`` when the rule named no scenarios, or named this one.
        """
        return not self.scenarios or scenario in self.scenarios

    def satisfied_by(self, value: float) -> bool:
        """Return whether one observed value satisfies the rule.

        Args:
            value: The observed number.

        Returns:
            Whether the comparison holds.
        """
        match self.operator:
            case ThresholdOperator.AT_LEAST:
                return value >= self.bound
            case ThresholdOperator.AT_MOST:
                return value <= self.bound
            case ThresholdOperator.GREATER_THAN:
                return value > self.bound
            case ThresholdOperator.LESS_THAN:
                return value < self.bound

    def evaluate(
        self,
        scenario_id: str,
        *,
        value: float | None,
        reason: str = "",
    ) -> ThresholdEvaluation:
        """Judge one scenario's observed value.

        Args:
            scenario_id: Which scenario is being judged.
            value: The observed number, or ``None`` when there was not one.
            reason: Why there was not one, when there was not.

        Returns:
            The evaluation. A ``None`` value produces
            :attr:`ThresholdOutcome.UNDEFINED` and never a pass - a scenario that
            destroyed the trade ledger is exactly the one whose profit factor
            cannot be computed, and treating that as satisfying a minimum profit
            factor would make the most fragile scenarios the ones that pass.
        """
        if value is None or not math.isfinite(value):
            return ThresholdEvaluation(
                rule=self,
                scenario_id=scenario_id,
                observed=None,
                outcome=ThresholdOutcome.UNDEFINED,
                reason=reason or "the metric produced no finite value on this scenario",
            )
        passed = self.satisfied_by(value)
        return ThresholdEvaluation(
            rule=self,
            scenario_id=scenario_id,
            observed=value,
            outcome=ThresholdOutcome.PASSED if passed else ThresholdOutcome.FAILED,
        )

    def sort_key(self) -> tuple[str, str, str, float]:
        """Return the deterministic ordering key.

        Returns:
            Metric, form, operator, bound. Rules are held in this order on the
            configuration so that two configurations built in different orders
            fingerprint identically.
        """
        return (
            self.metric_id,
            self.form.value if self.form else "",
            self.operator.value,
            self.bound,
        )

    def expression(self) -> str:
        """Return the rule as a readable expression.

        Returns:
            ``metric [form] operator bound``, which is what a report prints beside
            the value it judged.
        """
        subject = f"{self.metric_id} {self.form.value}" if self.form else self.metric_id
        return f"{subject} {self.operator.value} {self.bound:g}"

    def describe(self) -> dict[str, Any]:
        """Return the rule as a JSON-ready mapping.

        Returns:
            Every field plus the derived identifier and expression.
        """
        return {
            "rule_id": self.rule_id,
            "metric_id": self.metric_id,
            "operator": self.operator.value,
            "bound": self.bound,
            "form": self.form.value if self.form else None,
            "scenarios": list(self.scenarios),
            "label": self.label,
            "expression": self.expression(),
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return self.label or self.expression()


@dataclass(frozen=True, slots=True, kw_only=True)
class ThresholdEvaluation:
    """What one rule concluded about one scenario.

    Attributes:
        rule: The rule that was applied.
        scenario_id: The scenario it judged.
        observed: The value it saw, or ``None`` when there was not one.
        outcome: Passed, failed, or undefined.
        reason: Why there was no value, when there was not.

    Example:
        >>> rule = ThresholdRule.at_most("drawdown.maximum", 0.25)
        >>> rule.evaluate("sc-1", value=0.31).outcome.value
        'failed'
        >>> rule.evaluate("sc-1", value=None).outcome.value
        'undefined'
    """

    rule: ThresholdRule
    scenario_id: str
    observed: float | None = None
    outcome: ThresholdOutcome = ThresholdOutcome.UNDEFINED
    reason: str = ""

    @property
    def passed(self) -> bool:
        """Return whether the rule was satisfied. Undefined is not satisfied."""
        return self.outcome is ThresholdOutcome.PASSED

    @property
    def failed(self) -> bool:
        """Return whether the rule was violated."""
        return self.outcome is ThresholdOutcome.FAILED

    def describe(self) -> dict[str, Any]:
        """Return the evaluation as a JSON-ready mapping.

        Returns:
            The rule, the scenario, the observed value and the outcome.
        """
        return {
            "rule": self.rule.describe(),
            "scenario_id": self.scenario_id,
            "observed": self.observed,
            "outcome": self.outcome.value,
            "reason": self.reason,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        seen = "-" if self.observed is None else f"{self.observed:,.6g}"
        return (
            f"{self.scenario_id}: {self.rule.expression()} observed {seen} -> {self.outcome.value}"
        )


def value_for(
    rule: ThresholdRule,
    *,
    value: float | None,
    degradation: Degradation | None,
) -> tuple[float | None, str]:
    """Return the number a rule should judge, and why there is not one.

    Args:
        rule: The rule.
        value: The scenario's own measured value.
        degradation: The comparison against the reference, when one was computed.

    Returns:
        The number to judge and an empty reason, or ``None`` and the reason. A
        rule that judges a degradation reads the degradation; a rule that judges a
        level reads the value. Neither substitutes for the other, because "the
        Sharpe ratio is at least 0.5" and "the Sharpe ratio fell by at most 30%"
        are different claims and a report that confused them would be wrong in the
        direction that flatters.
    """
    if rule.form is None:
        if value is None:
            return None, "the metric produced no value on this scenario"
        return value, ""
    if degradation is None:
        return None, "no degradation was computed for this metric on this scenario"
    found = degradation.of(rule.form)
    if found is None:
        return None, degradation.reason_for(rule.form)
    return found, ""
