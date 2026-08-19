"""Deterministic counts over a set of scenarios. Not a score, and not a ranking.

A :class:`FragilitySummary` answers questions a reader would otherwise answer by
scrolling: how many scenarios ran, how many could not, how many thresholds failed,
what was the worst movement in each metric and what was the median one. Every field
is a count or an order statistic over numbers already in the report.

**There is no robustness score.** No weighted index, no 0-100 rating, no letter
grade, no composite. This is deliberate and it is the module's most consequential
omission, so the reasoning is recorded here rather than in a commit message.

A score would be a single number summarising ninety scenarios. The moment one
exists, two strategies can be sorted by it - and a robustness layer that sorts
strategies is a selection mechanism, which is precisely what
:doc:`the research boundary </docs/adr/0028-robustness-validates-and-does-not-search>`
forbids this module from being. Worse, the weights in such a score are free
parameters: whoever picks them decides which fragilities matter, and picking them
after seeing the scenarios is an optimisation nobody would recognise as one.
So the summary counts, and the reader judges.

**The order statistics are not verdicts either.** ``worst_degradation`` is the most
negative movement observed in a metric; it is not a claim that the movement was
bad, or large, or disqualifying. A deeper drawdown and a lower Sharpe ratio both
move in a direction a human reads as worse and neither is labelled so anywhere in
this module - Module 019 records a metric's direction as a string constant
precisely so that nothing can branch on it, and this module inherits that.

**Undefined and skipped scenarios are counted, never dropped.** A summary reporting
"38 of 40 passed" over a run where twelve scenarios could not be evaluated would be
false in the direction that flatters. Four counts, always present, always summing
to the total.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.robustness.enums import DegradationForm, Provenance, ScenarioStatus
from aqrp.robustness.thresholds import ThresholdOutcome

if TYPE_CHECKING:
    from collections.abc import Sequence

    from aqrp.robustness.scenario import ScenarioResult

__all__ = ["FragilitySummary", "MetricSpread", "summarise"]


@dataclass(frozen=True, slots=True, kw_only=True)
class MetricSpread:
    """What one metric did across a set of scenarios.

    Attributes:
        metric_id: Which metric.
        measured: How many scenarios produced a number for it.
        undefined: How many did not.
        minimum: The smallest value observed, or ``None``.
        maximum: The largest, or ``None``.
        median: The median of the observed values, or ``None``.
        worst_degradation: The most negative movement from the reference, or
            ``None``. "Worst" names the extreme of the distribution, not a
            judgement: whether a negative movement matters depends on the metric,
            and this module does not decide that.
        best_degradation: The most positive movement, or ``None``. Reported for
            symmetry - a table showing only the negative extreme invites a reader
            to assume the other end was small.
        median_degradation: The median movement, or ``None``.

    Example:
        >>> MetricSpread(metric_id="risk.sharpe", measured=3, undefined=1).measured
        3
    """

    metric_id: str
    measured: int = 0
    undefined: int = 0
    minimum: float | None = None
    maximum: float | None = None
    median: float | None = None
    worst_degradation: float | None = None
    best_degradation: float | None = None
    median_degradation: float | None = None

    def describe(self) -> dict[str, Any]:
        """Return the spread as a JSON-ready mapping.

        Returns:
            Every field.
        """
        return {
            "metric_id": self.metric_id,
            "measured": self.measured,
            "undefined": self.undefined,
            "minimum": self.minimum,
            "maximum": self.maximum,
            "median": self.median,
            "worst_degradation": self.worst_degradation,
            "best_degradation": self.best_degradation,
            "median_degradation": self.median_degradation,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class FragilitySummary:
    """Deterministic counts over the scenarios in one analysis.

    Attributes:
        scenario_count: How many scenarios the analysis holds.
        evaluated_count: How many produced measurements.
        skipped_count: How many stood down because an input was absent.
        undefined_count: How many applied and left too little to measure.
        failed_count: How many raised.
        experiment_count: How many experiments they came from.
        comparison_count: How many metric-against-reference comparisons were
            computed. Reported because a reader assessing a set of ninety
            scenarios across nine metrics is looking at 810 numbers, and knowing
            that is the first step to reading them properly.
        thresholds_applied: How many rule evaluations were performed.
        thresholds_passed: How many were satisfied.
        thresholds_failed: How many were violated.
        thresholds_undefined: How many could not be evaluated. Never counted as
            passes.
        by_family: Robustness family to how many scenarios it contributed.
        by_provenance: Provenance to how many scenarios declared it. The row that
            matters: a run where sixty scenarios are ``undeclared`` is a run whose
            evidence nobody can weigh.
        by_execution_path: Execution path to how many scenarios used it, so a
            reader can see how much of the table was measured and how much rebuilt.
        metrics: Metric identifier to what it did across the scenarios.

    Example:
        >>> summary = summarise((), metrics=("risk.sharpe",))
        >>> summary.scenario_count
        0
        >>> summary.all_evaluated
        True
        >>> summary.has_verdict
        False
    """

    scenario_count: int = 0
    evaluated_count: int = 0
    skipped_count: int = 0
    undefined_count: int = 0
    failed_count: int = 0
    experiment_count: int = 0
    comparison_count: int = 0
    thresholds_applied: int = 0
    thresholds_passed: int = 0
    thresholds_failed: int = 0
    thresholds_undefined: int = 0
    by_family: dict[str, int] = field(default_factory=dict)
    by_provenance: dict[str, int] = field(default_factory=dict)
    by_execution_path: dict[str, int] = field(default_factory=dict)
    metrics: dict[str, MetricSpread] = field(default_factory=dict)

    @property
    def all_evaluated(self) -> bool:
        """Return whether every scenario produced measurements."""
        return self.skipped_count == 0 and self.undefined_count == 0 and self.failed_count == 0

    @property
    def has_verdict(self) -> bool:
        """Return whether any threshold was applied.

        Returns:
            ``False`` when the caller supplied none, which is the default. A
            summary with no verdict is the expected output of this module, not an
            incomplete one: there is no universal pass mark and it publishes none.
        """
        return self.thresholds_applied > 0

    @property
    def data_dependent_count(self) -> int:
        """Return how many scenarios were chosen after inspecting performance."""
        return self.by_provenance.get(Provenance.DATA_DEPENDENT.value, 0)

    @property
    def undeclared_count(self) -> int:
        """Return how many scenarios did not say where they came from."""
        return self.by_provenance.get(Provenance.UNDECLARED.value, 0)

    def spread_of(self, metric_id: str) -> MetricSpread | None:
        """Return what one metric did across the scenarios.

        Args:
            metric_id: The Module 019 identifier.

        Returns:
            The spread, or ``None`` when the metric was not measured.
        """
        return self.metrics.get(metric_id)

    def describe(self) -> dict[str, Any]:
        """Return the summary as a JSON-ready mapping.

        Returns:
            Every count and every per-metric spread. There is no composite figure
            anywhere in it, deliberately.
        """
        return {
            "scenario_count": self.scenario_count,
            "evaluated_count": self.evaluated_count,
            "skipped_count": self.skipped_count,
            "undefined_count": self.undefined_count,
            "failed_count": self.failed_count,
            "experiment_count": self.experiment_count,
            "comparison_count": self.comparison_count,
            "thresholds": {
                "applied": self.thresholds_applied,
                "passed": self.thresholds_passed,
                "failed": self.thresholds_failed,
                "undefined": self.thresholds_undefined,
            },
            "by_family": dict(sorted(self.by_family.items())),
            "by_provenance": dict(sorted(self.by_provenance.items())),
            "by_execution_path": dict(sorted(self.by_execution_path.items())),
            "metrics": {key: found.describe() for key, found in sorted(self.metrics.items())},
        }

    def lines(self) -> tuple[str, ...]:
        """Return the summary as human-readable lines.

        Returns:
            The counts, and the threshold tally only where thresholds were applied.
            Where none were, one line says so - because "this report applied no
            pass mark" is the single most important thing a reader can be told
            about a robustness table.
        """
        declared = ", ".join(f"{key}={value}" for key, value in sorted(self.by_provenance.items()))
        counted = (
            f"{self.evaluated_count} evaluated, {self.skipped_count} skipped, "
            f"{self.undefined_count} undefined, {self.failed_count} failed"
        )
        rendered = [
            f"scenarios      {self.scenario_count} ({counted})",
            f"experiments    {self.experiment_count}",
            f"comparisons    {self.comparison_count}",
            f"provenance     {declared}",
        ]
        if self.has_verdict:
            rendered.append(
                f"thresholds     {self.thresholds_applied} applied: "
                f"{self.thresholds_passed} passed, {self.thresholds_failed} failed, "
                f"{self.thresholds_undefined} undefined"
            )
        else:
            rendered.append("thresholds     none supplied; this report carries no verdict")
        return tuple(rendered)

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return (
            f"{self.evaluated_count}/{self.scenario_count} evaluated, "
            f"{self.thresholds_failed} threshold failure(s)"
        )


def summarise(
    scenarios: Sequence[ScenarioResult],
    *,
    metrics: Sequence[str],
    experiments: int = 0,
    form: DegradationForm = DegradationForm.PERCENTAGE,
) -> FragilitySummary:
    """Count what a set of scenarios did.

    Args:
        scenarios: The scenarios, in the result's own order.
        metrics: The metric identifiers the run measured.
        experiments: How many experiments they came from.
        form: Which degradation form the per-metric extremes are taken over.
            Recorded on the caller's side; the absolute form is used where the
            percentage form is undefined for every scenario.

    Returns:
        The summary. Deterministic: the same scenarios in the same order produce
        the same counts, and no field depends on a clock, a hash order or an
        insertion order.

        Nothing here is a score and nothing here sorts scenarios. The extremes are
        order statistics over movements already in the report, and a caller who
        wants to know which scenario produced one reads the scenarios.
    """
    families: dict[str, int] = {}
    provenances: dict[str, int] = {}
    paths: dict[str, int] = {}
    tally = dict.fromkeys(ScenarioStatus, 0)
    applied = passed = failed = undefined_rules = comparisons = 0

    for row in scenarios:
        tally[row.status] += 1
        if row.family is not None:
            families[row.family.value] = families.get(row.family.value, 0) + 1
        key = row.provenance.value
        provenances[key] = provenances.get(key, 0) + 1
        path = row.execution_path.value
        paths[path] = paths.get(path, 0) + 1
        comparisons += len(row.degradations)
        for evaluation in row.thresholds:
            applied += 1
            if evaluation.outcome is ThresholdOutcome.PASSED:
                passed += 1
            elif evaluation.outcome is ThresholdOutcome.FAILED:
                failed += 1
            else:
                undefined_rules += 1

    return FragilitySummary(
        scenario_count=len(scenarios),
        evaluated_count=tally[ScenarioStatus.EVALUATED],
        skipped_count=tally[ScenarioStatus.SKIPPED],
        undefined_count=tally[ScenarioStatus.UNDEFINED],
        failed_count=tally[ScenarioStatus.FAILED],
        experiment_count=experiments,
        comparison_count=comparisons,
        thresholds_applied=applied,
        thresholds_passed=passed,
        thresholds_failed=failed,
        thresholds_undefined=undefined_rules,
        by_family=families,
        by_provenance=provenances,
        by_execution_path=paths,
        metrics={
            metric_id: _spread(metric_id, scenarios, form) for metric_id in sorted(set(metrics))
        },
    )


def _spread(
    metric_id: str,
    scenarios: Sequence[ScenarioResult],
    form: DegradationForm,
) -> MetricSpread:
    """Return what one metric did across the scenarios.

    Args:
        metric_id: The metric.
        scenarios: The scenarios.
        form: Which degradation form to take the extremes over.

    Returns:
        The spread. The baseline's identity scenario is included in the value
        statistics - it is one of the measurements - and contributes a degradation
        of zero, which is correct rather than a distortion: the unperturbed case
        genuinely did not move.
    """
    values = [row.value_of(metric_id) for row in scenarios if row.value_of(metric_id) is not None]
    numbers = [value for value in values if value is not None]
    movements = [
        found.of(form)
        for row in scenarios
        if (found := row.degradation_of(metric_id)) is not None and found.of(form) is not None
    ]
    moves = [value for value in movements if value is not None]
    undefined = sum(1 for row in scenarios if row.is_evaluated and row.value_of(metric_id) is None)
    return MetricSpread(
        metric_id=metric_id,
        measured=len(numbers),
        undefined=undefined,
        minimum=min(numbers) if numbers else None,
        maximum=max(numbers) if numbers else None,
        median=statistics.median(numbers) if numbers else None,
        worst_degradation=min(moves) if moves else None,
        best_degradation=max(moves) if moves else None,
        median_degradation=statistics.median(moves) if moves else None,
    )
