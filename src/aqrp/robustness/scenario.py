"""One scenario's whole record: what was done, what it produced, and how.

A :class:`ScenarioResult` is the unit a robustness report is made of, and the
property that matters most is that **it is independently inspectable**. A reader
handed one row can answer, without the rest of the report: what perturbation was
this, with what parameters, where did the configuration come from, which baseline
was it applied to, by what execution path was the view produced, what did the
metrics say, what were they compared against, what could not be computed, and what
did the derivation have to reconstruct.

That is a long list, and every item on it is there because a robustness table
missing it has been misread by somebody. A row without its execution path hides
whether the drawdown was measured or rebuilt. A row without its provenance hides
whether the test was chosen before or after the result was seen. A row without its
reference hides whether the comparison was against the baseline or against the
baseline reconstructed the same way. A row without its warnings hides that the
strategy was never allowed to react to the cost it was charged.

**A scenario is reproducible from its own record.** The perturbation specification
is data - a kind, a parameter mapping, a provenance - so re-running one means
rebuilding the specification from the record and applying it to the same baseline.
Nothing in a scenario is a callable, a closure or a live object.

**A failed or skipped scenario is a first-class row.** It carries its reason, it
appears in the report, and it is counted separately in the fragility summary. It
is never dropped and never rendered as a pass: "nobody could test this" and "this
survived the test" are different facts, and a table that showed them alike would be
reassuring in exactly the cases where it should not be.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.robustness.enums import ExecutionPath, ScenarioStatus

if TYPE_CHECKING:
    from aqrp.robustness.degradation import Degradation
    from aqrp.robustness.enums import CheckFamily, Provenance
    from aqrp.robustness.spec import PerturbationSpec
    from aqrp.robustness.thresholds import ThresholdEvaluation

__all__ = ["ScenarioResult"]


@dataclass(frozen=True, slots=True, kw_only=True)
class ScenarioResult:
    """Everything one scenario did, and everything it could not.

    Attributes:
        scenario_id: The deterministic identifier, prefixed ``sc-``. Derived from
            the perturbation and the baseline together, because the same
            perturbation over two results is two different scenarios.
        experiment_id: Which experiment it belongs to.
        perturbation: What was done, fully specified.
        family: Which robustness question it answers.
        check_id: Which registered check produced it.
        status: Evaluated, skipped, undefined, or failed.
        execution_path: How the derived view was produced.
        values: Metric identifier to the number the scenario measured, or ``None``
            where the metric had no answer.
        reasons: Metric identifier to why it had no answer.
        degradations: Metric identifier to its movement from the reference.
        thresholds: What each applicable rule concluded about this scenario.
        reference_id: The identifier of what the degradation was computed against -
            the baseline, or a view derived the same way.
        reference_is_baseline: Whether that reference is the immutable baseline
            itself. ``False`` says the comparison is against a reconstruction, and
            a reader has to know which.
        observations: How many observations the derived view held.
        trades: How many completed trades it held.
        reason: Why the scenario produced nothing, when it produced nothing.
        warnings: What the derivation had to assume, reconstruct or leave out.
        detail: Structured facts about the derivation - the multipliers, the
            trades withheld, the blocks the mask left, the resolved findings.

    Example:
        >>> from aqrp.robustness.spec import PerturbationSpec
        >>> row = ScenarioResult(
        ...     scenario_id="sc-1",
        ...     experiment_id="rx-1",
        ...     perturbation=PerturbationSpec.identity(),
        ...     status=ScenarioStatus.EVALUATED,
        ...     values={"risk.sharpe": 1.1},
        ... )
        >>> row.value_of("risk.sharpe")
        1.1
        >>> row.value_of("risk.sortino") is None
        True
        >>> row.is_evaluated
        True
    """

    scenario_id: str
    experiment_id: str = ""
    perturbation: PerturbationSpec
    family: CheckFamily | None = None
    check_id: str = ""
    status: ScenarioStatus = ScenarioStatus.EVALUATED
    execution_path: ExecutionPath = ExecutionPath.BASELINE
    values: dict[str, float | None] = field(default_factory=dict)
    reasons: dict[str, str] = field(default_factory=dict)
    degradations: dict[str, Degradation] = field(default_factory=dict)
    thresholds: tuple[ThresholdEvaluation, ...] = ()
    reference_id: str = ""
    reference_is_baseline: bool = True
    observations: int = 0
    trades: int = 0
    reason: str = ""
    warnings: tuple[str, ...] = ()
    detail: dict[str, Any] = field(default_factory=dict)

    @property
    def name(self) -> str:
        """Return the scenario's human label."""
        return self.perturbation.name

    @property
    def provenance(self) -> Provenance:
        """Return where the configuration came from."""
        return self.perturbation.provenance

    @property
    def is_evaluated(self) -> bool:
        """Return whether the scenario produced measurements."""
        return self.status is ScenarioStatus.EVALUATED

    @property
    def is_measurable(self) -> bool:
        """Return whether any metric on this scenario produced a number."""
        return any(value is not None for value in self.values.values())

    def value_of(self, metric_id: str) -> float | None:
        """Return one metric's number on this scenario.

        Args:
            metric_id: The Module 019 identifier.

        Returns:
            The number, or ``None`` when the metric was not measured or had no
            answer. A caller that needs to tell those apart reads
            :attr:`reasons` - "not asked for" and "asked for and undefined" are
            different facts, and this module inherits that distinction from
            Module 019 rather than flattening it.
        """
        return self.values.get(metric_id)

    def degradation_of(self, metric_id: str) -> Degradation | None:
        """Return one metric's movement from the reference.

        Args:
            metric_id: The Module 019 identifier.

        Returns:
            The degradation, or ``None`` when none was computed.
        """
        return self.degradations.get(metric_id)

    @property
    def failed_thresholds(self) -> tuple[ThresholdEvaluation, ...]:
        """Return every rule this scenario violated, in evaluation order."""
        return tuple(item for item in self.thresholds if item.failed)

    @property
    def undefined_thresholds(self) -> tuple[ThresholdEvaluation, ...]:
        """Return every rule that could not be evaluated here.

        Returns:
            The evaluations. Reported separately from the failures because an
            unmeasurable metric is not a violated bound - but it is never a pass
            either, and a summary that folded the two together would hide the
            scenarios that destroyed the very statistic they were being judged on.
        """
        from aqrp.robustness.thresholds import ThresholdOutcome  # noqa: PLC0415

        return tuple(item for item in self.thresholds if item.outcome is ThresholdOutcome.UNDEFINED)

    def describe(self) -> dict[str, Any]:
        """Return the scenario as a JSON-ready mapping.

        Returns:
            Everything needed to reproduce and to read the row: the perturbation
            in full, the provenance, the execution path, every value with its
            reason, every degradation, every threshold evaluation and every
            warning.
        """
        return {
            "scenario_id": self.scenario_id,
            "experiment_id": self.experiment_id,
            "check_id": self.check_id,
            "family": self.family.value if self.family else None,
            "name": self.name,
            "status": self.status.value,
            "execution_path": self.execution_path.value,
            "provenance": self.provenance.value,
            "perturbation": self.perturbation.describe(),
            "values": dict(self.values),
            "reasons": dict(self.reasons),
            "degradations": {
                key: found.describe() for key, found in sorted(self.degradations.items())
            },
            "thresholds": [item.describe() for item in self.thresholds],
            "reference_id": self.reference_id,
            "reference_is_baseline": self.reference_is_baseline,
            "observations": self.observations,
            "trades": self.trades,
            "reason": self.reason,
            "warnings": list(self.warnings),
            "detail": self.detail,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.name} [{self.status.value}] {self.scenario_id}"

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return (
            f"ScenarioResult(scenario_id={self.scenario_id!r}, name={self.name!r}, "
            f"status={self.status.value!r}, values={len(self.values)})"
        )
