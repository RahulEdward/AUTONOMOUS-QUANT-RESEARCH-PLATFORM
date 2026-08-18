"""Warm-up rules: where does this dataset actually begin?

A rolling window cannot produce a value until it has seen enough bars, so every
computed dataset has a stretch at the front where some column is not yet valid.
Module 017 accounts for it: a :class:`~aqrp.datasets.warmup.WarmupAccount`
records where the raw data began, where the dependencies became computable,
where every requested column became valid, and where the label horizon stops the
tail being computable.

These rules check the account against the arrays.

**The account and the columns must agree.** A column whose leading run of holes
is longer than its declared warm-up is a column whose first valid row is later
than the account says. Every row between the two is a row the dataset presents as
usable and a model will fit on, and each carries a not-a-number in that column -
or, worse, does not, because something upstream filled it.

**The warm-up must leave a sample behind.** A dataset whose longest window
exceeds its own length produces a frame of holes rather than an error, which is
the failure mode that looks most like success: the build completes, the schema is
right, the row count is plausible and not one row is modellable.

**A segment must not begin inside the warm-up.** A training segment whose first
rows predate the point at which every column became valid is a segment fitted
partly on holes, and the metric it produces is computed over a smaller sample
than it reports.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from aqrp.validation.enums import FindingCategory, RuleScope, Severity
from aqrp.validation.rules import ValidationRule

if TYPE_CHECKING:
    from aqrp.validation.findings import ValidationFinding
    from aqrp.validation.rules import RuleContext

__all__ = [
    "ColumnWarmupRule",
    "SegmentWarmupRule",
    "WarmupExceedsSampleRule",
    "warmup_rules",
]


class WarmupExceedsSampleRule(ValidationRule):
    """A dataset whose warm-up consumes its own sample."""

    rule_id = "WARMUP.EXCEEDS_SAMPLE"
    name = "warm-up exceeds the sample"
    description = (
        "The composed warm-up plus the label horizon must leave usable rows behind. When "
        "they do not, the build still succeeds and the frame is the right shape - it is "
        "simply all holes, and nothing but this says so."
    )
    category = FindingCategory.WARMUP
    severity = Severity.FATAL
    scope = RuleScope.METADATA

    def applies(self, context: RuleContext) -> bool:
        """Return whether the whole dataset is under validation.

        Args:
            context: The dataset and the configuration.

        Returns:
            ``True`` only for a full-range run. A window of a dataset says
            nothing about the whole dataset's warm-up, and reporting on one
            would be a partial answer wearing a complete one's clothes.
        """
        return context.is_full_range

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report a warm-up account that leaves no usable row.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding when the account reports the dataset unusable.
        """
        account = context.dataset.warmup
        if account.is_usable:
            return []
        return [
            self.finding(
                context,
                message="the warm-up and label horizon leave the dataset with no usable row",
                expected="dependency warm-up + label horizon < rows",
                observed=account.usable_rows,
                metadata={
                    "rows": account.rows,
                    "dependency_warmup": account.dependency_warmup,
                    "label_horizon": account.label_horizon,
                    "widest_columns": [list(pair) for pair in account.widest_columns()],
                },
            )
        ]


class ColumnWarmupRule(ValidationRule):
    """A column's observed leading holes must match its declared warm-up."""

    rule_id = "WARMUP.COLUMN_MISMATCH"
    name = "column warm-up mismatch"
    description = (
        "A column's leading run of non-finite values must be within the configured "
        "tolerance of its declared warm-up. Longer, and rows the account calls usable hold "
        "holes; much shorter, and something filled values the recipe could not have "
        "produced."
    )
    category = FindingCategory.WARMUP
    severity = Severity.WARNING
    scope = RuleScope.VALUES

    def applies(self, context: RuleContext) -> bool:
        """Return whether the whole dataset is under validation.

        Args:
            context: The dataset and the configuration.

        Returns:
            ``True`` only for a full-range run: a leading run of holes is only
            leading when the window starts where the dataset does.
        """
        return context.is_full_range

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report columns whose leading holes disagree with their declared warm-up.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per disagreeing column.
        """
        tolerance = context.config.thresholds.warmup_tolerance_rows
        trimmed = context.dataset.warmup.trimmed_rows
        findings: list[ValidationFinding] = []
        for column in context.dataset.schema:
            if not column.warmup:
                continue
            values = context.column(column.name)
            if values is None or not values.size:
                continue
            observed = _leading_holes(values)
            declared = max(column.warmup - trimmed, 0)
            if abs(observed - declared) <= tolerance:
                continue
            findings.append(
                self.finding(
                    context,
                    message="a column's leading run of absent values disagrees with its warm-up",
                    expected=f"leading holes within {tolerance} of {declared}",
                    observed=observed,
                    column=column.name,
                    instrument=column.instrument,
                    occurrences=observed,
                    confidence=0.8,
                    metadata={
                        "declared_warmup": column.warmup,
                        "trimmed_rows": trimmed,
                        "observed_leading_holes": observed,
                        "recipe": column.recipe,
                    },
                )
            )
        return findings


class SegmentWarmupRule(ValidationRule):
    """No split segment may begin before every column is valid."""

    rule_id = "WARMUP.SEGMENT_CONTAMINATED"
    name = "segment begins inside the warm-up"
    description = (
        "Every segment of a declared split must start at or after the row on which all "
        "columns became valid. A segment starting earlier is fitted or measured partly on "
        "holes, and the sample it reports is larger than the sample it used."
    )
    category = FindingCategory.WARMUP
    severity = Severity.ERROR
    scope = RuleScope.SPLIT

    def applies(self, context: RuleContext) -> bool:
        """Return whether a resolved split exists over the whole dataset.

        Args:
            context: The dataset and the configuration.

        Returns:
            ``True`` when the dataset carries a split and the whole of it is
            under validation.
        """
        return context.is_full_range and context.dataset.split is not None

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report segments beginning inside the warm-up.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per contaminated segment.
        """
        plan = context.dataset.split
        if plan is None:
            return []
        first_valid = context.dataset.warmup.effective_start_row
        return [
            self.finding(
                context,
                message="a split segment begins before every column is valid",
                expected=f"segment start row >= {first_valid}",
                observed=segment.start_row,
                rows=(segment.start_row,),
                start=segment.start,
                end=segment.end,
                metadata={
                    "role": segment.role.value,
                    "effective_start_row": first_valid,
                    "segment_rows": len(segment),
                },
            )
            for segment in plan
            if segment.start_row < first_valid
        ]


def _leading_holes(values: np.ndarray) -> int:
    """Return how many leading values are not finite.

    Args:
        values: The column.

    Returns:
        The length of the run of non-finite values at the start of the array, or
        the array's length when every value is non-finite.
    """
    finite = np.flatnonzero(np.isfinite(values))
    return int(values.shape[0]) if not finite.size else int(finite[0])


def warmup_rules() -> tuple[ValidationRule, ...]:
    """Return one instance of every warm-up rule.

    Returns:
        The rules, in declaration order.
    """
    return (
        WarmupExceedsSampleRule(),
        ColumnWarmupRule(),
        SegmentWarmupRule(),
    )
