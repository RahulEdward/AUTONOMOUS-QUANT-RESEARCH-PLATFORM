"""Timeline rules: are these instants a timeline at all?

Everything the platform computes is a function of row order. A feature is a
window over preceding rows, a label is a window over following ones, and a split
is a pair of row indices. All three are meaningless if the rows are not in time
order, and all three are *wrong rather than absent* if two rows claim one
instant.

**Nothing here sorts, de-duplicates or repairs.** A validator that quietly
sorted a series would produce a dataset that passed and a manifest that no
longer described the file it was built from, and the next build - which did not
sort - would disagree with the first for no visible reason. Correction is an
explicit transformation and it lives outside validation, in Module 007's
cleaning pipeline, which records every change it makes.

**The future is bounded by the declaration, not by the clock.** A rule that
compared an instant with ``now`` would produce a different report tomorrow, and
determinism is the property that makes a validation report worth storing. So a
bar "in the future" means a bar after the coverage the specification declared,
which is a fact about the dataset rather than about when somebody looked at it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

import numpy as np

from aqrp.validation.checks.support import MIN_ROWS_FOR_STEP
from aqrp.validation.enums import FindingCategory, RuleScope, Severity
from aqrp.validation.findings import rows_from_mask
from aqrp.validation.rules import ValidationRule

if TYPE_CHECKING:
    from aqrp.validation.findings import ValidationFinding
    from aqrp.validation.rules import RuleContext

__all__ = [
    "CoverageRule",
    "DuplicateTimestampRule",
    "FrequencyRule",
    "ImpossibleTimestampRule",
    "IrregularSpacingRule",
    "OrderingRule",
    "TimezoneRule",
    "timestamp_rules",
]

#: The window outside which an instant is not a market instant but a parsing
#: fault - an epoch zero, a two-digit year read as a four-digit one, a sentinel
#: written as a date. Deliberately wide: the platform is not in the business of
#: deciding which decades are plausible, only which values cannot be instants.
_EARLIEST: Final[np.datetime64] = np.datetime64("1900-01-01", "ns")
_LATEST: Final[np.datetime64] = np.datetime64("2200-01-01", "ns")


class OrderingRule(ValidationRule):
    """Instants must ascend."""

    rule_id = "TIMESTAMP.UNSORTED"
    name = "unsorted timestamps"
    description = (
        "Every instant must be greater than or equal to the one before it. A rolling "
        "window over unsorted rows reads the future for some of them and the past for "
        "others, and the resulting feature is neither."
    )
    category = FindingCategory.TIMESTAMP
    severity = Severity.FATAL
    scope = RuleScope.TIMELINE

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report rows whose instant precedes the row before it.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding when any row is out of order.
        """
        stamps = context.timestamps
        if int(stamps.shape[0]) < MIN_ROWS_FOR_STEP:
            return []
        backwards = stamps[1:] < stamps[:-1]
        total, rows = rows_from_mask(backwards, offset=context.row_start + 1)
        if not total:
            return []
        start, end = context.span(rows)
        return [
            self.finding(
                context,
                message="the dataset's instants are not in ascending order",
                expected="timestamps[i] >= timestamps[i - 1]",
                observed=total,
                occurrences=total,
                rows=rows,
                start=start,
                end=end,
                metadata={"hint": "sorting is a transformation, not a validation"},
            )
        ]


class DuplicateTimestampRule(ValidationRule):
    """Two rows must not claim one instant."""

    rule_id = "TIMESTAMP.DUPLICATE"
    name = "duplicate timestamps"
    description = (
        "Each instant may appear once. A duplicate is not a redundant row: it makes every "
        "window one bar longer than it claims, and it makes a split boundary land in two "
        "places at once."
    )
    category = FindingCategory.TIMESTAMP
    severity = Severity.FATAL
    scope = RuleScope.TIMELINE

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report rows repeating the previous row's instant.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding when any instant repeats. Detected against the previous
            row rather than by a set, so that the reported rows are the repeats
            themselves and the check costs one pass rather than a hash of every
            instant.
        """
        stamps = context.timestamps
        if int(stamps.shape[0]) < MIN_ROWS_FOR_STEP:
            return []
        repeated = stamps[1:] == stamps[:-1]
        total, rows = rows_from_mask(repeated, offset=context.row_start + 1)
        if not total:
            return []
        start, end = context.span(rows)
        return [
            self.finding(
                context,
                message="two or more rows claim the same instant",
                expected="every instant appears once",
                observed=total,
                occurrences=total,
                rows=rows,
                start=start,
                end=end,
            )
        ]


class ImpossibleTimestampRule(ValidationRule):
    """An instant must be an instant."""

    rule_id = "TIMESTAMP.IMPOSSIBLE"
    name = "impossible timestamp"
    description = (
        "Every instant must be a real date inside a window no market instant falls "
        "outside. A not-a-time, an epoch zero or a year in the fourth millennium is a "
        "parsing fault, and a series holding one has a row nothing downstream can place."
    )
    category = FindingCategory.TIMESTAMP
    severity = Severity.FATAL
    scope = RuleScope.TIMELINE

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report instants that are not-a-time or outside the plausible window.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding when any instant is impossible.
        """
        stamps = context.timestamps
        if not int(stamps.shape[0]) or stamps.dtype.kind != "M":
            return []
        nanos = stamps.astype("datetime64[ns]")
        impossible = np.isnat(nanos) | (nanos < _EARLIEST) | (nanos >= _LATEST)
        total, rows = rows_from_mask(impossible, offset=context.row_start)
        if not total:
            return []
        return [
            self.finding(
                context,
                message="the dataset holds instants that are not market instants",
                expected=f"{_EARLIEST} <= timestamp < {_LATEST}, and not NaT",
                observed=total,
                occurrences=total,
                rows=rows,
                metadata={"earliest": str(_EARLIEST), "latest": str(_LATEST)},
            )
        ]


class CoverageRule(ValidationRule):
    """Every bar must fall inside the coverage the specification declared."""

    rule_id = "TIMESTAMP.OUT_OF_COVERAGE"
    name = "bar outside declared coverage"
    description = (
        "A dataset declares a start and an end, and every row must lie between them. A "
        "row outside is a sample nobody chose: the study recorded one period and measured "
        "another, and no artefact but this one shows it."
    )
    category = FindingCategory.TIMESTAMP
    severity = Severity.ERROR
    scope = RuleScope.TIMELINE

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report rows outside the declared start and end.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding for rows before the start and one for rows at or after
            the end. Kept separate because the two mean different things: a bar
            before the start is usually warm-up that was not trimmed, and a bar
            after the end is usually a read that ignored its bound.
        """
        spec = context.dataset.spec
        stamps = context.timestamps
        if not int(stamps.shape[0]) or stamps.dtype.kind != "M":
            return []
        start = np.datetime64(spec.start.replace(tzinfo=None), "ns")
        end = np.datetime64(spec.end.replace(tzinfo=None), "ns")
        findings: list[ValidationFinding] = []
        for label, mask, bound in (
            ("before", stamps < start, spec.start),
            ("after", stamps > end, spec.end),
        ):
            total, rows = rows_from_mask(mask, offset=context.row_start)
            if not total:
                continue
            findings.append(
                self.finding(
                    context,
                    message=f"the dataset holds rows {label} its declared coverage",
                    expected=f"{spec.start.isoformat()} <= timestamp <= {spec.end.isoformat()}",
                    observed=total,
                    occurrences=total,
                    rows=rows,
                    metadata={"side": label, "bound": bound.isoformat()},
                )
            )
        return findings


class TimezoneRule(ValidationRule):
    """The declared zone must resolve and the declared bounds must carry one."""

    rule_id = "TIMESTAMP.TIMEZONE"
    name = "timezone declaration"
    description = (
        "The specification's timezone must be a zone Module 008 can resolve, and its "
        "coverage bounds must be timezone-aware. A naive bound is an hour of ambiguity "
        "twice a year, and an unresolvable zone is every local-date feature computed "
        "against the wrong day."
    )
    category = FindingCategory.TIMESTAMP
    severity = Severity.ERROR
    scope = RuleScope.METADATA

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report an unresolvable zone or a naive coverage bound.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per problem found.
        """
        spec = context.dataset.spec
        findings: list[ValidationFinding] = []
        zone = spec.sessions.timezone
        try:
            from aqrp.sessions.zones import resolve_zone  # noqa: PLC0415 - optional path

            resolve_zone(zone)
        except Exception:  # noqa: BLE001 - an unresolvable zone is a finding, not a crash
            findings.append(
                self.finding(
                    context,
                    message="the dataset's declared timezone cannot be resolved",
                    expected="an IANA timezone name",
                    observed=zone,
                )
            )
        for name, moment in (("start", spec.start), ("end", spec.end)):
            if moment.tzinfo is None:
                findings.append(
                    self.finding(
                        context,
                        message="a coverage bound is not timezone-aware",
                        expected="a timezone-aware datetime",
                        observed=name,
                        metadata={"bound": name},
                    )
                )
        return findings


class FrequencyRule(ValidationRule):
    """The observed bar interval must be the declared one."""

    rule_id = "TIMESTAMP.FREQUENCY"
    name = "unexpected frequency"
    description = (
        "The median spacing between instants must equal the declared timeframe. A file "
        "named for one timeframe and holding another produces a dataset whose every "
        "window is the wrong length, and whose warm-up is therefore wrong too."
    )
    category = FindingCategory.TIMESTAMP
    severity = Severity.WARNING
    scope = RuleScope.TIMELINE

    def applies(self, context: RuleContext) -> bool:
        """Return whether a declared interval is available to compare against.

        Args:
            context: The dataset and the configuration.

        Returns:
            ``True`` when both a declared and an observed interval resolve.
        """
        return context.expected_interval() is not None and context.observed_interval() is not None

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report a median spacing that differs from the declared timeframe.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding when the two differ.
        """
        expected = context.expected_interval()
        observed = context.observed_interval()
        if expected is None or observed is None or expected == observed:
            return []
        return [
            self.finding(
                context,
                message="the dataset's bars are not spaced at its declared timeframe",
                expected=f"median spacing of {expected}",
                observed=str(observed),
                confidence=0.9,
                metadata={
                    "declared_timeframe": context.config.expected_frequency
                    or context.dataset.spec.timeframe,
                    "expected_ns": int(expected.astype("timedelta64[ns]").astype("int64")),
                    "observed_ns": int(observed.astype("timedelta64[ns]").astype("int64")),
                },
            )
        ]


class IrregularSpacingRule(ValidationRule):
    """Spacing between bars must be a whole multiple of the bar interval."""

    rule_id = "TIMESTAMP.IRREGULAR"
    name = "irregular spacing"
    description = (
        "Consecutive instants must be separated by a whole number of bar intervals. A "
        "spacing that is not is a bar printed off-grid - a resampling boundary that "
        "drifted, a vendor's daylight-saving handling, a merge of two files that did not "
        "share a clock - and every window that crosses it is a window of the wrong span."
    )
    category = FindingCategory.TIMESTAMP
    severity = Severity.WARNING
    scope = RuleScope.TIMELINE

    def applies(self, context: RuleContext) -> bool:
        """Return whether a bar interval is known.

        Args:
            context: The dataset and the configuration.

        Returns:
            ``True`` when a declared interval resolves and the window holds at
            least two rows.
        """
        return context.expected_interval() is not None and context.rows >= MIN_ROWS_FOR_STEP

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report spacings that are not whole multiples of the bar interval.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding when any spacing is off-grid.
        """
        expected = context.expected_interval()
        stamps = context.timestamps
        if expected is None or int(stamps.shape[0]) < MIN_ROWS_FOR_STEP:
            return []
        step = int(expected.astype("timedelta64[ns]").astype("int64"))
        if step <= 0:
            return []
        deltas = np.diff(stamps.astype("datetime64[ns]").astype("int64"))
        off_grid = (deltas > 0) & (deltas % step != 0)
        total, rows = rows_from_mask(off_grid, offset=context.row_start + 1)
        if not total:
            return []
        start, end = context.span(rows)
        return [
            self.finding(
                context,
                message="bars are spaced by something other than a whole number of intervals",
                expected=f"(t[i] - t[i - 1]) % {expected} == 0",
                observed=total,
                occurrences=total,
                rows=rows,
                start=start,
                end=end,
                confidence=0.9,
                metadata={"interval_ns": step},
            )
        ]


def timestamp_rules() -> tuple[ValidationRule, ...]:
    """Return one instance of every timeline rule.

    Returns:
        The rules, in declaration order.
    """
    return (
        OrderingRule(),
        DuplicateTimestampRule(),
        ImpossibleTimestampRule(),
        CoverageRule(),
        TimezoneRule(),
        FrequencyRule(),
        IrregularSpacingRule(),
    )
