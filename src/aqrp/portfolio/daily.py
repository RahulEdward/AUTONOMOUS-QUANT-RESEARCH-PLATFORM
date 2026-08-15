"""Where one trading day ends, and what the portfolio lost inside it.

A daily loss limit is only as well defined as its day. The platform already
answered this question once - for a day order's lifetime, in ``docs/BACKTEST.md``
- and the answer is the **UTC calendar day**. That convention is adopted here
unchanged, because a portfolio that used a different day from the order book
would halt on a loss the order book had already carried into tomorrow.

**A different boundary is declared, never inferred.**
:class:`~aqrp.portfolio.enums.DayBoundary` offers a fixed offset from UTC for a
book whose day genuinely starts elsewhere. It is an *offset*, not a named
timezone, and that is deliberate: a named zone carries daylight-saving
transitions, and a daily loss limit whose window silently lengthened by an hour
twice a year is a limit nobody can audit. A study needing a session-aligned day
computes its own boundaries and supplies the equity points.

**The day's starting equity is the first equity observed inside it**, not the
last of the previous day. On a continuous series the two are the same instant's
value; across a gap - a weekend, a halt, a missing session - they are not, and
measuring from the last stale point would charge the day with a move that
happened while nothing was tradeable.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, timedelta
from typing import TYPE_CHECKING

from aqrp.portfolio.enums import DayBoundary
from aqrp.portfolio.errors import RiskConfigurationError
from aqrp.portfolio.exposure import safe_ratio

if TYPE_CHECKING:
    from datetime import datetime

__all__ = ["DailyRiskReport", "DailyRiskTracker", "TradingDay"]


@dataclass(frozen=True, slots=True, kw_only=True)
class TradingDay:
    """Where the portfolio's day begins.

    Attributes:
        boundary: Which convention is in force.
        offset: How far the day's start sits from UTC midnight, used only under
            :attr:`~aqrp.portfolio.enums.DayBoundary.UTC_OFFSET`. Positive
            offsets move the boundary later.

    Example:
        >>> from datetime import UTC, datetime, timedelta
        >>> TradingDay().key(datetime(2026, 3, 4, 23, 30, tzinfo=UTC))
        '2026-03-04'
        >>> shifted = TradingDay(boundary=DayBoundary.UTC_OFFSET, offset=timedelta(hours=-5))
        >>> shifted.key(datetime(2026, 3, 4, 23, 30, tzinfo=UTC))
        '2026-03-05'
    """

    boundary: DayBoundary = DayBoundary.UTC_CALENDAR
    offset: timedelta = timedelta(0)

    def __post_init__(self) -> None:
        """Validate the offset.

        Raises:
            RiskConfigurationError: If the offset is at least a whole day, which
                shifts the boundary past the day it is meant to delimit, or if
                one is supplied under the calendar convention, where it would be
                silently ignored.
        """
        if abs(self.offset) >= timedelta(days=1):
            message = "a trading-day offset must be smaller than one day"
            raise RiskConfigurationError(message, context={"offset": str(self.offset)})
        if self.boundary is DayBoundary.UTC_CALENDAR and self.offset != timedelta(0):
            message = "an offset was supplied for the UTC calendar convention, which ignores it"
            raise RiskConfigurationError(
                message, context={"boundary": str(self.boundary), "offset": str(self.offset)}
            )

    def key(self, moment: datetime) -> str:
        """Return the identifier of the day an instant belongs to.

        Args:
            moment: The instant. Converted to UTC first, so a caller passing an
                aware timestamp in another zone lands on the same day as one
                passing the equivalent UTC instant.

        Returns:
            An ISO date string. A string rather than a
            :class:`~datetime.date` so it survives into a JSON audit record
            without a converter, and sorts correctly as text.
        """
        instant = (
            moment.astimezone(UTC) if moment.tzinfo is not None else moment.replace(tzinfo=UTC)
        )
        return (instant - self.offset).date().isoformat()

    def fingerprint(self) -> dict[str, str]:
        """Return the convention's identity, for the portfolio's record."""
        return {"boundary": str(self.boundary), "offset": str(self.offset)}


@dataclass(frozen=True, slots=True, kw_only=True)
class DailyRiskReport:
    """What the portfolio has done inside the current day.

    Attributes:
        day: The day's identifier.
        starting_equity: Equity at the first instant observed inside the day.
        high_water: The highest equity reached inside the day.
        equity: Equity now.
        days_observed: How many distinct days the tracker has seen.

    Example:
        >>> report = DailyRiskReport(
        ...     day="2026-01-02", starting_equity=100_000.0, high_water=101_000.0, equity=98_000.0
        ... )
        >>> report.pnl
        -2000.0
        >>> report.loss
        2000.0
        >>> round(report.loss_fraction, 4)
        0.02
        >>> round(report.intraday_loss_fraction, 6)
        0.029703
    """

    day: str
    starting_equity: float
    high_water: float
    equity: float
    days_observed: int = 1

    @property
    def pnl(self) -> float:
        """Return the day's profit, signed, measured from the day's open."""
        return self.equity - self.starting_equity

    @property
    def loss(self) -> float:
        """Return the day's loss as a positive number, ``0.0`` when up."""
        return max(0.0, -self.pnl)

    @property
    def loss_fraction(self) -> float:
        """Return the day's loss as a fraction of the day's starting equity.

        Returns:
            The fraction, or ``0.0`` when the day opened at or below zero
            equity. This is the figure a daily loss limit is stated against,
            because "lose no more than two per cent in a day" is a statement
            about the capital the day started with.
        """
        return safe_ratio(self.loss, self.starting_equity)

    @property
    def intraday_loss_fraction(self) -> float:
        """Return the fall from the day's high water mark, as a fraction of it.

        Returns:
            The fraction, or ``0.0`` when the day's high is not positive.
            Reported alongside :attr:`loss_fraction` rather than instead of it:
            a day that opened up four per cent and gave it all back has lost
            nothing against its open and four per cent against its high, and a
            desk limit is usually written against one of those two specifically.
        """
        return safe_ratio(max(0.0, self.high_water - self.equity), self.high_water)

    def to_dict(self) -> dict[str, object]:
        """Return the report as a JSON-serialisable mapping."""
        return {
            "day": self.day,
            "starting_equity": self.starting_equity,
            "high_water": self.high_water,
            "equity": self.equity,
            "pnl": self.pnl,
            "loss": self.loss,
            "loss_fraction": self.loss_fraction,
            "intraday_loss_fraction": self.intraday_loss_fraction,
            "days_observed": self.days_observed,
        }


class DailyRiskTracker:
    """Rolls the day's figures forward, one equity point at a time.

    Example:
        >>> from datetime import UTC, datetime
        >>> tracker = DailyRiskTracker(
        ...     day=TradingDay(), initial_equity=100.0, at=datetime(2026, 1, 1, tzinfo=UTC)
        ... )
        >>> tracker.observe(equity=95.0, at=datetime(2026, 1, 1, 12, tzinfo=UTC))
        >>> tracker.report().loss
        5.0
        >>> tracker.observe(equity=95.0, at=datetime(2026, 1, 2, tzinfo=UTC))
        >>> tracker.report().loss
        0.0
        >>> tracker.report().day
        '2026-01-02'
    """

    __slots__ = ("_current", "_day", "_days", "_equity", "_high_water", "_start_equity")

    def __init__(self, *, day: TradingDay, initial_equity: float, at: datetime) -> None:
        """Start tracking from an opening equity.

        Args:
            day: The trading-day convention.
            initial_equity: Equity at the start of the run.
            at: When the run started, UTC.
        """
        self._day = day
        self._current = day.key(at)
        self._start_equity = initial_equity
        self._high_water = initial_equity
        self._equity = initial_equity
        self._days = 1

    @property
    def convention(self) -> TradingDay:
        """Return the trading-day convention in force."""
        return self._day

    @property
    def day(self) -> str:
        """Return the identifier of the day currently being measured."""
        return self._current

    def observe(self, *, equity: float, at: datetime) -> None:
        """Fold one equity point into the day's figures.

        Args:
            equity: Account worth at this instant.
            at: The instant, UTC.

        Crossing a boundary resets the day's starting equity and high water mark
        to this point's equity - the first value observed *inside* the new day -
        rather than carrying the previous day's close across a gap that may span
        a weekend.
        """
        key = self._day.key(at)
        if key != self._current:
            self._current = key
            self._start_equity = equity
            self._high_water = equity
            self._days += 1
        self._equity = equity
        self._high_water = max(self._high_water, equity)

    def report(self) -> DailyRiskReport:
        """Return the day's figures as an immutable record."""
        return DailyRiskReport(
            day=self._current,
            starting_equity=self._start_equity,
            high_water=self._high_water,
            equity=self._equity,
            days_observed=self._days,
        )

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"DailyRiskTracker(day={self._current}, equity={self._equity:.2f})"
