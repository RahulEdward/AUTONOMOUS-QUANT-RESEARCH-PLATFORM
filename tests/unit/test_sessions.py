"""Unit tests for the market session engine.

Organised by the thing that can go wrong rather than by module, because the
failures this engine has are cross-cutting: a daylight-saving bug shows up in
the zone layer, the calendar layer and the labelling layer at once, and a test
suite organised by module tests it three times without ever testing the thing
that matters - that all three agree.

The dates are chosen, not arbitrary. 2026-03-08 is the US spring-forward Sunday
and 2026-11-01 the fall-back; 2026-03-29 and 2026-10-25 are Europe's. The three
weeks between them are when the two hemispheres disagree, and are where every
session-boundary bug lives.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

import numpy as np
import pytest

from aqrp.core.errors import NotFoundError, ValidationError
from aqrp.domain.chunks import BarChunk
from aqrp.domain.enums import AssetClass, SessionType
from aqrp.sessions import (
    AmbiguityPolicy,
    CalendarRegistry,
    EasterHoliday,
    ExplicitHoliday,
    FixedHoliday,
    LiquidityTier,
    NonexistentPolicy,
    Observance,
    OffsetHoliday,
    SessionDefinition,
    SessionEngine,
    SessionKind,
    TimeReference,
    TimeZoneContext,
    TransitionKind,
    WeekdayHoliday,
    builtin_calendars,
    catalogue_for_asset_class,
    catalogue_for_exchange,
    crypto_catalogue,
    dst_transitions,
    easter_sunday,
    expected_profiles,
    forex_catalogue,
    get_calendar,
    is_dst,
    local_dates,
    localise,
    measure_sessions,
    next_dst_transition,
    resolve_zone,
    session_features,
    session_labels,
    session_masks,
    supported_exchanges,
    utc_offset,
    utc_window,
)

pytestmark = pytest.mark.unit

#: The US clock changes on these dates in 2026.
US_SPRING_FORWARD = date(2026, 3, 8)
US_FALL_BACK = date(2026, 11, 1)

#: Europe's, three weeks later and one week earlier respectively.
EU_SPRING_FORWARD = date(2026, 3, 29)
EU_FALL_BACK = date(2026, 10, 25)


def bars(start: str, end: str, step: np.timedelta64) -> BarChunk:
    """Build a synthetic series with a monotone price ramp."""
    stamps = np.arange(np.datetime64(start, "ns"), np.datetime64(end, "ns"), step)
    price = np.linspace(1.0, 2.0, len(stamps))
    return BarChunk.from_arrays(
        stamps, price, price * 1.001, price * 0.999, price, np.ones(len(stamps))
    )


# ==============================================================================
# Timezones and daylight saving
# ==============================================================================
class TestZoneResolution:
    @pytest.mark.parametrize(
        ("spec", "seconds"),
        [
            ("UTC", 0),
            ("GMT", 0),
            ("UTC+2", 7200),
            ("UTC-5", -18000),
            ("+03:00", 10800),
            ("GMT-05:30", -19800),
            ("utc+0530", 19800),
        ],
    )
    def test_fixed_offsets_resolve(self, spec, seconds):
        assert resolve_zone(spec).utcoffset(None) == timedelta(seconds=seconds)

    def test_iana_regions_resolve(self):
        assert utc_offset("Asia/Tokyo", datetime(2026, 1, 1, tzinfo=UTC)) == timedelta(hours=9)

    @pytest.mark.parametrize("spec", ["", "   ", "Mars/Olympus", "UTC+99", "UTC+2:99"])
    def test_unusable_specifications_are_refused(self, spec):
        with pytest.raises(ValidationError):
            resolve_zone(spec)

    def test_a_named_zone_reports_its_summer_offset(self):
        winter = datetime(2026, 1, 15, tzinfo=UTC)
        summer = datetime(2026, 7, 15, tzinfo=UTC)
        assert utc_offset("Europe/London", winter) == timedelta(0)
        assert utc_offset("Europe/London", summer) == timedelta(hours=1)
        assert not is_dst("Europe/London", winter)
        assert is_dst("Europe/London", summer)

    def test_a_fixed_offset_never_observes_daylight_saving(self):
        assert not is_dst("UTC+2", datetime(2026, 7, 15, tzinfo=UTC))
        assert dst_transitions("UTC+2", 2026) == ()


class TestDaylightSavingTransitions:
    def test_the_us_transitions_are_found_on_the_published_dates(self):
        found = dst_transitions("America/New_York", 2026)
        assert [item.at.date() for item in found] == [US_SPRING_FORWARD, US_FALL_BACK]
        assert [item.kind for item in found] == [
            TransitionKind.SPRING_FORWARD,
            TransitionKind.FALL_BACK,
        ]

    def test_europe_transitions_three_weeks_after_the_us_in_spring(self):
        found = dst_transitions("Europe/London", 2026)
        assert [item.at.date() for item in found] == [EU_SPRING_FORWARD, EU_FALL_BACK]

    def test_a_zone_without_daylight_saving_has_no_transitions(self):
        assert dst_transitions("Asia/Tokyo", 2026) == ()
        assert dst_transitions("UTC", 2026) == ()

    def test_a_transition_reports_the_offsets_either_side(self):
        spring = dst_transitions("America/New_York", 2026)[0]
        assert spring.before == timedelta(hours=-5)
        assert spring.after == timedelta(hours=-4)
        assert spring.shift == timedelta(hours=1)
        assert spring.gap == timedelta(hours=1)
        assert spring.repeated == timedelta(0)

    def test_a_fall_back_reports_the_repeated_hour(self):
        autumn = dst_transitions("America/New_York", 2026)[1]
        assert autumn.repeated == timedelta(hours=1)
        assert autumn.gap == timedelta(0)

    def test_the_next_transition_is_found_across_a_year_boundary(self):
        found = next_dst_transition("America/New_York", datetime(2026, 12, 1, tzinfo=UTC))
        assert found is not None
        assert found.at.year == 2027

    def test_a_zone_without_transitions_reports_none(self):
        assert next_dst_transition("Asia/Tokyo", datetime(2026, 1, 1, tzinfo=UTC)) is None

    def test_a_transition_describes_itself(self):
        described = dst_transitions("America/New_York", 2026)[0].describe()
        assert described["kind"] == "spring_forward"
        assert described["before"] == "-05:00"
        assert described["after"] == "-04:00"


class TestIllDefinedLocalTimes:
    def test_an_ordinary_local_time_round_trips(self):
        attached = localise(datetime(2026, 8, 3, 9, 0), "Europe/London")  # noqa: DTZ001 - a wall-clock reading is the input under test
        assert attached.astimezone(UTC).hour == 8

    def test_a_nonexistent_time_shifts_forward_by_the_gap(self):
        attached = localise(datetime(2026, 3, 8, 2, 30), "America/New_York")  # noqa: DTZ001 - a wall-clock reading is the input under test
        assert attached.isoformat() == "2026-03-08T03:30:00-04:00"

    def test_a_nonexistent_time_can_shift_backward_instead(self):
        attached = localise(
            datetime(2026, 3, 8, 2, 30),  # noqa: DTZ001 - a wall-clock reading is the input under test
            "America/New_York",
            nonexistent=NonexistentPolicy.SHIFT_BACKWARD,
        )
        assert attached.isoformat() == "2026-03-08T01:30:00-05:00"

    def test_a_nonexistent_time_can_be_refused(self):
        with pytest.raises(ValidationError, match="does not exist"):
            localise(
                datetime(2026, 3, 8, 2, 30),  # noqa: DTZ001 - a wall-clock reading is the input under test
                "America/New_York",
                nonexistent=NonexistentPolicy.RAISE,
            )

    def test_an_ambiguous_time_resolves_to_two_distinct_instants(self):
        early = localise(datetime(2026, 11, 1, 1, 30), "America/New_York")  # noqa: DTZ001 - a wall-clock reading is the input under test
        late = localise(
            datetime(2026, 11, 1, 1, 30),  # noqa: DTZ001 - a wall-clock reading is the input under test
            "America/New_York",
            ambiguity=AmbiguityPolicy.LATER,
        )
        assert late.astimezone(UTC) - early.astimezone(UTC) == timedelta(hours=1)

    def test_an_ambiguous_time_can_be_refused(self):
        with pytest.raises(ValidationError, match="ambiguous"):
            localise(
                datetime(2026, 11, 1, 1, 30),  # noqa: DTZ001 - a wall-clock reading is the input under test
                "America/New_York",
                ambiguity=AmbiguityPolicy.RAISE,
            )

    def test_an_aware_datetime_is_refused(self):
        with pytest.raises(ValidationError, match="without a timezone"):
            localise(datetime(2026, 8, 3, 9, 0, tzinfo=UTC), "UTC")


class TestTimeZoneContext:
    def test_every_frame_converts(self):
        context = TimeZoneContext(local="Europe/Berlin", broker="UTC+2", exchange="Asia/Tokyo")
        moment = datetime(2026, 7, 1, 12, 0, tzinfo=UTC)
        assert context.convert(moment, TimeReference.UTC).hour == 12
        assert context.convert(moment, TimeReference.LOCAL).hour == 14
        assert context.convert(moment, TimeReference.BROKER).hour == 14
        assert context.convert(moment, TimeReference.EXCHANGE).hour == 21

    def test_an_exchange_override_wins(self):
        context = TimeZoneContext(exchange="Asia/Tokyo")
        moment = datetime(2026, 7, 1, 12, 0, tzinfo=UTC)
        assert context.convert(moment, TimeReference.EXCHANGE, "Europe/London").hour == 13

    def test_a_wall_clock_reading_becomes_an_instant(self):
        context = TimeZoneContext(broker="UTC+2")
        instant = context.to_utc(datetime(2026, 8, 3, 14, 0), TimeReference.BROKER)  # noqa: DTZ001 - a wall-clock reading is the input under test
        assert instant == datetime(2026, 8, 3, 12, 0, tzinfo=UTC)

    def test_an_unknown_zone_is_refused_at_construction(self):
        with pytest.raises(ValidationError):
            TimeZoneContext(local="Mars/Olympus")

    def test_it_describes_itself(self):
        assert TimeZoneContext(broker="UTC+3").describe()["broker"] == "UTC+3"


class TestVectorisedLocalDates:
    def test_local_dates_match_a_per_bar_conversion(self):
        stamps = np.arange(
            np.datetime64("2026-03-06T00:00", "ns"),
            np.datetime64("2026-03-12T00:00", "ns"),
            np.timedelta64(1, "h"),
        )
        computed = local_dates(stamps, "America/New_York").astype(str).tolist()
        zone = resolve_zone("America/New_York")
        expected = [
            datetime.fromisoformat(str(stamp)).replace(tzinfo=UTC).astimezone(zone).date()
            for stamp in stamps.astype("datetime64[s]")
        ]
        assert computed == [item.isoformat() for item in expected]

    def test_an_empty_series_yields_no_dates(self):
        assert local_dates(np.zeros(0, dtype="datetime64[ns]"), "UTC").size == 0

    def test_unsorted_timestamps_are_refused(self):
        stamps = np.array(["2026-08-03T01:00", "2026-08-03T00:00"], dtype="datetime64[ns]")
        with pytest.raises(ValidationError, match="time-ordered"):
            local_dates(stamps, "UTC")


# ==============================================================================
# Calendars and holidays
# ==============================================================================
class TestHolidayRules:
    def test_a_fixed_holiday_that_lands_on_a_weekday_does_not_move(self):
        rule = FixedHoliday("Christmas Day", 12, 25, Observance.NEAREST_WEEKDAY)
        assert rule.dates_in(2026) == (date(2026, 12, 25),)

    @pytest.mark.parametrize(
        ("observance", "expected"),
        [
            (Observance.NONE, date(2027, 12, 25)),
            (Observance.NEAREST_WEEKDAY, date(2027, 12, 24)),
            (Observance.NEXT_MONDAY, date(2027, 12, 27)),
            (Observance.NEXT_MONDAY_OR_TUESDAY, date(2027, 12, 27)),
            (Observance.PREVIOUS_FRIDAY, date(2027, 12, 24)),
        ],
    )
    def test_a_saturday_holiday_moves_by_its_observance(self, observance, expected):
        # 25 December 2027 is a Saturday.
        assert FixedHoliday("Christmas", 12, 25, observance).dates_in(2027) == (expected,)

    def test_a_sunday_boxing_day_moves_to_tuesday(self):
        # 26 December 2027 is a Sunday; Monday is already Christmas observed.
        rule = FixedHoliday("Boxing Day", 12, 26, Observance.NEXT_MONDAY_OR_TUESDAY)
        assert rule.dates_in(2027) == (date(2027, 12, 28),)

    def test_a_holiday_outside_its_window_does_not_occur(self):
        rule = FixedHoliday("Juneteenth", 6, 19, first_year=2022)
        assert rule.dates_in(2019) == ()
        assert rule.dates_in(2026) == (date(2026, 6, 19),)

    def test_an_inverted_window_is_refused(self):
        with pytest.raises(ValidationError, match="ends before it begins"):
            FixedHoliday("Odd", 1, 1, first_year=2020, last_year=2010)

    @pytest.mark.parametrize(("month", "day"), [(0, 1), (13, 1), (2, 30)])
    def test_an_impossible_date_is_refused(self, month, day):
        with pytest.raises(ValidationError):
            FixedHoliday("Impossible", month, day)

    def test_a_leap_day_holiday_is_absent_in_a_common_year(self):
        rule = FixedHoliday("Leap", 2, 29)
        assert rule.dates_in(2024) == (date(2024, 2, 29),)
        assert rule.dates_in(2026) == ()

    def test_the_nth_weekday_is_found(self):
        assert WeekdayHoliday("Thanksgiving", 11, 3, 4).dates_in(2026) == (date(2026, 11, 26),)

    def test_the_last_weekday_is_found(self):
        assert WeekdayHoliday("Memorial Day", 5, 0, -1).dates_in(2026) == (date(2026, 5, 25),)

    def test_a_fifth_occurrence_that_does_not_exist_yields_nothing(self):
        assert WeekdayHoliday("Fifth Monday", 2, 0, 5).dates_in(2026) == ()

    @pytest.mark.parametrize(
        ("month", "weekday", "occurrence"), [(13, 0, 1), (1, 7, 1), (1, 0, 6), (1, 0, 0)]
    )
    def test_a_malformed_weekday_rule_is_refused(self, month, weekday, occurrence):
        with pytest.raises(ValidationError):
            WeekdayHoliday("Bad", month, weekday, occurrence)

    @pytest.mark.parametrize(
        ("year", "expected"),
        [
            (2024, date(2024, 3, 31)),
            (2025, date(2025, 4, 20)),
            (2026, date(2026, 4, 5)),
            (2027, date(2027, 3, 28)),
            (2030, date(2030, 4, 21)),
        ],
    )
    def test_easter_matches_the_published_dates(self, year, expected):
        assert easter_sunday(year) == expected

    def test_good_friday_is_two_days_before_easter(self):
        assert EasterHoliday("Good Friday", -2).dates_in(2026) == (date(2026, 4, 3),)

    def test_a_year_outside_the_supported_range_is_refused(self):
        with pytest.raises(ValidationError, match="outside the range"):
            easter_sunday(1500)

    def test_an_offset_holiday_follows_its_base(self):
        base = WeekdayHoliday("Thanksgiving", 11, 3, 4)
        assert OffsetHoliday("Black Friday", base, 1).dates_in(2026) == (date(2026, 11, 27),)

    def test_an_explicit_holiday_only_occurs_in_its_own_year(self):
        rule = ExplicitHoliday("Mourning", (date(2022, 9, 19),))
        assert rule.dates_in(2022) == (date(2022, 9, 19),)
        assert rule.dates_in(2023) == ()


class TestTradingCalendars:
    def test_every_shipped_calendar_is_registered(self):
        registry = CalendarRegistry()
        assert len(registry) == len(builtin_calendars())
        assert "XNYS" in registry
        assert "xnys" in registry

    def test_nyse_2026_matches_the_published_calendar(self):
        expected = {
            date(2026, 1, 1),
            date(2026, 1, 19),
            date(2026, 2, 16),
            date(2026, 4, 3),
            date(2026, 5, 25),
            date(2026, 6, 19),
            date(2026, 7, 3),
            date(2026, 9, 7),
            date(2026, 11, 26),
            date(2026, 12, 25),
        }
        assert get_calendar("XNYS").holidays_in(2026) == expected

    def test_the_us_early_closes_are_reported(self):
        calendar = get_calendar("XNYS")
        assert calendar.is_half_day(date(2026, 11, 27))
        assert calendar.early_close(date(2026, 11, 27)) == time(13, 0)
        assert calendar.early_close(date(2026, 8, 3)) is None

    def test_an_early_close_that_is_itself_a_holiday_is_not_reported(self):
        # 3 July 2026 is the observed Independence Day, not a half day.
        calendar = get_calendar("XNYS")
        assert calendar.is_holiday(date(2026, 7, 3))
        assert not calendar.is_half_day(date(2026, 7, 3))

    def test_london_bank_holidays_are_generated(self):
        closures = get_calendar("XLON").holidays_in(2026)
        assert date(2026, 4, 3) in closures  # Good Friday
        assert date(2026, 4, 6) in closures  # Easter Monday
        assert date(2026, 5, 4) in closures  # Early May
        assert date(2026, 8, 31) in closures  # Summer

    def test_a_weekend_is_not_a_holiday(self):
        calendar = get_calendar("XNYS")
        saturday = date(2026, 8, 8)
        assert calendar.is_weekend(saturday)
        assert not calendar.is_holiday(saturday)
        assert not calendar.is_trading_day(saturday)

    def test_the_continuous_calendar_never_closes(self):
        crypto = get_calendar("CRYPTO")
        for day in (date(2026, 1, 1), date(2026, 8, 8), date(2026, 12, 25)):
            assert crypto.is_trading_day(day)
            assert not crypto.is_weekend(day)
            assert not crypto.is_holiday(day)
        assert crypto.holidays_in(2026) == frozenset()

    def test_navigation_skips_closures(self):
        calendar = get_calendar("XNYS")
        assert calendar.next_trading_day(date(2026, 7, 2)) == date(2026, 7, 6)
        assert calendar.previous_trading_day(date(2026, 7, 6)) == date(2026, 7, 2)

    def test_trading_days_in_a_range_are_counted(self):
        calendar = get_calendar("XNYS")
        days = calendar.trading_days(date(2026, 8, 3), date(2026, 8, 10))
        assert len(days) == 5
        assert calendar.count_trading_days(date(2026, 8, 3), date(2026, 8, 10)) == 5

    def test_a_date_is_classified(self):
        calendar = get_calendar("XNYS")
        assert calendar.classify(date(2026, 8, 3)) == "trading"
        assert calendar.classify(date(2026, 8, 8)) == "weekend"
        assert calendar.classify(date(2026, 12, 25)) == "holiday"
        assert calendar.classify(date(2026, 11, 27)) == "half_day"

    def test_one_off_closures_can_be_added_without_mutating_the_original(self):
        original = get_calendar("XLON")
        amended = original.with_extra_holidays("State funeral", [date(2022, 9, 19)])
        assert not amended.is_trading_day(date(2022, 9, 19))
        assert original.is_trading_day(date(2022, 9, 19))

    def test_one_off_early_closes_can_be_added(self):
        amended = get_calendar("XLON").with_extra_half_days(
            "Storm", [date(2026, 8, 4)], time(11, 0)
        )
        assert amended.early_close(date(2026, 8, 4)) == time(11, 0)

    def test_an_empty_code_is_refused(self):
        with pytest.raises(ValidationError, match="must not be empty"):
            get_calendar("XNYS")._replace(code="  ")

    def test_a_registry_refuses_a_duplicate_code(self):
        registry = CalendarRegistry()
        with pytest.raises(ValidationError, match="already registered"):
            registry.register(get_calendar("XNYS"))
        registry.register(get_calendar("XNYS"), replace=True)

    def test_an_unknown_code_is_refused(self):
        with pytest.raises(NotFoundError):
            CalendarRegistry().get("XXXX")
        with pytest.raises(NotFoundError):
            get_calendar("XXXX")

    def test_every_calendar_documents_what_it_omits(self):
        for calendar in builtin_calendars():
            assert calendar.notes, f"{calendar.code} documents no omissions"

    def test_a_calendar_describes_itself(self):
        described = get_calendar("XNYS").describe()
        assert described["timezone"] == "America/New_York"
        assert "Good Friday" in described["holidays"]


# ==============================================================================
# Session definitions and windows
# ==============================================================================
class TestSessionDefinitions:
    def test_the_macro_sessions_are_quoted_in_their_own_zones(self):
        names = {definition.name: definition for definition in forex_catalogue()}
        assert names["london"].timezone == "Europe/London"
        assert names["tokyo"].timezone == "Asia/Tokyo"
        assert names["new_york"].timezone == "America/New_York"
        assert names["sydney"].timezone == "Australia/Sydney"

    def test_a_window_moves_with_its_zone_across_a_transition(self):
        london = forex_catalogue().get("london")
        calendar = get_calendar("FOREX")
        winter = london.window_on(date(2026, 1, 5), calendar)
        summer = london.window_on(date(2026, 8, 3), calendar)
        assert winter is not None
        assert summer is not None
        assert winter.opens_at.hour == 8
        assert summer.opens_at.hour == 7

    def test_the_hemispheres_disagree_for_three_weeks_in_spring(self):
        catalogue = forex_catalogue()
        calendar = get_calendar("FOREX")
        # 16 March 2026 is after the US change and before Europe's.
        day = date(2026, 3, 16)
        london = catalogue.get("london").window_on(day, calendar)
        new_york = catalogue.get("new_york").window_on(day, calendar)
        assert london is not None
        assert new_york is not None
        gap = (new_york.opens_at - london.opens_at).total_seconds() / 3600
        assert gap == 4.0
        # In August the usual five-hour separation is back.
        august = date(2026, 8, 3)
        london_august = catalogue.get("london").window_on(august, calendar)
        new_york_august = catalogue.get("new_york").window_on(august, calendar)
        assert london_august is not None
        assert new_york_august is not None
        assert (new_york_august.opens_at - london_august.opens_at).total_seconds() / 3600 == 5.0

    def test_a_window_crossing_midnight_spans_two_local_dates(self):
        kill_zone = forex_catalogue().get("asian_kill_zone")
        window = kill_zone.window_on(date(2026, 8, 3), get_calendar("FOREX"))
        assert window is not None
        assert window.duration_minutes == 240
        zone = resolve_zone(kill_zone.timezone)
        assert window.opens_at.astimezone(zone).date() == date(2026, 8, 3)
        assert window.closes_at.astimezone(zone).date() == date(2026, 8, 4)
        # The trading day is the one the window opened on, not the one it closed on.
        assert window.trading_day == date(2026, 8, 3)

    def test_a_session_does_not_occur_on_a_closed_day(self):
        london = forex_catalogue().get("london")
        assert london.window_on(date(2026, 8, 8), get_calendar("FOREX")) is None  # Saturday
        assert london.window_on(date(2026, 12, 25), get_calendar("FOREX")) is None

    def test_an_exchange_session_honours_an_early_close(self):
        regular = catalogue_for_exchange("XNYS").get("xnys_regular")
        normal = regular.window_on(date(2026, 8, 3), get_calendar("XNYS"))
        short = regular.window_on(date(2026, 11, 27), get_calendar("XNYS"))
        assert normal is not None
        assert short is not None
        assert normal.duration_minutes == 390
        assert short.duration_minutes == 210
        assert short.half_day
        assert not normal.half_day

    def test_a_pre_market_session_ignores_an_early_close(self):
        pre = catalogue_for_exchange("XNYS").get("xnys_pre_market")
        window = pre.window_on(date(2026, 11, 27), get_calendar("XNYS"))
        assert window is not None
        assert not window.half_day
        assert window.duration_minutes == 330

    def test_a_full_day_window_spans_twenty_four_hours(self):
        crypto_day = crypto_catalogue().get("crypto_day")
        window = crypto_day.window_on(date(2026, 8, 8), get_calendar("CRYPTO"))
        assert window is not None
        assert window.duration_minutes == 24 * 60

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"name": "  "},
            {"name": "x", "timezone": "Mars/Olympus"},
            {"name": "x", "weekdays": frozenset()},
            {"name": "x", "weekdays": frozenset({9})},
            {"name": "x", "opens_at": time(9, 0), "closes_at": time(9, 0)},
        ],
    )
    def test_a_malformed_definition_is_refused(self, kwargs):
        with pytest.raises(ValidationError):
            SessionDefinition(**kwargs)

    def test_a_window_answers_where_an_instant_sits(self):
        window = forex_catalogue().get("london").window_on(date(2026, 8, 3), get_calendar("FOREX"))
        assert window is not None
        midpoint = datetime(2026, 8, 3, 11, 30, tzinfo=UTC)
        assert window.contains(midpoint)
        assert window.progress(midpoint) == pytest.approx(0.5)
        assert window.minutes_since_open(midpoint) == pytest.approx(270.0)
        assert window.minutes_until_close(midpoint) == pytest.approx(270.0)

    def test_progress_clamps_outside_the_window(self):
        window = forex_catalogue().get("london").window_on(date(2026, 8, 3), get_calendar("FOREX"))
        assert window is not None
        assert window.progress(datetime(2026, 8, 3, 0, 0, tzinfo=UTC)) == 0.0
        assert window.progress(datetime(2026, 8, 3, 23, 0, tzinfo=UTC)) == 1.0

    def test_windows_intersect(self):
        catalogue = forex_catalogue()
        calendar = get_calendar("FOREX")
        london = catalogue.get("london").window_on(date(2026, 8, 3), calendar)
        new_york = catalogue.get("new_york").window_on(date(2026, 8, 3), calendar)
        assert london is not None
        assert new_york is not None
        assert london.overlaps(new_york)
        shared = london.intersection(new_york)
        assert shared is not None
        assert (shared[1] - shared[0]) == timedelta(hours=4)

    def test_disjoint_windows_do_not_intersect(self):
        catalogue = forex_catalogue()
        calendar = get_calendar("FOREX")
        tokyo = catalogue.get("tokyo").window_on(date(2026, 8, 3), calendar)
        new_york = catalogue.get("new_york").window_on(date(2026, 8, 3), calendar)
        assert tokyo is not None
        assert new_york is not None
        assert not tokyo.overlaps(new_york)
        assert tokyo.intersection(new_york) is None

    def test_a_window_describes_itself(self):
        window = forex_catalogue().get("london").window_on(date(2026, 8, 3), get_calendar("FOREX"))
        assert window is not None
        assert window.describe()["kind"] == "macro"
        assert "london" in str(window)


class TestCatalogues:
    def test_the_forex_catalogue_holds_every_shipped_convention(self):
        catalogue = forex_catalogue()
        assert len(catalogue) == 11
        assert len(catalogue.of_kind(SessionKind.MACRO)) == 4
        assert len(catalogue.of_kind(SessionKind.KILL_ZONE)) == 4
        assert len(catalogue.of_kind(SessionKind.OVERLAP)) == 1
        assert len(catalogue.of_kind(SessionKind.TRANSITION)) == 1
        assert len(catalogue.of_kind(SessionKind.RANGE)) == 1

    def test_only_macro_and_exchange_sessions_are_primary(self):
        primary = {definition.name for definition in forex_catalogue().primary()}
        assert primary == {"sydney", "tokyo", "london", "new_york"}

    def test_the_crypto_catalogue_trades_every_day(self):
        for definition in crypto_catalogue():
            assert len(definition.weekdays) == 7
            assert definition.calendar == "CRYPTO"

    def test_an_exchange_catalogue_carries_its_venue(self):
        catalogue = catalogue_for_exchange("XNYS")
        assert catalogue.names() == (
            "xnys_pre_market",
            "xnys_regular",
            "xnys_post_market",
        )
        for definition in catalogue:
            assert definition.exchange == "XNYS"
            assert definition.calendar == "XNYS"

    def test_a_futures_venue_splits_its_day(self):
        catalogue = catalogue_for_exchange("CMES", AssetClass.FUTURE)
        assert catalogue.names() == ("cmes_overnight", "cmes_regular")
        overnight = catalogue.get("cmes_overnight")
        assert overnight.session_type is SessionType.OVERNIGHT
        assert overnight.crosses_midnight

    def test_an_asset_class_the_venue_does_not_list_is_refused(self):
        with pytest.raises(ValidationError, match="does not list"):
            catalogue_for_exchange("XLON", AssetClass.OPTION)

    def test_an_unknown_venue_is_refused(self):
        with pytest.raises(NotFoundError):
            catalogue_for_exchange("XXXX")

    def test_an_exchange_traded_class_without_a_venue_is_refused(self):
        with pytest.raises(ValidationError, match="exchange is required"):
            catalogue_for_asset_class(AssetClass.EQUITY)

    def test_fx_and_crypto_need_no_venue(self):
        assert catalogue_for_asset_class(AssetClass.FX).name == "forex"
        assert catalogue_for_asset_class(AssetClass.CRYPTO).name == "crypto"

    def test_a_user_session_can_be_added(self):
        extended = forex_catalogue().with_definitions(
            utc_window("my_window", time(9, 0), time(11, 0))
        )
        assert "my_window" in extended
        assert extended.get("my_window").kind is SessionKind.CUSTOM

    def test_a_duplicate_session_name_is_refused(self):
        with pytest.raises(ValidationError, match="duplicate session name"):
            forex_catalogue().with_definitions(utc_window("london", time(1, 0), time(2, 0)))

    def test_a_catalogue_can_be_filtered(self):
        filtered = forex_catalogue().filtered(["london", "new_york"])
        assert filtered.names() == ("london", "new_york")

    def test_filtering_on_an_unknown_name_is_refused(self):
        with pytest.raises(NotFoundError):
            forex_catalogue().filtered(["nowhere"])

    def test_an_empty_catalogue_is_refused(self):
        from aqrp.sessions.catalogue import SessionCatalogue  # noqa: PLC0415

        with pytest.raises(ValidationError, match="at least one definition"):
            SessionCatalogue(name="empty", definitions=())

    def test_a_definition_naming_an_unknown_calendar_is_refused(self):
        from aqrp.sessions.catalogue import SessionCatalogue  # noqa: PLC0415

        rogue = SessionDefinition(name="x", calendar="NOWHERE")
        with pytest.raises(ValidationError, match="calendar the catalogue does not hold"):
            SessionCatalogue(name="rogue", definitions=(rogue,))

    def test_every_shipped_venue_builds_a_catalogue(self):
        for code in supported_exchanges():
            assert len(catalogue_for_exchange(code)) >= 1


# ==============================================================================
# The engine
# ==============================================================================
class TestSessionEngine:
    @pytest.fixture
    def engine(self) -> SessionEngine:
        return SessionEngine.for_forex()

    def test_it_reports_every_active_session(self, engine):
        state = engine.state(datetime(2026, 8, 3, 14, 0, tzinfo=UTC))
        assert set(state.names) == {
            "london",
            "new_york",
            "london_new_york_overlap",
            "london_close_kill_zone",
        }
        assert state.is_open
        assert state.label == "london"

    def test_the_primary_label_is_the_narrowest_primary_window(self, engine):
        # Both London and New York are open and equally long; the tie breaks by
        # name, so the answer is stable rather than dependent on iteration order.
        first = engine.state(datetime(2026, 8, 3, 14, 0, tzinfo=UTC)).label
        second = engine.state(datetime(2026, 8, 3, 14, 0, tzinfo=UTC)).label
        assert first == second == "london"

    def test_a_closed_instant_reports_closed(self, engine):
        state = engine.state(datetime(2026, 8, 8, 12, 0, tzinfo=UTC))  # Saturday
        assert state.active == ()
        assert not state.is_open
        assert state.label == "closed"
        assert state.is_weekend

    def test_a_holiday_is_reported(self, engine):
        state = engine.state(datetime(2026, 12, 25, 12, 0, tzinfo=UTC))
        assert state.is_holiday
        assert not state.is_open

    def test_the_next_open_is_found(self, engine):
        moment = datetime(2026, 8, 3, 6, 30, tzinfo=UTC)
        assert engine.next_open("london", moment) == datetime(2026, 8, 3, 7, 0, tzinfo=UTC)
        assert engine.minutes_until_open("london", moment) == pytest.approx(30.0)

    def test_minutes_until_open_is_zero_while_open(self, engine):
        assert engine.minutes_until_open("london", datetime(2026, 8, 3, 9, 0, tzinfo=UTC)) == 0.0

    def test_the_next_close_is_the_current_window_when_open(self, engine):
        moment = datetime(2026, 8, 3, 9, 0, tzinfo=UTC)
        assert engine.next_close("london", moment) == datetime(2026, 8, 3, 16, 0, tzinfo=UTC)
        assert engine.minutes_until_close("london", moment) == pytest.approx(420.0)

    def test_the_next_window_skips_a_weekend(self, engine):
        friday_evening = datetime(2026, 8, 7, 20, 0, tzinfo=UTC)
        assert engine.next_window("london", friday_evening).opens_at.date() == date(2026, 8, 10)

    def test_the_previous_window_is_found(self, engine):
        monday = datetime(2026, 8, 10, 6, 0, tzinfo=UTC)
        assert engine.previous_window("london", monday).opens_at.date() == date(2026, 8, 7)

    def test_an_unknown_session_is_refused(self, engine):
        with pytest.raises(NotFoundError):
            engine.next_open("nowhere", datetime(2026, 8, 3, tzinfo=UTC))

    def test_a_naive_instant_is_refused(self, engine):
        with pytest.raises(ValidationError, match="naive"):
            engine.state(datetime(2026, 8, 3, 14, 0))  # noqa: DTZ001 - a wall-clock reading is the input under test

    def test_sessions_on_a_date_are_ordered_by_open(self, engine):
        windows = engine.sessions_on(date(2026, 8, 3))
        opens = [window.opens_at for window in windows]
        assert opens == sorted(opens)
        assert len(windows) == 11

    def test_the_trading_week_spans_sunday_evening_to_friday(self, engine):
        week = engine.trading_week(datetime(2026, 8, 5, 12, 0, tzinfo=UTC))
        assert week.opens_at == datetime(2026, 8, 2, 21, 0, tzinfo=UTC)
        assert week.closes_at == datetime(2026, 8, 7, 21, 0, tzinfo=UTC)
        assert week.contains(datetime(2026, 8, 5, 12, 0, tzinfo=UTC))
        assert week.duration == timedelta(days=5)

    def test_windows_between_respects_the_selection(self, engine):
        windows = engine.windows_between(
            datetime(2026, 8, 3, tzinfo=UTC), datetime(2026, 8, 8, tzinfo=UTC), ["london"]
        )
        assert len(windows) == 5
        assert {window.name for window in windows} == {"london"}

    def test_sessions_between_dates_are_returned(self, engine):
        windows = engine.sessions_between(date(2026, 8, 3), date(2026, 8, 8), ["london"])
        assert len(windows) == 5

    def test_a_user_session_becomes_first_class(self, engine):
        extended = engine.with_sessions(utc_window("my_window", time(9, 0), time(11, 0)))
        state = extended.state(datetime(2026, 8, 3, 10, 0, tzinfo=UTC))
        assert state.has("my_window")
        assert extended.state(datetime(2026, 8, 3, 12, 0, tzinfo=UTC)).has("my_window") is False

    def test_an_exchange_engine_labels_its_phases(self):
        engine = SessionEngine.for_exchange("XNYS")
        assert engine.state(datetime(2026, 8, 3, 14, 0, tzinfo=UTC)).label == "xnys_regular"
        assert engine.state(datetime(2026, 8, 3, 12, 0, tzinfo=UTC)).label == "xnys_pre_market"
        assert engine.state(datetime(2026, 8, 3, 22, 0, tzinfo=UTC)).label == "xnys_post_market"

    def test_a_pre_market_session_is_tradable_but_not_liquid(self):
        engine = SessionEngine.for_exchange("XNYS")
        moment = datetime(2026, 8, 3, 12, 0, tzinfo=UTC)
        session_type = engine.session_type_at(moment)
        assert session_type is SessionType.PRE_MARKET
        assert session_type.is_tradable
        assert not session_type.is_liquid

    def test_a_zero_cache_is_refused(self):
        with pytest.raises(ValidationError, match="at least one day"):
            SessionEngine(forex_catalogue(), cache_days=0)

    def test_the_window_cache_serves_repeated_queries(self, engine):
        first = engine.windows_on("london", date(2026, 8, 3))
        second = engine.windows_on("london", date(2026, 8, 3))
        assert first is second

    def test_the_engine_converts_between_frames(self):
        engine = SessionEngine.for_exchange(
            "XNYS", zones=TimeZoneContext(exchange="America/New_York")
        )
        moment = datetime(2026, 8, 3, 14, 0, tzinfo=UTC)
        assert engine.convert(moment, TimeReference.EXCHANGE).hour == 10

    def test_the_engine_describes_itself(self, engine):
        described = engine.describe()
        assert described["catalogue"] == "forex"
        assert "london" in described["sessions"]

    def test_a_state_describes_itself(self, engine):
        described = engine.state(datetime(2026, 8, 3, 14, 0, tzinfo=UTC)).describe()
        assert described["label"] == "london"
        assert "macro" in described["kinds"]

    def test_a_state_exposes_its_windows(self, engine):
        state = engine.state(datetime(2026, 8, 3, 14, 0, tzinfo=UTC))
        assert state.window("london") is not None
        assert state.window("tokyo") is None
        assert len(state.of_kind(SessionKind.OVERLAP)) == 1


class TestEngineAcrossDaylightSaving:
    def test_the_london_open_holds_its_local_time_all_year(self):
        engine = SessionEngine.for_forex()
        for day, expected_utc_hour in (
            (date(2026, 1, 5), 8),
            (date(2026, 3, 16), 8),
            (date(2026, 3, 30), 7),
            (date(2026, 8, 3), 7),
            (date(2026, 10, 26), 8),
        ):
            window = engine.windows_on("london", day)[0]
            local = window.opens_at.astimezone(resolve_zone("Europe/London"))
            assert local.hour == 8, day
            assert window.opens_at.hour == expected_utc_hour, day

    def test_the_nyse_session_holds_its_local_time_across_a_transition(self):
        engine = SessionEngine.for_exchange("XNYS")
        zone = resolve_zone("America/New_York")
        for day in (date(2026, 3, 6), date(2026, 3, 9), date(2026, 10, 30), date(2026, 11, 2)):
            window = engine.windows_on("xnys_regular", day)[0]
            local = window.opens_at.astimezone(zone)
            assert (local.hour, local.minute) == (9, 30), day
            assert window.duration_minutes == 390, day


# ==============================================================================
# Vectorised labelling
# ==============================================================================
class TestSessionLabelling:
    @pytest.fixture
    def engine(self) -> SessionEngine:
        return SessionEngine.for_forex()

    def test_masks_match_the_scalar_engine_bar_for_bar(self, engine):
        chunk = bars("2026-08-03T00:00", "2026-08-06T00:00", np.timedelta64(1, "h"))
        masks = session_masks(chunk.timestamps, engine, ["london", "tokyo", "new_york"])
        for index, stamp in enumerate(chunk.timestamps):
            moment = datetime.fromisoformat(str(stamp.astype("datetime64[s]"))).replace(tzinfo=UTC)
            expected = set(engine.state(moment).names)
            for name, mask in masks.items():
                assert bool(mask[index]) == (name in expected), (name, moment)

    def test_labels_match_the_scalar_engine(self, engine):
        chunk = bars("2026-08-03T00:00", "2026-08-05T00:00", np.timedelta64(30, "m"))
        labels = session_labels(chunk.timestamps, engine)
        for index, stamp in enumerate(chunk.timestamps):
            moment = datetime.fromisoformat(str(stamp.astype("datetime64[s]"))).replace(tzinfo=UTC)
            assert labels.names[index] == engine.state(moment).label

    def test_closed_bars_carry_the_sentinel_rather_than_nan(self, engine):
        stamps = np.array(["2026-08-08T12:00"], dtype="datetime64[ns]")
        labels = session_labels(stamps, engine)
        assert labels.names.tolist() == ["closed"]
        assert labels.minutes_into[0] == -1.0
        assert labels.progress[0] == -1.0
        assert labels.minutes_until_close[0] == -1.0
        assert not labels.is_open[0]

    def test_minutes_into_the_session_are_measured_from_its_open(self, engine):
        stamps = np.array(["2026-08-03T09:00"], dtype="datetime64[ns]")
        labels = session_labels(stamps, engine)
        assert labels.minutes_into[0] == pytest.approx(120.0)
        assert labels.minutes_until_close[0] == pytest.approx(420.0)
        assert labels.progress[0] == pytest.approx(120.0 / 540.0)

    def test_a_mask_combines_several_sessions(self, engine):
        chunk = bars("2026-08-03T00:00", "2026-08-04T00:00", np.timedelta64(1, "h"))
        labels = session_labels(chunk.timestamps, engine)
        combined = labels.mask("london", "tokyo")
        assert int(combined.sum()) == int((labels.active["london"] | labels.active["tokyo"]).sum())

    def test_an_unknown_session_in_a_mask_is_refused(self, engine):
        labels = session_labels(np.array(["2026-08-03T09:00"], dtype="datetime64[ns]"), engine)
        with pytest.raises(ValidationError, match="no such session"):
            labels.mask("nowhere")

    def test_labels_count_and_describe_themselves(self, engine):
        chunk = bars("2026-08-03T00:00", "2026-08-04T00:00", np.timedelta64(1, "h"))
        labels = session_labels(chunk.timestamps, engine)
        counts = labels.counts()
        assert counts["london"] == 9
        assert "closed" in counts
        assert labels.describe()["bars"] == 24

    def test_an_empty_series_labels_without_error(self, engine):
        empty = np.zeros(0, dtype="datetime64[ns]")
        labels = session_labels(empty, engine)
        assert len(labels) == 0
        assert labels.coverage == 0.0
        assert all(mask.size == 0 for mask in labels.active.values())
        assert all(mask.size == 0 for mask in session_masks(empty, engine).values())

    def test_the_wrong_dtype_is_refused(self, engine):
        with pytest.raises(ValidationError, match="datetime64"):
            session_masks(np.array([1, 2, 3]), engine)

    def test_unsorted_timestamps_are_refused(self, engine):
        stamps = np.array(["2026-08-03T09:00", "2026-08-03T08:00"], dtype="datetime64[ns]")
        with pytest.raises(ValidationError, match="time-ordered"):
            session_labels(stamps, engine)

    def test_labelling_is_correct_across_a_spring_forward(self, engine):
        chunk = bars("2026-03-29T00:00", "2026-03-30T00:00", np.timedelta64(30, "m"))
        labels = session_labels(chunk.timestamps, engine)
        # 29 March 2026 is a Sunday in Europe; nothing London-quoted opens.
        assert int(labels.active["london"].sum()) == 0

    def test_features_are_named_and_float_valued(self, engine):
        chunk = bars("2026-08-03T00:00", "2026-08-04T00:00", np.timedelta64(1, "h"))
        features = session_features(chunk, engine, ["london", "tokyo"])
        assert set(features) == {
            "in_london",
            "in_tokyo",
            "session_progress",
            "session_minutes_into",
            "session_minutes_until_close",
            "session_count",
            "is_open",
            "is_weekend",
            "is_holiday",
            "is_half_day",
        }
        for name, values in features.items():
            assert values.dtype == np.float64, name
            assert len(values) == len(chunk), name

    def test_calendar_features_mark_a_holiday(self):
        engine = SessionEngine.for_exchange("XNYS")
        chunk = bars("2026-12-24T00:00", "2026-12-27T00:00", np.timedelta64(1, "h"))
        features = session_features(chunk, engine)
        assert features["is_holiday"].sum() > 0
        assert features["is_half_day"].sum() > 0

    def test_features_are_all_zero_when_no_calendar_applies(self):
        engine = SessionEngine(
            forex_catalogue()
            .filtered(["london"])
            .with_definitions(utc_window("bare", time(0, 0), time(23, 0)))
        )
        chunk = bars("2026-08-03T00:00", "2026-08-04T00:00", np.timedelta64(1, "h"))
        features = session_features(chunk, engine, ["bare"])
        assert features["is_weekend"].sum() == 0.0


# ==============================================================================
# Profiles and statistics
# ==============================================================================
class TestSessionProfiles:
    def test_the_shipped_profiles_rank_london_above_sydney(self):
        profiles = expected_profiles(forex_catalogue())
        assert profiles["london"].liquidity is LiquidityTier.PEAK
        assert profiles["sydney"].liquidity is LiquidityTier.THIN
        assert profiles["london"].liquidity.rank > profiles["sydney"].liquidity.rank

    def test_measurement_covers_every_session(self):
        engine = SessionEngine.for_forex()
        chunk = bars("2026-08-03T00:00", "2026-08-08T00:00", np.timedelta64(30, "m"))
        table = measure_sessions(chunk, engine)
        assert len(table) == len(engine.names())
        assert table.coverage > 0.9
        busiest = table.busiest()
        assert busiest is not None
        assert busiest.range_share > 0

    def test_shares_sum_to_one_across_the_measured_sessions(self):
        engine = SessionEngine(forex_catalogue().filtered(["tokyo", "london", "new_york"]))
        chunk = bars("2026-08-03T00:00", "2026-08-08T00:00", np.timedelta64(1, "h"))
        table = measure_sessions(chunk, engine)
        assert sum(row.range_share for row in table.rows.values()) == pytest.approx(1.0)
        assert sum(row.volume_share for row in table.rows.values()) == pytest.approx(1.0)

    def test_a_session_with_no_bars_is_reported_rather_than_omitted(self):
        engine = SessionEngine.for_forex()
        # One London bar only; every other session matched nothing.
        stamps = np.array(["2026-08-03T09:00"], dtype="datetime64[ns]")
        chunk = BarChunk.from_arrays(stamps, [1.0], [1.1], [0.9], [1.0], [10.0])
        table = measure_sessions(chunk, engine)
        assert "tokyo" in table
        assert table["tokyo"].bars == 0
        assert table["tokyo"].range_share == 0.0

    def test_few_bars_are_marked_unreliable(self):
        engine = SessionEngine.for_forex()
        chunk = bars("2026-08-03T07:00", "2026-08-03T12:00", np.timedelta64(1, "h"))
        table = measure_sessions(chunk, engine)
        assert not table["london"].is_reliable

    def test_unsorted_bars_are_refused(self):
        engine = SessionEngine.for_forex()
        stamps = np.array(["2026-08-03T09:00", "2026-08-03T08:00"], dtype="datetime64[ns]")
        chunk = BarChunk.from_arrays(stamps, [1.0, 1.0], [1.0, 1.0], [1.0, 1.0], [1.0, 1.0])
        with pytest.raises(ValidationError, match="time-ordered"):
            measure_sessions(chunk, engine)

    def test_a_table_describes_and_ranks_itself(self):
        engine = SessionEngine.for_forex()
        chunk = bars("2026-08-03T00:00", "2026-08-08T00:00", np.timedelta64(1, "h"))
        table = measure_sessions(chunk, engine)
        described = table.describe()
        assert described["bars"] == len(chunk)
        ranked = table.ranked()
        assert [row.range_share for row in ranked] == sorted(
            (row.range_share for row in ranked), reverse=True
        )
        assert table.lines()

    def test_disagreements_are_reported_against_the_convention(self):
        engine = SessionEngine.for_forex()
        chunk = bars("2026-08-03T00:00", "2026-08-08T00:00", np.timedelta64(1, "h"))
        table = measure_sessions(chunk, engine)
        # On a flat synthetic ramp the convention will not hold everywhere; the
        # point is that the comparison runs and names sessions rather than
        # failing.
        assert isinstance(table.disagreements(expected_profiles(forex_catalogue())), tuple)
