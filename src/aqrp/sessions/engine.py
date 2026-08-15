"""The session engine: every question a study asks about market time.

One object, constructed from a :class:`~aqrp.sessions.catalogue.SessionCatalogue`,
answering the questions a strategy, a feature and a report all need:

* which sessions contain this instant, and which one is *the* session;
* when does a named session next open, and how long until it closes;
* which sessions occurred on a date, and what did the calendar do to them;
* is this instant inside the market's trading week at all.

**Windows are generated on demand and cached by date.** A study over twenty
years of one-minute bars asks about seven million instants and about five
thousand *days*; generating the day's windows once and answering from them is
what makes the difference between a labelling pass that takes a second and one
that takes an hour. The cache is bounded, and its bound is a property of the
engine rather than of the query, so a long backtest cannot grow it without
limit.

**Nothing here consults the wall clock.** Every method takes the instant it is
asked about. An engine that read "now" from the system would give a different
answer during a backtest than during a replay of it, which is the definition of
a look-ahead hazard that only appears in production.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Any, Final

from aqrp.core.clock import ensure_utc
from aqrp.core.constants import SECONDS_PER_MINUTE
from aqrp.core.errors import NotFoundError, ValidationError
from aqrp.sessions.catalogue import (
    catalogue_for_asset_class,
    catalogue_for_exchange,
    forex_catalogue,
)
from aqrp.sessions.zones import TimeReference, TimeZoneContext, resolve_zone

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence
    from datetime import date, datetime

    from aqrp.domain.enums import AssetClass, SessionType
    from aqrp.sessions.calendars import CalendarRegistry, TradingCalendar
    from aqrp.sessions.catalogue import SessionCatalogue
    from aqrp.sessions.definitions import SessionDefinition, SessionKind, SessionWindow

__all__ = ["DEFAULT_CACHE_DAYS", "SessionEngine", "SessionState", "TradingWeek"]

#: Days of generated windows the engine keeps. Twenty years of daily queries is
#: five thousand entries; this holds a quarter of that, which covers every
#: sliding-window access pattern a study has while staying well under a
#: megabyte.
DEFAULT_CACHE_DAYS: Final[int] = 1_024

#: How far ahead :meth:`SessionEngine.next_window` will search before giving up.
#: Long enough to clear the longest closure any calendar declares, short enough
#: that a mistyped session name does not spin.
_SEARCH_HORIZON_DAYS: Final[int] = 30


@dataclass(frozen=True, slots=True)
class SessionState:
    """Everything the engine knows about one instant.

    The value a bar's session metadata is built from, and the answer to "what
    was happening in the market when this happened?".

    Attributes:
        moment: The instant, UTC.
        active: Every window containing it, in catalogue order.
        primary: The single window a bar belongs to for reporting - the
            narrowest active window of a primary kind, or ``None`` when the
            market is closed. Narrowest rather than first, because an exchange's
            regular session inside its overnight phase is the more specific
            statement.
        trading_day: The primary window's trading day, or ``None``.
        is_open: Whether any tradable window contains the instant.
        is_weekend: Whether the reference calendar treats the local date as a
            weekend.
        is_holiday: Whether the reference calendar closes the venue that day.
        is_half_day: Whether the venue closes early that day.

    Example:
        >>> from datetime import UTC, datetime
        >>> engine = SessionEngine.for_forex()
        >>> state = engine.state(datetime(2026, 8, 3, 14, 0, tzinfo=UTC))
        >>> state.primary.name
        'london'
        >>> state.is_open
        True
        >>> "london_new_york_overlap" in state.names
        True
    """

    moment: datetime
    active: tuple[SessionWindow, ...]
    primary: SessionWindow | None
    trading_day: date | None
    is_open: bool
    is_weekend: bool
    is_holiday: bool
    is_half_day: bool

    @property
    def names(self) -> tuple[str, ...]:
        """Return the names of every active window, in catalogue order."""
        return tuple(window.name for window in self.active)

    @property
    def label(self) -> str:
        """Return the single label a report prints for this instant.

        Returns:
            The primary window's name, or ``"closed"``. One string rather than
            a set, because a chart axis and a group-by need exactly one.
        """
        return self.primary.name if self.primary else "closed"

    @property
    def kinds(self) -> tuple[SessionKind, ...]:
        """Return the distinct kinds of the active windows."""
        seen: list[SessionKind] = []
        for window in self.active:
            if window.kind not in seen:
                seen.append(window.kind)
        return tuple(seen)

    def has(self, name: str) -> bool:
        """Return whether a named session is active.

        Args:
            name: The session name.

        Returns:
            ``True`` when a window of that name contains the instant.
        """
        return any(window.name == name for window in self.active)

    def of_kind(self, kind: SessionKind) -> tuple[SessionWindow, ...]:
        """Return the active windows of one kind.

        Args:
            kind: The kind to select.

        Returns:
            The matching windows.
        """
        return tuple(window for window in self.active if window.kind is kind)

    def window(self, name: str) -> SessionWindow | None:
        """Return one active window by name.

        Args:
            name: The session name.

        Returns:
            The window, or ``None`` when that session is not active.
        """
        return next((window for window in self.active if window.name == name), None)

    def describe(self) -> dict[str, Any]:
        """Return the state as a JSON-ready mapping."""
        return {
            "moment": self.moment.isoformat(),
            "label": self.label,
            "active": [window.name for window in self.active],
            "kinds": [kind.value for kind in self.kinds],
            "trading_day": self.trading_day.isoformat() if self.trading_day else None,
            "is_open": self.is_open,
            "is_weekend": self.is_weekend,
            "is_holiday": self.is_holiday,
            "is_half_day": self.is_half_day,
        }


@dataclass(frozen=True, slots=True)
class TradingWeek:
    """The market's continuous open span around an instant.

    A trading *week* rather than a trading day, because for a five-day market
    that is the real unit: the FX market opens once on Sunday evening and closes
    once on Friday afternoon, and the daily boundaries inside that are
    conventions rather than closures.

    Attributes:
        opens_at: When the span began, UTC.
        closes_at: When it ends, UTC.
        sessions: How many primary windows fall inside it.

    Example:
        >>> from datetime import UTC, datetime
        >>> week = SessionEngine.for_forex().trading_week(datetime(2026, 8, 5, 12, 0, tzinfo=UTC))
        >>> week.opens_at.strftime("%a %H:%M")
        'Sun 21:00'
        >>> week.closes_at.strftime("%a %H:%M")
        'Fri 21:00'
    """

    opens_at: datetime
    closes_at: datetime
    sessions: int

    @property
    def duration(self) -> timedelta:
        """Return how long the span lasts."""
        return self.closes_at - self.opens_at

    def contains(self, moment: datetime) -> bool:
        """Return whether an instant falls inside the span.

        Args:
            moment: The instant; must be timezone-aware.

        Returns:
            ``True`` when ``opens_at <= moment < closes_at``.

        Raises:
            ValidationError: If ``moment`` is naive.
        """
        return self.opens_at <= ensure_utc(moment) < self.closes_at

    def describe(self) -> dict[str, Any]:
        """Return the span as a JSON-ready mapping."""
        return {
            "opens_at": self.opens_at.isoformat(),
            "closes_at": self.closes_at.isoformat(),
            "hours": round(self.duration.total_seconds() / 3600, 2),
            "sessions": self.sessions,
        }


class SessionEngine:
    """Answers every question a study asks about market time.

    Args:
        catalogue: The sessions that apply. Construct one with
            :func:`~aqrp.sessions.catalogue.forex_catalogue`,
            :func:`~aqrp.sessions.catalogue.catalogue_for_exchange` or the
            classmethods on this type.
        zones: The four reference frames, for callers that want a boundary in
            broker or local time rather than UTC.
        cache_days: How many days of generated windows to retain.

    Example:
        >>> from datetime import UTC, datetime
        >>> engine = SessionEngine.for_forex()
        >>> moment = datetime(2026, 8, 3, 6, 30, tzinfo=UTC)
        >>> engine.is_open(moment)
        True
        >>> engine.next_open("london", moment).isoformat()
        '2026-08-03T07:00:00+00:00'
        >>> round(engine.minutes_until_open("london", moment))
        30
    """

    __slots__ = ("_cache", "_cache_days", "_catalogue", "_zones")

    def __init__(
        self,
        catalogue: SessionCatalogue,
        zones: TimeZoneContext | None = None,
        cache_days: int = DEFAULT_CACHE_DAYS,
    ) -> None:
        """Initialise the engine.

        Raises:
            ValidationError: If the cache size is not positive. A zero-entry
                cache would regenerate every window on every query, turning a
                labelling pass over ten million bars into an afternoon.
        """
        if cache_days < 1:
            message = "session window cache must hold at least one day"
            raise ValidationError(message, context={"cache_days": cache_days})
        self._catalogue = catalogue
        self._zones = zones or TimeZoneContext()
        self._cache_days = cache_days
        self._cache: OrderedDict[tuple[str, date], tuple[SessionWindow, ...]] = OrderedDict()

    # -- construction ----------------------------------------------------------

    @classmethod
    def for_forex(
        cls, zones: TimeZoneContext | None = None, calendars: CalendarRegistry | None = None
    ) -> SessionEngine:
        """Return an engine covering the four macro FX sessions and their zones.

        Args:
            zones: The reference frames.
            calendars: The calendar registry; the built-ins when omitted.

        Returns:
            The engine.
        """
        return cls(forex_catalogue(calendars), zones)

    @classmethod
    def for_exchange(
        cls,
        code: str,
        asset_class: AssetClass | None = None,
        zones: TimeZoneContext | None = None,
        calendars: CalendarRegistry | None = None,
    ) -> SessionEngine:
        """Return an engine covering one venue's phases.

        Args:
            code: The venue code.
            asset_class: The family being traded.
            zones: The reference frames; the venue's own zone is used as the
                exchange frame.
            calendars: The calendar registry.

        Returns:
            The engine.

        Raises:
            NotFoundError: If the platform ships no hours for that venue.

        Example:
            >>> from datetime import UTC, datetime
            >>> engine = SessionEngine.for_exchange("XNYS")
            >>> engine.is_open(datetime(2026, 8, 3, 14, 0, tzinfo=UTC))
            True
            >>> engine.state(datetime(2026, 8, 3, 14, 0, tzinfo=UTC)).label
            'xnys_regular'
        """
        catalogue = catalogue_for_exchange(code, asset_class, calendars)
        exchange_zone = catalogue.definitions[0].timezone
        frames = zones or TimeZoneContext(exchange=exchange_zone)
        return cls(catalogue, frames)

    @classmethod
    def for_asset_class(
        cls,
        asset_class: AssetClass,
        exchange: str | None = None,
        zones: TimeZoneContext | None = None,
        calendars: CalendarRegistry | None = None,
    ) -> SessionEngine:
        """Return the engine that applies to an asset class.

        Args:
            asset_class: The family being traded.
            exchange: The venue, required for every exchange-traded class.
            zones: The reference frames.
            calendars: The calendar registry.

        Returns:
            The engine.

        Raises:
            ValidationError: If an exchange-traded class is requested without a
                venue.
            NotFoundError: If the venue is unknown.
        """
        return cls(catalogue_for_asset_class(asset_class, exchange, calendars), zones)

    # -- accessors -------------------------------------------------------------

    @property
    def catalogue(self) -> SessionCatalogue:
        """Return the catalogue this engine answers from."""
        return self._catalogue

    @property
    def zones(self) -> TimeZoneContext:
        """Return the reference frames this engine converts between."""
        return self._zones

    def names(self) -> tuple[str, ...]:
        """Return every session name this engine knows."""
        return self._catalogue.names()

    def definition(self, name: str) -> SessionDefinition:
        """Return one session definition by name.

        Args:
            name: The session name.

        Returns:
            The definition.

        Raises:
            NotFoundError: If this engine does not know it.
        """
        return self._catalogue.get(name)

    def with_sessions(self, *added: SessionDefinition) -> SessionEngine:
        """Return an engine that also knows some user-defined sessions.

        Args:
            *added: The definitions to add.

        Returns:
            A new engine sharing this one's zones and cache size. The window
            cache is *not* shared, because a cached day would be missing the
            new sessions.

        Raises:
            ValidationError: If an added name collides with an existing one.

        Example:
            >>> from datetime import UTC, datetime, time
            >>> from aqrp.sessions.definitions import utc_window
            >>> engine = SessionEngine.for_forex().with_sessions(
            ...     utc_window("my_window", time(9, 0), time(11, 0))
            ... )
            >>> engine.state(datetime(2026, 8, 3, 10, 0, tzinfo=UTC)).has("my_window")
            True
        """
        return SessionEngine(
            self._catalogue.with_definitions(*added), self._zones, self._cache_days
        )

    # -- window generation -----------------------------------------------------

    def windows_on(self, name: str, day: date) -> tuple[SessionWindow, ...]:
        """Return one session's occurrences opening on a local date.

        Args:
            name: The session name.
            day: The date in the *definition's* zone, not in UTC. Use
                :meth:`local_date` to convert an instant.

        Returns:
            The occurrences - at most one for every definition the platform
            ships, but a tuple so a user-defined session that occurs twice a day
            needs no special case.

        Raises:
            NotFoundError: If this engine does not know the session.
        """
        key = (name, day)
        cached = self._cache.get(key)
        if cached is not None:
            self._cache.move_to_end(key)
            return cached

        definition = self._catalogue.get(name)
        calendar = self._catalogue.calendar_for(definition)
        window = definition.window_on(day, calendar)
        windows = () if window is None else (window,)
        self._cache[key] = windows
        self._cache.move_to_end(key)
        while len(self._cache) > self._cache_days * max(len(self._catalogue), 1):
            self._cache.popitem(last=False)
        return windows

    def sessions_on(self, day: date) -> tuple[SessionWindow, ...]:
        """Return every occurrence opening on a local date, ordered by open.

        Args:
            day: The local date. Each definition interprets it in its own zone,
                so a single date produces the Tokyo, London and New York windows
                that *open* on it - which is what a daily report wants.

        Returns:
            The windows, ordered by opening instant.

        Example:
            >>> from datetime import date
            >>> windows = SessionEngine.for_forex().sessions_on(date(2026, 8, 3))
            >>> [window.name for window in windows][:3]
            ['sydney', 'asian_range', 'tokyo']
        """
        windows = [
            window
            for definition in self._catalogue
            for window in self.windows_on(definition.name, day)
        ]
        return tuple(sorted(windows, key=lambda window: (window.opens_at, window.name)))

    def local_date(self, moment: datetime, name: str) -> date:
        """Return the local date an instant falls on in a session's zone.

        Args:
            moment: The instant; must be timezone-aware.
            name: The session name whose zone to reckon in.

        Returns:
            The local calendar date.

        Raises:
            NotFoundError: If this engine does not know the session.
            ValidationError: If ``moment`` is naive.
        """
        zone = resolve_zone(self._catalogue.get(name).timezone)
        return ensure_utc(moment).astimezone(zone).date()

    # -- point queries ---------------------------------------------------------

    def active_windows(self, moment: datetime) -> tuple[SessionWindow, ...]:
        """Return every window containing an instant, in catalogue order.

        Args:
            moment: The instant; must be timezone-aware.

        Returns:
            The windows. Several is the normal case, not an anomaly: an instant
            in the London-New York overlap is inside four of them.

        Raises:
            ValidationError: If ``moment`` is naive.
        """
        instant = ensure_utc(moment)
        found: list[SessionWindow] = []
        for definition in self._catalogue:
            zone = resolve_zone(definition.timezone)
            local_day = instant.astimezone(zone).date()
            # A window opening on the previous local day can still be open, so
            # both are examined. One day of look-back suffices because no
            # definition may span more than a day.
            for candidate_day in (local_day, local_day - timedelta(days=1)):
                found.extend(
                    window
                    for window in self.windows_on(definition.name, candidate_day)
                    if window.contains(instant)
                )
        return tuple(found)

    def state(self, moment: datetime) -> SessionState:
        """Return everything the engine knows about an instant.

        Args:
            moment: The instant; must be timezone-aware.

        Returns:
            The state, including the calendar's classification of the day.

        Raises:
            ValidationError: If ``moment`` is naive.
        """
        instant = ensure_utc(moment)
        active = self.active_windows(instant)
        primary = _narrowest(window for window in active if window.kind.is_primary)
        calendar = self.reference_calendar()
        reference_day = self._reference_date(instant)
        return SessionState(
            moment=instant,
            active=active,
            primary=primary,
            trading_day=primary.trading_day if primary else None,
            is_open=any(window.session_type.is_tradable for window in active),
            is_weekend=calendar.is_weekend(reference_day) if calendar else False,
            is_holiday=calendar.is_holiday(reference_day) if calendar else False,
            is_half_day=calendar.is_half_day(reference_day) if calendar else False,
        )

    def is_open(self, moment: datetime) -> bool:
        """Return whether the market is trading at an instant.

        Args:
            moment: The instant; must be timezone-aware.

        Returns:
            ``True`` when a tradable window contains it.

        Raises:
            ValidationError: If ``moment`` is naive.
        """
        return any(window.session_type.is_tradable for window in self.active_windows(moment))

    def label(self, moment: datetime) -> str:
        """Return the single session label for an instant.

        Args:
            moment: The instant; must be timezone-aware.

        Returns:
            The primary session's name, or ``"closed"``.

        Raises:
            ValidationError: If ``moment`` is naive.
        """
        return self.state(moment).label

    def current(self, name: str, moment: datetime) -> SessionWindow | None:
        """Return a named session's occurrence containing an instant.

        Args:
            name: The session name.
            moment: The instant; must be timezone-aware.

        Returns:
            The window, or ``None`` when that session is not open.

        Raises:
            NotFoundError: If this engine does not know the session.
            ValidationError: If ``moment`` is naive.
        """
        instant = ensure_utc(moment)
        local_day = self.local_date(instant, name)
        for candidate_day in (local_day, local_day - timedelta(days=1)):
            for window in self.windows_on(name, candidate_day):
                if window.contains(instant):
                    return window
        return None

    # -- navigation ------------------------------------------------------------

    def next_window(self, name: str, moment: datetime) -> SessionWindow:
        """Return a session's next occurrence opening at or after an instant.

        Args:
            name: The session name.
            moment: The instant; must be timezone-aware.

        Returns:
            The window. The *next* one, so an instant inside an occurrence
            returns the following one rather than the current - "next" and
            "current" are different questions and
            :meth:`current` answers the other.

        Raises:
            NotFoundError: If this engine does not know the session, or none
                occurs within a month. The horizon exists so that a session
                defined on a weekday a calendar never opens fails with a message
                rather than searching forever.
            ValidationError: If ``moment`` is naive.
        """
        instant = ensure_utc(moment)
        cursor = self.local_date(instant, name) - timedelta(days=1)
        for _ in range(_SEARCH_HORIZON_DAYS + 2):
            for window in self.windows_on(name, cursor):
                if window.opens_at > instant:
                    return window
            cursor += timedelta(days=1)
        message = "no occurrence of this session within the search horizon"
        raise NotFoundError(
            message,
            context={"session": name, "from": instant.isoformat(), "days": _SEARCH_HORIZON_DAYS},
        )

    def previous_window(self, name: str, moment: datetime) -> SessionWindow:
        """Return a session's last occurrence that closed at or before an instant.

        Args:
            name: The session name.
            moment: The instant; must be timezone-aware.

        Returns:
            The window.

        Raises:
            NotFoundError: If this engine does not know the session, or none
                occurred within the preceding month.
            ValidationError: If ``moment`` is naive.
        """
        instant = ensure_utc(moment)
        cursor = self.local_date(instant, name) + timedelta(days=1)
        for _ in range(_SEARCH_HORIZON_DAYS + 2):
            for window in reversed(self.windows_on(name, cursor)):
                if window.closes_at <= instant:
                    return window
            cursor -= timedelta(days=1)
        message = "no prior occurrence of this session within the search horizon"
        raise NotFoundError(
            message,
            context={"session": name, "before": instant.isoformat(), "days": _SEARCH_HORIZON_DAYS},
        )

    def next_open(self, name: str, moment: datetime) -> datetime:
        """Return when a session next opens.

        Args:
            name: The session name.
            moment: The instant; must be timezone-aware.

        Returns:
            The opening instant of the current occurrence if it has not opened
            yet, otherwise of the next one.

        Raises:
            NotFoundError: If this engine does not know the session, or none
                occurs within a month.
            ValidationError: If ``moment`` is naive.
        """
        return self.next_window(name, moment).opens_at

    def next_close(self, name: str, moment: datetime) -> datetime:
        """Return when a session next closes.

        Args:
            name: The session name.
            moment: The instant; must be timezone-aware.

        Returns:
            The current occurrence's close when the session is open, otherwise
            the next occurrence's close.

        Raises:
            NotFoundError: If this engine does not know the session, or none
                occurs within a month.
            ValidationError: If ``moment`` is naive.
        """
        current = self.current(name, moment)
        return current.closes_at if current else self.next_window(name, moment).closes_at

    def minutes_until_open(self, name: str, moment: datetime) -> float:
        """Return minutes until a session next opens.

        Args:
            name: The session name.
            moment: The instant; must be timezone-aware.

        Returns:
            The gap in minutes. ``0.0`` while the session is already open, which
            is the reading a sizing rule wants: there is nothing to wait for.

        Raises:
            NotFoundError: If this engine does not know the session, or none
                occurs within a month.
            ValidationError: If ``moment`` is naive.
        """
        instant = ensure_utc(moment)
        if self.current(name, instant) is not None:
            return 0.0
        return (self.next_open(name, instant) - instant).total_seconds() / SECONDS_PER_MINUTE

    def minutes_until_close(self, name: str, moment: datetime) -> float:
        """Return minutes until a session next closes.

        Args:
            name: The session name.
            moment: The instant; must be timezone-aware.

        Returns:
            The gap in minutes, measured to the current occurrence's close when
            the session is open and to the next one's otherwise.

        Raises:
            NotFoundError: If this engine does not know the session, or none
                occurs within a month.
            ValidationError: If ``moment`` is naive.
        """
        instant = ensure_utc(moment)
        return (self.next_close(name, instant) - instant).total_seconds() / SECONDS_PER_MINUTE

    def trading_week(self, moment: datetime) -> TradingWeek:
        """Return the market's continuous open span around an instant.

        Windows that touch or overlap are merged, so the span runs from the
        first open of the week to the last close - one value rather than the
        five daily sessions inside it.

        Args:
            moment: The instant; must be timezone-aware.

        Returns:
            The span containing the instant, or the next one when the market is
            closed.

        Raises:
            NotFoundError: If no span is found within a month.
            ValidationError: If ``moment`` is naive.
        """
        instant = ensure_utc(moment)
        windows = self._primary_windows_around(instant)
        if not windows:
            message = "no trading span within the search horizon"
            raise NotFoundError(message, context={"from": instant.isoformat()})

        spans = _merge(windows)
        for opens_at, closes_at, count in spans:
            if closes_at > instant:
                return TradingWeek(opens_at=opens_at, closes_at=closes_at, sessions=count)
        opens_at, closes_at, count = spans[-1]
        return TradingWeek(opens_at=opens_at, closes_at=closes_at, sessions=count)

    # -- range queries ---------------------------------------------------------

    def windows_between(
        self, start: datetime, end: datetime, names: Iterable[str] | None = None
    ) -> tuple[SessionWindow, ...]:
        """Return every occurrence intersecting a half-open instant range.

        Args:
            start: First instant, inclusive; must be aware.
            end: Last instant, exclusive; must be aware.
            names: Which sessions to include; all of them when omitted.

        Returns:
            The windows, ordered by opening instant.

        Raises:
            NotFoundError: If a named session is unknown.
            ValidationError: If either bound is naive.

        Example:
            >>> from datetime import UTC, datetime
            >>> engine = SessionEngine.for_forex()
            >>> windows = engine.windows_between(
            ...     datetime(2026, 8, 3, tzinfo=UTC),
            ...     datetime(2026, 8, 4, tzinfo=UTC),
            ...     ["london"],
            ... )
            >>> [window.opens_at.isoformat() for window in windows]
            ['2026-08-03T07:00:00+00:00']
        """
        first = ensure_utc(start)
        last = ensure_utc(end)
        selected = self._selected(names)
        found: list[SessionWindow] = []
        for definition in selected:
            calendar = self._catalogue.calendar_for(definition)
            found.extend(definition.iter_windows(first, last, calendar))
        return tuple(sorted(found, key=lambda window: (window.opens_at, window.name)))

    def sessions_between(
        self, start: date, end: date, names: Iterable[str] | None = None
    ) -> tuple[SessionWindow, ...]:
        """Return every occurrence opening in a half-open date range.

        Args:
            start: First local date, inclusive.
            end: Last local date, exclusive.
            names: Which sessions to include; all of them when omitted.

        Returns:
            The windows, ordered by opening instant.

        Raises:
            NotFoundError: If a named session is unknown.
        """
        selected = self._selected(names)
        found: list[SessionWindow] = []
        cursor = start
        while cursor < end:
            for definition in selected:
                found.extend(self.windows_on(definition.name, cursor))
            cursor += timedelta(days=1)
        return tuple(sorted(found, key=lambda window: (window.opens_at, window.name)))

    def session_type_at(self, moment: datetime) -> SessionType | None:
        """Return the domain classification of the primary session at an instant.

        Args:
            moment: The instant; must be timezone-aware.

        Returns:
            The session type, or ``None`` when the market is closed.

        Raises:
            ValidationError: If ``moment`` is naive.
        """
        primary = self.state(moment).primary
        return primary.session_type if primary else None

    def convert(
        self, moment: datetime, reference: TimeReference = TimeReference.EXCHANGE
    ) -> datetime:
        """Express an instant in one of the engine's reference frames.

        Args:
            moment: The instant; must be timezone-aware.
            reference: The frame.

        Returns:
            The same instant, with the frame's offset attached.

        Raises:
            ValidationError: If ``moment`` is naive.
        """
        return self._zones.convert(moment, reference)

    def describe(self) -> dict[str, Any]:
        """Return the engine's configuration as a JSON-ready mapping."""
        return {
            "catalogue": self._catalogue.name,
            "sessions": list(self._catalogue.names()),
            "zones": self._zones.describe(),
            "cache_days": self._cache_days,
        }

    # -- internals -------------------------------------------------------------

    def _selected(self, names: Iterable[str] | None) -> tuple[SessionDefinition, ...]:
        """Resolve a selection of session names to definitions.

        Args:
            names: The names, or ``None`` for all of them.

        Returns:
            The definitions in catalogue order.

        Raises:
            NotFoundError: If a name is unknown.
        """
        if names is None:
            return tuple(self._catalogue)
        wanted = list(names)
        return tuple(self._catalogue.get(name) for name in wanted)

    def reference_calendar(self) -> TradingCalendar | None:
        """Return the calendar whose day classification the engine reports.

        Returns:
            The calendar of the first primary definition that names one, or of
            the first definition that does. ``None`` when no definition names a
            calendar, in which case day classification is unavailable and is
            reported as false rather than guessed.
        """
        for definition in (*self._catalogue.primary(), *self._catalogue):
            if definition.calendar:
                return self._catalogue.calendar_for(definition)
        return None

    def _reference_date(self, moment: datetime) -> date:
        """Return the local date an instant falls on for day classification.

        Args:
            moment: The instant, UTC.

        Returns:
            The date in the reference calendar's zone, or the UTC date when no
            calendar applies.
        """
        calendar = self.reference_calendar()
        if calendar is None:
            return moment.date()
        return moment.astimezone(resolve_zone(calendar.timezone)).date()

    def _primary_windows_around(self, moment: datetime) -> tuple[SessionWindow, ...]:
        """Return the primary windows near an instant, for span merging.

        Args:
            moment: The instant, UTC.

        Returns:
            Every primary window opening within a fortnight either side,
            ordered by open. A fortnight covers the longest closure any
            supported calendar declares while keeping the merge bounded.
        """
        names = [definition.name for definition in self._catalogue.primary()]
        if not names:
            return ()
        span = timedelta(days=14)
        return self.windows_between(moment - span, moment + span, names)


def _narrowest(windows: Iterable[SessionWindow]) -> SessionWindow | None:
    """Return the shortest of some windows.

    Args:
        windows: The candidates.

    Returns:
        The one with the smallest duration, or ``None`` when there are none.
        Ties are broken by name so the answer does not depend on iteration
        order, which would make a label non-reproducible.
    """
    candidates = list(windows)
    if not candidates:
        return None
    return min(candidates, key=lambda window: (window.duration, window.name))


def _merge(windows: Sequence[SessionWindow]) -> list[tuple[datetime, datetime, int]]:
    """Merge touching or overlapping windows into continuous spans.

    Args:
        windows: The windows, ordered by opening instant.

    Returns:
        One tuple per span: its open, its close, and how many windows it
        absorbed.
    """
    spans: list[tuple[datetime, datetime, int]] = []
    for window in windows:
        if spans and window.opens_at <= spans[-1][1]:
            opens_at, closes_at, count = spans[-1]
            spans[-1] = (opens_at, max(closes_at, window.closes_at), count + 1)
        else:
            spans.append((window.opens_at, window.closes_at, 1))
    return spans
