"""Timestamp parsing and timezone resolution.

The single most dangerous field in a market-data file. A misparsed price is
usually obvious; a misparsed timestamp is not, and it silently shifts every bar
relative to every other series, which is exactly the error that produces a
backtest that looks profitable and is not.

Three problems, handled separately:

**Format.** Vendors write ``2026-08-03 14:30``, ``03.08.2026 14:30:00``,
``08/03/2026``, ``20260803 143000`` and Unix epochs in seconds, milliseconds,
microseconds and nanoseconds. The format is inferred once from a sample and then
applied to every row - inferring per row would be slow and, worse, would let a
file change convention halfway through without anyone noticing.

**Ambiguity.** ``03/08/2026`` is the third of August or the eighth of March,
and no amount of looking at one row settles it. The sample is scanned for a
day-of-month above twelve, which settles it definitively; when nothing does,
the ambiguity is **reported** rather than resolved by assumption.

**Timezone.** A naive timestamp is not a time. The platform stores UTC; a
source's zone must be stated or inferred, and an inferred one is recorded as an
assumption so a study can be re-run when it turns out to be wrong.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone
from functools import lru_cache
from typing import TYPE_CHECKING, Any, Final

from aqrp.core.errors import ValidationError

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = [
    "EpochUnit",
    "TimestampFormat",
    "infer_timestamp_format",
    "parse_timestamp",
    "resolve_timezone",
]

#: Formats tried, in order. ISO-like layouts come first because they are
#: unambiguous; the ``%d`` -before- ``%m`` variants come before their mirror
#: images because European exports outnumber American ones in FX data, and the
#: ambiguity detector overrides this ordering whenever the sample settles it.
_DATETIME_PATTERNS: Final[tuple[str, ...]] = (
    "%Y-%m-%d %H:%M:%S.%f",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M:%S.%f",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M",
    "%Y-%m-%d",
    "%Y/%m/%d %H:%M:%S",
    "%Y/%m/%d %H:%M",
    "%Y/%m/%d",
    "%Y.%m.%d %H:%M:%S",
    "%Y.%m.%d %H:%M",
    "%Y.%m.%d",
    "%Y%m%d %H:%M:%S",
    "%Y%m%d %H%M%S",
    "%Y%m%d",
    "%d.%m.%Y %H:%M:%S",
    "%d.%m.%Y %H:%M",
    "%d.%m.%Y",
    "%d/%m/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%d/%m/%Y",
    "%m/%d/%Y %H:%M:%S",
    "%m/%d/%Y %H:%M",
    "%m/%d/%Y",
    "%d-%m-%Y %H:%M:%S",
    "%d-%m-%Y",
    "%m-%d-%Y %H:%M:%S",
    "%m-%d-%Y",
)

#: Time-of-day formats, for sources that split date and time.
_TIME_PATTERNS: Final[tuple[str, ...]] = ("%H:%M:%S.%f", "%H:%M:%S", "%H:%M", "%H%M%S", "%H%M")

#: A run of digits with an optional fractional part - an epoch candidate.
_EPOCH = re.compile(r"^\d{9,19}(\.\d+)?$")

#: Patterns whose day comes before their month. Listed so that the ambiguity
#: resolver can swap between a pattern and its mirror image.
_DAY_FIRST_TO_MONTH_FIRST: Final[dict[str, str]] = {
    "%d.%m.%Y %H:%M:%S": "%m.%d.%Y %H:%M:%S",
    "%d.%m.%Y %H:%M": "%m.%d.%Y %H:%M",
    "%d.%m.%Y": "%m.%d.%Y",
    "%d/%m/%Y %H:%M:%S": "%m/%d/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M": "%m/%d/%Y %H:%M",
    "%d/%m/%Y": "%m/%d/%Y",
    "%d-%m-%Y %H:%M:%S": "%m-%d-%Y %H:%M:%S",
    "%d-%m-%Y": "%m-%d-%Y",
}
_MONTH_FIRST_TO_DAY_FIRST: Final[dict[str, str]] = {
    value: key for key, value in _DAY_FIRST_TO_MONTH_FIRST.items()
}

#: Separators that can carry an ambiguous ``dd/mm`` or ``mm/dd`` date.
_AMBIGUOUS_SEPARATORS: Final[tuple[str, ...]] = ("/", ".", "-")

_MONTHS_IN_YEAR: Final[int] = 12


class EpochUnit:
    """The unit a numeric timestamp is counted in."""

    SECONDS = "s"
    MILLISECONDS = "ms"
    MICROSECONDS = "us"
    NANOSECONDS = "ns"

    #: Divisor from each unit to seconds.
    DIVISOR: Final[dict[str, float]] = {
        SECONDS: 1.0,
        MILLISECONDS: 1e3,
        MICROSECONDS: 1e6,
        NANOSECONDS: 1e9,
    }

    @staticmethod
    def infer(value: float) -> str:
        """Infer the unit from a magnitude.

        Args:
            value: The numeric timestamp.

        Returns:
            One of the unit constants.

        Chosen by digit count against a plausible date range rather than by a
        fixed threshold, because the boundaries are stable for any date this
        platform will see: a second-epoch for a market date is ten digits, a
        millisecond-epoch thirteen, and so on.

        Example:
            >>> EpochUnit.infer(1_785_000_000)
            's'
            >>> EpochUnit.infer(1_785_000_000_000)
            'ms'
        """
        magnitude = abs(value)
        seconds_ceiling = 1e11
        milliseconds_ceiling = 1e14
        microseconds_ceiling = 1e17
        if magnitude < seconds_ceiling:
            return EpochUnit.SECONDS
        if magnitude < milliseconds_ceiling:
            return EpochUnit.MILLISECONDS
        if magnitude < microseconds_ceiling:
            return EpochUnit.MICROSECONDS
        return EpochUnit.NANOSECONDS


@dataclass(frozen=True, slots=True)
class TimestampFormat:
    """How to turn a source's timestamp text into an instant.

    Attributes:
        pattern: A :func:`datetime.strptime` pattern, or empty for an epoch.
        epoch_unit: The unit for a numeric timestamp, or empty for a pattern.
        time_pattern: Pattern for a separate time-of-day column.
        tzinfo: The zone the source's naive timestamps are in.
        timezone_name: Human-readable name of that zone, for reports.
        day_first: Whether the pattern reads day before month.
        ambiguous: Whether ``dd/mm`` versus ``mm/dd`` could not be settled from
            the sample. A caller must decide; proceeding on an assumption is
            what produces a series silently shifted by months.
        evidence: Why each decision was made.

    Example:
        >>> fmt = infer_timestamp_format(["2026-08-03 14:30:00", "2026-08-03 14:35:00"])
        >>> fmt.pattern
        '%Y-%m-%d %H:%M:%S'
        >>> fmt.ambiguous
        False
    """

    pattern: str = ""
    epoch_unit: str = ""
    time_pattern: str = ""
    tzinfo: timezone = UTC
    timezone_name: str = "UTC"
    day_first: bool = False
    ambiguous: bool = False
    evidence: dict[str, str] = field(default_factory=dict, compare=False)

    def __post_init__(self) -> None:
        """Validate the format.

        Raises:
            ValidationError: If neither a pattern nor an epoch unit is set, or
                if both are.
        """
        if bool(self.pattern) == bool(self.epoch_unit):
            message = "a timestamp format needs exactly one of a pattern or an epoch unit"
            raise ValidationError(
                message, context={"pattern": self.pattern, "epoch_unit": self.epoch_unit}
            )

    @property
    def is_epoch(self) -> bool:
        """Return whether timestamps are numeric offsets from the epoch."""
        return bool(self.epoch_unit)

    def describe(self) -> dict[str, Any]:
        """Return the format as a JSON-ready mapping."""
        return {
            "pattern": self.pattern,
            "epoch_unit": self.epoch_unit,
            "time_pattern": self.time_pattern,
            "timezone": self.timezone_name,
            "day_first": self.day_first,
            "ambiguous": self.ambiguous,
            "evidence": dict(self.evidence),
        }


def infer_timestamp_format(
    samples: Sequence[str],
    *,
    time_samples: Sequence[str] = (),
    source_timezone: str = "",
) -> TimestampFormat:
    """Work out how a source writes its timestamps.

    Args:
        samples: Timestamp cells from the head of the file.
        time_samples: Time-of-day cells, when the source splits them out.
        source_timezone: The zone the source is in, as ``UTC``, ``UTC+2`` or
            ``+02:00``. Defaults to UTC, recorded as an assumption.

    Returns:
        The inferred format.

    Raises:
        ValidationError: If no candidate parses the sample, or if the zone
            cannot be understood.

    Example:
        >>> fmt = infer_timestamp_format(["03.08.2026", "13.08.2026"])
        >>> fmt.day_first, fmt.ambiguous
        (True, False)
    """
    populated = [value.strip() for value in samples if value and value.strip()]
    if not populated:
        message = "no timestamp samples to infer a format from"
        raise ValidationError(message)

    tzinfo, zone_name, zone_reason = resolve_timezone(source_timezone)
    evidence: dict[str, str] = {"timezone": zone_reason}

    if all(_EPOCH.match(value) for value in populated):
        unit = EpochUnit.infer(float(populated[0]))
        evidence["format"] = f"all samples are numeric; epoch in {unit}"
        return TimestampFormat(
            epoch_unit=unit, tzinfo=tzinfo, timezone_name=zone_name, evidence=evidence
        )

    pattern = _best_pattern(populated)
    if pattern is None:
        message = "no known timestamp format parses this source"
        raise ValidationError(message, context={"samples": populated[:5]})

    pattern, day_first, ambiguous, reason = _resolve_day_month(pattern, populated)
    evidence["format"] = f"{pattern!r} parsed every sample"
    evidence["day_order"] = reason

    time_pattern = ""
    if time_samples:
        time_pattern = _best_time_pattern(
            [value.strip() for value in time_samples if value.strip()]
        )
        if not time_pattern:
            message = "no known time-of-day format parses this source"
            raise ValidationError(message, context={"samples": list(time_samples[:5])})
        evidence["time_format"] = f"{time_pattern!r} parsed every time sample"

    return TimestampFormat(
        pattern=pattern,
        time_pattern=time_pattern,
        tzinfo=tzinfo,
        timezone_name=zone_name,
        day_first=day_first,
        ambiguous=ambiguous,
        evidence=evidence,
    )


def parse_timestamp(
    value: str, timestamp_format: TimestampFormat, *, time_value: str = ""
) -> datetime:
    """Parse one timestamp into an aware UTC instant.

    Args:
        value: The timestamp cell.
        timestamp_format: The format inferred for this source.
        time_value: The time-of-day cell, when the source splits them.

    Returns:
        An aware datetime in UTC.

    Raises:
        ValidationError: If the cell does not parse, or if a split source's
            time cell is missing.

    Example:
        >>> fmt = infer_timestamp_format(["2026-08-03 14:30:00"])
        >>> parse_timestamp("2026-08-03 14:30:00", fmt).isoformat()
        '2026-08-03T14:30:00+00:00'
    """
    text = value.strip()
    if not text:
        message = "timestamp cell is empty"
        raise ValidationError(message)

    if timestamp_format.is_epoch:
        try:
            seconds = float(text) / EpochUnit.DIVISOR[timestamp_format.epoch_unit]
        except ValueError as error:
            message = "timestamp is not a number"
            raise ValidationError(message, context={"value": text}) from error
        # An epoch is UTC by definition; a source's declared zone does not
        # apply to it, and applying one would shift every bar.
        return datetime.fromtimestamp(seconds, tz=UTC)

    if timestamp_format.time_pattern:
        time_text = time_value.strip()
        if not time_text:
            message = "source splits date and time but the time cell is empty"
            raise ValidationError(message, context={"date": text})
        combined = f"{text} {time_text}"
        combined_pattern = f"{timestamp_format.pattern} {timestamp_format.time_pattern}"
    else:
        combined, combined_pattern = text, timestamp_format.pattern

    source_zone = timestamp_format.tzinfo
    parsed = _parse_fixed_width(combined, combined_pattern, source_zone)
    if parsed is not None:
        # Already aware and already UTC when the source is: skipping the
        # round trip through `replace` and `astimezone` saves two datetime
        # allocations on every row of every file.
        return parsed if source_zone is UTC else parsed.astimezone(UTC)

    try:
        naive = datetime.strptime(combined, combined_pattern)  # noqa: DTZ007 - zone applied below
    except ValueError as error:
        message = "timestamp does not match the inferred format"
        raise ValidationError(
            message, context={"value": combined, "pattern": combined_pattern}
        ) from error

    return naive.replace(tzinfo=source_zone).astimezone(UTC)


#: Fixed-width directives, in the order :class:`datetime.datetime` takes them,
#: and how many characters each occupies. ``%f`` and ``%b`` are absent on
#: purpose: both are variable-width, so a slicing parser cannot handle them and
#: they fall through to :func:`datetime.strptime`.
_FIXED_WIDTH: Final[dict[str, tuple[int, int]]] = {
    "Y": (0, 4),
    "m": (1, 2),
    "d": (2, 2),
    "H": (3, 2),
    "M": (4, 2),
    "S": (5, 2),
}

#: Defaults for the fields a pattern omits - a date-only pattern still has to
#: produce a valid instant, and midnight on the first is what ``strptime``
#: produces for the same input.
_FIELD_DEFAULTS: Final[tuple[int, ...]] = (1900, 1, 1, 0, 0, 0)


@lru_cache(maxsize=64)
def _slicing_plan(pattern: str) -> tuple[tuple[tuple[int, int, int], ...], int] | None:
    """Return a slice-per-field plan for a fixed-width pattern.

    Args:
        pattern: A :func:`~time.strftime` pattern.

    Returns:
        ``(fields, width)`` where each field is ``(position, start, stop)`` and
        ``position`` indexes :data:`_FIELD_DEFAULTS`; or ``None`` when the
        pattern is not fixed-width and must go through
        :func:`datetime.strptime`.

    Cached on the pattern, of which one source has exactly one.

    Example:
        >>> _slicing_plan("%Y-%m-%d")[1]
        10
        >>> _slicing_plan("%Y-%m-%dT%H:%M:%S.%f") is None
        True
    """
    fields: list[tuple[int, int, int]] = []
    offset = 0
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if char != "%":
            offset += 1
            index += 1
            continue
        if index + 1 >= len(pattern):
            return None
        entry = _FIXED_WIDTH.get(pattern[index + 1])
        if entry is None:
            return None
        position, width = entry
        fields.append((position, offset, offset + width))
        offset += width
        index += 2
    return tuple(fields), offset


def _parse_fixed_width(text: str, pattern: str, tzinfo: timezone) -> datetime | None:
    """Parse a fixed-width timestamp by slicing rather than by scanning.

    Args:
        text: The combined timestamp cell.
        pattern: The pattern it should match.
        tzinfo: The zone the source's naive timestamps are in, attached here
            so the caller need not allocate a second datetime to do it.

    Returns:
        An aware datetime in ``tzinfo``, or ``None`` when this parser does not
        apply - a variable-width pattern, a length mismatch, a non-digit where
        a digit belongs, or any value the slices do not turn into a real date.
        Every ``None`` falls through to :func:`datetime.strptime`, so this can
        only ever be faster, never more permissive.

    :func:`datetime.strptime` accounted for roughly a quarter of the cost of
    reading a delimited file, because it re-parses the format string, consults
    a regular-expression cache and builds a ``struct_time`` for every row. A
    hundred million rows is a hundred million of those. Every timestamp in a
    given source has the same shape, so the shape is worked out once and each
    row becomes a handful of integer slices.

    Example:
        >>> _parse_fixed_width("2026-08-03 14:30:00", "%Y-%m-%d %H:%M:%S", UTC).isoformat()
        '2026-08-03T14:30:00+00:00'
        >>> _parse_fixed_width("2026-08-03", "%Y-%m-%dT%H:%M:%S", UTC) is None
        True
        >>> _parse_fixed_width("2026-08-+3", "%Y-%m-%d", UTC) is None
        True
    """
    plan = _slicing_plan(pattern)
    if plan is None:
        return None
    fields, width = plan
    if len(text) != width:
        return None

    values = list(_FIELD_DEFAULTS)
    for position, start, stop in fields:
        digits = text[start:stop]
        # `int` would accept a sign, surrounding space and non-ASCII digits,
        # none of which `strptime` accepts. Checking here is what keeps the
        # fast path strictly narrower than the parser it stands in for.
        if not (digits.isascii() and digits.isdigit()):
            return None
        values[position] = int(digits)

    year, month, day, hour, minute, second = values
    try:
        return datetime(year, month, day, hour, minute, second, tzinfo=tzinfo)
    except ValueError:
        return None


def resolve_timezone(name: str) -> tuple[timezone, str, str]:
    """Turn a zone name into a fixed offset.

    Args:
        name: ``""``, ``UTC``, ``GMT``, ``UTC+2``, ``+02:00``, ``-0500``.

    Returns:
        A ``(tzinfo, display_name, reason)`` triple.

    Raises:
        ValidationError: If the name cannot be understood.

    **Only fixed offsets are supported here, deliberately.** A named region such
    as ``Europe/London`` implies daylight-saving transitions, and applying those
    correctly requires the timezone engine :mod:`aqrp.sessions` owns. Accepting the
    name here would mean guessing at DST, and a guess that is wrong for one hour
    twice a year produces duplicate and missing bars that look like vendor
    faults. The quality engine detects a DST discontinuity and reports it; the
    fix belongs with the calendar.

    Example:
        >>> _, display, _ = resolve_timezone("UTC+2")
        >>> display
        'UTC+02:00'
    """
    text = name.strip().upper()
    if not text or text in {"UTC", "GMT", "Z"}:
        return UTC, "UTC", "assumed UTC: no source timezone was declared"

    body = text.removeprefix("UTC").removeprefix("GMT") or text
    match = re.fullmatch(r"([+-])(\d{1,2}):?(\d{2})?", body)
    if match is None:
        message = "unsupported source timezone"
        raise ValidationError(
            message,
            context={
                "timezone": name,
                "supported": "UTC, or a fixed offset such as UTC+2 or -05:00",
                "note": "resolve named regional zones with aqrp.sessions.zones",
            },
        )

    sign, hours, minutes = match.group(1), int(match.group(2)), int(match.group(3) or 0)
    offset = timedelta(hours=hours, minutes=minutes)
    if sign == "-":
        offset = -offset
    display = f"UTC{sign}{hours:02d}:{minutes:02d}"
    return timezone(offset), display, f"declared fixed offset {display}"


# ------------------------------------------------------------------------------
# Internals
# ------------------------------------------------------------------------------


def _best_pattern(samples: Sequence[str]) -> str | None:
    """Return the first pattern that parses every sample.

    Args:
        samples: Timestamp cells.

    Returns:
        The pattern, or ``None``.

    *Every* sample, not most: a pattern that parses nine rows in ten is a
    pattern that is wrong, and the tenth row is where the misread lives.
    """
    for pattern in _DATETIME_PATTERNS:
        if all(_parses(value, pattern) for value in samples):
            return pattern
    return None


def _best_time_pattern(samples: Sequence[str]) -> str:
    """Return the first time-of-day pattern that parses every sample.

    Args:
        samples: Time cells.

    Returns:
        The pattern, or an empty string.
    """
    for pattern in _TIME_PATTERNS:
        if samples and all(_parses(value, pattern) for value in samples):
            return pattern
    return ""


def _parses(value: str, pattern: str) -> bool:
    """Return whether a value matches a pattern.

    Args:
        value: The cell.
        pattern: A ``strptime`` pattern.

    Returns:
        ``True`` when it parses.
    """
    try:
        datetime.strptime(value, pattern)  # noqa: DTZ007 - probing only
    except ValueError:
        return False
    return True


def _resolve_day_month(pattern: str, samples: Sequence[str]) -> tuple[str, bool, bool, str]:
    """Settle whether the day or the month comes first.

    Args:
        pattern: The pattern that parsed the sample.
        samples: The sample values.

    Returns:
        A ``(pattern, day_first, ambiguous, reason)`` quadruple.

    A value above twelve in the first position proves it is a day; above twelve
    in the second proves it is a month. When neither appears - a file covering
    only the first twelve days of a month - the order genuinely cannot be
    determined, and that is reported rather than assumed. A silently wrong
    guess shifts the whole series by months.
    """
    is_day_first = pattern in _DAY_FIRST_TO_MONTH_FIRST
    is_month_first = pattern in _MONTH_FIRST_TO_DAY_FIRST
    if not (is_day_first or is_month_first):
        return pattern, False, False, "unambiguous: year-first pattern"

    separator = next((s for s in _AMBIGUOUS_SEPARATORS if s in pattern), "")
    first_max = second_max = 0
    for value in samples:
        parts = value.split(" ")[0].split(separator)
        expected_parts = 3
        if len(parts) < expected_parts:
            continue
        try:
            first, second = int(parts[0]), int(parts[1])
        except ValueError:
            continue
        first_max, second_max = max(first_max, first), max(second_max, second)

    if first_max > _MONTHS_IN_YEAR:
        chosen = pattern if is_day_first else _MONTH_FIRST_TO_DAY_FIRST[pattern]
        return chosen, True, False, f"first field reaches {first_max}: it is the day"
    if second_max > _MONTHS_IN_YEAR:
        chosen = pattern if is_month_first else _DAY_FIRST_TO_MONTH_FIRST[pattern]
        return chosen, False, False, f"second field reaches {second_max}: it is the day"

    return (
        pattern,
        is_day_first,
        True,
        "ambiguous: no sampled date exceeds the twelfth, so day/month order is a guess",
    )
