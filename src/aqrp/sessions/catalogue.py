"""Catalogues: the set of sessions that applies to one kind of market.

A session definition on its own answers nothing. "Is the market open?" needs a
*set* of definitions and the calendars they defer to, and which set applies
depends on what is being traded: an FX pair has four macro sessions and no
exchange, an equity has one venue's three phases and no macro sessions, a
digital asset has both and no weekend.

:class:`SessionCatalogue` is that set. It is the unit a
:class:`~aqrp.sessions.engine.SessionEngine` is constructed from, and the unit a
deployment overrides when it disagrees with a convention.

The seven supported asset classes map onto catalogues as follows:

===============  ===========================================================
Forex            Four macro sessions, the overlap, the transition, four kill
                 zones and the Asian range. Calendar: ``FOREX``.
Crypto           The same macro windows on every day of the week, plus a
                 whole-day window. Calendar: ``CRYPTO``.
Stocks           One venue's pre-market, regular and post-market phases.
                 Calendar: the venue's own.
Indices          The venue's phases for the cash index, on the venue's
                 calendar. Index CFDs follow the underlying venue.
Futures          An overnight phase and a day phase either side of the daily
                 halt. Calendar: the venue's own.
Options          The listing venue's phases; options trade the venue's hours.
CFDs             The underlying's catalogue. A CFD has no venue of its own,
                 and modelling one would invent hours.
===============  ===========================================================

The last row is the important one. A CFD is a contract *about* an instrument
traded somewhere else, so its hours are the underlying's minus whatever the
issuer chooses to withhold. The platform models the underlying's and records
that the issuer's may be narrower, because the alternative - inventing a
broker-specific schedule - would be a fiction the results could not be corrected
for.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import time
from typing import TYPE_CHECKING, Any

from aqrp.core.errors import NotFoundError, ValidationError
from aqrp.domain.enums import AssetClass
from aqrp.sessions.calendars import CalendarRegistry, TradingCalendar
from aqrp.sessions.definitions import (
    SessionDefinition,
    SessionKind,
    asian_range_definition,
    crypto_definitions,
    equity_definitions,
    forex_definitions,
    futures_definitions,
    kill_zone_definitions,
    overlap_definitions,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

__all__ = [
    "EXCHANGE_PROFILES",
    "ExchangeProfile",
    "SessionCatalogue",
    "catalogue_for_asset_class",
    "catalogue_for_exchange",
    "crypto_catalogue",
    "forex_catalogue",
    "supported_exchanges",
]


@dataclass(frozen=True, slots=True)
class ExchangeProfile:
    """The trading hours of one venue, as the platform ships them.

    Attributes:
        code: Venue code; also the calendar code.
        name: Human-readable venue name.
        timezone: The venue's IANA zone.
        asset_classes: Instrument families the venue lists.
        regular: Local open and close of the continuous session.
        pre_market: Local open and close of the pre-market phase, or ``None``.
        post_market: Local open and close of the post-market phase, or ``None``.
        day_open: Local time a futures venue's day session begins, splitting the
            trading day into an overnight and a day phase.
        continuous_style: Whether the venue trades a futures-style day - opening
            the previous evening and running past midnight - rather than an
            equity-style day inside one calendar date.
        default_asset_class: The family used when a caller names none.

    Example:
        >>> EXCHANGE_PROFILES["XNYS"].timezone
        'America/New_York'
    """

    code: str
    name: str
    timezone: str
    asset_classes: frozenset[AssetClass]
    regular: tuple[time, time]
    default_asset_class: AssetClass = AssetClass.EQUITY
    pre_market: tuple[time, time] | None = None
    post_market: tuple[time, time] | None = None
    day_open: time | None = None
    continuous_style: bool = False

    def definitions(self, asset_class: AssetClass | None = None) -> tuple[SessionDefinition, ...]:
        """Return this venue's session definitions.

        Args:
            asset_class: The family to tag the definitions with;
                :attr:`default_asset_class` when omitted.

        Returns:
            The phases.

        Raises:
            ValidationError: If the venue does not list the requested class.
        """
        listed = self.resolve_asset_class(asset_class)
        if self.continuous_style:
            return futures_definitions(
                self.code,
                self.timezone,
                opens_at=self.regular[0],
                closes_at=self.regular[1],
                day_open=self.day_open,
                asset_class=listed,
            )
        return equity_definitions(
            self.code,
            self.timezone,
            regular=self.regular,
            pre_market=self.pre_market,
            post_market=self.post_market,
            asset_class=listed,
        )

    def resolve_asset_class(self, asset_class: AssetClass | None) -> AssetClass:
        """Return the family to build definitions for, checking it is listed.

        Args:
            asset_class: The requested family, or ``None`` for the default.

        Returns:
            The family.

        Raises:
            ValidationError: If the venue does not list the requested family.
                Checked rather than ignored, because an option catalogue built
                from a venue that lists no options would produce plausible
                windows for a market that does not exist.
        """
        listed = asset_class or self.default_asset_class
        if listed not in self.asset_classes:
            message = "exchange does not list this asset class"
            raise ValidationError(
                message,
                context={
                    "exchange": self.code,
                    "asset_class": listed.value,
                    "listed": sorted(item.value for item in self.asset_classes),
                },
            )
        return listed


#: The venues the platform ships hours for. Every one of these is a *published*
#: schedule; a venue whose hours a deployment knows better is registered by
#: building its own catalogue rather than by editing this table.
EXCHANGE_PROFILES: dict[str, ExchangeProfile] = {
    profile.code: profile
    for profile in (
        ExchangeProfile(
            code="XNYS",
            name="New York Stock Exchange",
            timezone="America/New_York",
            asset_classes=frozenset({AssetClass.EQUITY, AssetClass.INDEX, AssetClass.OPTION}),
            regular=(time(9, 30), time(16, 0)),
            pre_market=(time(4, 0), time(9, 30)),
            post_market=(time(16, 0), time(20, 0)),
        ),
        ExchangeProfile(
            code="XNAS",
            name="Nasdaq Stock Market",
            timezone="America/New_York",
            asset_classes=frozenset({AssetClass.EQUITY, AssetClass.INDEX, AssetClass.OPTION}),
            regular=(time(9, 30), time(16, 0)),
            pre_market=(time(4, 0), time(9, 30)),
            post_market=(time(16, 0), time(20, 0)),
        ),
        ExchangeProfile(
            code="XLON",
            name="London Stock Exchange",
            timezone="Europe/London",
            asset_classes=frozenset({AssetClass.EQUITY, AssetClass.INDEX}),
            regular=(time(8, 0), time(16, 30)),
            pre_market=(time(5, 5), time(7, 50)),
        ),
        ExchangeProfile(
            code="XETR",
            name="Deutsche Boerse Xetra",
            timezone="Europe/Berlin",
            asset_classes=frozenset({AssetClass.EQUITY, AssetClass.INDEX}),
            regular=(time(9, 0), time(17, 30)),
        ),
        ExchangeProfile(
            code="XPAR",
            name="Euronext Paris",
            timezone="Europe/Paris",
            asset_classes=frozenset({AssetClass.EQUITY, AssetClass.INDEX}),
            regular=(time(9, 0), time(17, 30)),
        ),
        ExchangeProfile(
            code="XTKS",
            name="Tokyo Stock Exchange",
            timezone="Asia/Tokyo",
            asset_classes=frozenset({AssetClass.EQUITY, AssetClass.INDEX}),
            regular=(time(9, 0), time(15, 30)),
        ),
        ExchangeProfile(
            code="XHKG",
            name="Hong Kong Exchanges and Clearing",
            timezone="Asia/Hong_Kong",
            asset_classes=frozenset({AssetClass.EQUITY, AssetClass.INDEX}),
            regular=(time(9, 30), time(16, 0)),
        ),
        ExchangeProfile(
            code="XASX",
            name="Australian Securities Exchange",
            timezone="Australia/Sydney",
            asset_classes=frozenset({AssetClass.EQUITY, AssetClass.INDEX}),
            regular=(time(10, 0), time(16, 0)),
        ),
        ExchangeProfile(
            code="XSES",
            name="Singapore Exchange",
            timezone="Asia/Singapore",
            asset_classes=frozenset({AssetClass.EQUITY, AssetClass.INDEX}),
            regular=(time(9, 0), time(17, 0)),
        ),
        ExchangeProfile(
            code="CMES",
            name="CME Group",
            timezone="America/Chicago",
            asset_classes=frozenset(
                {AssetClass.FUTURE, AssetClass.INDEX, AssetClass.COMMODITY, AssetClass.RATE}
            ),
            regular=(time(17, 0), time(16, 0)),
            default_asset_class=AssetClass.FUTURE,
            day_open=time(8, 30),
            continuous_style=True,
        ),
        ExchangeProfile(
            code="IFUS",
            name="ICE Futures US",
            timezone="America/New_York",
            asset_classes=frozenset({AssetClass.FUTURE, AssetClass.COMMODITY}),
            regular=(time(20, 0), time(18, 0)),
            default_asset_class=AssetClass.FUTURE,
            day_open=time(8, 0),
            continuous_style=True,
        ),
    )
}


@dataclass(frozen=True, slots=True)
class SessionCatalogue:
    """A named set of session definitions and the calendars they defer to.

    Attributes:
        name: What this catalogue describes - ``forex``, ``xnys_equity``.
        definitions: The definitions, in the order they should be reported.
        calendars: The registry the definitions' ``calendar`` codes resolve
            against. Held here rather than looked up globally so that a
            deployment which amends a calendar amends it for one catalogue.
        asset_class: The family this catalogue is for, when it is specific to
            one.

    Example:
        >>> catalogue = forex_catalogue()
        >>> catalogue.name
        'forex'
        >>> "london" in catalogue
        True
        >>> [d.name for d in catalogue.of_kind(SessionKind.OVERLAP)]
        ['london_new_york_overlap']
    """

    name: str
    definitions: tuple[SessionDefinition, ...]
    calendars: CalendarRegistry = field(default_factory=CalendarRegistry, compare=False)
    asset_class: AssetClass | None = None

    def __post_init__(self) -> None:
        """Validate the catalogue.

        Raises:
            ValidationError: If it is empty, or two definitions share a name.
                Duplicate names would make a session filter ambiguous and a
                session label meaningless, both silently.
        """
        if not self.definitions:
            message = "a session catalogue must hold at least one definition"
            raise ValidationError(message, context={"catalogue": self.name})
        seen: set[str] = set()
        for definition in self.definitions:
            if definition.name in seen:
                message = "duplicate session name in a catalogue"
                raise ValidationError(
                    message, context={"catalogue": self.name, "session": definition.name}
                )
            seen.add(definition.name)
        for definition in self.definitions:
            if definition.calendar and definition.calendar not in self.calendars:
                message = "session definition names a calendar the catalogue does not hold"
                raise ValidationError(
                    message,
                    context={
                        "catalogue": self.name,
                        "session": definition.name,
                        "calendar": definition.calendar,
                        "available": self.calendars.codes(),
                    },
                )

    def __contains__(self, name: str) -> bool:
        """Return whether a session name is defined here."""
        return any(definition.name == name for definition in self.definitions)

    def __len__(self) -> int:
        """Return how many definitions the catalogue holds."""
        return len(self.definitions)

    def __iter__(self) -> Iterator[SessionDefinition]:
        """Iterate over the definitions in report order."""
        return iter(self.definitions)

    def names(self) -> tuple[str, ...]:
        """Return every session name, in report order."""
        return tuple(definition.name for definition in self.definitions)

    def get(self, name: str) -> SessionDefinition:
        """Return one definition by name.

        Args:
            name: The session name.

        Returns:
            The definition.

        Raises:
            NotFoundError: If the catalogue does not define it.
        """
        for definition in self.definitions:
            if definition.name == name:
                return definition
        message = "no session with this name in the catalogue"
        raise NotFoundError(
            message, context={"catalogue": self.name, "session": name, "available": self.names()}
        )

    def of_kind(self, *kinds: SessionKind) -> tuple[SessionDefinition, ...]:
        """Return the definitions of one or more kinds.

        Args:
            *kinds: The kinds to select.

        Returns:
            The matching definitions in report order.
        """
        wanted = set(kinds)
        return tuple(definition for definition in self.definitions if definition.kind in wanted)

    def primary(self) -> tuple[SessionDefinition, ...]:
        """Return the definitions that tile the day rather than nest inside it.

        Returns:
            The macro and exchange definitions - the ones "which session is this
            bar in?" has a single answer among.
        """
        return tuple(definition for definition in self.definitions if definition.kind.is_primary)

    def calendar_for(self, definition: SessionDefinition) -> TradingCalendar | None:
        """Return the calendar a definition defers to.

        Args:
            definition: The definition.

        Returns:
            The calendar, or ``None`` when the definition names none and
            therefore observes only its own weekday set.

        Raises:
            NotFoundError: If the definition names a calendar the registry does
                not hold. Cannot occur for a catalogue built by this module,
                which validates the reference at construction.
        """
        return self.calendars.get(definition.calendar) if definition.calendar else None

    def with_definitions(self, *added: SessionDefinition) -> SessionCatalogue:
        """Return a copy with further definitions appended.

        The supported path for a user-defined session: build it, add it, and it
        is thereafter indistinguishable from a built-in one.

        Args:
            *added: The definitions to add.

        Returns:
            A new catalogue.

        Raises:
            ValidationError: If an added name collides with an existing one.

        Example:
            >>> from datetime import time
            >>> from aqrp.sessions.definitions import utc_window
            >>> extended = forex_catalogue().with_definitions(
            ...     utc_window("my_window", time(9, 0), time(11, 0))
            ... )
            >>> "my_window" in extended
            True
        """
        return SessionCatalogue(
            name=self.name,
            definitions=(*self.definitions, *added),
            calendars=self.calendars,
            asset_class=self.asset_class,
        )

    def filtered(self, names: Iterable[str]) -> SessionCatalogue:
        """Return a copy holding only the named definitions.

        Args:
            names: The session names to keep, in any order.

        Returns:
            A new catalogue in this catalogue's report order.

        Raises:
            NotFoundError: If a name is not defined here.
            ValidationError: If the selection is empty.
        """
        wanted = list(names)
        for name in wanted:
            self.get(name)
        kept = tuple(
            definition for definition in self.definitions if definition.name in set(wanted)
        )
        return SessionCatalogue(
            name=self.name,
            definitions=kept,
            calendars=self.calendars,
            asset_class=self.asset_class,
        )

    def describe(self) -> dict[str, Any]:
        """Return the catalogue as a JSON-ready mapping."""
        return {
            "name": self.name,
            "asset_class": self.asset_class.value if self.asset_class else None,
            "sessions": [definition.describe() for definition in self.definitions],
            "calendars": sorted(
                {definition.calendar for definition in self.definitions if definition.calendar}
            ),
        }


def forex_catalogue(calendars: CalendarRegistry | None = None) -> SessionCatalogue:
    """Return the catalogue for spot foreign exchange.

    Args:
        calendars: The calendar registry to resolve against; the built-ins when
            omitted.

    Returns:
        Four macro sessions, the London-New York overlap, the Tokyo-London
        transition, the four kill zones and the Asian range - eleven definitions
        in all.

    Example:
        >>> len(forex_catalogue())
        11
    """
    return SessionCatalogue(
        name="forex",
        definitions=(
            *forex_definitions(),
            *overlap_definitions(),
            *kill_zone_definitions(),
            asian_range_definition(),
        ),
        calendars=calendars or CalendarRegistry(),
        asset_class=AssetClass.FX,
    )


def crypto_catalogue(calendars: CalendarRegistry | None = None) -> SessionCatalogue:
    """Return the catalogue for continuously traded digital assets.

    Args:
        calendars: The calendar registry; the built-ins when omitted.

    Returns:
        The four macro windows on every day of the week, plus the whole-day
        window.

    Example:
        >>> crypto_catalogue().names()[-1]
        'crypto_day'
    """
    return SessionCatalogue(
        name="crypto",
        definitions=crypto_definitions(),
        calendars=calendars or CalendarRegistry(),
        asset_class=AssetClass.CRYPTO,
    )


def catalogue_for_exchange(
    code: str,
    asset_class: AssetClass | None = None,
    calendars: CalendarRegistry | None = None,
) -> SessionCatalogue:
    """Return the catalogue for one venue.

    Args:
        code: The venue code, case-insensitive.
        asset_class: The family to tag the definitions with; the venue's first
            listed class when omitted.
        calendars: The calendar registry; the built-ins when omitted.

    Returns:
        The venue's phases.

    Raises:
        NotFoundError: If the platform ships no hours for that venue. The
            message lists the venues it does, because the usual cause is a
            spelling that differs from the MIC.
        ValidationError: If the venue does not list the requested class.

    Example:
        >>> catalogue_for_exchange("XNYS").names()
        ('xnys_pre_market', 'xnys_regular', 'xnys_post_market')
    """
    profile = EXCHANGE_PROFILES.get(code.upper())
    if profile is None:
        message = "no trading hours shipped for this exchange"
        raise NotFoundError(message, context={"exchange": code, "available": supported_exchanges()})
    listed = profile.resolve_asset_class(asset_class)
    return SessionCatalogue(
        name=f"{profile.code.lower()}_{listed.value}",
        definitions=profile.definitions(listed),
        calendars=calendars or CalendarRegistry(),
        asset_class=listed,
    )


def catalogue_for_asset_class(
    asset_class: AssetClass,
    exchange: str | None = None,
    calendars: CalendarRegistry | None = None,
) -> SessionCatalogue:
    """Return the catalogue that applies to an asset class.

    Args:
        asset_class: The family being traded.
        exchange: The venue, required for every exchange-traded class. Ignored
            for FX and crypto, which have no venue.
        calendars: The calendar registry; the built-ins when omitted.

    Returns:
        The catalogue.

    Raises:
        ValidationError: If an exchange-traded class is requested without a
            venue. The platform refuses rather than picking a default, because
            "the equity session" is not a thing - Tokyo's and New York's share
            no hour of the day.
        NotFoundError: If the venue is unknown.

    Example:
        >>> from aqrp.domain.enums import AssetClass
        >>> catalogue_for_asset_class(AssetClass.FX).name
        'forex'
        >>> catalogue_for_asset_class(AssetClass.EQUITY, "XNAS").names()[1]
        'xnas_regular'
    """
    if asset_class is AssetClass.FX:
        return forex_catalogue(calendars)
    if asset_class is AssetClass.CRYPTO:
        return crypto_catalogue(calendars)
    if exchange is None:
        message = "an exchange is required for this asset class"
        raise ValidationError(
            message,
            context={
                "asset_class": asset_class.value,
                "reason": "venues in different regions share no trading hours",
                "available": supported_exchanges(),
            },
        )
    return catalogue_for_exchange(exchange, asset_class, calendars)


def supported_exchanges() -> tuple[str, ...]:
    """Return every venue the platform ships trading hours for.

    Returns:
        The venue codes, sorted.

    Example:
        >>> supported_exchanges()[:3]
        ('CMES', 'IFUS', 'XASX')
    """
    return tuple(sorted(EXCHANGE_PROFILES))
