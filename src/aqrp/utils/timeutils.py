"""Timestamp and duration handling.

Market data is a timestamped domain, and timestamp handling is where research
platforms quietly go wrong: a naive datetime interpreted as local time shifts
every session boundary, an epoch value in milliseconds parsed as seconds lands
in 1970, a duration written as ``15`` means minutes to one module and seconds
to another.

The rules enforced here:

* every timestamp inside the platform is timezone-aware and in UTC;
* parsing is explicit about its input format and never guesses a timezone;
* durations are written as strings with units (``"15m"``, ``"1h30m"``) at every
  boundary where a human types them.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Final

from aqrp.core.errors import ValidationError

__all__ = [
    "format_duration",
    "format_timestamp",
    "parse_duration",
    "parse_timestamp",
    "to_utc",
    "utc_now",
]

#: Epoch values above this are assumed to be milliseconds rather than seconds.
#: 1e11 seconds is the year 5138, so no plausible second-based timestamp
#: reaches it, while any millisecond timestamp after 1973 exceeds it.
_MILLISECOND_EPOCH_THRESHOLD: Final[float] = 1e11

_DURATION_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>ms|[smhdw])", re.IGNORECASE
)

_UNIT_SECONDS: Final[dict[str, float]] = {
    "ms": 0.001,
    "s": 1.0,
    "m": 60.0,
    "h": 3_600.0,
    "d": 86_400.0,
    "w": 604_800.0,
}


def utc_now() -> datetime:
    """Return the current instant as an aware UTC datetime.

    Prefer injecting a :class:`~aqrp.core.clock.Clock` in components that can
    be simulated. This helper is for code with no clock in scope - CLI entry
    points, log record stamping, one-shot scripts.

    Returns:
        The current UTC instant.
    """
    return datetime.now(tz=UTC)


def to_utc(moment: datetime, *, assume: str | None = None) -> datetime:
    """Normalise a datetime to aware UTC.

    Args:
        moment: The datetime to normalise.
        assume: Timezone to attach when ``moment`` is naive. Must be given
            explicitly - the alternative is guessing, and a guess that is wrong
            by one session shifts every statistic downstream. Only ``"UTC"`` is
            accepted here; other zones are attached at the ingestion adapter
            that knows the venue.

    Returns:
        The instant expressed in UTC.

    Raises:
        ValidationError: If ``moment`` is naive and ``assume`` was not given,
            or if ``assume`` is not ``"UTC"``.
    """
    if moment.tzinfo is not None and moment.tzinfo.utcoffset(moment) is not None:
        return moment.astimezone(UTC)
    if assume is None:
        message = "naive datetime requires an explicit `assume` timezone"
        raise ValidationError(message, context={"value": moment.isoformat()})
    if assume.upper() != "UTC":
        message = "only UTC may be assumed at this boundary"
        raise ValidationError(message, context={"assume": assume})
    return moment.replace(tzinfo=UTC)


def parse_timestamp(value: str | int | float | datetime) -> datetime:
    """Parse a timestamp from any of the forms the platform ingests.

    Accepted forms:

    * a :class:`datetime` (normalised to UTC, must be aware);
    * an ISO-8601 string, with ``Z`` accepted as the UTC designator;
    * a numeric Unix epoch in seconds or milliseconds - the unit is inferred
      from magnitude, since a value above 1e11 cannot be seconds.

    Args:
        value: The timestamp to parse.

    Returns:
        The instant as an aware UTC datetime.

    Raises:
        ValidationError: If the value cannot be parsed or is naive.

    Example:
        >>> parse_timestamp("2026-08-03T14:15:30Z").isoformat()
        '2026-08-03T14:15:30+00:00'
        >>> parse_timestamp(1_754_230_530).isoformat()
        '2025-08-03T14:15:30+00:00'
    """
    if isinstance(value, datetime):
        return to_utc(value)

    if isinstance(value, int | float):
        seconds = float(value)
        if abs(seconds) >= _MILLISECOND_EPOCH_THRESHOLD:
            seconds /= 1000.0
        try:
            return datetime.fromtimestamp(seconds, tz=UTC)
        except (OverflowError, OSError, ValueError) as exc:
            message = "epoch timestamp out of range"
            raise ValidationError(message, context={"value": value}, cause=exc) from exc

    text = value.strip()
    normalised = f"{text[:-1]}+00:00" if text.endswith(("Z", "z")) else text
    try:
        parsed = datetime.fromisoformat(normalised)
    except ValueError as exc:
        message = "unparseable timestamp"
        raise ValidationError(message, context={"value": value}, cause=exc) from exc
    if parsed.tzinfo is None:
        message = "timestamp string has no timezone designator"
        raise ValidationError(message, context={"value": value})
    return parsed.astimezone(UTC)


def format_timestamp(moment: datetime, *, precision: str = "seconds") -> str:
    """Render a timestamp in the platform's canonical form.

    Args:
        moment: The instant to render; must be aware.
        precision: One of ``"seconds"``, ``"milliseconds"`` or
            ``"microseconds"``.

    Returns:
        An ISO-8601 string in UTC, for example
        ``2026-08-03T14:15:30+00:00``.

    Raises:
        ValidationError: If ``moment`` is naive or ``precision`` is unknown.
    """
    if precision not in {"seconds", "milliseconds", "microseconds"}:
        message = "unknown timestamp precision"
        raise ValidationError(message, context={"precision": precision})
    return to_utc(moment).isoformat(timespec=precision)


def parse_duration(value: str | int | float | timedelta) -> timedelta:
    """Parse a duration written with explicit units.

    Args:
        value: A :class:`timedelta` (returned unchanged), a number of seconds,
            or a string composed of ``<number><unit>`` terms where the unit is
            one of ``ms``, ``s``, ``m``, ``h``, ``d``, ``w``. Terms accumulate,
            so ``"1h30m"`` is ninety minutes.

    Returns:
        The parsed duration.

    Raises:
        ValidationError: If the string contains no recognisable term, or
            characters outside the recognised terms - which is what catches a
            typo such as ``"15min"`` before it silently becomes 15 minutes plus
            a discarded ``in``.

    Example:
        >>> parse_duration("1h30m").total_seconds()
        5400.0
        >>> parse_duration("250ms").total_seconds()
        0.25
    """
    if isinstance(value, timedelta):
        return value
    if isinstance(value, int | float):
        return timedelta(seconds=float(value))

    text = value.strip().lower()
    matches = list(_DURATION_PATTERN.finditer(text))
    if not matches:
        message = "unparseable duration"
        raise ValidationError(message, context={"value": value, "units": sorted(_UNIT_SECONDS)})

    consumed = sum(match.end() - match.start() for match in matches)
    if consumed != len(text.replace(" ", "")):
        message = "duration contains unrecognised characters"
        raise ValidationError(message, context={"value": value, "units": sorted(_UNIT_SECONDS)})

    seconds = sum(
        float(match.group("value")) * _UNIT_SECONDS[match.group("unit")] for match in matches
    )
    return timedelta(seconds=seconds)


def format_duration(duration: timedelta | float) -> str:
    """Render a duration for humans.

    Args:
        duration: A :class:`timedelta` or a number of seconds.

    Returns:
        A compact string such as ``"1h30m"``, ``"250ms"`` or ``"0s"``. Sub-second
        durations are rendered in milliseconds because that is the resolution
        at which platform performance is discussed.

    Example:
        >>> format_duration(timedelta(seconds=5400))
        '1h30m'
        >>> format_duration(0.25)
        '250ms'
    """
    total = duration.total_seconds() if isinstance(duration, timedelta) else float(duration)
    sign = "-" if total < 0 else ""
    total = abs(total)

    if total < 1.0:
        return f"{sign}{round(total * 1000)}ms"

    parts: list[str] = []
    remaining = int(total)
    for unit, size in (("w", 604_800), ("d", 86_400), ("h", 3_600), ("m", 60)):
        count, remaining = divmod(remaining, size)
        if count:
            parts.append(f"{count}{unit}")
    if remaining or not parts:
        parts.append(f"{remaining}s")
    return sign + "".join(parts)
