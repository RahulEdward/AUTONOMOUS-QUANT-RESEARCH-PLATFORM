"""Bucket boundaries: which source bars belong to which output bar.

Every resample is two steps, and this module is the first: decide the grouping,
then reduce over it. Separating them is what lets one aggregation kernel serve
fixed, calendar and session-anchored targets - the kernel never learns what a
month is.

The output is a :class:`BoundaryPlan`: for every source bar, which output bar it
belongs to, and for every output bar, where its group begins. That second array
is what :func:`numpy.ufunc.reduceat` consumes, and it is why a hundred million
bars aggregate in a handful of passes rather than in a Python loop.

Three ways to compute the grouping, and the difference between them is the whole
correctness argument of the module:

:func:`fixed_plan`
    Integer arithmetic on epoch nanoseconds. A four-hour bar is exactly
    14,400,000,000,000 nanoseconds, always, everywhere. No calendar, no zone, no
    ambiguity.

:func:`calendar_plan`
    Days, weeks and months in a stated timezone. **A day is not 86,400
    seconds.** On the two days a year a local clock moves it is 82,800 or 90,000,
    and dividing the epoch by 86,400 puts an hour of one day into the next - for
    six months, until the clock moves back. So the local calendar date is
    computed first, the grouping is done on *that*, and only then is each
    group's opening instant converted back to UTC.

:func:`session_plan`
    One bar per session occurrence, from the session engine. The daily bar an FX
    desk actually uses starts at the New York close, not at UTC midnight, and
    every "daily" statistic computed against the wrong boundary is measuring a
    different day's news.

**Bars outside every bucket are dropped, not folded into a neighbour.** A tick
that arrives during an exchange's maintenance halt belongs to no session bar;
attaching it to the next one would move a print into a period it did not occur
in. The plan records how many were dropped so the caller is told rather than
left to notice.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import TYPE_CHECKING, Any, Final

import numpy as np

from aqrp.core.errors import ValidationError
from aqrp.domain.chunks import TIMESTAMP_DTYPE
from aqrp.domain.timeframe import TimeframeUnit
from aqrp.resampling.timeframes import TimeframeClass, classify, fixed_seconds
from aqrp.sessions.metadata import local_dates
from aqrp.sessions.zones import NonexistentPolicy, combine, resolve_zone

if TYPE_CHECKING:
    from datetime import date

    from numpy.typing import NDArray

    from aqrp.domain.timeframe import Timeframe
    from aqrp.sessions.engine import SessionEngine

__all__ = [
    "BoundaryPlan",
    "calendar_plan",
    "fixed_plan",
    "session_plan",
]

#: Nanoseconds in a second. Every timestamp here is an ``int64`` count of
#: nanoseconds since the epoch, because that is what ``datetime64[ns]`` already
#: is: the conversion is a view, and the arithmetic is exact to the resolution
#: the data was stored at.
_NANOSECONDS_PER_SECOND: Final[int] = 1_000_000_000

#: The epoch every timestamp is measured from.
_EPOCH: Final[datetime] = datetime(1970, 1, 1, tzinfo=UTC)

#: Months in a year, for the monthly bucket index.
_MONTHS_IN_YEAR: Final[int] = 12

#: Days in a week, for the weekly bucket index.
_DAYS_IN_WEEK: Final[int] = 7


@dataclass(frozen=True, slots=True)
class BoundaryPlan:
    """Which source bars form which output bars.

    Attributes:
        group: One entry per *kept* source bar, giving the index of the output
            bar it belongs to. Non-decreasing, and dense from zero.
        starts: One entry per output bar, giving the position in the kept bars
            where its group begins. The array
            :func:`numpy.ufunc.reduceat` consumes.
        opens: One epoch-nanosecond instant per output bar: when its bucket
            began.
        closes: One per output bar: when its bucket ends, exclusive.
        keep: One boolean per *original* source bar; false where the bar fell
            outside every bucket. Empty when nothing was dropped, which is the
            common case and avoids allocating an all-true array per chunk.
        dropped: How many source bars fell outside every bucket.

    Example:
        >>> import numpy as np
        >>> from aqrp.domain.timeframe import Timeframe
        >>> stamps = np.arange(
        ...     np.datetime64("2026-08-03T00:00", "ns"),
        ...     np.datetime64("2026-08-03T04:00", "ns"),
        ...     np.timedelta64(15, "m"),
        ... )
        >>> plan = fixed_plan(stamps, Timeframe.parse("1h"))
        >>> len(plan)
        4
        >>> plan.counts().tolist()
        [4, 4, 4, 4]
    """

    group: NDArray[np.intp]
    starts: NDArray[np.intp]
    opens: NDArray[np.int64]
    closes: NDArray[np.int64]
    keep: NDArray[np.bool_]
    dropped: int = 0

    def __len__(self) -> int:
        """Return how many output bars the plan produces."""
        return int(self.starts.shape[0])

    def __bool__(self) -> bool:
        """Return whether the plan produces any output bars."""
        return len(self) > 0

    @property
    def kept(self) -> int:
        """Return how many source bars contribute to an output bar."""
        return int(self.group.shape[0])

    def counts(self) -> NDArray[np.int64]:
        """Return how many source bars each output bar aggregates.

        Returns:
            One count per output bar.
        """
        if not len(self):
            return np.zeros(0, dtype=np.int64)
        ends = np.append(self.starts[1:], self.kept)
        return (ends - self.starts).astype(np.int64)

    def ends(self) -> NDArray[np.intp]:
        """Return the position of each output bar's last source bar.

        Returns:
            One index per output bar, into the kept bars. What the closing price
            is read from.
        """
        if not len(self):
            return np.zeros(0, dtype=np.intp)
        return np.append(self.starts[1:], self.kept) - 1

    def open_timestamps(self) -> NDArray[np.datetime64]:
        """Return each bucket's opening instant as ``datetime64[ns]``."""
        return self.opens.astype(TIMESTAMP_DTYPE)

    def close_timestamps(self) -> NDArray[np.datetime64]:
        """Return each bucket's closing instant as ``datetime64[ns]``."""
        return self.closes.astype(TIMESTAMP_DTYPE)

    def describe(self) -> dict[str, Any]:
        """Return the plan as a JSON-ready mapping."""
        return {
            "bars": len(self),
            "source_bars": self.kept,
            "dropped": self.dropped,
            "first_open": str(self.opens[0].astype(TIMESTAMP_DTYPE)) if len(self) else None,
            "last_close": str(self.closes[-1].astype(TIMESTAMP_DTYPE)) if len(self) else None,
        }


def fixed_plan(
    timestamps: NDArray[np.datetime64],
    timeframe: Timeframe,
    anchor: time | None = None,
) -> BoundaryPlan:
    """Group bars into fixed-duration buckets.

    Args:
        timestamps: Source bar opening times as ``datetime64[ns]``, UTC, sorted.
        timeframe: The target, which must be of the fixed class.
        anchor: A phase offset from UTC midnight, so that four-hour bars can
            start at 21:00 rather than at 00:00. ``None`` anchors to the epoch,
            which for every fixed timeframe that divides a day is the same as
            anchoring to midnight.

    Returns:
        The plan. No bar is ever dropped: a fixed grid covers the whole timeline.

    Raises:
        ValidationError: If the timeframe is not fixed, or the timestamps are
            not ``datetime64[ns]`` or not sorted.

    Example:
        >>> import numpy as np
        >>> from datetime import time
        >>> from aqrp.domain.timeframe import Timeframe
        >>> stamps = np.arange(
        ...     np.datetime64("2026-08-03T00:00", "ns"),
        ...     np.datetime64("2026-08-03T08:00", "ns"),
        ...     np.timedelta64(1, "h"),
        ... )
        >>> fixed_plan(stamps, Timeframe.parse("4h")).open_timestamps().astype(str).tolist()
        ['2026-08-03T00:00:00.000000000', '2026-08-03T04:00:00.000000000']
        >>> anchored = fixed_plan(stamps, Timeframe.parse("4h"), anchor=time(2, 0))
        >>> anchored.open_timestamps().astype(str).tolist()[0]
        '2026-08-02T22:00:00.000000000'
    """
    if classify(timeframe) is not TimeframeClass.FIXED:
        message = "a fixed bucket plan needs a fixed-duration timeframe"
        raise ValidationError(
            message,
            context={"timeframe": timeframe.canonical, "class": classify(timeframe).value},
        )
    epochs = _epochs(timestamps)
    step = fixed_seconds(timeframe) * _NANOSECONDS_PER_SECOND
    phase = 0 if anchor is None else _time_nanoseconds(anchor) % step
    if not len(epochs):
        return _empty_plan()

    opens = ((epochs - phase) // step) * step + phase
    return _plan_from_keys(opens, opens + step)


def calendar_plan(
    timestamps: NDArray[np.datetime64],
    timeframe: Timeframe,
    timezone: str = "UTC",
    week_start: int = 0,
) -> BoundaryPlan:
    """Group bars into daily, weekly or monthly buckets in a stated timezone.

    The local calendar date is computed first and the grouping is done on it, so
    a daily bar is the local day - 23 or 25 hours long on the two days a year
    the clock moves - rather than a fixed 86,400 seconds that drifts an hour out
    of phase for half the year.

    Args:
        timestamps: Source bar opening times as ``datetime64[ns]``, UTC, sorted.
        timeframe: The target, which must be of the calendar class.
        timezone: The zone the calendar is reckoned in. UTC by default, because
            an unstated "daily" bar is a UTC day and that should be visible in
            the call rather than assumed.
        week_start: Which weekday a week begins on, Monday ``0``. Sunday is
            ``6``, which is what a foreign-exchange week uses.

    Returns:
        The plan. No bar is dropped: the calendar grid covers the timeline.

    Raises:
        ValidationError: If the timeframe is not of the calendar class, the zone
            is unknown, the weekday is out of range, or the timestamps are
            malformed.

    Example:
        >>> import numpy as np
        >>> from aqrp.domain.timeframe import Timeframe
        >>> stamps = np.arange(
        ...     np.datetime64("2026-08-03T00:00", "ns"),
        ...     np.datetime64("2026-08-06T00:00", "ns"),
        ...     np.timedelta64(6, "h"),
        ... )
        >>> plan = calendar_plan(stamps, Timeframe.parse("1d"), "America/New_York")
        >>> plan.open_timestamps().astype(str).tolist()[:2]
        ['2026-08-02T04:00:00.000000000', '2026-08-03T04:00:00.000000000']
    """
    if classify(timeframe) is not TimeframeClass.CALENDAR:
        message = "a calendar bucket plan needs a calendar timeframe"
        raise ValidationError(
            message,
            context={"timeframe": timeframe.canonical, "class": classify(timeframe).value},
        )
    if not 0 <= week_start < _DAYS_IN_WEEK:
        message = "week start must be a weekday index, Monday 0"
        raise ValidationError(message, context={"week_start": week_start})
    resolve_zone(timezone)
    epochs = _epochs(timestamps)
    if not len(epochs):
        return _empty_plan()

    days = local_dates(timestamps, timezone)
    bucket_days = _bucket_days(days, timeframe, week_start)
    # A zone whose clock moves at local midnight can send the local date
    # backwards for an hour. Forcing the keys non-decreasing attributes that
    # hour to the day the clock had already entered, which keeps the buckets
    # contiguous; the alternative is a bar that reopens after it closed.
    monotonic = np.maximum.accumulate(bucket_days.astype("datetime64[D]").astype(np.int64))

    unique, inverse = np.unique(monotonic, return_inverse=True)
    starts = _starts_from(inverse.astype(np.intp), len(unique))
    opens, closes = _calendar_instants(unique, timeframe, timezone, week_start)
    return BoundaryPlan(
        group=inverse.astype(np.intp),
        starts=starts,
        opens=opens,
        closes=closes,
        keep=np.zeros(0, dtype=bool),
    )


def session_plan(
    timestamps: NDArray[np.datetime64],
    engine: SessionEngine,
    session: str,
) -> BoundaryPlan:
    """Group bars into one bar per occurrence of a named session.

    The daily bar a desk actually uses. An FX day starts at the New York close
    and an index-future day starts the previous evening; a statistic computed
    against a UTC midnight boundary is measuring a different day's news, and no
    amount of care downstream recovers from that.

    Args:
        timestamps: Source bar opening times as ``datetime64[ns]``, UTC, sorted.
        engine: The engine supplying the windows.
        session: The session name whose occurrences become bars.

    Returns:
        The plan. Bars outside every occurrence - a weekend, a holiday, an
        exchange's maintenance halt - are **dropped**, and counted in
        :attr:`BoundaryPlan.dropped`.

    Raises:
        NotFoundError: If the engine does not know the session.
        ValidationError: If the timestamps are malformed.

    Example:
        >>> import numpy as np
        >>> from aqrp.sessions.engine import SessionEngine
        >>> stamps = np.arange(
        ...     np.datetime64("2026-08-03T00:00", "ns"),
        ...     np.datetime64("2026-08-05T00:00", "ns"),
        ...     np.timedelta64(1, "h"),
        ... )
        >>> plan = session_plan(stamps, SessionEngine.for_forex(), "london")
        >>> len(plan), plan.dropped
        (2, 30)
    """
    epochs = _epochs(timestamps)
    engine.definition(session)
    if not len(epochs):
        return _empty_plan()

    first = _to_datetime(timestamps[0])
    last = _to_datetime(timestamps[-1]) + timedelta(microseconds=1)
    windows = engine.windows_between(first, last, [session])
    if not windows:
        return BoundaryPlan(
            group=np.zeros(0, dtype=np.intp),
            starts=np.zeros(0, dtype=np.intp),
            opens=np.zeros(0, dtype=np.int64),
            closes=np.zeros(0, dtype=np.int64),
            keep=np.zeros(len(epochs), dtype=bool),
            dropped=len(epochs),
        )

    opens = np.array([_epoch(window.opens_at) for window in windows], dtype=np.int64)
    closes = np.array([_epoch(window.closes_at) for window in windows], dtype=np.int64)
    position = np.searchsorted(opens, epochs, side="right") - 1
    clamped = np.clip(position, 0, len(windows) - 1)
    keep = (position >= 0) & (epochs >= opens[clamped]) & (epochs < closes[clamped])
    dropped = int(np.count_nonzero(~keep))

    used = clamped[keep]
    if not used.size:
        return BoundaryPlan(
            group=np.zeros(0, dtype=np.intp),
            starts=np.zeros(0, dtype=np.intp),
            opens=np.zeros(0, dtype=np.int64),
            closes=np.zeros(0, dtype=np.int64),
            keep=keep,
            dropped=dropped,
        )

    occupied, inverse = np.unique(used, return_inverse=True)
    return BoundaryPlan(
        group=inverse.astype(np.intp),
        starts=_starts_from(inverse.astype(np.intp), len(occupied)),
        opens=opens[occupied],
        closes=closes[occupied],
        keep=keep if dropped else np.zeros(0, dtype=bool),
        dropped=dropped,
    )


# ------------------------------------------------------------------------------
# Internals
# ------------------------------------------------------------------------------


def _empty_plan() -> BoundaryPlan:
    """Return the plan for an empty series.

    Returns:
        A plan producing no bars, so a caller never has to special-case
        ``None``.
    """
    return BoundaryPlan(
        group=np.zeros(0, dtype=np.intp),
        starts=np.zeros(0, dtype=np.intp),
        opens=np.zeros(0, dtype=np.int64),
        closes=np.zeros(0, dtype=np.int64),
        keep=np.zeros(0, dtype=bool),
    )


def _plan_from_keys(opens: NDArray[np.int64], closes: NDArray[np.int64]) -> BoundaryPlan:
    """Build a plan from per-bar bucket bounds.

    Args:
        opens: The bucket open each bar falls in, non-decreasing.
        closes: The matching bucket close.

    Returns:
        The plan, with one output bar per distinct bucket.
    """
    changed = np.empty(len(opens), dtype=bool)
    changed[0] = True
    np.not_equal(opens[1:], opens[:-1], out=changed[1:])
    starts = np.flatnonzero(changed).astype(np.intp)
    group = (np.cumsum(changed) - 1).astype(np.intp)
    return BoundaryPlan(
        group=group,
        starts=starts,
        opens=opens[starts],
        closes=closes[starts],
        keep=np.zeros(0, dtype=bool),
    )


def _starts_from(inverse: NDArray[np.intp], count: int) -> NDArray[np.intp]:
    """Return the first position of each group in a non-decreasing index array.

    Args:
        inverse: Per-bar group index, non-decreasing and dense from zero.
        count: How many groups there are.

    Returns:
        One start position per group.
    """
    return np.searchsorted(inverse, np.arange(count, dtype=np.intp), side="left").astype(np.intp)


def _bucket_days(
    days: NDArray[np.datetime64], timeframe: Timeframe, week_start: int
) -> NDArray[np.datetime64]:
    """Return the local date each bar's calendar bucket begins on.

    Args:
        days: The local date of each bar, as ``datetime64[D]``.
        timeframe: The calendar timeframe.
        week_start: Which weekday a week begins on, Monday ``0``.

    Returns:
        One ``datetime64[D]`` per bar: the first local date of its bucket.
    """
    if timeframe.unit is TimeframeUnit.DAY:
        if timeframe.value == 1:
            return days
        ordinals = days.astype(np.int64)
        return ((ordinals // timeframe.value) * timeframe.value).astype("datetime64[D]")
    if timeframe.unit is TimeframeUnit.WEEK:
        ordinals = days.astype(np.int64)
        # Epoch day 0 was a Thursday, weekday index 3.
        weekday = (ordinals + 3) % _DAYS_IN_WEEK
        offset = (weekday - week_start) % _DAYS_IN_WEEK
        starts = ordinals - offset
        if timeframe.value > 1:
            weeks = starts // _DAYS_IN_WEEK
            starts = (weeks // timeframe.value) * timeframe.value * _DAYS_IN_WEEK
        return starts.astype("datetime64[D]")
    months = days.astype("datetime64[M]").astype(np.int64)
    if timeframe.value > 1:
        months = (months // timeframe.value) * timeframe.value
    return months.astype("datetime64[M]").astype("datetime64[D]")


def _calendar_instants(
    buckets: NDArray[np.int64], timeframe: Timeframe, timezone: str, week_start: int
) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
    """Convert local bucket start dates into UTC open and close instants.

    Done per distinct bucket rather than per bar: a twenty-year minute series
    has seven million bars and five thousand daily buckets, and the conversion
    is the expensive part.

    Args:
        buckets: Local bucket start dates as day ordinals since the epoch.
        timeframe: The calendar timeframe.
        timezone: The zone the dates are local to.
        week_start: Which weekday a week begins on. Unused for daily and monthly
            buckets; accepted so the signature matches the grouping's.

    Returns:
        Opening and closing instants in epoch nanoseconds, one per bucket. The
        close is the *next* bucket's open, so consecutive bars tile the timeline
        exactly and no instant belongs to two of them.
    """
    del week_start  # the grouping already applied it; kept for signature symmetry
    starts = [_ordinal_to_date(int(value)) for value in buckets]
    nexts = [_advance(day, timeframe) for day in starts]
    opens = np.array([_local_midnight(day, timezone) for day in starts], dtype=np.int64)
    closes = np.array([_local_midnight(day, timezone) for day in nexts], dtype=np.int64)
    return opens, closes


def _ordinal_to_date(ordinal: int) -> date:
    """Return the calendar date a day ordinal since the epoch denotes.

    Args:
        ordinal: Days since 1 January 1970.

    Returns:
        The date.
    """
    return (_EPOCH + timedelta(days=ordinal)).date()


def _advance(day: date, timeframe: Timeframe) -> date:
    """Return the local date the bucket after this one begins on.

    Args:
        day: The bucket's first local date.
        timeframe: The calendar timeframe.

    Returns:
        The next bucket's first local date.
    """
    if timeframe.unit is TimeframeUnit.DAY:
        return day + timedelta(days=timeframe.value)
    if timeframe.unit is TimeframeUnit.WEEK:
        return day + timedelta(days=_DAYS_IN_WEEK * timeframe.value)
    total = day.year * _MONTHS_IN_YEAR + (day.month - 1) + timeframe.value
    return day.replace(year=total // _MONTHS_IN_YEAR, month=total % _MONTHS_IN_YEAR + 1, day=1)


def _local_midnight(day: date, timezone: str) -> int:
    """Return local midnight on a date as epoch nanoseconds.

    Args:
        day: The local date.
        timezone: The zone.

    Returns:
        The instant. A date whose local midnight does not exist - a handful of
        zones move their clocks at midnight - resolves forward to the first
        instant that does, which is when the day actually began there.
    """
    return _epoch(combine(day, time(0, 0), timezone, nonexistent=NonexistentPolicy.SHIFT_FORWARD))


def _time_nanoseconds(moment: time) -> int:
    """Return a wall-clock time as nanoseconds since midnight.

    Args:
        moment: The time.

    Returns:
        The offset.
    """
    seconds = moment.hour * 3600 + moment.minute * 60 + moment.second
    return seconds * _NANOSECONDS_PER_SECOND + moment.microsecond * 1_000


def _epoch(moment: datetime) -> int:
    """Return an aware datetime as epoch nanoseconds.

    Args:
        moment: The instant.

    Returns:
        Nanoseconds since the epoch, computed by integer arithmetic so that a
        boundary is exact rather than within a few hundred nanoseconds of exact.
    """
    delta = moment - _EPOCH
    return (delta.days * 86_400 + delta.seconds) * _NANOSECONDS_PER_SECOND + (
        delta.microseconds * 1_000
    )


def _to_datetime(value: np.datetime64) -> datetime:
    """Convert one ``datetime64`` scalar to an aware UTC datetime.

    Args:
        value: The scalar.

    Returns:
        The instant, in UTC.
    """
    nanoseconds = int(value.astype(TIMESTAMP_DTYPE).astype("int64"))
    return _EPOCH + timedelta(microseconds=nanoseconds / 1_000)


def _epochs(timestamps: NDArray[np.datetime64]) -> NDArray[np.int64]:
    """Return timestamps as epoch nanoseconds, checking dtype and ordering.

    Args:
        timestamps: The array.

    Returns:
        The integer view.

    Raises:
        ValidationError: If the dtype is wrong or the array is not sorted. Every
            plan here assumes non-decreasing input; an unsorted series would
            produce interleaved groups and bars whose high is not the highest
            price they contain.
    """
    if timestamps.dtype != np.dtype(TIMESTAMP_DTYPE):
        message = "resampling requires datetime64[ns] timestamps"
        raise ValidationError(message, context={"dtype": str(timestamps.dtype)})
    epochs: NDArray[np.int64] = timestamps.astype("int64")
    if len(epochs) > 1 and not bool(np.all(epochs[1:] >= epochs[:-1])):
        message = "resampling requires a time-ordered series"
        raise ValidationError(message, context={"bars": len(epochs)})
    return epochs
