"""Market session engine.

Answers the question every other quantitative module has to ask before it can
say anything: *what was the market doing when this bar happened?*

A price series is not a uniform sequence of observations. The same instrument
behaves differently at 03:00 and at 14:00, and the difference is larger than
most of the effects a study is trying to measure. A rule validated on a series
that averages the Tokyo and London sessions together has been validated on a
market that does not exist.

Three layers, each usable on its own::

    from aqrp.sessions import SessionEngine, get_calendar, session_features

    calendar = get_calendar("XNYS")  # which days, and how long
    engine = SessionEngine.for_forex()  # which windows, and where in them
    features = session_features(chunk, engine)  # one column per session

**Rules generate instants; instants are never stored.** A session is
"08:00 Europe/London", not a UTC offset, because the offset changes twice a
year on dates that differ between hemispheres. Every conversion happens in one
place, :meth:`~aqrp.sessions.definitions.SessionDefinition.window_on`, and the
two ill-defined local times - the hour a spring-forward skips and the hour an
autumn fall-back repeats - are resolved by a stated policy rather than by
whatever the standard library does.

**Holidays are rules, not tables.** A rule answers for 2031 without anyone
having maintained a list that far ahead. What no rule generates - a national day
of mourning, a storm, an outage - is not guessed: it is the operator's to supply
through :meth:`~aqrp.sessions.calendars.TradingCalendar.with_extra_holidays`,
and every built-in calendar's :attr:`notes` says what it leaves out.

**Conventions are labelled as conventions.** There is no venue that opens the
foreign-exchange market, and the four macro sessions, the kill zones and the
Asian range are the platform's stated convention rather than a fact. Each says
so in its ``description``, each is replaceable, and nothing in the engine treats
a shipped definition differently from one a user wrote.

**Labelling is vectorised or it is useless.** Seven million bars against eleven
sessions is a labelling problem that must cost a handful of binary searches, not
seventy-seven million interval comparisons. :mod:`aqrp.sessions.metadata` does
it in ``searchsorted`` calls over a few thousand window boundaries.

Boundary
    Layer: **application**. Depends on the kernel, utilities, the domain,
    configuration and observability. It consumes timestamps and
    :class:`~aqrp.domain.chunks.BarChunk` values and knows nothing about where
    they came from, so a series read from a CSV, a database or a plugin is
    labelled identically.

Submodules:
    calendars: Which days a venue trades, and which it cuts short.
    catalogue: The set of sessions that applies to one kind of market.
    definitions: Session rules and the windows they generate.
    engine: The query API - current, next, previous, until open, until close.
    metadata: Vectorised per-candle labels, masks and features.
    profiles: Expected and measured session behaviour, and where they disagree.
    zones: Timezones, offsets, daylight saving and the four reference frames.
"""

from __future__ import annotations

from aqrp.sessions.calendars import (
    CalendarRegistry,
    EasterHoliday,
    ExplicitHoliday,
    FixedHoliday,
    HalfDay,
    HolidayRule,
    Observance,
    OffsetHoliday,
    TradingCalendar,
    WeekdayHoliday,
    builtin_calendars,
    easter_sunday,
    get_calendar,
)
from aqrp.sessions.catalogue import (
    EXCHANGE_PROFILES,
    ExchangeProfile,
    SessionCatalogue,
    catalogue_for_asset_class,
    catalogue_for_exchange,
    crypto_catalogue,
    forex_catalogue,
    supported_exchanges,
)
from aqrp.sessions.definitions import (
    LiquidityTier,
    SessionDefinition,
    SessionKind,
    SessionWindow,
    VolatilityTier,
    asian_range_definition,
    crypto_definitions,
    equity_definitions,
    forex_definitions,
    futures_definitions,
    kill_zone_definitions,
    overlap_definitions,
    utc_window,
)
from aqrp.sessions.engine import SessionEngine, SessionState, TradingWeek
from aqrp.sessions.metadata import (
    CLOSED_LABEL,
    SessionLabels,
    local_dates,
    session_features,
    session_labels,
    session_masks,
)
from aqrp.sessions.profiles import (
    SessionProfile,
    SessionStatistics,
    SessionStatisticsTable,
    expected_profiles,
    measure_sessions,
)
from aqrp.sessions.zones import (
    AmbiguityPolicy,
    DstTransition,
    NonexistentPolicy,
    TimeReference,
    TimeZoneContext,
    TransitionKind,
    dst_transitions,
    is_dst,
    localise,
    next_dst_transition,
    resolve_zone,
    utc_offset,
)

__all__ = [
    "CLOSED_LABEL",
    "EXCHANGE_PROFILES",
    "AmbiguityPolicy",
    "CalendarRegistry",
    "DstTransition",
    "EasterHoliday",
    "ExchangeProfile",
    "ExplicitHoliday",
    "FixedHoliday",
    "HalfDay",
    "HolidayRule",
    "LiquidityTier",
    "NonexistentPolicy",
    "Observance",
    "OffsetHoliday",
    "SessionCatalogue",
    "SessionDefinition",
    "SessionEngine",
    "SessionKind",
    "SessionLabels",
    "SessionProfile",
    "SessionState",
    "SessionStatistics",
    "SessionStatisticsTable",
    "SessionWindow",
    "TimeReference",
    "TimeZoneContext",
    "TradingCalendar",
    "TradingWeek",
    "TransitionKind",
    "VolatilityTier",
    "WeekdayHoliday",
    "asian_range_definition",
    "builtin_calendars",
    "catalogue_for_asset_class",
    "catalogue_for_exchange",
    "crypto_catalogue",
    "crypto_definitions",
    "dst_transitions",
    "easter_sunday",
    "equity_definitions",
    "expected_profiles",
    "forex_catalogue",
    "forex_definitions",
    "futures_definitions",
    "get_calendar",
    "is_dst",
    "kill_zone_definitions",
    "local_dates",
    "localise",
    "measure_sessions",
    "next_dst_transition",
    "overlap_definitions",
    "resolve_zone",
    "session_features",
    "session_labels",
    "session_masks",
    "supported_exchanges",
    "utc_offset",
    "utc_window",
]
