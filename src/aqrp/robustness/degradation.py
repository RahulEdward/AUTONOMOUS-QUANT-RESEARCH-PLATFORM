"""How far a scenario's number moved from the one it is compared against.

This is the whole arithmetic of the module, and it is deliberately three lines of
subtraction and division rather than a model. What makes it worth its own file is
everything it refuses to do.

**It does not say which direction is bad.** ``risk.sharpe`` falling by 0.4 and
``drawdown.maximum`` rising by 0.4 are both reported as signed movements, and
neither is labelled a deterioration. Module 019 records a metric's ``direction``
as a string constant precisely so that nothing can branch on it, and this module
inherits that: a report renders the sign, a reader knows that a deeper drawdown is
worse, and no code here decides it. The moment a degradation carries a "worse"
flag, a fragility summary can sort by it, and a sorted list of scenarios is a
ranking.

**It does not choose a form.** Three forms exist; the configuration names which
are computed; every one that is computed is reported. Picking the form that made a
scenario look most stable would be exactly the kind of post-hoc selection this
module exists to make visible.

**An undefined comparison is undefined, with its reason.** A percentage change
through a zero reference, a ratio across a sign change, a metric the scenario
could not measure. Each produces ``None`` and a sentence, never a zero and never
an infinity. A degradation table where an unmeasurable scenario reads ``0.0%``
tells a reader that nothing changed, which is the opposite of what happened.

**Nothing is compared across a reference it does not share.** A degradation is
computed against the *reference* the scenario declares, which for most scenarios
is the baseline and for a trade-reconstructed scenario is the baseline
reconstructed the same way. Comparing a curve rebuilt from trade records against
the source's recorded equity curve would report the reconstruction as if it were
the perturbation, and the reconstruction is usually the larger of the two.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.robustness.enums import DegradationForm

if TYPE_CHECKING:
    from collections.abc import Iterable

__all__ = ["Degradation", "compare"]

#: The reason a form could not be computed, by form. Written once here rather than
#: at each call site, so that two undefined degradations for the same cause carry
#: the same sentence and a reader can group them.
_REASONS: dict[DegradationForm, str] = {
    DegradationForm.ABSOLUTE: "one of the two values is missing",
    DegradationForm.PERCENTAGE: "the reference value is zero, so a relative change is undefined",
    DegradationForm.RATIO: "the reference value is zero, so a ratio is undefined",
}


@dataclass(frozen=True, slots=True, kw_only=True)
class Degradation:
    """One metric's movement from its reference, in every requested form.

    Attributes:
        metric_id: Which metric moved.
        scenario_value: What the scenario measured, or ``None``.
        reference_value: What it is compared against, or ``None``.
        absolute: ``scenario - reference``, or ``None``.
        percentage: ``(scenario - reference) / |reference|``, or ``None``. A
            fraction, not a percent: ``-0.34`` is a 34% fall, and a report
            multiplies by a hundred where it renders.
        ratio: ``scenario / reference``, or ``None``.
        reasons: Form to the sentence saying why it has no value.

    Example:
        >>> found = compare("risk.sharpe", scenario=0.62, reference=1.10)
        >>> round(found.absolute, 4)
        -0.48
        >>> round(found.percentage, 4)
        -0.4364
        >>> compare("risk.sharpe", scenario=0.5, reference=0.0).percentage is None
        True
    """

    metric_id: str
    scenario_value: float | None = None
    reference_value: float | None = None
    absolute: float | None = None
    percentage: float | None = None
    ratio: float | None = None
    reasons: dict[DegradationForm, str] | None = None

    @property
    def is_computable(self) -> bool:
        """Return whether both values were present, whatever the forms produced."""
        return self.scenario_value is not None and self.reference_value is not None

    def of(self, form: DegradationForm) -> float | None:
        """Return one form's value.

        Args:
            form: The form.

        Returns:
            The number, or ``None`` when that form is undefined here.
        """
        match form:
            case DegradationForm.ABSOLUTE:
                return self.absolute
            case DegradationForm.PERCENTAGE:
                return self.percentage
            case DegradationForm.RATIO:
                return self.ratio

    def reason_for(self, form: DegradationForm) -> str:
        """Return why one form has no value.

        Args:
            form: The form.

        Returns:
            The sentence, or the empty string when the form has a value.
        """
        if self.of(form) is not None:
            return ""
        if self.reasons and form in self.reasons:
            return self.reasons[form]
        return _REASONS[form]

    def describe(self) -> dict[str, Any]:
        """Return the degradation as a JSON-ready mapping.

        Returns:
            Both values, every form, and the reason for each form that has none.
            The reasons are included rather than implied by a null, because a
            reader looking at a blank cell needs to know whether the metric was
            unmeasurable or the reference was zero.
        """
        return {
            "metric_id": self.metric_id,
            "scenario_value": self.scenario_value,
            "reference_value": self.reference_value,
            "absolute": self.absolute,
            "percentage": self.percentage,
            "ratio": self.ratio,
            "reasons": {
                form.value: self.reason_for(form)
                for form in DegradationForm
                if self.reason_for(form)
            },
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        if self.percentage is not None:
            return f"{self.metric_id} {self.percentage:+.2%}"
        if self.absolute is not None:
            return f"{self.metric_id} {self.absolute:+,.6g}"
        return f"{self.metric_id} -"


def compare(
    metric_id: str,
    *,
    scenario: float | None,
    reference: float | None,
    forms: Iterable[DegradationForm] = (),
    scenario_reason: str = "",
    reference_reason: str = "",
) -> Degradation:
    """Compare one scenario value against its reference.

    Args:
        metric_id: Which metric.
        scenario: What the scenario measured, or ``None``.
        reference: What it is compared against, or ``None``.
        forms: The forms to compute. Every form when empty, so a caller reaching
            for the function directly gets everything that is defined; the
            analyser passes the configuration's selection.
        scenario_reason: Why the scenario has no value, when it has none.
        reference_reason: Why the reference has no value, when it has none.

    Returns:
        The degradation. Nothing is ranked, nothing is labelled better or worse,
        and no direction of travel is asserted: a signed number is reported beside
        the metric that produced it, and the reader knows which way is which.

    Example:
        >>> compare("trade.count", scenario=80.0, reference=84.0).absolute
        -4.0
        >>> compare("risk.sharpe", scenario=None, reference=1.0).absolute is None
        True
        >>> compare("risk.sharpe", scenario=-0.5, reference=1.0).ratio
        -0.5
    """
    wanted = tuple(forms) or tuple(DegradationForm)
    reasons: dict[DegradationForm, str] = {}
    if scenario is None or reference is None:
        missing = (scenario_reason if scenario is None else reference_reason) or _REASONS[
            DegradationForm.ABSOLUTE
        ]
        return Degradation(
            metric_id=metric_id,
            scenario_value=scenario,
            reference_value=reference,
            reasons=dict.fromkeys(wanted, missing),
        )

    computed: dict[DegradationForm, float | None] = {}
    for form in wanted:
        value, why = _form(form, scenario, reference)
        computed[form] = value
        if why:
            reasons[form] = why
    absolute = computed.get(DegradationForm.ABSOLUTE)
    percentage = computed.get(DegradationForm.PERCENTAGE)
    ratio = computed.get(DegradationForm.RATIO)
    return Degradation(
        metric_id=metric_id,
        scenario_value=scenario,
        reference_value=reference,
        absolute=absolute,
        percentage=percentage,
        ratio=ratio,
        reasons=reasons,
    )


def _form(
    form: DegradationForm,
    scenario: float,
    reference: float,
) -> tuple[float | None, str]:
    """Return one comparison form's value, or the reason it has none.

    Args:
        form: Which comparison.
        scenario: What the scenario measured.
        reference: What it is compared against.

    Returns:
        The number and an empty reason, or ``None`` and the reason. A result that
        is not finite - an overflow, an infinity arriving from a metric that was
        told to produce one - is reported as having no value rather than as an
        infinity, because an infinite degradation sorts above every finite one in
        every table ever built from it and means only that a denominator was
        small.
    """
    if form is DegradationForm.ABSOLUTE:
        value = scenario - reference
    elif reference == 0.0:
        return None, _REASONS[form]
    elif form is DegradationForm.PERCENTAGE:
        value = (scenario - reference) / abs(reference)
    else:
        value = scenario / reference
    if not math.isfinite(value):
        return None, "the comparison is not a finite number"
    return value, ""
