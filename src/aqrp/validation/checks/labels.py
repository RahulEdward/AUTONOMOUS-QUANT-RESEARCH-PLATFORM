"""Label rules: is the target still separated from the inputs?

A label is a column computed from bars *after* the row it describes. That is what
makes it a target and it is also what makes it the most dangerous column in any
dataset: a label that reaches a feature matrix produces a model whose accuracy is
a measurement of its own answer, and every artefact downstream - the equity
curve, the metrics, the report - looks entirely ordinary.

Module 017 separates features from labels structurally, in three places: the
declaration refuses a forward-looking factory under ``features``, the schema
derives ``is_forward_looking`` from the role rather than from a flag, and
:meth:`~aqrp.datasets.dataset.Dataset.view` refuses a decision-time view holding
a label unless the caller types out ``allow_labels=True``. These rules are the
fourth place, and they are the only one that runs *after* the dataset exists.

**They check the outcome, not the intent.** The declaration can be right and the
frame still wrong - a factory registered under the wrong family, a column added
after the build, a schema assembled by hand. So what is checked is the frame: is
every label role-tagged, is every label out of the decision-time set, does any
non-label column depend on one, and does the tail hold values it cannot have.

**A label with a value in the last rows of its own horizon is impossible.** A
five-bar forward return cannot be computed for the last five bars, so a value
there was either filled or computed from something that is not the data. This is
the one label finding that is a fatal, because it means the horizon is not what
the column claims.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from aqrp.datasets.enums import ColumnRole
from aqrp.validation.enums import FindingCategory, RuleScope, Severity
from aqrp.validation.findings import rows_from_mask
from aqrp.validation.rules import ValidationRule

if TYPE_CHECKING:
    from aqrp.validation.findings import ValidationFinding
    from aqrp.validation.rules import RuleContext

__all__ = [
    "DeclaredLabelRule",
    "LabelDependencyRule",
    "LabelHorizonRecordedRule",
    "LabelInDecisionSetRule",
    "LabelTailRule",
    "label_rules",
]


class DeclaredLabelRule(ValidationRule):
    """Every declared label must have produced a label-roled column."""

    rule_id = "LABEL.NOT_PRODUCED"
    name = "declared label produced no column"
    description = (
        "Each label the specification declared must own a column carrying the label role. "
        "A declared label that arrived under any other role is a target the dataset will "
        "hand to a model as an input."
    )
    category = FindingCategory.LABEL
    severity = Severity.ERROR
    scope = RuleScope.SCHEMA

    def applies(self, context: RuleContext) -> bool:
        """Return whether the specification declared any label.

        Args:
            context: The dataset and the configuration.

        Returns:
            ``True`` when at least one label was declared.
        """
        return bool(context.dataset.spec.labels)

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report declared labels with no label-roled column.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per label that did not arrive as a label.
        """
        labelled = {
            column.recipe for column in context.dataset.schema if column.role is ColumnRole.LABEL
        }
        elsewhere = {
            column.recipe: column.role.value
            for column in context.dataset.schema
            if column.role is not ColumnRole.LABEL
        }
        findings: list[ValidationFinding] = []
        for label in context.dataset.spec.labels:
            factory = label.spec.factory
            if factory in labelled:
                continue
            arrived_as = elsewhere.get(factory)
            findings.append(
                self.finding(
                    context,
                    message=(
                        "a declared label arrived under a non-label role"
                        if arrived_as
                        else "a declared label produced no column"
                    ),
                    expected=f"a column with recipe {factory!r} and the label role",
                    observed=arrived_as,
                    severity=Severity.FATAL if arrived_as else Severity.ERROR,
                    metadata={"factory": factory, "horizon": label.horizon},
                )
            )
        return findings


class LabelHorizonRecordedRule(ValidationRule):
    """Every label column must record how far ahead it reads."""

    rule_id = "LABEL.HORIZON_MISSING"
    name = "label horizon not recorded"
    description = (
        "A label column must record a positive forward horizon. The horizon is what a "
        "purge is sized from and what an embargo is checked against, so a label without "
        "one makes both unverifiable - and a split whose purge cannot be checked is a "
        "split that has not been checked."
    )
    category = FindingCategory.LABEL
    severity = Severity.ERROR
    scope = RuleScope.SCHEMA

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report label columns with no forward horizon.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per label missing its horizon.
        """
        return [
            self.finding(
                context,
                message="a label column records no forward horizon",
                expected="horizon > 0",
                observed=column.horizon,
                column=column.name,
                instrument=column.instrument,
                metadata={"recipe": column.recipe},
            )
            for column in context.dataset.schema
            if column.role is ColumnRole.LABEL and not column.horizon
        ]


class LabelInDecisionSetRule(ValidationRule):
    """No label may appear in the set a rule may read."""

    rule_id = "LEAKAGE.LABEL_IN_DECISION_SET"
    name = "label reachable at decision time"
    description = (
        "A column that reads bars ahead of its own row must not appear in the set the "
        "schema returns as knowable at decision time. If it does, the separation has been "
        "circumvented and a feature matrix contains its own target."
    )
    category = FindingCategory.DATA_LEAKAGE
    severity = Severity.FATAL
    scope = RuleScope.SCHEMA

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report forward-looking columns reachable at decision time.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per label in the decision-time set.
        """
        decision_time = set(context.dataset.schema.decision_time())
        return [
            self.finding(
                context,
                message="a forward-looking column is reachable at decision time",
                expected="every forward-looking column is excluded from the decision-time set",
                observed=column.name,
                column=column.name,
                instrument=column.instrument,
                metadata={"horizon": column.horizon, "role": column.role.value},
            )
            for column in context.dataset.schema
            if column.is_forward_looking and column.name in decision_time
        ]


class LabelDependencyRule(ValidationRule):
    """No decision-time column may be computed from a label."""

    rule_id = "LEAKAGE.FEATURE_DEPENDS_ON_LABEL"
    name = "feature depends on a label"
    description = (
        "A column readable at decision time must not list a forward-looking column among "
        "its dependencies. A feature computed from a label is a label wearing a feature's "
        "role, and it is invisible in every artefact but the dependency graph."
    )
    category = FindingCategory.DATA_LEAKAGE
    severity = Severity.FATAL
    scope = RuleScope.SCHEMA

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report decision-time columns depending on forward-looking ones.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per offending column.
        """
        forward = {column.name for column in context.dataset.schema if column.is_forward_looking}
        findings: list[ValidationFinding] = []
        for column in context.dataset.schema:
            if column.is_forward_looking:
                continue
            offending = sorted(set(column.dependencies) & forward)
            if not offending:
                continue
            findings.append(
                self.finding(
                    context,
                    message="a decision-time column is computed from a forward-looking column",
                    expected="no decision-time column depends on a label",
                    observed=offending,
                    column=column.name,
                    instrument=column.instrument,
                    metadata={"depends_on": offending, "recipe": column.recipe},
                )
            )
        return findings


class LabelTailRule(ValidationRule):
    """A label cannot hold a value in the rows its horizon cannot reach."""

    rule_id = "LABEL.TAIL_NOT_ABSENT"
    name = "label computed where it cannot be"
    description = (
        "The last rows of a label's own horizon read bars the dataset does not hold, so "
        "they must be absent. A value there was filled, carried forward, or computed from "
        "something other than the horizon the column declares - and whichever it was, the "
        "column does not mean what it says."
    )
    category = FindingCategory.LABEL
    severity = Severity.FATAL
    scope = RuleScope.VALUES

    def applies(self, context: RuleContext) -> bool:
        """Return whether the dataset's own tail is under validation.

        Args:
            context: The dataset and the configuration.

        Returns:
            ``True`` when the window ends where the dataset does; a window that
            stops short has a tail the dataset does hold bars for.
        """
        return context.row_stop == len(context.dataset)

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report label values in rows their horizon cannot reach.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per label holding a value in its unreachable tail.
        """
        findings: list[ValidationFinding] = []
        for column in context.dataset.schema:
            if not column.is_forward_looking or not column.horizon:
                continue
            values = context.column(column.name)
            if values is None or values.shape[0] <= column.horizon:
                continue
            tail = np.zeros(values.shape, dtype=bool)
            tail[-column.horizon :] = True
            total, rows = rows_from_mask(tail & np.isfinite(values), offset=context.row_start)
            if not total:
                continue
            start, end = context.span(rows)
            findings.append(
                self.finding(
                    context,
                    message="a label holds a value in rows its horizon cannot reach",
                    expected=f"the last {column.horizon} rows of the label are absent",
                    observed=total,
                    column=column.name,
                    instrument=column.instrument,
                    occurrences=total,
                    rows=rows,
                    start=start,
                    end=end,
                    metadata={"horizon": column.horizon, "recipe": column.recipe},
                )
            )
        return findings


def label_rules() -> tuple[ValidationRule, ...]:
    """Return one instance of every label and label-leakage rule.

    Returns:
        The rules, in declaration order.
    """
    return (
        DeclaredLabelRule(),
        LabelHorizonRecordedRule(),
        LabelInDecisionSetRule(),
        LabelDependencyRule(),
        LabelTailRule(),
    )
