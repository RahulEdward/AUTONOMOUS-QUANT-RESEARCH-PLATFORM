"""Timezones, offsets and daylight saving.

The layer everything else in this package stands on. A trading session is a rule
expressed in *local* time - "London opens at 08:00" - and a bar carries a UTC
instant. Turning one into the other is the whole problem, and it is a problem
because the mapping is not a constant: it changes twice a year, on dates that
differ by jurisdiction, and the change is not always one hour.

Four reference frames are recognised, and code that mixes them silently is the
single most common source of a session boundary that is right for ten months of
the year:

:attr:`TimeReference.UTC`
    The platform's storage and comparison frame. Every :class:`~datetime.datetime`
    that crosses a module boundary is in this frame.
:attr:`TimeReference.LOCAL`
    The researcher's wall clock. Only ever used for display.
:attr:`TimeReference.BROKER`
    The clock a broker stamps its bars with. MetaTrader servers commonly run on
    an EET-like clock that follows European daylight saving but is not any IANA
    region, which is why a fixed offset such as ``UTC+2`` is accepted here as
    well as a region name.
:attr:`TimeReference.EXCHANGE`
    The venue's own clock, which is what its published trading hours are quoted
    in.

Two local times are not instants, and both are handled explicitly rather than
by whatever the standard library happens to do:

*Nonexistent* times fall in the hour a spring-forward skips. ``02:30`` on the
US spring-forward Sunday never occurs. Constructing it yields a datetime that
does not round-trip through UTC.

*Ambiguous* times fall in the hour an autumn fall-back repeats. ``01:30``
occurs twice, an hour apart, and only :pep:`495`'s ``fold`` attribute
distinguishes them.

A session rule that lands on either must say which it means. Guessing produces a
session whose open is an hour wrong on one day a year, which is indistinguishable
from a vendor fault and is found, if ever, by accident.
"""

from __future__ import annotations

import datetime as dt
import enum
import functools
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from aqrp.core.clock import ensure_utc
from aqrp.core.errors import ValidationError

if TYPE_CHECKING:
    from collections.abc import Iterator
    from datetime import date, time, tzinfo

__all__ = [
    "AmbiguityPolicy",
    "DstTransition",
    "NonexistentPolicy",
    "TimeReference",
    "TimeZoneContext",
    "TransitionKind",
    "combine",
    "dst_transitions",
    "is_dst",
    "localise",
    "next_dst_transition",
    "resolve_zone",
    "utc_offset",
]

#: ``UTC+2``, ``GMT-5``, ``UTC+05:30``, ``+03:00`` - a fixed offset from UTC.
#: Accepted alongside IANA names because broker clocks are frequently quoted
#: this way and are not any region.
_OFFSET_FORM: Final[re.Pattern[str]] = re.compile(
    r"^(?:UTC|GMT)?(?P<sign>[+-])(?P<hours>\d{1,2})(?::?(?P<minutes>\d{2}))?$",
    re.IGNORECASE,
)

#: The widest offset any jurisdiction has ever used, in hours. UTC+14 (Line
#: Islands) and UTC-12 are the real extremes; the check exists to reject a typo
#: such as ``UTC+130`` rather than to police geography.
_MAX_OFFSET_HOURS: Final[int] = 14

#: Minutes in an hour, named so the offset arithmetic below reads as arithmetic
#: rather than as a magic number.
_MINUTES_PER_HOUR: Final[int] = 60

#: Resolution a daylight-saving transition is located to. Every transition in
#: the IANA database occurs on a whole minute, so a finer search buys nothing.
_TRANSITION_RESOLUTION: Final[timedelta] = timedelta(minutes=1)

#: Days scanned either side of a year when looking for its transitions, so a
#: transition on 1 January is not missed by an off-by-one at the boundary.
_SCAN_MARGIN_DAYS: Final[int] = 1


class TimeReference(enum.StrEnum):
    """Which clock a wall-clock time is expressed against."""

    UTC = "utc"
    """The platform's storage and comparison frame."""

    LOCAL = "local"
    """The researcher's own wall clock. Display only."""

    BROKER = "broker"
    """The clock the data vendor or broker stamps its bars with."""

    EXCHANGE = "exchange"
    """The venue's clock, in which its published hours are quoted."""


class TransitionKind(enum.StrEnum):
    """Which way a daylight-saving transition moves the clock."""

    SPRING_FORWARD = "spring_forward"
    """The clock jumps ahead; a span of local time never occurs."""

    FALL_BACK = "fall_back"
    """The clock jumps back; a span of local time occurs twice."""


class AmbiguityPolicy(enum.StrEnum):
    """How to read a local time that occurs twice on a fall-back day."""

    EARLIER = "earlier"
    """Take the first occurrence - before the clock went back."""

    LATER = "later"
    """Take the second occurrence - after the clock went back."""

    RAISE = "raise"
    """Refuse. For rules where either reading would be a fabrication."""


class NonexistentPolicy(enum.StrEnum):
    """How to read a local time that never occurs on a spring-forward day."""

    SHIFT_FORWARD = "shift_forward"
    """Move the wall clock forward by the width of the gap - the usual reading
    for a session open, since the venue opens once the skipped hour has
    passed."""

    SHIFT_BACKWARD = "shift_backward"
    """Move the wall clock back by the width of the gap - the usual reading for
    a session close, since a close cannot be later than the day it belongs
    to."""

    RAISE = "raise"
    """Refuse."""


@dataclass(frozen=True, slots=True)
class DstTransition:
    """One clock change in one zone.

    Attributes:
        zone: The IANA zone name the change belongs to.
        at: The UTC instant the new offset takes effect.
        before: The UTC offset in force immediately before.
        after: The UTC offset in force from ``at`` onward.

    Example:
        >>> spring = next(
        ...     t
        ...     for t in dst_transitions("America/New_York", 2026)
        ...     if t.kind is TransitionKind.SPRING_FORWARD
        ... )
        >>> spring.at.date().isoformat()
        '2026-03-08'
        >>> spring.shift
        datetime.timedelta(seconds=3600)
    """

    zone: str
    at: datetime
    before: timedelta
    after: timedelta

    @property
    def shift(self) -> timedelta:
        """Return how far the clock moved; positive when it moved ahead."""
        return self.after - self.before

    @property
    def kind(self) -> TransitionKind:
        """Return whether the clock jumped forward or back."""
        return (
            TransitionKind.SPRING_FORWARD if self.shift > timedelta(0) else TransitionKind.FALL_BACK
        )

    @property
    def gap(self) -> timedelta:
        """Return the length of local time skipped, zero on a fall-back."""
        return max(self.shift, timedelta(0))

    @property
    def repeated(self) -> timedelta:
        """Return the length of local time repeated, zero on a spring-forward."""
        return max(-self.shift, timedelta(0))

    def describe(self) -> dict[str, str]:
        """Return the transition as a JSON-ready mapping.

        Returns:
            Zone, instant, kind and the two offsets, all as strings.
        """
        return {
            "zone": self.zone,
            "at": self.at.isoformat(),
            "kind": self.kind.value,
            "before": _format_offset(self.before),
            "after": _format_offset(self.after),
        }


@functools.lru_cache(maxsize=256)
def resolve_zone(name: str) -> tzinfo:
    """Resolve a zone specification to a :class:`~datetime.tzinfo`.

    Args:
        name: An IANA region name (``Europe/London``), the literal ``UTC``, or
            a fixed offset written ``UTC+2``, ``GMT-5``, ``UTC+05:30`` or
            ``+03:00``.

    Returns:
        The resolved zone. Fixed offsets return a
        :class:`~datetime.timezone`, region names a
        :class:`~zoneinfo.ZoneInfo`.

    Raises:
        ValidationError: If the specification is empty, is not a known region
            and is not a well-formed offset. Falling back to UTC here would
            shift every session this zone defines, silently.

    Example:
        >>> resolve_zone("UTC+2").utcoffset(None)
        datetime.timedelta(seconds=7200)
        >>> resolve_zone("Europe/London").key
        'Europe/London'
    """
    candidate = name.strip()
    if not candidate:
        message = "timezone specification must not be empty"
        raise ValidationError(message, context={"timezone": name})

    if candidate.upper() in {"UTC", "GMT", "Z"}:
        return UTC

    offset = _OFFSET_FORM.match(candidate)
    if offset:
        return _fixed_offset(candidate, offset)

    try:
        return ZoneInfo(candidate)
    except (ZoneInfoNotFoundError, ValueError) as error:
        message = "unknown timezone"
        raise ValidationError(
            message,
            context={"timezone": name, "accepted": ["IANA region name", "UTC", "UTC+2", "-05:30"]},
            cause=error,
        ) from error


def _fixed_offset(candidate: str, match: re.Match[str]) -> tzinfo:
    """Build a fixed-offset zone from a parsed offset specification.

    Args:
        candidate: The original text, for error context.
        match: The successful match of :data:`_OFFSET_FORM`.

    Returns:
        A :class:`~datetime.timezone` at the stated offset.

    Raises:
        ValidationError: If the offset is outside the range any jurisdiction
            uses, which in practice means a typo.
    """
    hours = int(match.group("hours"))
    minutes = int(match.group("minutes") or 0)
    if hours > _MAX_OFFSET_HOURS or minutes >= _MINUTES_PER_HOUR:
        message = "UTC offset out of range"
        raise ValidationError(
            message, context={"timezone": candidate, "limit": f"±{_MAX_OFFSET_HOURS}:00"}
        )
    magnitude = timedelta(hours=hours, minutes=minutes)
    return dt.timezone(-magnitude if match.group("sign") == "-" else magnitude)


def utc_offset(zone: str | tzinfo, moment: datetime) -> timedelta:
    """Return the UTC offset in force in a zone at an instant.

    Args:
        zone: Zone specification or resolved zone.
        moment: The instant; must be timezone-aware.

    Returns:
        The offset, positive east of Greenwich.

    Raises:
        ValidationError: If ``moment`` is naive.

    Example:
        >>> from datetime import UTC, datetime
        >>> utc_offset("Europe/London", datetime(2026, 1, 15, tzinfo=UTC))
        datetime.timedelta(0)
        >>> utc_offset("Europe/London", datetime(2026, 7, 15, tzinfo=UTC))
        datetime.timedelta(seconds=3600)
    """
    resolved = zone if not isinstance(zone, str) else resolve_zone(zone)
    offset = ensure_utc(moment).astimezone(resolved).utcoffset()
    return offset if offset is not None else timedelta(0)


def is_dst(zone: str | tzinfo, moment: datetime) -> bool:
    """Return whether daylight saving is in force in a zone at an instant.

    Args:
        zone: Zone specification or resolved zone.
        moment: The instant; must be timezone-aware.

    Returns:
        ``True`` when the zone's summer-time adjustment is non-zero. Always
        ``False`` for a fixed offset, which by construction has none.

    Raises:
        ValidationError: If ``moment`` is naive.
    """
    resolved = zone if not isinstance(zone, str) else resolve_zone(zone)
    saving = ensure_utc(moment).astimezone(resolved).dst()
    return saving is not None and saving != timedelta(0)


def dst_transitions(zone: str | tzinfo, year: int) -> tuple[DstTransition, ...]:
    """Return every clock change a zone makes in a calendar year.

    The IANA database does not expose its transition table through the standard
    library, so the year is scanned. The scan is by day first and then bisected
    within the day that changed, which costs about four hundred offset lookups
    per year rather than the half million an exhaustive minute-by-minute scan
    would need.

    Args:
        zone: Zone specification or resolved zone.
        year: The calendar year, interpreted in UTC.

    Returns:
        The transitions in chronological order. Empty for a zone that does not
        observe daylight saving, and for every fixed offset.

    Example:
        >>> [t.kind.value for t in dst_transitions("Europe/London", 2026)]
        ['spring_forward', 'fall_back']
        >>> dst_transitions("Asia/Tokyo", 2026)
        ()
    """
    resolved = zone if not isinstance(zone, str) else resolve_zone(zone)
    name = zone if isinstance(zone, str) else str(getattr(zone, "key", zone))
    start = datetime(year, 1, 1, tzinfo=UTC) - timedelta(days=_SCAN_MARGIN_DAYS)
    end = datetime(year + 1, 1, 1, tzinfo=UTC) + timedelta(days=_SCAN_MARGIN_DAYS)

    found: list[DstTransition] = []
    for lower, upper in _changed_days(resolved, start, end):
        instant = _bisect_transition(resolved, lower, upper)
        if instant.year != year:
            continue
        found.append(
            DstTransition(
                zone=name,
                at=instant,
                before=utc_offset(resolved, instant - _TRANSITION_RESOLUTION),
                after=utc_offset(resolved, instant),
            )
        )
    return tuple(found)


def next_dst_transition(zone: str | tzinfo, after: datetime) -> DstTransition | None:
    """Return the first clock change a zone makes after an instant.

    Args:
        zone: Zone specification or resolved zone.
        after: The instant to search from; must be timezone-aware.

    Returns:
        The transition, or ``None`` when the zone makes none in the following
        two calendar years - which is the honest answer for a zone that does
        not observe daylight saving, rather than a search that never ends.

    Raises:
        ValidationError: If ``after`` is naive.
    """
    instant = ensure_utc(after)
    for year in (instant.year, instant.year + 1, instant.year + 2):
        for transition in dst_transitions(zone, year):
            if transition.at > instant:
                return transition
    return None


def localise(
    naive: datetime,
    zone: str | tzinfo,
    *,
    ambiguity: AmbiguityPolicy = AmbiguityPolicy.EARLIER,
    nonexistent: NonexistentPolicy = NonexistentPolicy.SHIFT_FORWARD,
) -> datetime:
    """Attach a zone to a wall-clock time, resolving the two ill-defined cases.

    Args:
        naive: The wall-clock time, without a timezone.
        zone: Zone specification or resolved zone.
        ambiguity: How to read a time that occurs twice on a fall-back day.
        nonexistent: How to read a time that never occurs on a spring-forward
            day.

    Returns:
        An aware datetime in ``zone``. For a nonexistent time under a shifting
        policy the returned *wall clock* is not the one asked for, because none
        such exists; the returned instant is the nearest one that does.

    Raises:
        ValidationError: If ``naive`` already carries a timezone, or if the
            time is ambiguous or nonexistent and the policy is ``RAISE``.

    Example:
        >>> from datetime import UTC, datetime
        >>> # 02:30 on the US spring-forward Sunday never occurs.
        >>> moment = localise(datetime(2026, 3, 8, 2, 30), "America/New_York")
        >>> moment.isoformat()
        '2026-03-08T03:30:00-04:00'
        >>> # 01:30 on the fall-back Sunday occurs twice. Compared in UTC,
        >>> # because subtracting two datetimes in one zone ignores the fold.
        >>> early = localise(datetime(2026, 11, 1, 1, 30), "America/New_York")
        >>> late = localise(
        ...     datetime(2026, 11, 1, 1, 30),
        ...     "America/New_York",
        ...     ambiguity=AmbiguityPolicy.LATER,
        ... )
        >>> late.astimezone(UTC) - early.astimezone(UTC)
        datetime.timedelta(seconds=3600)
    """
    if naive.tzinfo is not None:
        message = "localise expects a wall-clock time without a timezone"
        raise ValidationError(message, context={"value": naive.isoformat()})

    resolved = zone if not isinstance(zone, str) else resolve_zone(zone)
    first = naive.replace(tzinfo=resolved, fold=0)
    second = naive.replace(tzinfo=resolved, fold=1)

    # Under PEP 495 both an ambiguous and a nonexistent local time have
    # different offsets between the two folds, so the offsets alone do not
    # separate them. What does is the round trip: an ambiguous time maps to two
    # real instants and survives it, a nonexistent time does not.
    if first.utcoffset() == second.utcoffset():
        return first
    if first.astimezone(UTC).astimezone(resolved).replace(tzinfo=None) == naive:
        return _resolve_ambiguous(naive, first, second, ambiguity)
    return _resolve_nonexistent(naive, first, second, resolved, nonexistent)


def _resolve_ambiguous(
    naive: datetime, first: datetime, second: datetime, policy: AmbiguityPolicy
) -> datetime:
    """Choose between the two instants an ambiguous wall-clock time denotes.

    Args:
        naive: The original wall-clock time, for error context.
        first: The reading before the clock went back.
        second: The reading after the clock went back.
        policy: Which to take.

    Returns:
        The chosen instant.

    Raises:
        ValidationError: If the policy is ``RAISE``.
    """
    if policy is AmbiguityPolicy.EARLIER:
        return first
    if policy is AmbiguityPolicy.LATER:
        return second
    message = "local time is ambiguous; it occurs twice on this date"
    raise ValidationError(
        message,
        context={
            "value": naive.isoformat(),
            "earlier": first.isoformat(),
            "later": second.isoformat(),
        },
    )


def _resolve_nonexistent(
    naive: datetime,
    before: datetime,
    after: datetime,
    zone: tzinfo,
    policy: NonexistentPolicy,
) -> datetime:
    """Choose an instant for a wall-clock time a spring-forward skipped.

    Args:
        naive: The original wall-clock time, for error context.
        before: The reading under the pre-transition offset.
        after: The reading under the post-transition offset.
        zone: The resolved zone.
        policy: Which direction to move, or whether to refuse.

    Returns:
        The wall-clock time moved by the width of the gap, in the requested
        direction. Symmetric rather than "the nearest instant that exists",
        because a session open shifted to the first surviving instant and a
        session close shifted to the last one would silently change the
        session's length on one day a year; moving both by the gap preserves it.

    Raises:
        ValidationError: If the policy is ``RAISE``.
    """
    if policy is NonexistentPolicy.RAISE:
        message = "local time does not exist; it falls in a skipped hour"
        raise ValidationError(message, context={"value": naive.isoformat(), "zone": str(zone)})

    gap = (after.utcoffset() or timedelta(0)) - (before.utcoffset() or timedelta(0))
    shifted = naive + gap if policy is NonexistentPolicy.SHIFT_FORWARD else naive - gap
    return shifted.replace(tzinfo=zone)


@dataclass(frozen=True, slots=True)
class TimeZoneContext:
    """The four clocks a deployment works in, named once.

    Passed to the session engine so that a caller can ask for a session boundary
    in the frame it will be compared against, without every call site repeating
    the zone names.

    Attributes:
        local: The researcher's wall clock.
        broker: The clock the data source stamps bars with. May be a fixed
            offset, which is what most MetaTrader servers effectively are.
        exchange: The venue's clock. Overridden per query when a session engine
            covers several venues.

    Example:
        >>> from datetime import UTC, datetime
        >>> context = TimeZoneContext(local="Europe/Berlin", broker="UTC+2")
        >>> moment = datetime(2026, 7, 1, 12, 0, tzinfo=UTC)
        >>> context.convert(moment, TimeReference.BROKER).hour
        14
        >>> context.convert(moment, TimeReference.LOCAL).hour
        14
    """

    local: str = "UTC"
    broker: str = "UTC"
    exchange: str = "UTC"

    def __post_init__(self) -> None:
        """Resolve every zone eagerly.

        Raises:
            ValidationError: If any of the three is not a known zone. Checked
                at construction so that a misspelled zone fails when the context
                is built rather than at the first session query, which in a long
                run can be hours later.
        """
        for field_name in ("local", "broker", "exchange"):
            resolve_zone(getattr(self, field_name))

    def zone_for(self, reference: TimeReference, exchange: str | None = None) -> tzinfo:
        """Return the resolved zone for one reference frame.

        Args:
            reference: Which frame.
            exchange: Venue zone overriding :attr:`exchange`, for an engine
                serving several venues.

        Returns:
            The resolved zone.
        """
        if reference is TimeReference.UTC:
            return UTC
        if reference is TimeReference.LOCAL:
            return resolve_zone(self.local)
        if reference is TimeReference.BROKER:
            return resolve_zone(self.broker)
        return resolve_zone(exchange or self.exchange)

    def convert(
        self,
        moment: datetime,
        reference: TimeReference,
        exchange: str | None = None,
    ) -> datetime:
        """Express an instant in one of the four frames.

        Args:
            moment: The instant; must be timezone-aware.
            reference: The frame to express it in.
            exchange: Venue zone overriding :attr:`exchange`.

        Returns:
            The same instant, with the frame's offset attached.

        Raises:
            ValidationError: If ``moment`` is naive.
        """
        return ensure_utc(moment).astimezone(self.zone_for(reference, exchange))

    def to_utc(
        self,
        wall_clock: datetime,
        reference: TimeReference,
        exchange: str | None = None,
        *,
        ambiguity: AmbiguityPolicy = AmbiguityPolicy.EARLIER,
        nonexistent: NonexistentPolicy = NonexistentPolicy.SHIFT_FORWARD,
    ) -> datetime:
        """Interpret a wall-clock reading in one frame as a UTC instant.

        Args:
            wall_clock: The reading, without a timezone.
            reference: The frame it was read in.
            exchange: Venue zone overriding :attr:`exchange`.
            ambiguity: How to read a repeated hour.
            nonexistent: How to read a skipped hour.

        Returns:
            The instant, in UTC.

        Raises:
            ValidationError: If ``wall_clock`` carries a timezone, or the
                policies refuse the reading.
        """
        zone = self.zone_for(reference, exchange)
        attached = localise(wall_clock, zone, ambiguity=ambiguity, nonexistent=nonexistent)
        return attached.astimezone(UTC)

    def describe(self) -> dict[str, str]:
        """Return the context as a JSON-ready mapping."""
        return {"local": self.local, "broker": self.broker, "exchange": self.exchange}


def combine(
    day: date,
    moment: time,
    zone: str | tzinfo,
    *,
    ambiguity: AmbiguityPolicy = AmbiguityPolicy.EARLIER,
    nonexistent: NonexistentPolicy = NonexistentPolicy.SHIFT_FORWARD,
) -> datetime:
    """Combine a local date and time into a UTC instant.

    The single place a session rule becomes an instant, so that the daylight-
    saving policy is applied once rather than at every rule.

    Args:
        day: The local calendar date.
        moment: The local wall-clock time.
        zone: Zone specification or resolved zone.
        ambiguity: How to read a repeated hour.
        nonexistent: How to read a skipped hour.

    Returns:
        The instant, in UTC.

    Raises:
        ValidationError: If the policies refuse the reading.

    Example:
        >>> from datetime import date, time
        >>> combine(date(2026, 8, 3), time(8, 0), "Europe/London").isoformat()
        '2026-08-03T07:00:00+00:00'
    """
    attached = localise(
        datetime.combine(day, moment), zone, ambiguity=ambiguity, nonexistent=nonexistent
    )
    return attached.astimezone(UTC)


def _changed_days(
    zone: tzinfo, start: datetime, end: datetime
) -> Iterator[tuple[datetime, datetime]]:
    """Yield day-wide brackets in which the UTC offset changed.

    Args:
        zone: The resolved zone.
        start: First instant of the scan.
        end: Last instant of the scan.

    Yields:
        Pairs of instants one day apart whose offsets differ, so that the
        transition lies strictly between them.
    """
    step = timedelta(days=1)
    previous = start
    previous_offset = utc_offset(zone, previous)
    while previous < end:
        current = previous + step
        current_offset = utc_offset(zone, current)
        if current_offset != previous_offset:
            yield previous, current
        previous, previous_offset = current, current_offset


def _bisect_transition(zone: tzinfo, lower: datetime, upper: datetime) -> datetime:
    """Locate a transition to the minute within a bracket.

    Args:
        zone: The resolved zone.
        lower: An instant before the change, with the old offset.
        upper: An instant after the change, with the new offset.

    Returns:
        The first instant at which the new offset is in force.
    """
    before = utc_offset(zone, lower)
    while upper - lower > _TRANSITION_RESOLUTION:
        middle = lower + (upper - lower) / 2
        if utc_offset(zone, middle) == before:
            lower = middle
        else:
            upper = middle
    return upper.replace(second=0, microsecond=0)


def _format_offset(offset: timedelta) -> str:
    """Render an offset as ``+HH:MM``.

    Args:
        offset: The offset.

    Returns:
        The signed, zero-padded rendering.
    """
    total = int(offset.total_seconds()) // int(timedelta(minutes=1).total_seconds())
    sign = "-" if total < 0 else "+"
    hours, minutes = divmod(abs(total), _MINUTES_PER_HOUR)
    return f"{sign}{hours:02d}:{minutes:02d}"
