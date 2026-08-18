"""Missing-data rules: which holes are the market and which are the pipeline?

Every real dataset has holes, and counting them is nearly useless. An FX series
has one every weekend; an equity series has nine a year for holidays; a panel
under a union alignment has one for every instrument on every day another
instrument traded and it did not. A report saying "412,096 missing values" tells
a reader nothing they can act on, and it hides the forty-minute hole inside a
Tuesday session that they could.

So every hole here is *classified* before it is reported, into the three kinds
:class:`~aqrp.validation.enums.MissingKind` names.

**EXPECTED** - the declared calendar or session engine says the market was shut.
Reported once, as a count, so that a reader can see the sample was not what they
assumed without reading six thousand findings.

**SUSPICIOUS** - the timeline has a hole no declared rule explains. This is the
finding these rules exist for.

**INVALID** - a column the specification or the caller declared required does
not hold a value. The only kind that is a defect by declaration rather than by
judgement, and the only one that is an error.

**With no declared market, nothing is EXPECTED.** A dataset that names no
exchange and no asset class gives the engine nothing to explain a hole with, and
the honest answer is that every hole is unexplained. Inventing a calendar to make
the report quieter would be inventing the very fact the report exists to state.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

import numpy as np

from aqrp.validation.checks.support import MIN_ROWS_FOR_STEP
from aqrp.validation.enums import FindingCategory, MissingKind, RuleScope, Severity
from aqrp.validation.findings import rows_from_mask
from aqrp.validation.rules import ValidationRule

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from aqrp.validation.findings import ValidationFinding
    from aqrp.validation.rules import RuleContext

__all__ = [
    "AbsentBarRule",
    "ColumnCompletenessRule",
    "InventedDataRule",
    "TimelineHoleRule",
    "missing_rules",
]

#: The largest expected grid the timeline rule will materialise. A grid is one
#: instant per interval between the first and last row, so a minute series over
#: twenty years is about ten million - within the bound - and a second series
#: over the same span is not. Beyond it the rule declines to run rather than
#: allocating gigabytes to answer a question about gaps.
_MAX_GRID: Final[int] = 20_000_000


class TimelineHoleRule(ValidationRule):
    """Every instant the grid expects and the dataset lacks, classified."""

    rule_id = "MISSING.TIMELINE_HOLE"
    name = "hole in the timeline"
    description = (
        "Between the first and last row, every instant the declared timeframe expects must "
        "either be present or be explained by the declared calendar. The ones that are "
        "explained are counted; the ones that are not are the finding."
    )
    category = FindingCategory.MISSING_DATA
    severity = Severity.WARNING
    scope = RuleScope.TIMELINE

    def applies(self, context: RuleContext) -> bool:
        """Return whether the expected grid is small enough to build.

        Args:
            context: The dataset and the configuration.

        Returns:
            ``True`` when a bar interval resolves, the window holds at least two
            rows, and the grid the interval implies is under
            :data:`_MAX_GRID` instants. Declining is recorded as a skip rather
            than a pass: an unbuilt grid has confirmed nothing about the gaps.
        """
        interval = context.expected_interval()
        if interval is None or context.rows < MIN_ROWS_FOR_STEP:
            return False
        step = int(interval.astype("timedelta64[ns]").astype("int64"))
        if step <= 0:
            return False
        stamps = context.timestamps.astype("datetime64[ns]").astype("int64")
        return (int(stamps[-1]) - int(stamps[0])) // step < _MAX_GRID

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report the holes in the expected grid, classified by kind.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per non-empty classification: at most one for the
            expected holes and one for the suspicious ones.
        """
        absent = _absent_instants(context)
        if absent is None or not absent.size:
            return []
        explained = _explained_by_calendar(context, absent)
        findings: list[ValidationFinding] = []
        for kind, mask, severity, confidence in (
            (MissingKind.EXPECTED, explained, Severity.PASS, 1.0),
            (MissingKind.SUSPICIOUS, ~explained, Severity.WARNING, 0.8),
        ):
            count = int(mask.sum())
            if not count:
                continue
            selected = absent[mask]
            findings.append(
                self.finding(
                    context,
                    message=(
                        "instants the declared calendar accounts for are absent"
                        if kind is MissingKind.EXPECTED
                        else "the timeline has holes no declared calendar explains"
                    ),
                    expected="every expected instant is present or explained",
                    observed=count,
                    occurrences=count,
                    severity=severity,
                    confidence=confidence,
                    missing_kind=kind,
                    metadata={
                        "first_absent": str(selected[0]),
                        "last_absent": str(selected[-1]),
                        "market_declared": context.dataset.spec.sessions.is_declared,
                    },
                )
            )
        return findings


class ColumnCompletenessRule(ValidationRule):
    """A column must not be mostly holes."""

    rule_id = "MISSING.COLUMN_FRACTION"
    name = "column largely missing"
    description = (
        "The share of a column's rows holding no finite value must stay under the "
        "configured maximum. A column that is nine-tenths absent is a column a study will "
        "fit on and a reader will assume is populated."
    )
    category = FindingCategory.MISSING_DATA
    severity = Severity.WARNING
    scope = RuleScope.VALUES

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report columns whose missing share exceeds the configured maximum.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per offending column, severity raised to an error where
            the column was declared required.
        """
        expectation = context.config.missing
        ceiling = expectation.max_missing_fraction
        rows = max(context.rows, 1)
        findings: list[ValidationFinding] = []
        for column in context.dataset.schema:
            if expectation.is_ignored(column.name):
                continue
            values = context.column(column.name)
            if values is None:
                continue
            missing = int((~np.isfinite(values)).sum())
            fraction = missing / rows
            if not missing or fraction <= ceiling:
                continue
            required = expectation.is_required(column.name)
            findings.append(
                self.finding(
                    context,
                    message="a column holds no value in a large share of its rows",
                    expected=f"missing fraction <= {ceiling}",
                    observed=round(fraction, 6),
                    column=column.name,
                    instrument=column.instrument,
                    occurrences=missing,
                    severity=Severity.ERROR if required else Severity.WARNING,
                    missing_kind=MissingKind.INVALID if required else MissingKind.SUSPICIOUS,
                    metadata={
                        "missing": missing,
                        "rows": rows,
                        "role": column.role.value,
                        "warmup": column.warmup,
                        "required": required,
                    },
                )
            )
        return findings


class AbsentBarRule(ValidationRule):
    """An instrument absent for a large share of the panel is worth stating."""

    rule_id = "MISSING.ABSENT_BARS"
    name = "instrument absent from the panel"
    description = (
        "Under a union alignment an instrument has no bar on every instant another "
        "instrument traded and it did not. That is what the alignment was asked to "
        "produce, so it is not an error - but an instrument absent for half the panel is a "
        "study whose sample is a third of what its row count suggests."
    )
    category = FindingCategory.MISSING_DATA
    severity = Severity.WARNING
    scope = RuleScope.INSTRUMENT

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report instruments absent for more than the configured share of rows.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per instrument above the threshold.
        """
        ceiling = context.config.thresholds.max_absent_fraction
        rows = max(context.rows, 1)
        findings: list[ValidationFinding] = []
        for symbol in context.instruments():
            present = context.present(symbol)
            if present is None:
                continue
            absent_mask = ~present
            total, sample = rows_from_mask(absent_mask, offset=context.row_start)
            fraction = total / rows
            if not total or fraction <= ceiling:
                continue
            findings.append(
                self.finding(
                    context,
                    message="an instrument has no bar for a large share of the panel's rows",
                    expected=f"absent fraction <= {ceiling}",
                    observed=round(fraction, 6),
                    instrument=symbol,
                    column=f"{context.prefix(symbol)}present",
                    occurrences=total,
                    rows=sample,
                    missing_kind=(
                        MissingKind.SUSPICIOUS
                        if context.config.missing.treat_absent_bars_as_missing
                        else MissingKind.EXPECTED
                    ),
                    metadata={
                        "absent_rows": total,
                        "rows": rows,
                        "alignment": context.dataset.spec.alignment.policy.value,
                    },
                )
            )
        return findings


class InventedDataRule(ValidationRule):
    """A value the market did not produce must be visible in the report."""

    rule_id = "MISSING.INVENTED_DATA"
    name = "dataset contains invented data"
    description = (
        "Where the missing-data policy forward-filled a permitted column, the dataset "
        "holds values no venue printed. Module 017 counts them; this states them, because "
        "a manifest reading CONTAINS INVENTED DATA is the one property a reader must not "
        "have to dig for."
    )
    category = FindingCategory.MISSING_DATA
    severity = Severity.WARNING
    scope = RuleScope.METADATA

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report the forward fills the build applied.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per filled column, and nothing at all when the policy
            invented nothing.
        """
        alignment = context.dataset.manifest.alignment
        filled = alignment.get("filled_values") or {}
        return [
            self.finding(
                context,
                message="a column holds values produced by a forward fill, not by the market",
                expected="no invented values, or a policy that permits them by name",
                observed=int(count),
                column=str(column),
                occurrences=int(count),
                missing_kind=MissingKind.SUSPICIOUS,
                metadata={
                    "policy": context.dataset.spec.missing.policy.value,
                    "filled_values": int(count),
                },
            )
            for column, count in sorted(filled.items())
            if int(count) > 0
        ]


def _absent_instants(context: RuleContext) -> NDArray[np.datetime64] | None:
    """Return the instants the expected grid holds and the dataset does not.

    Args:
        context: The dataset and the configuration.

    Returns:
        The absent instants, ascending, or ``None`` when no interval resolves.
        Computed as a set difference over the grid rather than by walking the
        gaps, so the cost is one allocation and one sorted comparison.
    """
    interval = context.expected_interval()
    stamps = context.timestamps
    if interval is None or int(stamps.shape[0]) < MIN_ROWS_FOR_STEP:
        return None
    step = int(interval.astype("timedelta64[ns]").astype("int64"))
    if step <= 0:
        return None
    nanos = stamps.astype("datetime64[ns]").astype("int64")
    grid = np.arange(int(nanos[0]), int(nanos[-1]) + 1, step, dtype="int64")
    absent = grid[~np.isin(grid, nanos)]
    return absent.astype("datetime64[ns]")


def _explained_by_calendar(
    context: RuleContext, absent: NDArray[np.datetime64]
) -> NDArray[np.bool_]:
    """Return which absent instants the declared market accounts for.

    Args:
        context: The dataset and the configuration.
        absent: The instants the grid expects and the dataset lacks.

    Returns:
        A boolean mask over ``absent``. All ``False`` when no market is declared
        or the expectation forbids calendar explanations - which is the honest
        answer rather than a quiet one, because a hole nobody can explain is
        exactly what a reader needs to be shown.
    """
    unexplained = np.zeros(absent.shape[0], dtype=bool)
    if not context.config.missing.expect_closed_sessions:
        return unexplained
    labels = _labels_for(context, absent)
    if labels is not None:
        return ~labels
    calendar = context.calendar()
    if calendar is None:
        return unexplained
    days = absent.astype("datetime64[D]")
    unique, inverse = np.unique(days, return_inverse=True)
    trading = np.array([calendar.is_trading_day(day.astype(object)) for day in unique], dtype=bool)
    return ~trading[inverse]


def _labels_for(context: RuleContext, absent: NDArray[np.datetime64]) -> NDArray[np.bool_] | None:
    """Return whether the session engine reports the market open at each instant.

    Args:
        context: The dataset and the configuration.
        absent: The instants to label.

    Returns:
        The open mask, or ``None`` when the specification names no session
        engine or the engine cannot label the instants. Module 008 does the
        labelling; this package owns no calendar of its own.
    """
    try:
        engine = context.dataset.spec.sessions.engine()
        if engine is None:
            return None
        from aqrp.sessions.metadata import session_labels  # noqa: PLC0415 - optional path

        return session_labels(absent, engine).is_open
    except Exception:  # noqa: BLE001 - an unlabellable instant is unexplained, not a crash
        return None


def missing_rules() -> tuple[ValidationRule, ...]:
    """Return one instance of every missing-data rule.

    Returns:
        The rules, in declaration order.
    """
    return (
        TimelineHoleRule(),
        ColumnCompletenessRule(),
        AbsentBarRule(),
        InventedDataRule(),
    )
