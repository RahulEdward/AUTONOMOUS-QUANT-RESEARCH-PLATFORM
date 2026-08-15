"""The timeframes the engine converts between, and when a conversion is legal.

:class:`~aqrp.domain.timeframe.Timeframe` already parses every spelling a vendor
uses and orders them by duration. What it deliberately does not do is decide
whether one timeframe can be *aggregated into* another, because that question is
not about duration alone.

Three kinds of timeframe behave differently under aggregation, and conflating
them is how a resampler produces monthly bars that are all 30 days long:

``TICK``
    No duration at all. A tick is an event, and turning ticks into bars is
    counting, not summing. It is the source of everything and the target of
    nothing.
``FIXED``
    A constant number of seconds - one second to four hours. Boundaries are
    arithmetic on the epoch, so aggregation is exact, cheap and independent of
    any calendar.
``CALENDAR``
    Daily, weekly and monthly. A "day" is not 86,400 seconds: it is 82,800 or
    90,000 on the two days a year the local clock moves, and a month is 28 to 31
    of them. Boundaries here come from a calendar and a timezone, never from
    division.

The rule the engine enforces is that **a source must nest evenly inside its
target**. Fifteen minutes nests inside an hour; seven minutes does not, and
aggregating it would produce bars that straddle their own boundaries - each one
partly from the previous target bar, silently, with no error anywhere. Fixed
into calendar requires the source to divide a day, which is what lines its grid
up with midnight. Calendar into fixed never nests.

One case the predicate cannot settle on its own: a fixed source against a
calendar target in a **non-UTC** zone. Whether a four-hour bar straddles a New
York midnight depends on the zone's offset, which changes twice a year and is
not known here. The predicate allows it; the resampler checks the actual bucket
opens against the source grid and records a note on the report when a source bar
can cross a boundary. A source bar is never split - it is attributed to the
bucket its *open* falls in - so the totals stay conserved either way, and the
note says when the interval is nominal rather than exact.

:func:`can_resample` is the whole rule in one predicate, and
:func:`require_resample` is the same predicate raising the explanation.
"""

from __future__ import annotations

import enum
from typing import TYPE_CHECKING, Final

from aqrp.core.constants import SECONDS_PER_DAY, SECONDS_PER_HOUR, SECONDS_PER_MINUTE
from aqrp.core.errors import ValidationError
from aqrp.domain.timeframe import Timeframe, TimeframeUnit

if TYPE_CHECKING:
    from collections.abc import Iterator

__all__ = [
    "SUPPORTED_TIMEFRAMES",
    "TICK",
    "TimeframeClass",
    "can_resample",
    "classify",
    "coarser_than",
    "fixed_seconds",
    "parse_timeframe",
    "require_resample",
    "supported_names",
]

#: The sentinel timeframe for tick data. One second is its nominal length purely
#: so that it orders below every bar timeframe; nothing divides by it, and
#: :func:`classify` reports it as :attr:`TimeframeClass.TICK` rather than as a
#: one-second bar.
TICK: Final[Timeframe] = Timeframe(value=1, unit=TimeframeUnit.SECOND)

#: Every spelling that resolves to the tick sentinel.
_TICK_NAMES: Final[frozenset[str]] = frozenset({"tick", "ticks", "t", "tk"})


class TimeframeClass(enum.StrEnum):
    """How a timeframe's boundaries are computed."""

    TICK = "tick"
    """An event, not an interval. A source only."""

    FIXED = "fixed"
    """A constant number of seconds; boundaries are epoch arithmetic."""

    CALENDAR = "calendar"
    """A calendar unit; boundaries come from a timezone and a calendar."""

    @property
    def is_aggregatable_target(self) -> bool:
        """Return whether bars of this class can be produced by aggregation."""
        return self is not TimeframeClass.TICK


#: The timeframes the platform ships direct support for, coarsest last. Any
#: other timeframe :class:`~aqrp.domain.timeframe.Timeframe` can parse also
#: works - this list is what the CLI offers and what the benchmarks cover, not a
#: restriction on the engine.
SUPPORTED_TIMEFRAMES: Final[tuple[Timeframe, ...]] = (
    TICK,
    Timeframe(1, TimeframeUnit.SECOND),
    Timeframe(5, TimeframeUnit.SECOND),
    Timeframe(15, TimeframeUnit.SECOND),
    Timeframe(30, TimeframeUnit.SECOND),
    Timeframe(1, TimeframeUnit.MINUTE),
    Timeframe(2, TimeframeUnit.MINUTE),
    Timeframe(3, TimeframeUnit.MINUTE),
    Timeframe(5, TimeframeUnit.MINUTE),
    Timeframe(10, TimeframeUnit.MINUTE),
    Timeframe(15, TimeframeUnit.MINUTE),
    Timeframe(30, TimeframeUnit.MINUTE),
    Timeframe(1, TimeframeUnit.HOUR),
    Timeframe(2, TimeframeUnit.HOUR),
    Timeframe(4, TimeframeUnit.HOUR),
    Timeframe(1, TimeframeUnit.DAY),
    Timeframe(1, TimeframeUnit.WEEK),
    Timeframe(1, TimeframeUnit.MONTH),
)

#: Seconds in the units the fixed class covers, for the nesting check.
_FIXED_UNIT_SECONDS: Final[dict[TimeframeUnit, int]] = {
    TimeframeUnit.SECOND: 1,
    TimeframeUnit.MINUTE: SECONDS_PER_MINUTE,
    TimeframeUnit.HOUR: SECONDS_PER_HOUR,
}

#: Units whose boundaries a calendar decides.
_CALENDAR_UNITS: Final[frozenset[TimeframeUnit]] = frozenset(
    {TimeframeUnit.DAY, TimeframeUnit.WEEK, TimeframeUnit.MONTH}
)


def parse_timeframe(text: str | Timeframe) -> Timeframe:
    """Parse a timeframe, accepting the tick spellings as well.

    Args:
        text: Any spelling :class:`~aqrp.domain.timeframe.Timeframe` accepts,
            plus ``tick``, ``ticks``, ``t`` and ``tk``. A
            :class:`~aqrp.domain.timeframe.Timeframe` passes through unchanged.

    Returns:
        The parsed timeframe; :data:`TICK` for any tick spelling.

    Raises:
        ValidationError: If the text matches no accepted form.

    Example:
        >>> parse_timeframe("M15")
        Timeframe(15m)
        >>> parse_timeframe("tick") is TICK
        True
    """
    if isinstance(text, Timeframe):
        return text
    if text.strip().lower() in _TICK_NAMES:
        return TICK
    return Timeframe.parse(text)


def classify(timeframe: Timeframe) -> TimeframeClass:
    """Return how a timeframe's boundaries are computed.

    Args:
        timeframe: The timeframe.

    Returns:
        Its class. The tick sentinel is recognised by identity, so a genuine
        one-second bar timeframe - which is a different thing - classifies as
        ``FIXED``.

    Example:
        >>> classify(TICK).value
        'tick'
        >>> classify(Timeframe.parse("4h")).value
        'fixed'
        >>> classify(Timeframe.parse("1w")).value
        'calendar'
    """
    if timeframe is TICK:
        return TimeframeClass.TICK
    if timeframe.unit in _CALENDAR_UNITS:
        return TimeframeClass.CALENDAR
    return TimeframeClass.FIXED


def fixed_seconds(timeframe: Timeframe) -> int:
    """Return a fixed timeframe's exact length in seconds.

    Args:
        timeframe: The timeframe.

    Returns:
        The length.

    Raises:
        ValidationError: If the timeframe is not of the fixed class. A day is
            not 86,400 seconds on the two days a year a clock moves, and a
            caller that wanted that number would be building boundaries that are
            an hour wrong twice a year.

    Example:
        >>> fixed_seconds(Timeframe.parse("15m"))
        900
    """
    if classify(timeframe) is not TimeframeClass.FIXED:
        message = "only a fixed-duration timeframe has an exact length in seconds"
        raise ValidationError(
            message,
            context={"timeframe": timeframe.canonical, "class": classify(timeframe).value},
        )
    return timeframe.value * _FIXED_UNIT_SECONDS[timeframe.unit]


def can_resample(source: Timeframe, target: Timeframe) -> bool:
    """Return whether a source timeframe can be aggregated into a target.

    Args:
        source: The timeframe the bars arrive at.
        target: The timeframe wanted.

    Returns:
        ``True`` when the conversion is exact. The four cases:

        * **tick to anything** - always, because ticks have no boundary of their
          own to straddle;
        * **fixed to fixed** - when the target's length is a whole multiple of
          the source's;
        * **fixed to calendar** - when the source divides a day evenly, which
          is what makes its grid line up with midnight. Whether it also lines up
          with a *non-UTC* midnight depends on the zone's offset, which is not
          known here; the resampler checks that at execution and records a note
          on the report when a source bar can straddle a boundary;
        * **calendar to calendar** - only upward, and only between units that
          nest: days into weeks or months, weeks into months. Weeks do not nest
          into months and are refused;
        * **calendar to fixed** - never.

    Example:
        >>> can_resample(Timeframe.parse("15m"), Timeframe.parse("1h"))
        True
        >>> can_resample(Timeframe.parse("7m"), Timeframe.parse("1h"))
        False
        >>> can_resample(Timeframe.parse("1d"), Timeframe.parse("4h"))
        False
        >>> can_resample(TICK, Timeframe.parse("1mo"))
        True
    """
    source_class = classify(source)
    target_class = classify(target)
    if not target_class.is_aggregatable_target:
        return False
    if source_class is TimeframeClass.TICK:
        return True
    if target_class is TimeframeClass.CALENDAR:
        if source_class is TimeframeClass.FIXED:
            return SECONDS_PER_DAY % fixed_seconds(source) == 0
        return _calendar_nests(source, target)
    if source_class is TimeframeClass.CALENDAR:
        return False
    source_seconds = fixed_seconds(source)
    target_seconds = fixed_seconds(target)
    return target_seconds >= source_seconds and target_seconds % source_seconds == 0


def _calendar_nests(source: Timeframe, target: Timeframe) -> bool:
    """Return whether one calendar timeframe nests inside another.

    Args:
        source: The finer calendar timeframe.
        target: The coarser one.

    Returns:
        ``True`` for days into weeks or months and for one month into a whole
        number of months. Weeks into months is ``False``: a month is not a whole
        number of weeks, and aggregating one into the other would put a bar's
        first days in one month and its last in another.
    """
    if source.unit is TimeframeUnit.DAY and target.unit is not TimeframeUnit.DAY:
        return source.value == 1
    if source.unit == target.unit:
        return target.value >= source.value and target.value % source.value == 0
    return False


def require_resample(source: Timeframe, target: Timeframe) -> None:
    """Raise unless a conversion is exact.

    Args:
        source: The timeframe the bars arrive at.
        target: The timeframe wanted.

    Raises:
        ValidationError: If the conversion would produce bars straddling their
            own boundaries. The message says which of the three reasons applies,
            because "cannot resample" without one sends the reader to the source.

    Example:
        >>> require_resample(Timeframe.parse("5m"), Timeframe.parse("1h"))
        >>> require_resample(Timeframe.parse("1h"), Timeframe.parse("5m"))
        Traceback (most recent call last):
        ...
        aqrp.core.errors.ValidationError: cannot resample to a finer timeframe ...
    """
    if can_resample(source, target):
        return

    source_class = classify(source)
    target_class = classify(target)
    context = {
        "source": source.canonical,
        "target": target.canonical,
        "source_class": source_class.value,
        "target_class": target_class.value,
    }
    if target_class is TimeframeClass.TICK:
        message = "ticks cannot be produced by aggregation"
        raise ValidationError(message, context=context)
    if source_class is TimeframeClass.CALENDAR and target_class is TimeframeClass.FIXED:
        message = "cannot resample a calendar timeframe into a fixed one"
        raise ValidationError(message, context=context)
    if source_class is TimeframeClass.CALENDAR:
        message = "these calendar timeframes do not nest"
        raise ValidationError(message, context=context)
    if target_class is TimeframeClass.FIXED and target.seconds < source.seconds:
        message = "cannot resample to a finer timeframe"
        raise ValidationError(message, context=context)
    message = "source timeframe does not divide the target evenly"
    raise ValidationError(message, context=context)


def coarser_than(timeframe: Timeframe) -> Iterator[Timeframe]:
    """Yield every supported timeframe a source can be aggregated into.

    The multi-timeframe primitive: "every timeframe this series can produce"
    without the caller enumerating and filtering.

    Args:
        timeframe: The source timeframe.

    Yields:
        Supported targets in ascending order.

    Example:
        >>> [target.canonical for target in coarser_than(Timeframe.parse("30m"))]
        ['30m', '1h', '2h', '4h', '1d', '1w', '1mo']
    """
    for candidate in SUPPORTED_TIMEFRAMES:
        if candidate is TICK:
            continue
        if can_resample(timeframe, candidate):
            yield candidate


def supported_names() -> tuple[str, ...]:
    """Return the canonical spelling of every shipped timeframe.

    Returns:
        The names, coarsest last, with ``tick`` first.

    Example:
        >>> supported_names()[:4]
        ('tick', '1s', '5s', '15s')
    """
    return ("tick", *(item.canonical for item in SUPPORTED_TIMEFRAMES[1:]))
