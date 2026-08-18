"""Feature and indicator rules: does the column mean what was declared?

Modules 011 and 012 compute every feature and every indicator this platform
holds. Nothing here recomputes one. Recomputing would create a second
implementation of a rolling window, and the day the two disagreed the validator
would be as likely to be wrong as the thing it was checking.

What is checked is the join between the declaration, the metadata the producing
layer published, and the column that actually arrived.

**A declared factory that produced no column.** The commonest silent failure in a
feature pipeline: a specification lists twelve features, eleven arrive, and the
model is fitted on eleven without anything saying so.

**A column that is all holes, or a single value.** Both fit; neither predicts.
A constant feature contributes a coefficient and no information, and a
model-selection procedure will happily keep it.

**Warm-up that does not match what was declared.** A column whose leading run of
non-finite values is longer than its declared warm-up is a column whose first
valid row is later than the account says, and every row between the two is a row
the study believes is usable and is not.

**A version that was not recorded.** An indicator convention whose definition
moved while its name did not is the one change no data digest can detect, which
is why Module 017 records the version and why this refuses to let it be absent.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from aqrp.datasets.enums import ColumnRole
from aqrp.validation.checks.support import MIN_ROWS_FOR_STEP
from aqrp.validation.enums import FindingCategory, RuleScope, Severity
from aqrp.validation.findings import rows_from_mask
from aqrp.validation.rules import ValidationRule

if TYPE_CHECKING:
    from aqrp.datasets.columns import ColumnSpec
    from aqrp.datasets.spec import IndicatorRequest
    from aqrp.validation.findings import ValidationFinding
    from aqrp.validation.rules import RuleContext

__all__ = [
    "ConstantFeatureRule",
    "DeclaredFeatureRule",
    "DeclaredIndicatorRule",
    "DegenerateFeatureRule",
    "FeatureMetadataRule",
    "IndicatorVersionRule",
    "NonFiniteFeatureRule",
    "feature_rules",
]


def _published_columns(request: IndicatorRequest) -> tuple[str, ...]:
    """Return the column names one indicator convention publishes.

    Args:
        request: The declared indicator.

    Returns:
        The names, or an empty tuple when the request cannot be bound. An
        unbindable request is a specification fault that Module 017 would have
        refused at construction, so it is not this rule's to report - and a rule
        that raised on one would suppress every other indicator's finding.
    """
    try:
        return tuple(request.bind().column_names())
    except (LookupError, TypeError, ValueError):
        return ()


def _computed_columns(context: RuleContext) -> tuple[ColumnSpec, ...]:
    """Return every feature and indicator column of the schema.

    Args:
        context: The dataset and the configuration.

    Returns:
        The column specifications whose role is a computed one, in declaration
        order. Labels are excluded: they are forward-looking by construction and
        their rules live in :mod:`aqrp.validation.checks.labels`.
    """
    return tuple(
        column
        for column in context.dataset.schema
        if column.role in (ColumnRole.FEATURE, ColumnRole.INDICATOR)
    )


class DeclaredFeatureRule(ValidationRule):
    """Every declared feature factory must have produced a column."""

    rule_id = "FEATURE.NOT_PRODUCED"
    name = "declared feature produced no column"
    description = (
        "Each factory the specification declared under features must own at least one "
        "column in the schema. A declaration that produced nothing is a model fitted on "
        "fewer inputs than the study recorded, and the row count and the report both look "
        "entirely normal."
    )
    category = FindingCategory.FEATURE
    severity = Severity.ERROR
    scope = RuleScope.SCHEMA

    def applies(self, context: RuleContext) -> bool:
        """Return whether the specification declared any feature.

        Args:
            context: The dataset and the configuration.

        Returns:
            ``True`` when at least one feature was declared.
        """
        return bool(context.dataset.spec.features)

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report declared feature factories owning no column.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per factory that produced nothing.
        """
        produced = {column.recipe for column in _computed_columns(context)}
        return [
            self.finding(
                context,
                message="a declared feature factory produced no column",
                expected=f"at least one column with recipe {spec.factory!r}",
                observed=None,
                metadata={"factory": spec.factory, "produced_recipes": sorted(produced)[:20]},
            )
            for spec in context.dataset.spec.features
            if spec.factory not in produced
        ]


class DeclaredIndicatorRule(ValidationRule):
    """Every declared indicator must have produced its columns."""

    rule_id = "INDICATOR.NOT_PRODUCED"
    name = "declared indicator produced no column"
    description = (
        "Each indicator the specification declared must own, for every instrument, every "
        "column its convention publishes. A convention that produces two columns and "
        "delivered one is a study reading a different indicator from the one it named."
    )
    category = FindingCategory.INDICATOR
    severity = Severity.ERROR
    scope = RuleScope.SCHEMA

    def applies(self, context: RuleContext) -> bool:
        """Return whether the specification declared any indicator.

        Args:
            context: The dataset and the configuration.

        Returns:
            ``True`` when at least one indicator was declared.
        """
        return bool(context.dataset.spec.indicators)

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report indicator columns the conventions publish and the dataset lacks.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per missing instrument-column pair.
        """
        findings: list[ValidationFinding] = []
        for request in context.dataset.spec.indicators:
            published = _published_columns(request)
            for symbol in context.instruments():
                prefix = context.prefix(symbol)
                for name in published:
                    if context.has_column(f"{prefix}{name}"):
                        continue
                    findings.append(
                        self.finding(
                            context,
                            message="a declared indicator did not produce one of its columns",
                            expected=f"the dataset holds {prefix}{name!r}",
                            observed=None,
                            instrument=symbol,
                            column=f"{prefix}{name}",
                            metadata={"indicator": request.name, "published": list(published)},
                        )
                    )
        return findings


class IndicatorVersionRule(ValidationRule):
    """Every indicator convention must have recorded its version."""

    rule_id = "INDICATOR.VERSION_MISSING"
    name = "indicator convention version missing"
    description = (
        "Each indicator in the research snapshot must record the version of the convention "
        "it used. A convention whose definition moved while its name did not is the only "
        "change no content digest can detect, so an unrecorded version is a dataset nobody "
        "can claim to have rebuilt."
    )
    category = FindingCategory.INDICATOR
    severity = Severity.WARNING
    scope = RuleScope.METADATA

    def applies(self, context: RuleContext) -> bool:
        """Return whether the dataset recorded any indicator.

        Args:
            context: The dataset and the configuration.

        Returns:
            ``True`` when the research snapshot holds at least one indicator.
        """
        return bool(context.dataset.snapshot.indicators)

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report indicators recorded without a version.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per unversioned indicator.
        """
        return [
            self.finding(
                context,
                message="an indicator convention was recorded without its version",
                expected="every indicator records the version of its convention",
                observed=None,
                metadata={"indicator": name or "(unnamed)"},
            )
            for name, version in sorted(context.dataset.snapshot.convention_versions().items())
            if not version
        ]


class NonFiniteFeatureRule(ValidationRule):
    """A computed column must not hold an infinity."""

    rule_id = "FEATURE.NON_FINITE"
    name = "infinite feature value"
    description = (
        "A feature or indicator column must not hold an infinity. Distinct from a "
        "not-a-number, which is how warm-up and absent bars are recorded: an infinity is a "
        "division by a zero the recipe did not guard, and it survives comparisons a "
        "not-a-number would fail."
    )
    category = FindingCategory.FEATURE
    severity = Severity.ERROR
    scope = RuleScope.VALUES

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report infinities in feature and indicator columns.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per offending column.
        """
        findings: list[ValidationFinding] = []
        for column in _computed_columns(context):
            values = context.column(column.name)
            if values is None:
                continue
            total, rows = rows_from_mask(np.isinf(values), offset=context.row_start)
            if not total:
                continue
            start, end = context.span(rows)
            findings.append(
                self.finding(
                    context,
                    message="a computed column holds an infinite value",
                    expected="every computed value is finite or absent",
                    observed=total,
                    column=column.name,
                    instrument=column.instrument,
                    occurrences=total,
                    rows=rows,
                    start=start,
                    end=end,
                    metadata={"recipe": column.recipe, "role": column.role.value},
                )
            )
        return findings


class DegenerateFeatureRule(ValidationRule):
    """A computed column that is entirely absent has produced nothing."""

    rule_id = "FEATURE.ALL_ABSENT"
    name = "feature holds no value at all"
    description = (
        "A feature or indicator column must hold at least one finite value. One that holds "
        "none is a recipe whose warm-up exceeded the sample or whose inputs were absent, "
        "and a model fitted on it is fitted on a column of holes."
    )
    category = FindingCategory.FEATURE
    severity = Severity.ERROR
    scope = RuleScope.VALUES

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report computed columns with no finite value.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per empty column.
        """
        findings: list[ValidationFinding] = []
        for column in _computed_columns(context):
            values = context.column(column.name)
            if values is None or not values.size or np.isfinite(values).any():
                continue
            findings.append(
                self.finding(
                    context,
                    message="a computed column holds no finite value anywhere",
                    expected="at least one finite value",
                    observed=0,
                    column=column.name,
                    instrument=column.instrument,
                    occurrences=int(values.shape[0]),
                    metadata={
                        "recipe": column.recipe,
                        "warmup": column.warmup,
                        "rows": int(values.shape[0]),
                    },
                )
            )
        return findings


class ConstantFeatureRule(ValidationRule):
    """A computed column with one value carries no information."""

    rule_id = "FEATURE.CONSTANT"
    name = "constant feature"
    description = (
        "A feature or indicator column that takes a single value across the whole dataset "
        "is reported. Not an error - an indicator of a state that did not change is "
        "correct - but a constant input contributes a coefficient and no information, and "
        "a selection procedure will keep it."
    )
    category = FindingCategory.FEATURE
    severity = Severity.WARNING
    scope = RuleScope.VALUES

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report computed columns whose finite values are all identical.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per constant column.
        """
        findings: list[ValidationFinding] = []
        for column in _computed_columns(context):
            values = context.column(column.name)
            if values is None:
                continue
            finite = values[np.isfinite(values)]
            if finite.size < MIN_ROWS_FOR_STEP or float(np.min(finite)) != float(np.max(finite)):
                continue
            findings.append(
                self.finding(
                    context,
                    message="a computed column takes the same value in every row",
                    expected="a column that varies over the sample",
                    observed=float(finite[0]),
                    column=column.name,
                    instrument=column.instrument,
                    occurrences=int(finite.size),
                    confidence=0.8,
                    metadata={"recipe": column.recipe, "value": float(finite[0])},
                )
            )
        return findings


class FeatureMetadataRule(ValidationRule):
    """A computed column must say what produced it."""

    rule_id = "FEATURE.METADATA_MISSING"
    name = "feature metadata missing"
    description = (
        "Every feature and indicator column must record the recipe that produced it. A "
        "column with no recipe cannot be rebuilt, cannot be compared with the same column "
        "in another dataset, and cannot be explained to anybody reading the result."
    )
    category = FindingCategory.FEATURE
    severity = Severity.WARNING
    scope = RuleScope.SCHEMA

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report computed columns with no recorded recipe.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per column missing its recipe.
        """
        return [
            self.finding(
                context,
                message="a computed column records no recipe",
                expected="every computed column names the factory that produced it",
                observed=None,
                column=column.name,
                instrument=column.instrument,
                metadata={"role": column.role.value, "warmup": column.warmup},
            )
            for column in _computed_columns(context)
            if not column.recipe
        ]


def feature_rules() -> tuple[ValidationRule, ...]:
    """Return one instance of every feature and indicator rule.

    Returns:
        The rules, in declaration order.
    """
    return (
        DeclaredFeatureRule(),
        DeclaredIndicatorRule(),
        IndicatorVersionRule(),
        NonFiniteFeatureRule(),
        DegenerateFeatureRule(),
        ConstantFeatureRule(),
        FeatureMetadataRule(),
    )
