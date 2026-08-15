"""The resample rule: everything about a conversion, stated once.

A resample has more parameters than its two timeframes, and every one of them
changes the numbers:

* **which timezone** the daily boundary is reckoned in - a UTC daily bar and a
  New York daily bar disagree about which day a 22:00 print belongs to, all
  year;
* **which session** anchors the day, when a clock boundary is the wrong one;
* **where the bar is stamped** - at its open, as MetaTrader and most vendors do,
  or at its close, as several data warehouses do. Getting this wrong shifts an
  entire series by one bar, which looks like an extraordinarily good signal;
* **what counts as a complete bar** - whether a target bar built from two of the
  twelve source bars it should contain is a bar or a gap.

:class:`ResampleRule` carries all of it in one frozen value, so a conversion is
reproducible from a record rather than from the arguments someone happened to
pass. It validates at construction: a rule that cannot be executed is refused
before any data is read, not after four minutes of it.

**The rule is the thing that gets recorded.** Two runs that produce different
numbers must differ in something that was written down, and
:meth:`ResampleRule.describe` is what gets written.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from aqrp.core.errors import ValidationError
from aqrp.resampling.timeframes import (
    TimeframeClass,
    classify,
    parse_timeframe,
    require_resample,
)
from aqrp.sessions.zones import resolve_zone

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import time

    from aqrp.domain.timeframe import Timeframe
    from aqrp.resampling.aggregation import Aggregation

__all__ = ["BarLabel", "PartialPolicy", "ResampleRule"]

#: Weekdays, for validating the week start.
_DAYS_IN_WEEK: Final[int] = 7

#: The weekday a foreign-exchange week begins on, for a caller that wants it.
FX_WEEK_START: Final[int] = 6


class BarLabel(enum.StrEnum):
    """Which end of its bucket an output bar is stamped with."""

    OPEN = "open"
    """The bucket's opening instant. What MetaTrader, TradingView and most
    retail feeds use, and the platform's default: a bar stamped at its open is
    a bar whose timestamp is known before its prices are, which is the property
    that makes look-ahead detectable."""

    CLOSE = "close"
    """The bucket's closing instant. Several institutional warehouses use it.
    A series stamped this way is shifted one bar relative to an open-stamped
    one, and a strategy that reads it as open-stamped is trading on information
    it did not have."""


class PartialPolicy(enum.StrEnum):
    """What to do with an output bar built from fewer source bars than it should."""

    KEEP = "keep"
    """Emit it, marked partial. The default: a session that closed early
    produces a short bar that is entirely real, and dropping it would put a hole
    in the series on every half day."""

    DROP = "drop"
    """Omit it. For a study that needs every bar to represent a full interval -
    a volatility estimator scaled by bar length, for instance."""

    DROP_LAST = "drop_last"
    """Emit every partial bar except a trailing one. The bar at the end of a
    stream is usually incomplete because the interval has not finished, and it
    is the one partial bar that will *change* if more data arrives."""


@dataclass(frozen=True, slots=True)
class ResampleRule:
    """Everything a resample needs, stated once and recorded.

    Attributes:
        target: The timeframe to produce.
        source: The timeframe the bars arrive at, when it is known. Declaring it
            makes the nesting check happen at construction rather than after the
            data has been read; ``None`` defers the check to execution, where
            the observed cadence supplies it.
        timezone: The zone daily, weekly and monthly boundaries are reckoned in.
            Ignored for fixed timeframes, whose boundaries are epoch arithmetic.
        session: A session name whose occurrences become the buckets, overriding
            ``timezone`` and the calendar entirely. The way to build the daily
            bar a desk actually uses.
        anchor: A phase offset from UTC midnight for fixed timeframes, so that
            four-hour bars can start at 21:00 rather than at 00:00.
        week_start: Which weekday a week begins on, Monday ``0``. Sunday is
            :data:`FX_WEEK_START`.
        label: Which end of its bucket an output bar is stamped with.
        partial: What to do with an incomplete bar.
        min_completeness: The fraction of its expected source bars an output bar
            must contain to count as complete, in ``[0, 1]``. ``0`` treats every
            bar with at least one source bar as complete.
        columns: Aggregation policies for auxiliary columns, overriding the
            shipped defaults.

    Example:
        >>> rule = ResampleRule.of("1h", source="5m")
        >>> rule.target.canonical, rule.expected_source_bars()
        ('1h', 12)
        >>> daily = ResampleRule.of("1d", timezone="America/New_York")
        >>> daily.is_calendar
        True
        >>> ResampleRule.of("1h", source="7m")
        Traceback (most recent call last):
        ...
        aqrp.core.errors.ValidationError: source timeframe does not divide the target evenly ...
    """

    target: Timeframe
    source: Timeframe | None = None
    timezone: str = "UTC"
    session: str = ""
    anchor: time | None = None
    week_start: int = 0
    label: BarLabel = BarLabel.OPEN
    partial: PartialPolicy = PartialPolicy.KEEP
    min_completeness: float = 0.0
    columns: Mapping[str, Aggregation] | None = None

    def __post_init__(self) -> None:
        """Validate the rule.

        Raises:
            ValidationError: If the timezone is unknown, the week start is not a
                weekday, the completeness threshold is outside ``[0, 1]``, the
                declared source does not nest inside the target, or a session
                anchor is combined with a target that is not a calendar
                timeframe. That last one is refused rather than ignored: a
                session-anchored *hourly* bar is not a thing, and silently
                dropping the session would produce ordinary hourly bars from a
                call that asked for something else.
        """
        resolve_zone(self.timezone)
        if not 0 <= self.week_start < _DAYS_IN_WEEK:
            message = "week start must be a weekday index, Monday 0"
            raise ValidationError(message, context={"week_start": self.week_start})
        if not 0.0 <= self.min_completeness <= 1.0:
            message = "minimum completeness must be a fraction between 0 and 1"
            raise ValidationError(message, context={"min_completeness": self.min_completeness})
        if self.session and classify(self.target) is not TimeframeClass.CALENDAR:
            message = "a session anchor only applies to a daily or coarser target"
            raise ValidationError(
                message,
                context={
                    "session": self.session,
                    "target": self.target.canonical,
                    "target_class": classify(self.target).value,
                },
            )
        if self.source is not None:
            require_resample(self.source, self.target)

    @classmethod
    def of(
        cls,
        target: str | Timeframe,
        source: str | Timeframe | None = None,
        **options: Any,
    ) -> ResampleRule:
        """Build a rule from timeframe spellings.

        The convenient constructor: ``ResampleRule.of("1h", "5m")`` rather than
        two :meth:`~aqrp.domain.timeframe.Timeframe.parse` calls.

        Args:
            target: The timeframe to produce, in any accepted spelling.
            source: The timeframe the bars arrive at, or ``None``.
            **options: Any other field of the rule.

        Returns:
            The rule.

        Raises:
            ValidationError: If a spelling is unrecognised or the rule is
                invalid.
        """
        return cls(
            target=parse_timeframe(target),
            source=None if source is None else parse_timeframe(source),
            **options,
        )

    @property
    def is_calendar(self) -> bool:
        """Return whether the target's boundaries come from a calendar."""
        return classify(self.target) is TimeframeClass.CALENDAR

    @property
    def is_session_anchored(self) -> bool:
        """Return whether the buckets are session occurrences."""
        return bool(self.session)

    def expected_source_bars(self) -> int:
        """Return how many source bars a complete output bar should contain.

        Returns:
            The ratio of the two nominal durations, or ``0`` when the source is
            not declared - in which case completeness is measured against the
            *observed* cadence at execution time instead.

        Example:
            >>> ResampleRule.of("4h", "15m").expected_source_bars()
            16
            >>> ResampleRule.of("4h").expected_source_bars()
            0
        """
        if self.source is None:
            return 0
        return self.target.seconds // self.source.seconds

    def with_source(self, source: str | Timeframe) -> ResampleRule:
        """Return a copy with the source timeframe declared.

        The path taken once a series' cadence has been observed: the rule was
        built without a source, the loader measured one, and the nesting check
        can now happen.

        Args:
            source: The observed source timeframe.

        Returns:
            A new rule.

        Raises:
            ValidationError: If the source does not nest inside the target.
        """
        return ResampleRule(
            target=self.target,
            source=parse_timeframe(source),
            timezone=self.timezone,
            session=self.session,
            anchor=self.anchor,
            week_start=self.week_start,
            label=self.label,
            partial=self.partial,
            min_completeness=self.min_completeness,
            columns=self.columns,
        )

    def describe(self) -> dict[str, Any]:
        """Return the rule as a JSON-ready mapping.

        Returns:
            Every field that changes the output, so that two runs producing
            different numbers differ in something that was written down.
        """
        return {
            "target": self.target.canonical,
            "source": self.source.canonical if self.source else None,
            "timezone": self.timezone,
            "session": self.session,
            "anchor": self.anchor.isoformat() if self.anchor else None,
            "week_start": self.week_start,
            "label": self.label.value,
            "partial": self.partial.value,
            "min_completeness": self.min_completeness,
            "columns": (
                {name: policy.value for name, policy in self.columns.items()}
                if self.columns
                else {}
            ),
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        origin = self.source.canonical if self.source else "?"
        where = self.session or self.timezone
        return f"{origin} -> {self.target.canonical} ({where}, labelled at {self.label.value})"
