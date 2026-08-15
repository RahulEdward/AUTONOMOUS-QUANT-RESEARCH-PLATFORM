"""Venues, markets and trading sessions.

Three related but distinct concepts, kept separate because conflating them is
a recurring source of quiet error:

:class:`Exchange`
    A *venue*: where trading happens. Carries the timezone and the recurring
    session schedule, both of which change what a "day" means.
:class:`Market`
    A *tradable context*: an asset class on a venue, denominated in a currency.
    The same symbol on two venues is two markets with different liquidity,
    different hours and different costs.
:class:`Session` / :class:`SessionSchedule`
    A concrete trading window and the rule that generates it. Liquidity, spread
    and volatility differ enough between sessions that averaging across them
    hides the behaviour a study is trying to measure.

Everything here is timezone-explicit. A venue's local open time is stored as a
naive :class:`datetime.time` *plus* the venue's timezone name, never as a UTC
instant, because "09:30 in New York" is a rule and the UTC instant it maps to
changes twice a year.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import ClassVar
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from aqrp.core.clock import ensure_utc
from aqrp.core.errors import ValidationError
from aqrp.domain.base import DomainModel
from aqrp.domain.enums import AssetClass, SessionType

__all__ = ["Exchange", "Market", "Session", "SessionSchedule"]

#: Monday-to-Friday, the default trading week for venues that have one.
_WEEKDAYS: tuple[int, ...] = (0, 1, 2, 3, 4)

#: Days in a week, used to validate weekday indices.
_DAYS_IN_WEEK = 7

#: Length of an ISO 4217 currency code.
_CURRENCY_CODE_LENGTH = 3


def _require_timezone(name: str, *, field_name: str) -> ZoneInfo:
    """Resolve an IANA timezone name.

    Args:
        name: The timezone name, for example ``America/New_York``.
        field_name: The field being validated, for error context.

    Returns:
        The resolved zone.

    Raises:
        ValidationError: If the name is not a known IANA zone. Guessing here
            would shift every session boundary the venue defines.
    """
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        message = "unknown IANA timezone"
        raise ValidationError(
            message, context={"field": field_name, "timezone": name}, cause=exc
        ) from exc


@dataclass(frozen=True, slots=True)
class SessionSchedule(DomainModel):
    """A recurring trading window expressed in a venue's local time.

    Attributes:
        session_type: Which part of the trading day this window is.
        opens_at: Local opening time.
        closes_at: Local closing time. May be *earlier* than ``opens_at``, which
            denotes a window crossing midnight - the normal case for an
            overnight electronic session.
        weekdays: Weekday indices the window applies to, Monday being ``0``.

    Example:
        >>> from datetime import time
        >>> regular = SessionSchedule(
        ...     session_type=SessionType.REGULAR,
        ...     opens_at=time(9, 30),
        ...     closes_at=time(16, 0),
        ... )
        >>> regular.duration_minutes
        390
        >>> regular.crosses_midnight
        False
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    session_type: SessionType
    opens_at: time
    closes_at: time
    weekdays: tuple[int, ...] = _WEEKDAYS

    def _validate(self) -> None:
        """Check the weekday indices and reject a zero-length window.

        Raises:
            ValidationError: If a weekday index is out of range, the weekdays
                are empty, or the window opens and closes at the same instant.
        """
        if not self.weekdays:
            message = "a session schedule must apply to at least one weekday"
            raise ValidationError(message, context={"session": str(self.session_type)})
        for index in self.weekdays:
            if not 0 <= index < _DAYS_IN_WEEK:
                message = "weekday index out of range"
                raise ValidationError(
                    message, context={"weekday": index, "expected": "0 (Monday) to 6 (Sunday)"}
                )
        if self.opens_at == self.closes_at:
            message = "a session schedule cannot open and close at the same time"
            raise ValidationError(
                message,
                context={"session": str(self.session_type), "at": self.opens_at.isoformat()},
            )

    @property
    def crosses_midnight(self) -> bool:
        """Return whether the window spans a calendar-day boundary."""
        return self.closes_at < self.opens_at

    @property
    def duration_minutes(self) -> int:
        """Return the window's length in minutes, accounting for midnight."""
        opening = self.opens_at.hour * 60 + self.opens_at.minute
        closing = self.closes_at.hour * 60 + self.closes_at.minute
        if self.crosses_midnight:
            return (24 * 60 - opening) + closing
        return closing - opening

    def applies_on(self, day: date) -> bool:
        """Return whether the window occurs on a given date.

        Args:
            day: The calendar date, in venue-local terms.

        Returns:
            ``True`` when the schedule's weekday set includes that day.
        """
        return day.weekday() in self.weekdays


@dataclass(frozen=True, slots=True)
class Session(DomainModel):
    """One concrete occurrence of a trading window, in UTC.

    Produced by :meth:`Exchange.sessions_on`. Where :class:`SessionSchedule` is
    the rule, this is the instance - the pair of instants a bar's timestamp can
    actually be compared against.

    Attributes:
        session_type: Which part of the trading day this is.
        opens_at: Opening instant, UTC.
        closes_at: Closing instant, UTC.
        exchange_code: The venue this session belongs to.

    Example:
        >>> from datetime import UTC, datetime
        >>> session = Session(
        ...     session_type=SessionType.REGULAR,
        ...     opens_at=datetime(2026, 8, 3, 13, 30, tzinfo=UTC),
        ...     closes_at=datetime(2026, 8, 3, 20, 0, tzinfo=UTC),
        ...     exchange_code="XNYS",
        ... )
        >>> session.contains(datetime(2026, 8, 3, 15, 0, tzinfo=UTC))
        True
        >>> session.duration
        datetime.timedelta(seconds=23400)
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    session_type: SessionType
    opens_at: datetime
    closes_at: datetime
    exchange_code: str = ""

    def _normalise(self) -> None:
        """Convert both instants to UTC."""
        object.__setattr__(self, "opens_at", ensure_utc(self.opens_at))
        object.__setattr__(self, "closes_at", ensure_utc(self.closes_at))

    def _validate(self) -> None:
        """Reject a session that closes before it opens.

        Raises:
            ValidationError: If the close does not follow the open.
        """
        if self.closes_at <= self.opens_at:
            message = "session closes at or before it opens"
            raise ValidationError(
                message,
                context={
                    "opens_at": self.opens_at.isoformat(),
                    "closes_at": self.closes_at.isoformat(),
                },
            )

    @property
    def duration(self) -> timedelta:
        """Return how long the session lasts."""
        return self.closes_at - self.opens_at

    def contains(self, moment: datetime) -> bool:
        """Return whether an instant falls inside the session.

        Args:
            moment: The instant to test; must be timezone-aware.

        Returns:
            ``True`` when ``opens_at <= moment < closes_at``. The interval is
            half-open so consecutive sessions tile a day exactly once and a bar
            on the boundary is never counted twice.

        Raises:
            ValidationError: If ``moment`` is naive.
        """
        return self.opens_at <= ensure_utc(moment) < self.closes_at


@dataclass(frozen=True, slots=True)
class Exchange(DomainModel):
    """A trading venue, with the timezone and schedule that define its day.

    Attributes:
        code: Venue identifier, conventionally the MIC (``XNYS``, ``XLON``).
        name: Human-readable venue name.
        timezone: IANA timezone the venue's local times are expressed in.
        asset_classes: Instrument families this venue lists.
        schedules: Recurring session windows.
        holidays: Dates on which the venue does not trade.
        continuous: Whether the venue trades without a daily boundary. When
            true the schedules are ignored - a 24/7 venue has no session
            structure to model.

    Example:
        >>> from datetime import date, time
        >>> nyse = Exchange(
        ...     code="XNYS",
        ...     name="New York Stock Exchange",
        ...     timezone="America/New_York",
        ...     asset_classes=(AssetClass.EQUITY,),
        ...     schedules=(SessionSchedule(SessionType.REGULAR, time(9, 30), time(16, 0)),),
        ... )
        >>> sessions = nyse.sessions_on(date(2026, 8, 3))
        >>> sessions[0].opens_at.isoformat()
        '2026-08-03T13:30:00+00:00'
        >>> nyse.is_open(datetime(2026, 8, 3, 15, 0, tzinfo=UTC))
        True
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    code: str
    name: str
    timezone: str = "UTC"
    asset_classes: tuple[AssetClass, ...] = ()
    schedules: tuple[SessionSchedule, ...] = ()
    holidays: tuple[date, ...] = ()
    continuous: bool = False
    metadata: dict[str, str] = field(default_factory=dict, compare=False)

    def _normalise(self) -> None:
        """Upper-case the venue code and strip surrounding whitespace."""
        object.__setattr__(self, "code", self.code.strip().upper())
        object.__setattr__(self, "name", self.name.strip())
        object.__setattr__(self, "timezone", self.timezone.strip())

    def _validate(self) -> None:
        """Check the code, the timezone and the schedule set.

        Raises:
            ValidationError: If the code is empty, the timezone is unknown, two
                schedules describe the same session type, or a non-continuous
                venue declares no schedule at all.
        """
        if not self.code:
            message = "exchange code must not be empty"
            raise ValidationError(message, context={"name": self.name})

        _require_timezone(self.timezone, field_name="timezone")

        seen: set[SessionType] = set()
        for schedule in self.schedules:
            if schedule.session_type in seen:
                message = "duplicate session type in an exchange schedule"
                raise ValidationError(
                    message,
                    context={"exchange": self.code, "session": str(schedule.session_type)},
                )
            seen.add(schedule.session_type)

        if not self.continuous and not self.schedules:
            # A venue with neither a schedule nor continuous trading cannot say
            # when it is open, so every session query against it would silently
            # return nothing.
            message = "a non-continuous exchange must declare at least one session schedule"
            raise ValidationError(message, context={"exchange": self.code})

    @property
    def zone(self) -> ZoneInfo:
        """Return the venue's timezone as a :class:`~zoneinfo.ZoneInfo`."""
        return _require_timezone(self.timezone, field_name="timezone")

    def is_holiday(self, day: date) -> bool:
        """Return whether the venue is closed for the whole day.

        Args:
            day: The venue-local calendar date.

        Returns:
            ``True`` when the date is a declared holiday. A continuous venue is
            never on holiday.
        """
        return not self.continuous and day in self.holidays

    def sessions_on(self, day: date) -> tuple[Session, ...]:
        """Return the venue's sessions for a calendar date, in UTC.

        This is where local time becomes an instant, and the only place the
        conversion happens - which is what keeps a daylight-saving transition
        from shifting a study's session boundaries.

        Args:
            day: The venue-local calendar date.

        Returns:
            The day's sessions ordered by opening instant. Empty on a holiday,
            or on a weekday no schedule covers. A continuous venue returns one
            session spanning the whole UTC day.
        """
        if self.continuous:
            start = datetime.combine(day, time(0, 0), tzinfo=UTC)
            return (
                Session(
                    session_type=SessionType.REGULAR,
                    opens_at=start,
                    closes_at=start + timedelta(days=1),
                    exchange_code=self.code,
                ),
            )

        if self.is_holiday(day):
            return ()

        zone = self.zone
        sessions: list[Session] = []
        for schedule in self.schedules:
            if not schedule.applies_on(day):
                continue
            opens_local = datetime.combine(day, schedule.opens_at, tzinfo=zone)
            close_day = day + timedelta(days=1) if schedule.crosses_midnight else day
            closes_local = datetime.combine(close_day, schedule.closes_at, tzinfo=zone)
            sessions.append(
                Session(
                    session_type=schedule.session_type,
                    opens_at=opens_local.astimezone(UTC),
                    closes_at=closes_local.astimezone(UTC),
                    exchange_code=self.code,
                )
            )
        return tuple(sorted(sessions, key=lambda item: item.opens_at))

    def session_at(self, moment: datetime) -> Session | None:
        """Return the session containing an instant, if any.

        Args:
            moment: The instant to locate; must be timezone-aware.

        Returns:
            The containing session, or ``None`` when the venue is closed. The
            previous local day is also examined, because a session that crosses
            midnight belongs to the day it opened on.

        Raises:
            ValidationError: If ``moment`` is naive.
        """
        instant = ensure_utc(moment)
        local_day = instant.astimezone(self.zone).date()
        for candidate_day in (local_day, local_day - timedelta(days=1)):
            for session in self.sessions_on(candidate_day):
                if session.contains(instant):
                    return session
        return None

    def is_open(self, moment: datetime) -> bool:
        """Return whether the venue is trading at an instant.

        Args:
            moment: The instant to test; must be timezone-aware.

        Returns:
            ``True`` when a tradable session contains the instant.

        Raises:
            ValidationError: If ``moment`` is naive.
        """
        session = self.session_at(moment)
        return session is not None and session.session_type.is_tradable

    def __str__(self) -> str:
        """Return the venue code."""
        return self.code


@dataclass(frozen=True, slots=True)
class Market(DomainModel):
    """An asset class traded on a venue in a given currency.

    The same symbol listed on two venues is two markets: different hours,
    different liquidity, different costs, and - for a study - different
    results. Carrying the market rather than a bare symbol is what keeps those
    from being averaged together silently.

    Attributes:
        identifier: Stable key, conventionally ``<exchange>:<asset_class>``.
        exchange: The venue.
        asset_class: The instrument family traded in this market.
        quote_currency: Currency prices are expressed in.
        description: Human-readable name for reports.

    Example:
        >>> from datetime import time
        >>> nyse = Exchange(
        ...     code="XNYS",
        ...     name="NYSE",
        ...     timezone="America/New_York",
        ...     schedules=(SessionSchedule(SessionType.REGULAR, time(9, 30), time(16, 0)),),
        ... )
        >>> market = Market(
        ...     identifier="xnys:equity",
        ...     exchange=nyse,
        ...     asset_class=AssetClass.EQUITY,
        ...     quote_currency="USD",
        ... )
        >>> market.identifier
        'xnys:equity'
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    identifier: str
    exchange: Exchange
    asset_class: AssetClass
    quote_currency: str = "USD"
    description: str = ""

    def _normalise(self) -> None:
        """Canonicalise the identifier and currency."""
        object.__setattr__(self, "identifier", self.identifier.strip().lower())
        object.__setattr__(self, "quote_currency", self.quote_currency.strip().upper())

    def _validate(self) -> None:
        """Check the identifier, currency and venue/asset-class agreement.

        Raises:
            ValidationError: If the identifier or currency is malformed, or the
                venue does not list this asset class. The last check catches a
                configuration error - an equity market pointed at a crypto
                venue - at construction rather than at the first data request.
        """
        if not self.identifier:
            message = "market identifier must not be empty"
            raise ValidationError(message, context={"exchange": self.exchange.code})
        if len(self.quote_currency) != _CURRENCY_CODE_LENGTH or not self.quote_currency.isalpha():
            message = "quote currency must be a three-letter ISO 4217 code"
            raise ValidationError(
                message,
                context={"market": self.identifier, "quote_currency": self.quote_currency},
            )
        if self.exchange.asset_classes and self.asset_class not in self.exchange.asset_classes:
            message = "exchange does not list this asset class"
            raise ValidationError(
                message,
                context={
                    "market": self.identifier,
                    "exchange": self.exchange.code,
                    "asset_class": str(self.asset_class),
                    "listed": [str(item) for item in self.exchange.asset_classes],
                },
            )

    @property
    def is_continuous(self) -> bool:
        """Return whether this market trades without a daily boundary."""
        return self.exchange.continuous or self.asset_class.trades_continuously

    def is_open(self, moment: datetime) -> bool:
        """Return whether the market is trading at an instant.

        Args:
            moment: The instant to test; must be timezone-aware.

        Returns:
            ``True`` when the venue is open.

        Raises:
            ValidationError: If ``moment`` is naive.
        """
        return self.exchange.is_open(moment)

    def __str__(self) -> str:
        """Return the market identifier."""
        return self.identifier
