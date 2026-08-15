"""Session definitions and the concrete windows they generate.

The distinction this module rests on is the same one
:mod:`aqrp.domain.market` draws, applied to a wider vocabulary:

:class:`SessionDefinition`
    A *rule*. "London opens at 08:00 Europe/London on weekdays." It contains no
    instants, because the instant London opens changes twice a year.
:class:`SessionWindow`
    An *occurrence*. A pair of UTC instants a bar's timestamp can be compared
    against, produced by applying a definition to a date through a calendar.

Seven kinds of definition are recognised, and the distinction is not cosmetic -
:class:`SessionKind` is what lets a study say "exclude the overlaps" without
enumerating which sessions overlap:

``MACRO``
    A global foreign-exchange centre: Sydney, Tokyo, London, New York. These
    are conventions, not exchange hours - no venue opens the FX market - and
    the platform's convention is stated on each definition.
``EXCHANGE``
    A venue's own trading phase: pre-market, the continuous session, the close.
``OVERLAP``
    A window in which two macro sessions are both open. The London-New York
    overlap carries the largest share of daily FX turnover by a wide margin, and
    averaging it together with the Sydney session hides most of what a
    session-conditional study is trying to see.
``TRANSITION``
    The handover between two centres, where one book is thinning and the next
    has not yet filled.
``KILL_ZONE``
    A narrow window an intraday methodology treats as its operating hours. The
    platform ships the four conventional ones and treats them as *labels*, not
    as claims: a kill zone is where a family of strategies looks, and whether
    looking there pays is the study's question rather than the calendar's
    answer.
``RANGE``
    A window whose high and low are the object of interest rather than its
    activity - the Asian range.
``CUSTOM``
    Anything a user defined.

**Custom definitions are first-class.** Nothing in the engine treats a built-in
definition differently from one a user wrote; the built-ins are constructed
through the same public constructor, with no privileged path.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from datetime import time, timedelta
from typing import TYPE_CHECKING, Any, Final

from aqrp.core.clock import ensure_utc
from aqrp.core.constants import SECONDS_PER_MINUTE
from aqrp.core.errors import ValidationError
from aqrp.domain.enums import AssetClass, SessionType
from aqrp.sessions.calendars import WESTERN_WEEKEND
from aqrp.sessions.zones import (
    AmbiguityPolicy,
    NonexistentPolicy,
    combine,
    resolve_zone,
)

if TYPE_CHECKING:
    from collections.abc import Iterator
    from datetime import date, datetime

    from aqrp.sessions.calendars import TradingCalendar

__all__ = [
    "ALL_DAYS",
    "FX_WEEK",
    "WEEKDAYS",
    "LiquidityTier",
    "SessionDefinition",
    "SessionKind",
    "SessionWindow",
    "VolatilityTier",
    "asian_range_definition",
    "crypto_definitions",
    "default_weekend",
    "equity_definitions",
    "forex_definitions",
    "futures_definitions",
    "kill_zone_definitions",
    "overlap_definitions",
    "utc_window",
]

#: Weekdays a five-day venue trades, Monday first.
WEEKDAYS: Final[frozenset[int]] = frozenset({0, 1, 2, 3, 4})

#: Weekdays the interbank market is open, expressed in each centre's own zone.
#: The FX week opens on Sunday evening in New York, which is Monday morning
#: everywhere east of it, so a definition quoted in an Asian or European zone
#: spans Monday to Friday.
FX_WEEK: Final[frozenset[int]] = WEEKDAYS

#: Every weekday, for continuous venues.
ALL_DAYS: Final[frozenset[int]] = frozenset(range(7))

#: Minutes in a day, used when a window crosses midnight.
_MINUTES_PER_DAY: Final[int] = 24 * 60


class SessionKind(enum.StrEnum):
    """What sort of window a definition describes."""

    MACRO = "macro"
    """A global foreign-exchange centre."""

    EXCHANGE = "exchange"
    """A venue's own trading phase."""

    OVERLAP = "overlap"
    """A window two macro sessions share."""

    TRANSITION = "transition"
    """The handover between two centres."""

    KILL_ZONE = "kill_zone"
    """A narrow window an intraday methodology operates in."""

    RANGE = "range"
    """A window whose extremes are the object of interest."""

    CUSTOM = "custom"
    """Defined by the user. The default for anything the platform did not ship,
    so a report can separate house conventions from platform ones."""

    @property
    def is_primary(self) -> bool:
        """Return whether windows of this kind tile the day rather than nest.

        Overlaps, transitions, kill zones and ranges sit *inside* the macro and
        exchange sessions rather than beside them, so "which session is this bar
        in?" has one answer among the primary kinds and several among the rest.
        """
        return self in {SessionKind.MACRO, SessionKind.EXCHANGE}


class LiquidityTier(enum.StrEnum):
    """How deep a session's book is, relative to the instrument's own day.

    A judgement encoded as a coarse ordinal rather than a number, because the
    number would be spurious: the depth of the Tokyo session differs by orders
    of magnitude between USDJPY and a Nordic small cap. What generalises is the
    *ordering*, and that is all this claims.
    """

    THIN = "thin"
    MODERATE = "moderate"
    DEEP = "deep"
    PEAK = "peak"

    @property
    def rank(self) -> int:
        """Return the tier's position in the order, ``0`` thin to ``3`` peak."""
        return _LIQUIDITY_ORDER[self]


_LIQUIDITY_ORDER: Final[dict[LiquidityTier, int]] = {
    LiquidityTier.THIN: 0,
    LiquidityTier.MODERATE: 1,
    LiquidityTier.DEEP: 2,
    LiquidityTier.PEAK: 3,
}


class VolatilityTier(enum.StrEnum):
    """How much a session typically moves, relative to the instrument's day.

    Ordinal for the same reason as :class:`LiquidityTier`. Volatility and
    liquidity are *not* one axis and are not always aligned: the Tokyo session
    is thinner than London and can move further per unit of volume for exactly
    that reason.
    """

    QUIET = "quiet"
    NORMAL = "normal"
    ACTIVE = "active"
    EXPLOSIVE = "explosive"

    @property
    def rank(self) -> int:
        """Return the tier's position in the order, ``0`` quiet to ``3``."""
        return _VOLATILITY_ORDER[self]


_VOLATILITY_ORDER: Final[dict[VolatilityTier, int]] = {
    VolatilityTier.QUIET: 0,
    VolatilityTier.NORMAL: 1,
    VolatilityTier.ACTIVE: 2,
    VolatilityTier.EXPLOSIVE: 3,
}


@dataclass(frozen=True, slots=True)
class SessionWindow:
    """One concrete occurrence of a session, in UTC.

    Attributes:
        name: The definition's canonical name.
        kind: What sort of window this is.
        opens_at: Opening instant, UTC, inclusive.
        closes_at: Closing instant, UTC, exclusive.
        session_type: The domain's tradability classification.
        trading_day: The local date the window belongs to. A window that opens
            at 22:00 UTC on Sunday belongs to Monday's trading day in its own
            zone, and carrying that here is what stops an overnight session from
            being attributed to two days.
        half_day: Whether the venue closed early on this occurrence.
        exchange: Venue code, empty for a macro session.

    Example:
        >>> from datetime import UTC, date, datetime
        >>> window = SessionWindow(
        ...     name="london",
        ...     kind=SessionKind.MACRO,
        ...     opens_at=datetime(2026, 8, 3, 7, 0, tzinfo=UTC),
        ...     closes_at=datetime(2026, 8, 3, 16, 0, tzinfo=UTC),
        ...     session_type=SessionType.REGULAR,
        ...     trading_day=date(2026, 8, 3),
        ... )
        >>> window.contains(datetime(2026, 8, 3, 9, 0, tzinfo=UTC))
        True
        >>> window.duration_minutes
        540
        >>> round(window.progress(datetime(2026, 8, 3, 11, 30, tzinfo=UTC)), 3)
        0.5
    """

    name: str
    kind: SessionKind
    opens_at: datetime
    closes_at: datetime
    session_type: SessionType
    trading_day: date
    half_day: bool = False
    exchange: str = ""

    def __post_init__(self) -> None:
        """Normalise both instants to UTC and reject an inverted window.

        Raises:
            ValidationError: If either instant is naive, or the close does not
                follow the open.
        """
        object.__setattr__(self, "opens_at", ensure_utc(self.opens_at))
        object.__setattr__(self, "closes_at", ensure_utc(self.closes_at))
        if self.closes_at <= self.opens_at:
            message = "session window closes at or before it opens"
            raise ValidationError(
                message,
                context={
                    "session": self.name,
                    "opens_at": self.opens_at.isoformat(),
                    "closes_at": self.closes_at.isoformat(),
                },
            )

    @property
    def duration(self) -> timedelta:
        """Return how long the window lasts."""
        return self.closes_at - self.opens_at

    @property
    def duration_minutes(self) -> int:
        """Return the window's length in whole minutes."""
        return int(self.duration.total_seconds()) // SECONDS_PER_MINUTE

    def contains(self, moment: datetime) -> bool:
        """Return whether an instant falls inside the window.

        Args:
            moment: The instant; must be timezone-aware.

        Returns:
            ``True`` when ``opens_at <= moment < closes_at``. Half-open, so
            consecutive windows tile without a bar on the boundary belonging to
            both.

        Raises:
            ValidationError: If ``moment`` is naive.
        """
        return self.opens_at <= ensure_utc(moment) < self.closes_at

    def minutes_until_open(self, moment: datetime) -> float:
        """Return minutes from an instant to the open; negative once past it.

        Args:
            moment: The instant; must be timezone-aware.

        Returns:
            The signed difference in minutes.

        Raises:
            ValidationError: If ``moment`` is naive.
        """
        return (self.opens_at - ensure_utc(moment)).total_seconds() / SECONDS_PER_MINUTE

    def minutes_until_close(self, moment: datetime) -> float:
        """Return minutes from an instant to the close; negative once past it.

        Args:
            moment: The instant; must be timezone-aware.

        Returns:
            The signed difference in minutes.

        Raises:
            ValidationError: If ``moment`` is naive.
        """
        return (self.closes_at - ensure_utc(moment)).total_seconds() / SECONDS_PER_MINUTE

    def minutes_since_open(self, moment: datetime) -> float:
        """Return minutes from the open to an instant; negative before it.

        Args:
            moment: The instant; must be timezone-aware.

        Returns:
            The signed difference in minutes.

        Raises:
            ValidationError: If ``moment`` is naive.
        """
        return -self.minutes_until_open(moment)

    def progress(self, moment: datetime) -> float:
        """Return how far through the window an instant lies.

        Args:
            moment: The instant; must be timezone-aware.

        Returns:
            ``0.0`` at the open and ``1.0`` at the close, clamped outside. The
            normalised form is what makes "the last tenth of the session"
            expressible without knowing whether today was a half day.

        Raises:
            ValidationError: If ``moment`` is naive.
        """
        elapsed = (ensure_utc(moment) - self.opens_at).total_seconds()
        return min(1.0, max(0.0, elapsed / self.duration.total_seconds()))

    def overlaps(self, other: SessionWindow) -> bool:
        """Return whether two windows share any instant.

        Args:
            other: The window to compare against.

        Returns:
            ``True`` when the half-open intervals intersect.
        """
        return self.opens_at < other.closes_at and other.opens_at < self.closes_at

    def intersection(self, other: SessionWindow) -> tuple[datetime, datetime] | None:
        """Return the instants two windows share.

        Args:
            other: The window to intersect with.

        Returns:
            The shared half-open interval, or ``None`` when they are disjoint.
        """
        start = max(self.opens_at, other.opens_at)
        stop = min(self.closes_at, other.closes_at)
        return (start, stop) if start < stop else None

    def describe(self) -> dict[str, Any]:
        """Return the window as a JSON-ready mapping."""
        return {
            "name": self.name,
            "kind": self.kind.value,
            "opens_at": self.opens_at.isoformat(),
            "closes_at": self.closes_at.isoformat(),
            "session_type": self.session_type.value,
            "trading_day": self.trading_day.isoformat(),
            "minutes": self.duration_minutes,
            "half_day": self.half_day,
            "exchange": self.exchange,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        suffix = " (half day)" if self.half_day else ""
        return f"{self.name} {self.opens_at:%Y-%m-%d %H:%M}-{self.closes_at:%H:%M}Z{suffix}"


@dataclass(frozen=True, slots=True)
class SessionDefinition:
    """The rule that generates a session's windows.

    Attributes:
        name: Canonical name, lower snake case. Used as the label on every bar
            and as the key in every filter, so it is the one thing about a
            session that must not change once results reference it.
        kind: What sort of window this is.
        timezone: The zone ``opens_at`` and ``closes_at`` are quoted in.
        opens_at: Local opening time.
        closes_at: Local closing time. May be *earlier* than ``opens_at``,
            denoting a window that crosses midnight. Ignored when
            ``full_day`` is set.
        weekdays: Local weekdays the window opens on, Monday ``0``.
        session_type: The domain's tradability classification.
        asset_classes: Which instrument families this applies to; empty means
            all of them.
        liquidity: Typical depth, as a coarse ordinal.
        volatility: Typical activity, as a coarse ordinal.
        calendar: Venue code whose holidays and half days apply, or ``""`` for
            a definition that observes only its weekday set. A macro FX session
            names ``FOREX``; an exchange session names its own MIC.
        exchange: Venue code recorded on every window produced.
        honours_early_close: Whether an early close on the calendar shortens
            this window. True for an exchange's regular session and false for a
            kill zone, which is a clock window rather than a venue's hours.
        full_day: Whether the window spans a whole local day, midnight to
            midnight. Stated explicitly rather than by writing an open equal to
            a close, so that a definition whose two times are accidentally
            equal is refused rather than silently becoming twenty-four hours.
        description: One sentence a report can print.

    Example:
        >>> from datetime import date, time
        >>> from aqrp.sessions.calendars import get_calendar
        >>> london = SessionDefinition(
        ...     name="london",
        ...     kind=SessionKind.MACRO,
        ...     timezone="Europe/London",
        ...     opens_at=time(8, 0),
        ...     closes_at=time(17, 0),
        ... )
        >>> summer = london.window_on(date(2026, 8, 3), get_calendar("FOREX"))
        >>> summer.opens_at.isoformat()
        '2026-08-03T07:00:00+00:00'
        >>> winter = london.window_on(date(2026, 1, 5), get_calendar("FOREX"))
        >>> winter.opens_at.isoformat()
        '2026-01-05T08:00:00+00:00'
    """

    name: str
    kind: SessionKind = SessionKind.CUSTOM
    timezone: str = "UTC"
    opens_at: time = time(0, 0)
    closes_at: time = time(23, 59)
    weekdays: frozenset[int] = WEEKDAYS
    session_type: SessionType = SessionType.REGULAR
    asset_classes: frozenset[AssetClass] = field(default_factory=frozenset)
    liquidity: LiquidityTier = LiquidityTier.MODERATE
    volatility: VolatilityTier = VolatilityTier.NORMAL
    calendar: str = ""
    exchange: str = ""
    honours_early_close: bool = False
    full_day: bool = False
    description: str = ""

    def __post_init__(self) -> None:
        """Validate the name, zone, weekday set and window length.

        Raises:
            ValidationError: If the name is empty, the zone is unknown, the
                weekday set is empty or malformed, or a window that is not a
                full day opens and closes at the same time. A zero-length
                session would match no bar and be reported by nothing, which is
                the hardest kind of misconfiguration to notice.
        """
        if not self.name.strip():
            message = "session definition name must not be empty"
            raise ValidationError(message, context={"kind": str(self.kind)})
        resolve_zone(self.timezone)
        if not self.weekdays:
            message = "session definition must apply to at least one weekday"
            raise ValidationError(message, context={"session": self.name})
        for index in self.weekdays:
            if not 0 <= index < len(ALL_DAYS):
                message = "session weekday index out of range"
                raise ValidationError(message, context={"session": self.name, "weekday": index})
        if not self.full_day and self.opens_at == self.closes_at:
            message = "session definition opens and closes at the same time"
            raise ValidationError(
                message,
                context={
                    "session": self.name,
                    "at": self.opens_at.isoformat(),
                    "hint": "set full_day=True for a window spanning a whole day",
                },
            )

    @property
    def crosses_midnight(self) -> bool:
        """Return whether the window spans a local calendar-day boundary."""
        return self.full_day or self.closes_at < self.opens_at

    @property
    def nominal_minutes(self) -> int:
        """Return the window's length in minutes, ignoring early closes.

        Returns:
            The length the rule states. The *actual* length of an occurrence is
            :attr:`SessionWindow.duration_minutes`, which differs on a half day
            and on a daylight-saving date.
        """
        if self.full_day:
            return _MINUTES_PER_DAY
        opening = self.opens_at.hour * 60 + self.opens_at.minute
        closing = self.closes_at.hour * 60 + self.closes_at.minute
        if self.crosses_midnight:
            return _MINUTES_PER_DAY - opening + closing
        return closing - opening

    def applies_to(self, asset_class: AssetClass | None) -> bool:
        """Return whether this definition covers an asset class.

        Args:
            asset_class: The class, or ``None`` when the caller has none.

        Returns:
            ``True`` when the definition is unrestricted or names this class.
        """
        return not self.asset_classes or asset_class is None or asset_class in self.asset_classes

    def occurs_on(self, day: date, calendar: TradingCalendar | None = None) -> bool:
        """Return whether the window opens on a local date.

        Args:
            day: The local calendar date the window would open on.
            calendar: The calendar whose closures apply; the definition's own
                weekday set alone when omitted.

        Returns:
            ``True`` when the weekday matches and the calendar does not close
            the venue that day.
        """
        if day.weekday() not in self.weekdays:
            return False
        return calendar is None or calendar.is_trading_day(day)

    def window_on(self, day: date, calendar: TradingCalendar | None = None) -> SessionWindow | None:
        """Return the occurrence that opens on a local date.

        This is the one place a rule becomes a pair of instants, and therefore
        the one place daylight saving is applied. An open landing in a skipped
        hour moves forward to the first instant that exists; a close landing in
        one moves back to the last instant before it. Both readings preserve the
        invariant that a session does not extend past the day it belongs to.

        Args:
            day: The local calendar date the window opens on.
            calendar: The calendar whose closures and early closes apply.

        Returns:
            The window, or ``None`` when the definition does not occur that day.

        Raises:
            ValidationError: If an early close on a half day falls at or before
                the open, which means the calendar and the definition disagree
                about the venue's hours.
        """
        if not self.occurs_on(day, calendar):
            return None

        early = (
            calendar.early_close(day) if calendar is not None and self.honours_early_close else None
        )
        opens_at = time(0, 0) if self.full_day else self.opens_at
        closes_at = early or (time(0, 0) if self.full_day else self.closes_at)
        # A full day closes at midnight *the next day*; an early close always
        # lands inside the day it shortens, so it never crosses.
        crosses = closes_at < opens_at or (self.full_day and early is None)
        close_day = day + timedelta(days=1) if crosses else day

        opens = combine(
            day,
            opens_at,
            self.timezone,
            ambiguity=AmbiguityPolicy.EARLIER,
            nonexistent=NonexistentPolicy.SHIFT_FORWARD,
        )
        closes = combine(
            close_day,
            closes_at,
            self.timezone,
            ambiguity=AmbiguityPolicy.LATER,
            nonexistent=NonexistentPolicy.SHIFT_BACKWARD,
        )
        if closes <= opens:
            message = "session early close falls at or before the session open"
            raise ValidationError(
                message,
                context={
                    "session": self.name,
                    "day": day.isoformat(),
                    "opens_at": opens_at.isoformat(),
                    "closes_at": closes_at.isoformat(),
                },
            )
        return SessionWindow(
            name=self.name,
            kind=self.kind,
            opens_at=opens,
            closes_at=closes,
            session_type=self.session_type,
            trading_day=day,
            half_day=early is not None,
            exchange=self.exchange,
        )

    def windows_between(
        self,
        start: datetime,
        end: datetime,
        calendar: TradingCalendar | None = None,
    ) -> tuple[SessionWindow, ...]:
        """Return every occurrence intersecting a half-open instant range.

        Args:
            start: First instant considered, inclusive; must be aware.
            end: Last instant, exclusive; must be aware.
            calendar: The calendar whose closures apply.

        Returns:
            The windows in order. A window that begins before ``start`` and ends
            after it *is* included, because a bar at ``start`` is inside it -
            excluding it would leave the first bars of a study unlabelled.

        Raises:
            ValidationError: If either bound is naive.
        """
        return tuple(self.iter_windows(start, end, calendar))

    def iter_windows(
        self,
        start: datetime,
        end: datetime,
        calendar: TradingCalendar | None = None,
    ) -> Iterator[SessionWindow]:
        """Yield every occurrence intersecting a half-open instant range.

        Args:
            start: First instant considered, inclusive; must be aware.
            end: Last instant, exclusive; must be aware.
            calendar: The calendar whose closures apply.

        Yields:
            The windows in order.

        Raises:
            ValidationError: If either bound is naive.
        """
        first = ensure_utc(start)
        last = ensure_utc(end)
        zone = resolve_zone(self.timezone)
        # A day of slack either side: a window opening on the previous local day
        # can still be open at `start`, and the local date at `end` can be a day
        # ahead of the UTC one.
        cursor = first.astimezone(zone).date() - timedelta(days=1)
        stop = last.astimezone(zone).date() + timedelta(days=1)
        while cursor <= stop:
            window = self.window_on(cursor, calendar)
            if window is not None and window.opens_at < last and window.closes_at > first:
                yield window
            cursor += timedelta(days=1)

    def describe(self) -> dict[str, Any]:
        """Return the definition as a JSON-ready mapping."""
        return {
            "name": self.name,
            "kind": self.kind.value,
            "timezone": self.timezone,
            "opens_at": self.opens_at.isoformat(),
            "closes_at": self.closes_at.isoformat(),
            "full_day": self.full_day,
            "weekdays": sorted(self.weekdays),
            "session_type": self.session_type.value,
            "asset_classes": sorted(item.value for item in self.asset_classes),
            "liquidity": self.liquidity.value,
            "volatility": self.volatility.value,
            "calendar": self.calendar,
            "exchange": self.exchange,
            "nominal_minutes": self.nominal_minutes,
            "description": self.description,
        }

    def __str__(self) -> str:
        """Return the definition's name."""
        return self.name


# ------------------------------------------------------------------------------
# Built-in definitions
#
# The macro session times are the platform's stated convention, not a fact about
# the market: no venue opens the FX market, and every data vendor publishes a
# slightly different set. They are the interbank centres' core business hours in
# their own zones, which is the convention most of the literature uses. A
# deployment that disagrees replaces them; nothing in the engine privileges
# these.
# ------------------------------------------------------------------------------


def forex_definitions() -> tuple[SessionDefinition, ...]:
    """Return the four macro foreign-exchange sessions.

    Each is quoted in its own centre's zone, which is what makes the London
    session move relative to UTC in March and October while the Tokyo session
    does not.

    Returns:
        Sydney, Tokyo, London and New York, in that order.

    Example:
        >>> [definition.name for definition in forex_definitions()]
        ['sydney', 'tokyo', 'london', 'new_york']
    """
    return (
        SessionDefinition(
            name="sydney",
            kind=SessionKind.MACRO,
            timezone="Australia/Sydney",
            opens_at=time(7, 0),
            closes_at=time(16, 0),
            weekdays=FX_WEEK,
            liquidity=LiquidityTier.THIN,
            volatility=VolatilityTier.QUIET,
            calendar="FOREX",
            description="The week's first centre. Thin, and where the weekly gap forms.",
        ),
        SessionDefinition(
            name="tokyo",
            kind=SessionKind.MACRO,
            timezone="Asia/Tokyo",
            opens_at=time(9, 0),
            closes_at=time(18, 0),
            weekdays=FX_WEEK,
            liquidity=LiquidityTier.MODERATE,
            volatility=VolatilityTier.QUIET,
            calendar="FOREX",
            description="The Asian centre. Ranges more than it trends in the majors.",
        ),
        SessionDefinition(
            name="london",
            kind=SessionKind.MACRO,
            timezone="Europe/London",
            opens_at=time(8, 0),
            closes_at=time(17, 0),
            weekdays=FX_WEEK,
            liquidity=LiquidityTier.PEAK,
            volatility=VolatilityTier.ACTIVE,
            calendar="FOREX",
            description="The largest centre by turnover; the day's range usually forms here.",
        ),
        SessionDefinition(
            name="new_york",
            kind=SessionKind.MACRO,
            timezone="America/New_York",
            opens_at=time(8, 0),
            closes_at=time(17, 0),
            weekdays=FX_WEEK,
            liquidity=LiquidityTier.DEEP,
            volatility=VolatilityTier.ACTIVE,
            calendar="FOREX",
            description="The American centre. Carries the US data releases.",
        ),
    )


def overlap_definitions() -> tuple[SessionDefinition, ...]:
    """Return the overlap and transition windows between macro sessions.

    The overlap is quoted in New York time and the transition in London time -
    in each case the zone of the centre whose clock defines the boundary. Both
    are therefore stable in their own zone and move relative to the other's
    during the three weeks each spring and autumn when the two hemispheres'
    daylight-saving dates disagree. That movement is real, and is exactly what a
    UTC-quoted convention would hide.

    Returns:
        The London-New York overlap and the Tokyo-London transition.

    Example:
        >>> [definition.kind.value for definition in overlap_definitions()]
        ['overlap', 'transition']
    """
    return (
        SessionDefinition(
            name="london_new_york_overlap",
            kind=SessionKind.OVERLAP,
            timezone="America/New_York",
            opens_at=time(8, 0),
            closes_at=time(12, 0),
            weekdays=FX_WEEK,
            liquidity=LiquidityTier.PEAK,
            volatility=VolatilityTier.EXPLOSIVE,
            calendar="FOREX",
            description="Both major centres open. The deepest, most active window of the day.",
        ),
        SessionDefinition(
            name="tokyo_london_transition",
            kind=SessionKind.TRANSITION,
            timezone="Europe/London",
            opens_at=time(7, 0),
            closes_at=time(9, 0),
            weekdays=FX_WEEK,
            liquidity=LiquidityTier.MODERATE,
            volatility=VolatilityTier.ACTIVE,
            calendar="FOREX",
            description="The Asian book thinning as the European one fills.",
        ),
    )


def kill_zone_definitions() -> tuple[SessionDefinition, ...]:
    """Return the four conventional intraday kill zones.

    All four are quoted in New York time, which is the convention the
    methodology that named them uses. They are **labels, not claims**: the
    platform marks the windows so a study can condition on them, and says
    nothing about whether conditioning on them pays.

    Returns:
        The Asian, London, New York and London-close kill zones.

    Example:
        >>> [definition.name for definition in kill_zone_definitions()]
        ['asian_kill_zone', 'london_kill_zone', 'new_york_kill_zone', 'london_close_kill_zone']
        >>> kill_zone_definitions()[0].nominal_minutes
        240
    """
    return (
        SessionDefinition(
            name="asian_kill_zone",
            kind=SessionKind.KILL_ZONE,
            timezone="America/New_York",
            opens_at=time(20, 0),
            closes_at=time(0, 0),
            weekdays=FX_WEEK,
            liquidity=LiquidityTier.THIN,
            volatility=VolatilityTier.QUIET,
            calendar="FOREX",
            description="Convention: 20:00-00:00 New York, inside the Asian range.",
        ),
        SessionDefinition(
            name="london_kill_zone",
            kind=SessionKind.KILL_ZONE,
            timezone="America/New_York",
            opens_at=time(2, 0),
            closes_at=time(5, 0),
            weekdays=FX_WEEK,
            liquidity=LiquidityTier.DEEP,
            volatility=VolatilityTier.ACTIVE,
            calendar="FOREX",
            description="Convention: 02:00-05:00 New York, around the London open.",
        ),
        SessionDefinition(
            name="new_york_kill_zone",
            kind=SessionKind.KILL_ZONE,
            timezone="America/New_York",
            opens_at=time(7, 0),
            closes_at=time(10, 0),
            weekdays=FX_WEEK,
            liquidity=LiquidityTier.PEAK,
            volatility=VolatilityTier.EXPLOSIVE,
            calendar="FOREX",
            description="Convention: 07:00-10:00 New York, around the US open.",
        ),
        SessionDefinition(
            name="london_close_kill_zone",
            kind=SessionKind.KILL_ZONE,
            timezone="America/New_York",
            opens_at=time(10, 0),
            closes_at=time(12, 0),
            weekdays=FX_WEEK,
            liquidity=LiquidityTier.DEEP,
            volatility=VolatilityTier.ACTIVE,
            calendar="FOREX",
            description="Convention: 10:00-12:00 New York, around the London close.",
        ),
    )


def asian_range_definition() -> SessionDefinition:
    """Return the Asian range window.

    The window whose high and low a breakout methodology measures, rather than a
    session anything is traded in. Quoted in London time, midnight to the London
    open, so that the range is complete exactly when the session it is measured
    against begins - and so that its local weekday is Monday to Friday, which
    keeps it inside the FX week without a special case.

    Returns:
        The definition.

    Example:
        >>> asian_range_definition().kind
        <SessionKind.RANGE: 'range'>
        >>> asian_range_definition().nominal_minutes
        420
    """
    return SessionDefinition(
        name="asian_range",
        kind=SessionKind.RANGE,
        timezone="Europe/London",
        opens_at=time(0, 0),
        closes_at=time(7, 0),
        weekdays=FX_WEEK,
        liquidity=LiquidityTier.THIN,
        volatility=VolatilityTier.QUIET,
        calendar="FOREX",
        description="00:00-07:00 London. The range the London session breaks out of.",
    )


def crypto_definitions() -> tuple[SessionDefinition, ...]:
    """Return the sessions applied to continuously traded digital assets.

    A 24/7 market has no session boundary of its own, and inventing one would be
    a fiction. What it does have is the *rest of the world's* hours, which
    demonstrably move it: the four macro windows are therefore reproduced
    against the continuous calendar, so that "the London session" spans the same
    part of the clock in BTCUSD as in EURUSD, weekends included.

    Returns:
        The four macro sessions plus a whole-day window, all on every weekday.

    Example:
        >>> definitions = crypto_definitions()
        >>> definitions[-1].name, definitions[-1].nominal_minutes
        ('crypto_day', 1440)
    """
    macro = tuple(
        SessionDefinition(
            name=definition.name,
            kind=definition.kind,
            timezone=definition.timezone,
            opens_at=definition.opens_at,
            closes_at=definition.closes_at,
            weekdays=ALL_DAYS,
            session_type=definition.session_type,
            asset_classes=frozenset({AssetClass.CRYPTO}),
            liquidity=definition.liquidity,
            volatility=definition.volatility,
            calendar="CRYPTO",
            description=definition.description,
        )
        for definition in forex_definitions()
    )
    whole_day = SessionDefinition(
        name="crypto_day",
        kind=SessionKind.EXCHANGE,
        timezone="UTC",
        weekdays=ALL_DAYS,
        asset_classes=frozenset({AssetClass.CRYPTO}),
        liquidity=LiquidityTier.DEEP,
        volatility=VolatilityTier.ACTIVE,
        calendar="CRYPTO",
        full_day=True,
        description="The whole UTC day. A continuous venue's only real session.",
    )
    return (*macro, whole_day)


def equity_definitions(
    exchange: str,
    timezone: str,
    *,
    regular: tuple[time, time],
    pre_market: tuple[time, time] | None = None,
    post_market: tuple[time, time] | None = None,
    asset_class: AssetClass = AssetClass.EQUITY,
) -> tuple[SessionDefinition, ...]:
    """Return the trading phases of an exchange-traded market.

    Only the regular session honours an early close: a venue that shuts at 13:00
    does not run its post-market phase at the usual hour, and modelling one
    would invent bars.

    Args:
        exchange: Venue code; also the calendar consulted.
        timezone: The venue's IANA zone.
        regular: Local open and close of the continuous session.
        pre_market: Local open and close of the pre-market phase, or ``None``.
        post_market: Local open and close of the post-market phase, or ``None``.
        asset_class: The instrument family these phases apply to. Equity, index,
            option and CFD markets differ in what they list rather than in when
            the venue is open, so one builder serves all four.

    Returns:
        The phases in order, each carrying the venue's calendar.

    Example:
        >>> from datetime import time
        >>> phases = equity_definitions(
        ...     "XNYS",
        ...     "America/New_York",
        ...     regular=(time(9, 30), time(16, 0)),
        ...     pre_market=(time(4, 0), time(9, 30)),
        ...     post_market=(time(16, 0), time(20, 0)),
        ... )
        >>> [phase.name for phase in phases]
        ['xnys_pre_market', 'xnys_regular', 'xnys_post_market']
    """
    classes = frozenset({asset_class})
    phases: list[SessionDefinition] = []
    if pre_market is not None:
        phases.append(
            SessionDefinition(
                name=f"{exchange.lower()}_pre_market",
                kind=SessionKind.EXCHANGE,
                timezone=timezone,
                opens_at=pre_market[0],
                closes_at=pre_market[1],
                session_type=SessionType.PRE_MARKET,
                asset_classes=classes,
                liquidity=LiquidityTier.THIN,
                volatility=VolatilityTier.ACTIVE,
                calendar=exchange,
                exchange=exchange,
                description=f"{exchange} pre-market. Thin and wide; fills are not representative.",
            )
        )
    phases.append(
        SessionDefinition(
            name=f"{exchange.lower()}_regular",
            kind=SessionKind.EXCHANGE,
            timezone=timezone,
            opens_at=regular[0],
            closes_at=regular[1],
            session_type=SessionType.REGULAR,
            asset_classes=classes,
            liquidity=LiquidityTier.PEAK,
            volatility=VolatilityTier.ACTIVE,
            calendar=exchange,
            exchange=exchange,
            honours_early_close=True,
            description=f"{exchange} continuous session.",
        )
    )
    if post_market is not None:
        phases.append(
            SessionDefinition(
                name=f"{exchange.lower()}_post_market",
                kind=SessionKind.EXCHANGE,
                timezone=timezone,
                opens_at=post_market[0],
                closes_at=post_market[1],
                session_type=SessionType.POST_MARKET,
                asset_classes=classes,
                liquidity=LiquidityTier.THIN,
                volatility=VolatilityTier.NORMAL,
                calendar=exchange,
                exchange=exchange,
                description=f"{exchange} post-market.",
            )
        )
    return tuple(phases)


def futures_definitions(
    exchange: str,
    timezone: str,
    *,
    opens_at: time,
    closes_at: time,
    day_open: time | None = None,
    asset_class: AssetClass = AssetClass.FUTURE,
) -> tuple[SessionDefinition, ...]:
    """Return the phases of a near-continuous futures market.

    A futures trading day opens the *evening before* the date it settles
    against and runs almost around the clock. The daily maintenance halt is the
    gap between one day's close and the next day's open, so it is not modelled
    as a phase - a bar landing in it is outside every window, which is what a
    session-integrity check needs it to be.

    What *is* modelled, when the venue has one, is the boundary between the
    electronic overnight phase and the pit-hours day session. They differ enough
    in depth that treating them as one window would average a book five hundred
    lots deep together with one that is five.

    Args:
        exchange: Venue code; also the calendar consulted.
        timezone: The venue's IANA zone.
        opens_at: Local time the trading day opens, typically the previous
            evening.
        closes_at: Local time the trading day closes.
        day_open: Local time the day session begins, or ``None`` for a venue
            modelled as one continuous phase.
        asset_class: The instrument family. Futures by default; commodity and
            rate complexes use the same shape.

    Returns:
        One or two phases.

    Raises:
        ValidationError: If ``day_open`` coincides with either end of the
            trading day, which would produce a zero-length phase.

    Example:
        >>> from datetime import time
        >>> phases = futures_definitions(
        ...     "CMES",
        ...     "America/Chicago",
        ...     opens_at=time(17, 0),
        ...     closes_at=time(16, 0),
        ...     day_open=time(8, 30),
        ... )
        >>> [phase.name for phase in phases]
        ['cmes_overnight', 'cmes_regular']
        >>> [phase.nominal_minutes for phase in phases]
        [930, 450]
    """
    classes = frozenset({asset_class})
    if day_open is None:
        return (
            SessionDefinition(
                name=f"{exchange.lower()}_regular",
                kind=SessionKind.EXCHANGE,
                timezone=timezone,
                opens_at=opens_at,
                closes_at=closes_at,
                session_type=SessionType.REGULAR,
                asset_classes=classes,
                liquidity=LiquidityTier.DEEP,
                volatility=VolatilityTier.ACTIVE,
                calendar=exchange,
                exchange=exchange,
                honours_early_close=True,
                description=f"{exchange} continuous trading day.",
            ),
        )
    if day_open in {opens_at, closes_at}:
        message = "the futures day session must start strictly inside the trading day"
        raise ValidationError(
            message,
            context={
                "exchange": exchange,
                "opens_at": opens_at.isoformat(),
                "day_open": day_open.isoformat(),
                "closes_at": closes_at.isoformat(),
            },
        )
    return (
        SessionDefinition(
            name=f"{exchange.lower()}_overnight",
            kind=SessionKind.EXCHANGE,
            timezone=timezone,
            opens_at=opens_at,
            closes_at=day_open,
            session_type=SessionType.OVERNIGHT,
            asset_classes=classes,
            liquidity=LiquidityTier.THIN,
            volatility=VolatilityTier.NORMAL,
            calendar=exchange,
            exchange=exchange,
            description=f"{exchange} electronic overnight phase.",
        ),
        SessionDefinition(
            name=f"{exchange.lower()}_regular",
            kind=SessionKind.EXCHANGE,
            timezone=timezone,
            opens_at=day_open,
            closes_at=closes_at,
            session_type=SessionType.REGULAR,
            asset_classes=classes,
            liquidity=LiquidityTier.PEAK,
            volatility=VolatilityTier.ACTIVE,
            calendar=exchange,
            exchange=exchange,
            honours_early_close=True,
            description=f"{exchange} day session, ending at the daily close.",
        ),
    )


def default_weekend() -> frozenset[int]:
    """Return the standard weekend, for a caller building a custom definition.

    Returns:
        Saturday and Sunday.

    Example:
        >>> sorted(default_weekend())
        [5, 6]
    """
    return WESTERN_WEEKEND


def utc_window(name: str, opens_at: time, closes_at: time) -> SessionDefinition:
    """Return a simple UTC-quoted custom session.

    The shortest path to a user-defined session, for the common case of a window
    a researcher states in UTC and applies every weekday.

    Args:
        name: Canonical name.
        opens_at: UTC opening time.
        closes_at: UTC closing time; earlier than ``opens_at`` for a window that
            crosses midnight.

    Returns:
        The definition, of kind :attr:`SessionKind.CUSTOM`.

    Example:
        >>> from datetime import time
        >>> window = utc_window("my_window", time(9, 0), time(11, 0))
        >>> window.kind.value, window.nominal_minutes
        ('custom', 120)
    """
    return SessionDefinition(
        name=name,
        kind=SessionKind.CUSTOM,
        timezone="UTC",
        opens_at=opens_at,
        closes_at=closes_at,
    )
