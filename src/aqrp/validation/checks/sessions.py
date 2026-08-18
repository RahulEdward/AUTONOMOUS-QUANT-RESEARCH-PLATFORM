"""Session rules: does the timeline agree with the calendar it declared?

Module 008 owns exchange calendars, holidays, half-days, weekends and session
windows. This package owns none of that and implements none of it. Every rule
here resolves the dataset's declared market through
:class:`~aqrp.datasets.spec.SessionSpec`, asks Module 008 what it says, and
reports the disagreement.

**A dataset that declares no market is skipped, not passed.** With no exchange
and no asset class there is nothing to compare against, and a validator that
guessed a calendar would report a Tokyo instrument's ordinary Monday as a
holiday breach. The report records the rules as skipped, so the difference
between "the sessions are sound" and "nobody could check" survives into the
record. Setting ``require_sessions`` turns the absent declaration into a finding
of its own, which is what a backtest profile wants.

**Bars outside a session are a warning, not an error.** After-hours prints,
auction crosses and extended sessions are real, and many vendors include them.
What matters is that a study *knows* its sample includes them, because a
simulated fill at 03:00 on an exchange that opens at 09:30 is a fill that never
happened.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from aqrp.validation.checks.support import MIN_ROWS_FOR_STEP
from aqrp.validation.enums import FindingCategory, RuleScope, Severity
from aqrp.validation.findings import rows_from_mask
from aqrp.validation.rules import ValidationRule

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import date

    from numpy.typing import NDArray

    from aqrp.validation.findings import ValidationFinding
    from aqrp.validation.rules import RuleContext

__all__ = [
    "HolidayBarRule",
    "MarketDeclaredRule",
    "MissingTradingDayRule",
    "OutsideSessionRule",
    "WeekendBarRule",
    "session_rules",
]


class MarketDeclaredRule(ValidationRule):
    """A dataset that names no market cannot have its sessions checked."""

    rule_id = "SESSION.NO_MARKET_DECLARED"
    name = "no market declared"
    description = (
        "The specification names neither an exchange nor an asset class, so every session "
        "and calendar rule is skipped. Reported when the caller asked for sessions to be "
        "required, because a dataset whose sessions nobody could check is a different "
        "thing from a dataset whose sessions are sound."
    )
    category = FindingCategory.SESSION
    severity = Severity.WARNING
    scope = RuleScope.METADATA

    def applies(self, context: RuleContext) -> bool:
        """Return whether the caller required a declared market.

        Args:
            context: The dataset and the configuration.

        Returns:
            ``True`` only when ``require_sessions`` is set.
        """
        return context.config.require_sessions

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report a dataset with no declared exchange or asset class.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding when nothing names a market.
        """
        sessions = context.dataset.spec.sessions
        if sessions.is_declared:
            return []
        return [
            self.finding(
                context,
                message="the dataset names no market to check its sessions against",
                expected="an exchange code or an asset class on the session specification",
                observed=None,
                metadata={"timezone": sessions.timezone},
            )
        ]


class _SessionLabelRule(ValidationRule):
    """Shared gate for the rules that need Module 008's per-bar labels."""

    category = FindingCategory.SESSION
    severity = Severity.WARNING
    scope = RuleScope.TIMELINE

    def applies(self, context: RuleContext) -> bool:
        """Return whether the declared market could be labelled.

        Args:
            context: The dataset and the configuration.

        Returns:
            ``True`` when Module 008 produced labels for the window.
        """
        return context.session_labels() is not None


class OutsideSessionRule(_SessionLabelRule):
    """Bars printed while the declared market was shut."""

    rule_id = "SESSION.OUTSIDE_SESSION"
    name = "bar outside session"
    description = (
        "Every bar should fall inside a session the declared market reports as open. A bar "
        "outside is not necessarily wrong - after-hours and auction prints are real - but a "
        "simulation that fills on one has filled at a time the venue was not trading."
    )

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report bars the session engine reports as outside any open session.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding when any bar falls outside.
        """
        labels = context.session_labels()
        if labels is None:
            return []
        total, rows = rows_from_mask(~labels.is_open, offset=context.row_start)
        if not total:
            return []
        start, end = context.span(rows)
        return [
            self.finding(
                context,
                message="the dataset holds bars from instants the declared market was shut",
                expected="every bar falls inside an open session",
                observed=total,
                occurrences=total,
                rows=rows,
                start=start,
                end=end,
                metadata={
                    "exchange": context.dataset.spec.sessions.exchange,
                    "asset_class": context.dataset.spec.sessions.asset_class,
                    "fraction": total / max(context.rows, 1),
                },
            )
        ]


class WeekendBarRule(ValidationRule):
    """Bars on days the declared calendar treats as a weekend."""

    rule_id = "SESSION.WEEKEND_BAR"
    name = "weekend bar"
    description = (
        "A bar dated on a weekend of the declared calendar is reported. Legitimate for a "
        "venue that trades one - crypto, some futures sessions - which is why the calendar "
        "is asked rather than the weekday, and why a continuous calendar produces nothing."
    )
    category = FindingCategory.SESSION
    severity = Severity.WARNING
    scope = RuleScope.TIMELINE

    def applies(self, context: RuleContext) -> bool:
        """Return whether a calendar resolved.

        Args:
            context: The dataset and the configuration.

        Returns:
            ``True`` when the declared market resolves to a calendar that is not
            continuous.
        """
        calendar = context.calendar()
        return calendar is not None and not calendar.continuous

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report bars falling on the calendar's weekend days.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding when any bar falls on a weekend.
        """
        calendar = context.calendar()
        if calendar is None:
            return []
        mask = _day_mask(context, calendar.is_weekend)
        if mask is None:
            return []
        total, rows = rows_from_mask(mask, offset=context.row_start)
        if not total:
            return []
        start, end = context.span(rows)
        return [
            self.finding(
                context,
                message="the dataset holds bars dated on the calendar's weekend",
                expected="no bar falls on a weekend of the declared calendar",
                observed=total,
                occurrences=total,
                rows=rows,
                start=start,
                end=end,
                metadata={"calendar": calendar.code, "fraction": total / max(context.rows, 1)},
            )
        ]


class HolidayBarRule(ValidationRule):
    """Bars on days the declared calendar reports as closed."""

    rule_id = "SESSION.HOLIDAY_BAR"
    name = "holiday bar"
    description = (
        "A bar dated on a declared holiday is reported. Usually a vendor carrying the "
        "previous close forward, which produces a day of zero return that a study will "
        "count as a real observation."
    )
    category = FindingCategory.SESSION
    severity = Severity.WARNING
    scope = RuleScope.TIMELINE

    def applies(self, context: RuleContext) -> bool:
        """Return whether a non-continuous calendar resolved.

        Args:
            context: The dataset and the configuration.

        Returns:
            ``True`` when the declared market resolves to a calendar with
            holidays.
        """
        calendar = context.calendar()
        return calendar is not None and not calendar.continuous

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report bars falling on declared holidays.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding when any bar falls on a holiday.
        """
        calendar = context.calendar()
        if calendar is None:
            return []
        mask = _day_mask(context, calendar.is_holiday)
        if mask is None:
            return []
        total, rows = rows_from_mask(mask, offset=context.row_start)
        if not total:
            return []
        start, end = context.span(rows)
        return [
            self.finding(
                context,
                message="the dataset holds bars dated on a declared holiday",
                expected="no bar falls on a holiday of the declared calendar",
                observed=total,
                occurrences=total,
                rows=rows,
                start=start,
                end=end,
                metadata={"calendar": calendar.code, "fraction": total / max(context.rows, 1)},
            )
        ]


class MissingTradingDayRule(ValidationRule):
    """Trading days the calendar expects and the dataset does not hold."""

    rule_id = "SESSION.MISSING_TRADING_DAY"
    name = "missing trading day"
    description = (
        "Every day the declared calendar reports as a trading day, between the dataset's "
        "first and last bar, should carry at least one bar. A missing session is the hole "
        "that matters most and the one a raw gap count hides among the weekends."
    )
    category = FindingCategory.SESSION
    severity = Severity.WARNING
    scope = RuleScope.TIMELINE

    def applies(self, context: RuleContext) -> bool:
        """Return whether a non-continuous calendar resolved and the window is usable.

        Args:
            context: The dataset and the configuration.

        Returns:
            ``True`` when a calendar with trading days resolves and the window
            holds at least two rows.
        """
        calendar = context.calendar()
        return (
            calendar is not None and not calendar.continuous and context.rows >= MIN_ROWS_FOR_STEP
        )

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report trading days holding no bar.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding naming how many sessions are absent and the first few.
        """
        calendar = context.calendar()
        stamps = context.timestamps
        if calendar is None or int(stamps.shape[0]) < MIN_ROWS_FOR_STEP:
            return []
        days = stamps.astype("datetime64[D]").astype(object)
        held = set(days)
        expected = calendar.trading_days(min(held), max(held))
        absent = sorted(day for day in expected if day not in held)
        if not absent:
            return []
        return [
            self.finding(
                context,
                message="the declared calendar expects trading days the dataset holds no bar for",
                expected="every trading day between the first and last bar carries a bar",
                observed=len(absent),
                occurrences=len(absent),
                metadata={
                    "calendar": calendar.code,
                    "expected_trading_days": len(expected),
                    "first_absent": absent[0].isoformat(),
                    "last_absent": absent[-1].isoformat(),
                    "absent_sample": [day.isoformat() for day in absent[:20]],
                },
            )
        ]


def _day_mask(
    context: RuleContext,
    predicate: Callable[[date], bool],
) -> NDArray[np.bool_] | None:
    """Return which rows fall on a day the predicate accepts.

    Args:
        context: The dataset and the configuration.
        predicate: A callable taking a :class:`datetime.date` and returning a
            boolean.

    Returns:
        The mask over the window, or ``None`` when the window is empty. Evaluated
        once per distinct date and broadcast back over the rows, so a million
        intraday bars cost four thousand calendar lookups rather than a million.
    """
    stamps = context.timestamps
    if not int(stamps.shape[0]):
        return None
    days = stamps.astype("datetime64[D]")
    unique, inverse = np.unique(days, return_inverse=True)
    flags = np.array([bool(predicate(day.astype(object))) for day in unique], dtype=bool)
    return flags[inverse]


def session_rules() -> tuple[ValidationRule, ...]:
    """Return one instance of every session rule.

    Returns:
        The rules, in declaration order.
    """
    return (
        MarketDeclaredRule(),
        OutsideSessionRule(),
        WeekendBarRule(),
        HolidayBarRule(),
        MissingTradingDayRule(),
    )
