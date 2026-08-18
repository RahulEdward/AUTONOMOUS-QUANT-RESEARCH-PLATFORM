"""Schema rules: is the table the shape its specification says it is?

The cheapest rules in the package and the ones most worth running first. Every
later rule assumes the columns it reads exist, hold floats, and mean what their
role says they mean; a schema that has drifted from its specification makes
every finding downstream of it a finding about the wrong thing.

These rules read :class:`~aqrp.datasets.columns.DatasetSchema` and the arrays'
dtypes. They do not read values, which is what makes ``aqrp validate schema``
answerable in milliseconds on a dataset it would take a minute to check fully.

**Nothing here is repaired.** A missing column is reported, never synthesised; a
column of the wrong dtype is reported, never cast. A validator that quietly cast
an integer volume column to float would make the dataset pass and would make the
*next* build, which did not cast, fail for no visible reason.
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
    "ColumnTypeRule",
    "DeclaredColumnsRule",
    "EmptyDatasetRule",
    "InstrumentIdentifierRule",
    "NonNullableColumnRule",
    "RequiredBarColumnRule",
    "RoleConsistencyRule",
    "TimestampColumnRule",
    "UnitDeclarationRule",
    "schema_rules",
]


class EmptyDatasetRule(ValidationRule):
    """A dataset with no rows or no columns cannot answer any question."""

    rule_id = "SCHEMA.EMPTY"
    name = "empty dataset"
    description = (
        "A dataset must hold at least the configured minimum number of rows and at least "
        "one column. An empty dataset passes every other rule vacuously, which is the one "
        "way a validation report can be clean and worthless at the same time."
    )
    category = FindingCategory.SCHEMA
    severity = Severity.FATAL
    scope = RuleScope.SCHEMA

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report a dataset too small or too narrow to be checked.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per emptiness condition met.
        """
        findings: list[ValidationFinding] = []
        minimum = context.config.thresholds.min_rows
        if context.rows < minimum:
            findings.append(
                self.finding(
                    context,
                    message="the dataset holds fewer rows than the configured minimum",
                    expected=f"rows >= {minimum}",
                    observed=context.rows,
                    metadata={"min_rows": minimum},
                )
            )
        if not context.dataset.schema:
            findings.append(
                self.finding(
                    context,
                    message="the dataset declares no columns",
                    expected="at least one declared column",
                    observed=0,
                )
            )
        return findings


class RequiredBarColumnRule(ValidationRule):
    """Every bar column the specification named must exist for every instrument."""

    rule_id = "SCHEMA.MISSING_BAR_COLUMN"
    name = "required bar column missing"
    description = (
        "Each instrument in the universe must hold every bar column the specification "
        "declared. A missing close is not a dataset with fewer columns: it is a dataset "
        "whose every price-derived finding is silently about nothing."
    )
    category = FindingCategory.SCHEMA
    severity = Severity.FATAL
    scope = RuleScope.SCHEMA

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report bar columns the specification declared and the dataset lacks.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per missing instrument-column pair.
        """
        findings: list[ValidationFinding] = []
        for symbol in context.instruments():
            prefix = context.prefix(symbol)
            for name in context.dataset.spec.bar_columns:
                column = f"{prefix}{name}"
                if not context.has_column(column):
                    findings.append(
                        self.finding(
                            context,
                            message="a declared bar column is absent from the dataset",
                            expected=f"the dataset holds {column!r}",
                            observed=None,
                            instrument=symbol,
                            column=column,
                            metadata={"bar_field": name},
                        )
                    )
        return findings


class DeclaredColumnsRule(ValidationRule):
    """The schema and the held columns must name the same set."""

    rule_id = "SCHEMA.COLUMN_MISMATCH"
    name = "schema and columns disagree"
    description = (
        "Every column the schema declares must be held, and every column held must be "
        "declared. An undeclared column reaches a model matrix without a role, which is "
        "how a label becomes a feature without anybody writing it down."
    )
    category = FindingCategory.SCHEMA
    severity = Severity.FATAL
    scope = RuleScope.SCHEMA

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report columns declared but absent, and held but undeclared.

        Args:
            context: The dataset and the configuration.

        Returns:
            Up to two findings: one for each direction of the disagreement.
        """
        declared = set(context.dataset.schema.names())
        held = set(context.dataset.columns)
        findings: list[ValidationFinding] = []
        missing = sorted(declared - held)
        if missing:
            findings.append(
                self.finding(
                    context,
                    message="the schema declares columns the dataset does not hold",
                    expected="every declared column is held",
                    observed=missing[:20],
                    occurrences=len(missing),
                    metadata={"missing_columns": missing[:20], "total": len(missing)},
                )
            )
        undeclared = sorted(held - declared)
        if undeclared:
            findings.append(
                self.finding(
                    context,
                    message="the dataset holds columns the schema does not declare",
                    expected="every held column is declared",
                    observed=undeclared[:20],
                    occurrences=len(undeclared),
                    metadata={"undeclared_columns": undeclared[:20], "total": len(undeclared)},
                )
            )
        return findings


class ColumnTypeRule(ValidationRule):
    """Every column must hold the numeric type the platform reads."""

    rule_id = "SCHEMA.COLUMN_TYPE"
    name = "column type"
    description = (
        "Every dataset column must be a float64 array of the dataset's own length. An "
        "integer column silently truncates a price; a column of the wrong length "
        "misaligns every row after the fault, which is the one failure a wall of floats "
        "cannot show."
    )
    category = FindingCategory.SCHEMA
    severity = Severity.ERROR
    scope = RuleScope.SCHEMA

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report columns of the wrong dtype or the wrong length.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per offending column.
        """
        findings: list[ValidationFinding] = []
        rows = len(context.dataset)
        for name, values in sorted(context.dataset.columns.items()):
            if values.dtype != np.float64:
                findings.append(
                    self.finding(
                        context,
                        message="a dataset column is not a float64 array",
                        expected="dtype float64",
                        observed=str(values.dtype),
                        column=name,
                    )
                )
            if int(values.shape[0]) != rows:
                findings.append(
                    self.finding(
                        context,
                        message="a dataset column does not match the dataset's length",
                        expected=f"length {rows}",
                        observed=int(values.shape[0]),
                        column=name,
                        severity=Severity.FATAL,
                    )
                )
        return findings


class TimestampColumnRule(ValidationRule):
    """The dataset's instants must be a nanosecond datetime array of its own length."""

    rule_id = "SCHEMA.TIMESTAMP_COLUMN"
    name = "timestamp column"
    description = (
        "A dataset's timestamps must be a datetime64[ns] array holding one instant per "
        "row. Every session, calendar and split rule reads them, and one held at a "
        "coarser resolution silently collapses distinct intraday bars."
    )
    category = FindingCategory.SCHEMA
    severity = Severity.FATAL
    scope = RuleScope.SCHEMA

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report a timestamp array of the wrong dtype.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding when the dtype is not ``datetime64[ns]``.
        """
        stamps = context.dataset.timestamps
        if stamps.dtype == np.dtype("datetime64[ns]"):
            return []
        return [
            self.finding(
                context,
                message="the dataset's timestamps are not nanosecond instants",
                expected="dtype datetime64[ns]",
                observed=str(stamps.dtype),
            )
        ]


class RoleConsistencyRule(ValidationRule):
    """A column's role, horizon and recipe must describe one another."""

    rule_id = "SCHEMA.ROLE_CONSISTENCY"
    name = "column role consistency"
    description = (
        "A forward horizon belongs to a label and to nothing else, and a label with no "
        "horizon has not recorded how far ahead it reads. Both are how a purge is sized, "
        "so a role that disagrees with its horizon is a split that cannot be checked."
    )
    category = FindingCategory.SCHEMA
    severity = Severity.ERROR
    scope = RuleScope.SCHEMA

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report columns whose role and horizon disagree.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per offending column.
        """
        findings: list[ValidationFinding] = []
        for column in context.dataset.schema:
            if column.horizon and not column.role.is_forward_looking:
                findings.append(
                    self.finding(
                        context,
                        message="a non-label column declares a forward horizon",
                        expected="only a label column reads bars ahead of its own row",
                        observed=column.horizon,
                        column=column.name,
                        instrument=column.instrument,
                        severity=Severity.FATAL,
                        metadata={"role": column.role.value},
                    )
                )
            elif column.role is ColumnRole.LABEL and not column.horizon:
                findings.append(
                    self.finding(
                        context,
                        message="a label column records no forward horizon",
                        expected="horizon > 0",
                        observed=column.horizon,
                        column=column.name,
                        instrument=column.instrument,
                        metadata={"recipe": column.recipe},
                    )
                )
        return findings


class InstrumentIdentifierRule(ValidationRule):
    """Every column that names an instrument must name one in the universe."""

    rule_id = "SCHEMA.UNKNOWN_INSTRUMENT"
    name = "unknown instrument identifier"
    description = (
        "A column describing an instrument must describe one the specification declared. "
        "A column attributed to a symbol nobody asked for is a namespacing fault, and it "
        "puts one instrument's prices under another's name."
    )
    category = FindingCategory.SCHEMA
    severity = Severity.ERROR
    scope = RuleScope.SCHEMA

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report columns attributed to instruments outside the universe.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per unknown symbol.
        """
        universe = set(context.instruments())
        unknown = sorted(
            {
                column.instrument
                for column in context.dataset.schema
                if column.instrument and column.instrument not in universe
            }
        )
        return [
            self.finding(
                context,
                message="a column names an instrument outside the declared universe",
                expected=f"instrument in {sorted(universe)}",
                observed=symbol,
                instrument=symbol,
            )
            for symbol in unknown
        ]


class NonNullableColumnRule(ValidationRule):
    """A column declared required must hold a value in every retained row."""

    rule_id = "SCHEMA.NON_NULLABLE"
    name = "required column holds no value"
    description = (
        "A column the specification or the caller declared required must be finite in "
        "every row the dataset retains. This is the one missing-data condition that is a "
        "defect by declaration rather than by judgement."
    )
    category = FindingCategory.SCHEMA
    severity = Severity.ERROR
    scope = RuleScope.VALUES

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report required columns holding non-finite values.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per offending column.
        """
        findings: list[ValidationFinding] = []
        required = set(context.config.missing.required_columns)
        required.update(context.dataset.spec.missing.required_columns)
        for name in sorted(required):
            values = context.column(name)
            if values is None:
                continue
            mask = ~np.isfinite(values)
            total, rows = rows_from_mask(mask, offset=context.row_start)
            if not total:
                continue
            start, end = context.span(rows)
            findings.append(
                self.finding(
                    context,
                    message="a required column holds values the source did not supply",
                    expected="every row holds a finite value",
                    observed=total,
                    column=name,
                    occurrences=total,
                    rows=rows,
                    start=start,
                    end=end,
                    metadata={"fraction": total / max(context.rows, 1)},
                )
            )
        return findings


class UnitDeclarationRule(ValidationRule):
    """Two columns produced by one recipe must declare one unit."""

    rule_id = "SCHEMA.UNIT_DECLARATION"
    name = "inconsistent unit declaration"
    description = (
        "Where the producing layer records a unit in a column's parameters, every column "
        "produced by the same recipe must record the same one. A feature computed in basis "
        "points for one instrument and in per-cent for another is a model fitted on two "
        "scales it was never told apart."
    )
    category = FindingCategory.SCHEMA
    severity = Severity.WARNING
    scope = RuleScope.SCHEMA

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report recipes whose columns declare more than one unit.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per recipe with conflicting units.
        """
        units: dict[str, set[str]] = {}
        for column in context.dataset.schema:
            declared = dict(column.params).get("unit") or dict(column.params).get("units")
            if declared is None or not column.recipe:
                continue
            units.setdefault(column.recipe, set()).add(str(declared))
        return [
            self.finding(
                context,
                message="one recipe produced columns declaring different units",
                expected="one unit per recipe",
                observed=sorted(declared),
                metadata={"recipe": recipe, "units": sorted(declared)},
            )
            for recipe, declared in sorted(units.items())
            if len(declared) > 1
        ]


def schema_rules() -> tuple[ValidationRule, ...]:
    """Return one instance of every schema rule.

    Returns:
        The rules, in declaration order. The registry sorts them by identifier,
        so this order is documentation rather than execution order.
    """
    return (
        EmptyDatasetRule(),
        RequiredBarColumnRule(),
        DeclaredColumnsRule(),
        ColumnTypeRule(),
        TimestampColumnRule(),
        RoleConsistencyRule(),
        InstrumentIdentifierRule(),
        NonNullableColumnRule(),
        UnitDeclarationRule(),
    )
