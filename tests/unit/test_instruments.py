"""Unit tests for the contract roll and corporate actions engine.

Two properties do most of the work here, and both are stated as comparisons
rather than as expected values baked into a fixture:

**Adjustment is invertible.** Whatever is applied, ``unadjusted()`` recovers the
printed prices. That is the module's central claim, and a test that asserts it
over randomly generated schedules is worth more than any number of hand-checked
examples.

**A stitched series is continuous at every roll.** The adjusted close of the
last bar on the outgoing contract equals the incoming contract's close on the
same instant. That is what the whole stitch exists to produce, and it is checked
directly rather than inferred from a chart.

Where an expected value *is* written down it is one a reader can check by hand:
the third Friday of December 2026 is the 18th, and a 2-for-1 split halves the
price and doubles the volume.
"""

from __future__ import annotations

import itertools
from datetime import UTC, date, datetime

import numpy as np
import pytest

from aqrp.core.errors import DataIntegrityError, NotFoundError, ValidationError
from aqrp.domain.chunks import BarChunk
from aqrp.instruments import (
    ActionSchedule,
    AdjustedSeries,
    AdjustmentAudit,
    AdjustmentFactor,
    AdjustmentMethod,
    AdjustmentPolicy,
    AdjustmentRecord,
    AdjustmentReport,
    AdjustmentSeries,
    ContinuousSeries,
    ContractMonth,
    ContractQuotes,
    ContractSeries,
    ContractSpecification,
    CorporateAction,
    CorporateActionType,
    DayOfMonthExpiry,
    DeliveryCycle,
    ExplicitExpiry,
    IdentityTimeline,
    NthWeekdayExpiry,
    PreparationSpec,
    RollCalendar,
    RollRule,
    RollTrigger,
    SkippedAction,
    SymbolPeriod,
    ValidationSeverity,
    adjust_for_actions,
    adjust_prices,
    build_continuous,
    detect_rolls,
    difference_factor,
    expiration_calendar,
    factors_from_actions,
    get_specification,
    parse_contract_symbol,
    prepare_continuous,
    prepare_equity,
    ratio_factor,
    register_specification,
    series_fingerprint,
    supported_roots,
    validate_adjustment,
    validate_continuous,
)
from aqrp.sessions.calendars import get_calendar

pytestmark = pytest.mark.unit

Kind = CorporateActionType


def flat_series(start: str, days: int, level: float, volume: np.ndarray | float = 10.0) -> BarChunk:
    """Build a constant-price daily series."""
    stamps = np.arange(
        np.datetime64(start, "ns"),
        np.datetime64(start, "ns") + np.timedelta64(days, "D"),
        np.timedelta64(1, "D"),
    )
    prices = np.full(days, float(level))
    volumes = (
        np.asarray(volume, dtype=float)
        if isinstance(volume, np.ndarray)
        else np.full(days, float(volume))
    )
    return BarChunk.from_arrays(stamps, prices, prices, prices, prices, volumes)


def walk(start: str, days: int, level: float, *, seed: int = 11) -> BarChunk:
    """Build a synthetic daily series with reproducible pseudo-random prices."""
    stamps = np.arange(
        np.datetime64(start, "ns"),
        np.datetime64(start, "ns") + np.timedelta64(days, "D"),
        np.timedelta64(1, "D"),
    )
    generator = np.random.default_rng(seed)
    close = level + np.cumsum(generator.normal(0.0, level * 0.005, days))
    spread = np.abs(generator.normal(0.0, level * 0.002, days)) + level * 0.0005
    return BarChunk.from_arrays(
        stamps,
        close,
        close + spread,
        close - spread,
        close,
        generator.integers(1, 1000, days).astype(float),
    )


class TestContractMonth:
    def test_month_codes_cover_the_year(self):
        codes = [ContractMonth(2026, month).code for month in range(1, 13)]
        assert codes == list("FGHJKMNQUVXZ")
        assert len(set(codes)) == 12

    def test_suffix_and_parse_round_trip(self):
        for month in range(1, 13):
            original = ContractMonth(2026, month)
            assert ContractMonth.parse(original.suffix) == original
            assert ContractMonth.parse(original.long_suffix) == original

    def test_single_digit_year_resolves_forward_of_the_reference(self):
        assert ContractMonth.parse("H7", reference_year=2026) == ContractMonth(2027, 3)
        assert ContractMonth.parse("H6", reference_year=2026) == ContractMonth(2026, 3)

    def test_three_digit_year_is_refused(self):
        with pytest.raises(ValidationError, match="one, two or four digits"):
            ContractMonth.parse("H202")

    def test_next_in_cycle_crosses_the_year(self):
        assert ContractMonth(2026, 12).next_in((3, 6, 9, 12)) == ContractMonth(2027, 3)
        assert ContractMonth(2026, 3).next_in((3, 6, 9, 12)) == ContractMonth(2026, 6)

    def test_shift_crosses_the_year_in_both_directions(self):
        assert ContractMonth(2026, 12).shift(1) == ContractMonth(2027, 1)
        assert ContractMonth(2026, 1).shift(-1) == ContractMonth(2025, 12)

    def test_ordering_is_chronological(self):
        months = [ContractMonth(2027, 3), ContractMonth(2026, 12), ContractMonth(2026, 3)]
        assert sorted(months) == [
            ContractMonth(2026, 3),
            ContractMonth(2026, 12),
            ContractMonth(2027, 3),
        ]

    def test_an_impossible_month_is_refused(self):
        with pytest.raises(ValidationError, match="between 1 and 12"):
            ContractMonth(2026, 13)


class TestExpirationRules:
    def test_third_friday_matches_the_published_date(self):
        # December 2026: the 1st is a Tuesday, so Fridays fall on 4, 11, 18, 25.
        rule = NthWeekdayExpiry(nth=3, weekday=4)
        assert rule.expiry_for(ContractMonth(2026, 12), get_calendar("CMES")) == date(2026, 12, 18)

    def test_an_expiry_landing_on_a_holiday_moves_backwards(self):
        # 25 December 2026 is a Friday and a full closure, so the anchor snaps to
        # the 24th before the three-business-day shift is applied.
        rule = DayOfMonthExpiry(day=25, month_offset=-1, trading_days_before=3)
        assert rule.expiry_for(ContractMonth(2027, 1), get_calendar("CMES")) == date(2026, 12, 21)

    def test_a_missing_weekday_occurrence_is_refused(self):
        rule = NthWeekdayExpiry(nth=5, weekday=4)
        with pytest.raises(ValidationError, match="no such weekday occurrence"):
            rule.expiry_for(ContractMonth(2026, 2), get_calendar("CMES"))

    def test_last_weekday_of_the_month(self):
        rule = NthWeekdayExpiry(nth=-1, weekday=4)
        assert rule.expiry_for(ContractMonth(2026, 12), get_calendar("CMES")) == date(
            2026, 12, 25 - 1
        )

    def test_a_positive_shift_is_refused_as_a_sign_error(self):
        with pytest.raises(ValidationError, match="must not be negative"):
            NthWeekdayExpiry(trading_days_before=-1)


class TestContractSpecifications:
    def test_every_shipped_root_produces_a_full_year(self):
        for root in supported_roots():
            spec = get_specification(root)
            series = expiration_calendar(root, 2026, 2026)
            assert len(series) == len(spec.cycle.months())

    def test_physically_settled_contracts_notice_before_they_expire(self):
        for root in supported_roots():
            for contract in expiration_calendar(root, 2026, 2027):
                if contract.first_notice is not None:
                    assert contract.first_notice <= contract.last_trade
                    assert contract.roll_deadline == contract.first_notice

    def test_gold_notices_a_month_before_it_expires(self):
        # The case that makes roll_deadline worth having: a rule measured from
        # expiry rather than from the deadline would take delivery.
        contract = get_specification("GC").contract_for(ContractMonth(2026, 12))
        assert contract.first_notice is not None
        assert (contract.last_trade - contract.first_notice).days > 20

    def test_every_expiry_is_a_trading_day(self):
        calendar = get_calendar("CMES")
        for root in supported_roots():
            for contract in expiration_calendar(root, 2026, 2026):
                assert calendar.is_trading_day(contract.last_trade)

    def test_an_unlisted_delivery_month_is_refused(self):
        with pytest.raises(ValidationError, match="not listed"):
            get_specification("ES").contract_for(ContractMonth(2026, 1))

    def test_an_unknown_root_names_the_supported_set(self):
        with pytest.raises(NotFoundError) as error:
            get_specification("NOPE")
        assert "ES" in str(error.value)

    def test_symbol_parsing_handles_multi_character_roots(self):
        assert parse_contract_symbol("6EH27") == ("6E", ContractMonth(2027, 3))
        assert parse_contract_symbol("ZNZ26") == ("ZN", ContractMonth(2026, 12))
        assert parse_contract_symbol("CLF2027") == ("CL", ContractMonth(2027, 1))

    def test_a_non_symbol_is_refused(self):
        with pytest.raises(ValidationError, match="not a futures contract symbol"):
            parse_contract_symbol("HELLO")


class TestContractSeries:
    def test_front_and_back_month_on_a_date(self):
        series = expiration_calendar("ES", 2026, 2026)
        assert series.front_on(date(2026, 6, 30)).symbol == "ESU26"
        assert series.front_on(date(2026, 6, 30), depth=1).symbol == "ESZ26"

    def test_running_off_the_end_is_refused_rather_than_clamped(self):
        series = expiration_calendar("ES", 2026, 2026)
        with pytest.raises(NotFoundError, match="no contract at that depth"):
            series.front_on(date(2026, 12, 30))

    def test_out_of_order_contracts_are_refused(self):
        series = expiration_calendar("ES", 2026, 2026)
        with pytest.raises(ValidationError, match="strictly ascending"):
            ContractSeries(root="ES", contracts=tuple(reversed(series.contracts)))


class TestAdjustmentAlgebra:
    def test_a_factor_applies_only_to_earlier_bars(self):
        chunk = BarChunk.from_arrays(
            np.array(["2026-01-01", "2026-06-01", "2026-12-01"], dtype="datetime64[ns]"),
            [100.0, 50.0, 60.0],
            [100.0, 50.0, 60.0],
            [100.0, 50.0, 60.0],
            [100.0, 50.0, 60.0],
            [10.0, 20.0, 20.0],
        )
        series = AdjustmentSeries.of(
            [AdjustmentFactor(datetime(2026, 6, 1, tzinfo=UTC), price_ratio=0.5)],
            method=AdjustmentMethod.BACKWARD_RATIO,
        )
        adjusted = AdjustedSeries.raw(chunk).apply(series)
        # The bar stamped exactly at the effective instant is on the NEW basis.
        assert adjusted.chunk.close.tolist() == [50.0, 50.0, 60.0]

    def test_composition_is_order_independent(self):
        first = AdjustmentFactor(datetime(2026, 3, 1, tzinfo=UTC), price_ratio=0.5)
        second = AdjustmentFactor(datetime(2026, 9, 1, tzinfo=UTC), price_offset=7.0)
        forwards = AdjustmentSeries.of([first, second])
        backwards = AdjustmentSeries.of([second, first])
        assert forwards == backwards
        assert forwards.fingerprint() == backwards.fingerprint()

    def test_identity_factors_are_dropped(self):
        series = AdjustmentSeries.of(
            [AdjustmentFactor(datetime(2026, 3, 1, tzinfo=UTC))],
        )
        assert len(series) == 0
        assert not series

    @pytest.mark.parametrize("seed", [1, 2, 3, 4, 5])
    def test_a_random_schedule_round_trips_exactly(self, seed: int):
        generator = np.random.default_rng(seed)
        chunk = walk("2020-01-01", 400, 100.0, seed=seed)
        factors = [
            AdjustmentFactor(
                effective=datetime(2020, 1, 1, tzinfo=UTC)
                + np.timedelta64(int(day), "D").astype("timedelta64[s]").item(),
                price_ratio=float(generator.uniform(0.4, 2.5)),
                price_offset=float(generator.normal(0.0, 2.0)),
                volume_ratio=float(generator.uniform(0.5, 3.0)),
            )
            for day in generator.choice(390, size=6, replace=False)
        ]
        series = AdjustmentSeries.of(factors, method=AdjustmentMethod.BACKWARD_RATIO)
        adjusted = AdjustedSeries.raw(chunk).apply(series)
        recovered = adjusted.unadjusted()
        assert np.allclose(recovered.close, chunk.close, rtol=1e-12, atol=1e-9)
        assert np.allclose(recovered.volume, chunk.volume, rtol=1e-12, atol=1e-9)

    def test_applying_the_same_series_twice_is_refused(self):
        chunk = flat_series("2026-01-01", 4, 100.0)
        series = AdjustmentSeries.of(
            [AdjustmentFactor(datetime(2026, 1, 3, tzinfo=UTC), price_ratio=0.5)]
        )
        once = AdjustedSeries.raw(chunk).apply(series)
        with pytest.raises(DataIntegrityError, match="already been applied"):
            once.apply(series)

    def test_forward_adjustment_anchors_the_earliest_bar(self):
        series = AdjustmentSeries.of(
            [AdjustmentFactor(datetime(2026, 6, 1, tzinfo=UTC), price_ratio=0.5)],
            method=AdjustmentMethod.BACKWARD_RATIO,
        )
        early = datetime(2026, 1, 1, tzinfo=UTC)
        late = datetime(2026, 12, 1, tzinfo=UTC)
        assert series.price_at(early, 100.0) == pytest.approx(50.0)
        assert series.forward().price_at(early, 100.0) == pytest.approx(100.0)
        assert series.forward().price_at(late, 50.0) == pytest.approx(100.0)

    def test_both_directions_agree_on_percentage_returns(self):
        chunk = walk("2020-01-01", 300, 100.0)
        series = AdjustmentSeries.of(
            [
                AdjustmentFactor(datetime(2020, 4, 1, tzinfo=UTC), price_ratio=0.5),
                AdjustmentFactor(datetime(2020, 8, 1, tzinfo=UTC), price_ratio=2.0),
            ],
            method=AdjustmentMethod.BACKWARD_RATIO,
        )
        back = AdjustedSeries.raw(chunk).apply(series).chunk.close
        ahead = AdjustedSeries.raw(chunk).apply(series.forward()).chunk.close
        assert np.allclose(np.diff(np.log(back)), np.diff(np.log(ahead)), atol=1e-12)

    def test_a_non_positive_ratio_is_refused(self):
        with pytest.raises(ValidationError, match="strictly positive"):
            AdjustmentFactor(datetime(2026, 1, 1, tzinfo=UTC), price_ratio=0.0)

    def test_a_naive_effective_instant_is_refused(self):
        with pytest.raises(ValidationError, match="timezone-aware"):
            AdjustmentFactor(datetime(2026, 1, 1), price_ratio=0.5)  # noqa: DTZ001

    def test_ratio_and_difference_factors_close_the_same_gap(self):
        moment = datetime(2026, 6, 1, tzinfo=UTC)
        by_ratio = ratio_factor(moment, before=4000.0, after=4020.0)
        by_difference = difference_factor(moment, before=4000.0, after=4020.0)
        assert by_ratio.apply_price(4000.0) == pytest.approx(4020.0)
        assert by_difference.apply_price(4000.0) == pytest.approx(4020.0)

    def test_merging_incompatible_methods_is_refused(self):
        ratio = AdjustmentSeries.of(
            [AdjustmentFactor(datetime(2026, 1, 1, tzinfo=UTC), price_ratio=0.5)],
            method=AdjustmentMethod.BACKWARD_RATIO,
        )
        difference = AdjustmentSeries.of(
            [AdjustmentFactor(datetime(2026, 2, 1, tzinfo=UTC), price_offset=1.0)],
            method=AdjustmentMethod.BACKWARD_DIFFERENCE,
        )
        with pytest.raises(ValidationError, match="cannot merge"):
            ratio.merge(difference)

    def test_bare_price_columns_can_be_adjusted(self):
        stamps = np.array(["2026-01-01", "2026-12-01"], dtype="datetime64[ns]")
        series = AdjustmentSeries.of(
            [AdjustmentFactor(datetime(2026, 6, 1, tzinfo=UTC), price_ratio=0.5)]
        )
        assert adjust_prices([100.0, 60.0], stamps, series).tolist() == [50.0, 60.0]
        with pytest.raises(ValidationError, match="same length"):
            adjust_prices([100.0], stamps, series)


class TestRollDetection:
    @staticmethod
    def pair(front_leads_until: int, days: int = 28) -> list[ContractQuotes]:
        """Two overlapping ES contracts whose volume crosses on a known bar.

        The back month runs three weeks past the front month's last bar, which
        is what a real vendor history looks like and what lets a deadline roll
        find a bar to move onto.
        """
        spec = get_specification("ES")
        tail = 21
        front_index = np.arange(days)
        back_index = np.arange(days + tail)
        front_volume = np.where(front_index < front_leads_until, 900.0, 100.0)
        back_volume = np.where(back_index < front_leads_until, 100.0, 900.0)
        return [
            ContractQuotes(
                spec.contract_for(ContractMonth(2026, 3)),
                flat_series("2026-02-20", days, 4000.0, front_volume),
            ),
            ContractQuotes(
                spec.contract_for(ContractMonth(2026, 6)),
                flat_series("2026-02-20", days + tail, 4020.0, back_volume),
            ),
        ]

    def test_volume_roll_fires_on_the_crossover(self):
        calendar = detect_rolls(self.pair(15), RollRule(trigger=RollTrigger.VOLUME))
        assert len(calendar) == 1
        event = calendar.events[0]
        assert event.trigger is RollTrigger.VOLUME
        assert event.roll_date == date(2026, 3, 8)
        assert event.gap == pytest.approx(20.0)

    def test_confirmation_delays_the_roll_by_the_window(self):
        early = detect_rolls(
            self.pair(15), RollRule(trigger=RollTrigger.VOLUME, confirmation_days=1)
        )
        late = detect_rolls(
            self.pair(15), RollRule(trigger=RollTrigger.VOLUME, confirmation_days=3)
        )
        assert (late.events[0].first_new - early.events[0].first_new).days == 2

    def test_a_trigger_that_never_fires_falls_through_to_the_deadline(self):
        # The front month leads on volume for the whole overlap.
        calendar = detect_rolls(self.pair(999), RollRule(trigger=RollTrigger.VOLUME))
        assert calendar.events[0].trigger is RollTrigger.DEADLINE

    def test_open_interest_is_preferred_when_available(self):
        quotes = self.pair(15)
        with_interest = [
            ContractQuotes(entry.contract, entry.chunk, np.full(len(entry.chunk), level))
            for entry, level in zip(quotes, (500.0, 900.0), strict=True)
        ]
        calendar = detect_rolls(with_interest, RollRule(trigger=RollTrigger.AUTOMATIC))
        assert calendar.events[0].trigger is RollTrigger.OPEN_INTEREST

    def test_no_roll_happens_after_the_buffer(self):
        for rule in (
            RollRule(trigger=RollTrigger.VOLUME),
            RollRule(trigger=RollTrigger.FIRST_NOTICE),
            RollRule(trigger=RollTrigger.CALENDAR_DAYS, offset_days=3),
        ):
            calendar = detect_rolls(self.pair(15), rule)
            for event in calendar.events:
                assert event.days_to_deadline >= 1

    def test_events_chain_across_a_whole_year(self):
        spec = get_specification("ES")
        quotes = [
            ContractQuotes(
                spec.contract_for(month),
                walk("2026-01-01", 360, 4000.0 + 10 * index, seed=index),
            )
            for index, month in enumerate([ContractMonth(2026, m) for m in (3, 6, 9, 12)])
        ]
        calendar = detect_rolls(quotes, RollRule(trigger=RollTrigger.TRADING_DAYS))
        assert len(calendar) == 3
        for earlier, later in itertools.pairwise(calendar.events):
            assert later.outgoing == earlier.incoming

    def test_statistics_describe_the_rule(self):
        calendar = detect_rolls(self.pair(15), RollRule(trigger=RollTrigger.VOLUME))
        statistics = calendar.statistics()
        assert statistics.events == 1
        assert statistics.triggers == {"volume": 1}
        assert statistics.mean_absolute_gap == pytest.approx(20.0)
        assert "roll(s)" in statistics.summary()

    def test_mixed_roots_are_refused(self):
        quotes = self.pair(15)
        other = get_specification("NQ").contract_for(ContractMonth(2026, 3))
        with pytest.raises(ValidationError, match="one root"):
            detect_rolls([quotes[0], ContractQuotes(other, quotes[1].chunk)])

    def test_a_repeated_contract_is_refused(self):
        quotes = self.pair(15)
        with pytest.raises(ValidationError, match="more than once"):
            detect_rolls([quotes[0], quotes[0]])

    def test_a_forward_method_on_the_rule_is_refused(self):
        with pytest.raises(ValidationError, match="backward method"):
            RollRule(method=AdjustmentMethod.FORWARD_RATIO)


class TestContinuousSeries:
    @staticmethod
    def quotes(count: int = 4, days: int = 360) -> list[ContractQuotes]:
        """A year of ES contracts at rising price levels."""
        spec = get_specification("ES")
        months = [ContractMonth(2026, month) for month in (3, 6, 9, 12)][:count]
        return [
            ContractQuotes(
                spec.contract_for(month),
                walk("2026-01-01", days, 4000.0 + 25.0 * index, seed=index + 1),
            )
            for index, month in enumerate(months)
        ]

    def test_every_bar_names_its_contract(self):
        series = build_continuous(self.quotes(), RollRule(trigger=RollTrigger.TRADING_DAYS))
        assert len(series.symbols()) == len(series)
        assert set(series.symbols()) <= {contract.symbol for contract in series.contracts}

    def test_segments_partition_the_series(self):
        series = build_continuous(self.quotes(), RollRule(trigger=RollTrigger.TRADING_DAYS))
        segments = series.segments()
        assert segments[0][1] == 0
        assert segments[-1][2] == len(series)
        for earlier, later in itertools.pairwise(segments):
            assert earlier[2] == later[1]

    @pytest.mark.parametrize(
        "method",
        [AdjustmentMethod.BACKWARD_DIFFERENCE, AdjustmentMethod.BACKWARD_RATIO],
    )
    def test_the_stitch_is_gapless_at_every_roll(self, method: AdjustmentMethod):
        series = build_continuous(
            self.quotes(), RollRule(trigger=RollTrigger.TRADING_DAYS, method=method)
        )
        assert validate_continuous(series).is_valid

    def test_unadjusted_recovers_the_printed_prices(self):
        quotes = self.quotes()
        series = build_continuous(quotes, RollRule(trigger=RollTrigger.TRADING_DAYS))
        printed = series.unadjusted()
        by_symbol = {entry.contract.symbol: entry.chunk for entry in quotes}
        for symbol, start, stop in [
            (contract.symbol, start, stop) for contract, start, stop in series.segments()
        ]:
            source = by_symbol[symbol]
            for row in range(start, stop):
                position = int(np.searchsorted(source.timestamps, printed.timestamps[row], "left"))
                assert printed.close[row] == pytest.approx(float(source.close[position]), rel=1e-12)

    def test_an_unadjusted_series_keeps_the_roll_gaps(self):
        series = build_continuous(
            self.quotes(), RollRule(trigger=RollTrigger.TRADING_DAYS, method=AdjustmentMethod.NONE)
        )
        assert series.method is AdjustmentMethod.NONE
        assert np.array_equal(series.chunk.close, series.unadjusted().close)

    def test_a_back_month_series_uses_the_next_contract(self):
        front = build_continuous(self.quotes(), RollRule(trigger=RollTrigger.TRADING_DAYS, depth=0))
        back = build_continuous(self.quotes(), RollRule(trigger=RollTrigger.TRADING_DAYS, depth=1))
        assert front.contracts[0] != back.contracts[0]
        assert back.contracts[0] == front.contracts[1]

    def test_an_empty_input_produces_an_empty_series(self):
        series = build_continuous([], RollRule())
        assert len(series) == 0
        assert series.symbols() == ()


class TestCorporateActions:
    def test_a_split_halves_the_price_and_doubles_the_volume(self):
        chunk = BarChunk.from_arrays(
            np.array(["2026-05-29", "2026-06-01"], dtype="datetime64[ns]"),
            [100.0, 50.0],
            [101.0, 51.0],
            [99.0, 49.0],
            [100.0, 50.0],
            [10.0, 20.0],
        )
        schedule = ActionSchedule.of(
            [CorporateAction(date(2026, 6, 1), Kind.STOCK_SPLIT, "ACME", terms_new=2.0)]
        )
        adjusted, result = adjust_for_actions(chunk, schedule)
        assert adjusted.chunk.close.tolist() == [50.0, 50.0]
        assert adjusted.chunk.volume.tolist() == [20.0, 20.0]
        assert result.is_complete
        assert adjusted.unadjusted().close.tolist() == [100.0, 50.0]

    def test_a_reverse_split_moves_the_other_way(self):
        chunk = flat_series("2026-05-29", 4, 10.0)
        schedule = ActionSchedule.of(
            [
                CorporateAction(
                    date(2026, 5, 31),
                    Kind.REVERSE_SPLIT,
                    "ACME",
                    terms_new=1.0,
                    terms_old=10.0,
                )
            ]
        )
        adjusted, _ = adjust_for_actions(chunk, schedule)
        assert adjusted.chunk.close[0] == pytest.approx(100.0)
        assert adjusted.chunk.close[-1] == pytest.approx(10.0)

    def test_a_dividend_is_measured_against_the_prior_close(self):
        chunk = flat_series("2026-03-01", 5, 100.0)
        schedule = ActionSchedule.of(
            [CorporateAction(date(2026, 3, 4), Kind.CASH_DIVIDEND, "ACME", cash_amount=1.0)]
        )
        result = factors_from_actions(schedule, chunk)
        assert len(result.series) == 1
        assert result.series.factors[0].price_ratio == pytest.approx(0.99)

    def test_a_dividend_with_no_earlier_bar_is_skipped_and_recorded(self):
        chunk = flat_series("2026-03-04", 5, 100.0)
        schedule = ActionSchedule.of(
            [CorporateAction(date(2026, 3, 4), Kind.CASH_DIVIDEND, "ACME", cash_amount=1.0)]
        )
        result = factors_from_actions(schedule, chunk)
        assert not result.is_complete
        assert "no bar before the ex-date" in result.skipped[0].reason

    def test_a_rights_issue_uses_the_theoretical_ex_rights_price(self):
        chunk = flat_series("2026-03-01", 5, 100.0)
        # One new share for every four held, at 50: TERP = (4*100 + 1*50) / 5 = 90.
        schedule = ActionSchedule.of(
            [
                CorporateAction(
                    date(2026, 3, 4),
                    Kind.RIGHTS_ISSUE,
                    "ACME",
                    terms_new=5.0,
                    terms_old=4.0,
                    subscription_price=50.0,
                )
            ]
        )
        result = factors_from_actions(schedule, chunk)
        assert result.series.factors[0].price_ratio == pytest.approx(0.9)
        assert result.series.factors[0].volume_ratio == pytest.approx(1.25)

    def test_a_price_return_policy_ignores_dividends_but_not_splits(self):
        chunk = flat_series("2026-03-01", 6, 100.0)
        schedule = ActionSchedule.of(
            [
                CorporateAction(date(2026, 3, 3), Kind.CASH_DIVIDEND, "ACME", cash_amount=1.0),
                CorporateAction(date(2026, 3, 5), Kind.STOCK_SPLIT, "ACME", terms_new=2.0),
            ]
        )
        result = factors_from_actions(schedule, chunk, AdjustmentPolicy.price_return())
        assert len(result.series) == 1
        assert result.series.factors[0].price_ratio == pytest.approx(0.5)

    def test_the_none_policy_corrects_nothing(self):
        chunk = flat_series("2026-03-01", 6, 100.0)
        schedule = ActionSchedule.of(
            [CorporateAction(date(2026, 3, 3), Kind.STOCK_SPLIT, "ACME", terms_new=2.0)]
        )
        result = factors_from_actions(schedule, chunk, AdjustmentPolicy.none())
        assert len(result.series) == 0
        assert result.is_complete

    def test_a_split_recorded_the_wrong_way_round_is_refused(self):
        with pytest.raises(ValidationError, match="must increase"):
            CorporateAction(date(2026, 1, 1), Kind.STOCK_SPLIT, "ACME", terms_new=0.5)
        with pytest.raises(ValidationError, match="must decrease"):
            CorporateAction(
                date(2026, 1, 1), Kind.REVERSE_SPLIT, "ACME", terms_new=2.0, terms_old=1.0
            )

    def test_an_identity_action_needs_a_successor(self):
        with pytest.raises(ValidationError, match="successor"):
            CorporateAction(date(2026, 1, 1), Kind.TICKER_CHANGE, "FB")

    def test_the_same_action_from_two_vendors_is_one_action(self):
        first = CorporateAction(
            date(2026, 6, 1), Kind.STOCK_SPLIT, "ACME", terms_new=2.0, source="vendor-a"
        )
        second = CorporateAction(
            date(2026, 6, 1), Kind.STOCK_SPLIT, "ACME", terms_new=2.0, source="vendor-b"
        )
        assert first.action_id == second.action_id
        assert len(ActionSchedule.of([first, second])) == 1

    def test_disagreeing_records_both_survive(self):
        schedule = ActionSchedule.of(
            [
                CorporateAction(date(2026, 6, 1), Kind.STOCK_SPLIT, "ACME", terms_new=2.0),
                CorporateAction(date(2026, 6, 1), Kind.STOCK_SPLIT, "ACME", terms_new=3.0),
            ]
        )
        assert len(schedule) == 2

    def test_the_schedule_narrows_by_symbol_kind_and_date(self):
        schedule = ActionSchedule.of(
            [
                CorporateAction(date(2026, 3, 1), Kind.CASH_DIVIDEND, "A", cash_amount=1.0),
                CorporateAction(date(2026, 6, 1), Kind.STOCK_SPLIT, "A", terms_new=2.0),
                CorporateAction(date(2026, 6, 1), Kind.STOCK_SPLIT, "B", terms_new=2.0),
            ]
        )
        assert len(schedule.for_symbol("a")) == 2
        assert len(schedule.of_kind(Kind.STOCK_SPLIT)) == 2
        assert len(schedule.between(date(2026, 4, 1))) == 2
        assert schedule.symbols() == ("A", "B")


class TestIdentity:
    @staticmethod
    def chain() -> ActionSchedule:
        """A three-name chain ending in a delisting."""
        return ActionSchedule.of(
            [
                CorporateAction(date(2015, 1, 5), Kind.TICKER_CHANGE, "A", new_symbol="B"),
                CorporateAction(date(2020, 3, 2), Kind.MERGER, "B", new_symbol="C"),
                CorporateAction(date(2024, 7, 1), Kind.DELISTING, "C"),
            ]
        )

    def test_a_chain_resolves_from_any_of_its_names(self):
        for start in ("A", "B", "C"):
            timeline = IdentityTimeline.from_actions(self.chain(), start)
            assert [period.symbol for period in timeline] == ["A", "B", "C"]
            assert timeline.aliases() == ("A", "B", "C")

    def test_the_name_on_a_date_follows_the_chain(self):
        timeline = IdentityTimeline.from_actions(self.chain(), "A")
        assert timeline.symbol_on(date(2014, 1, 1)) == "A"
        assert timeline.symbol_on(date(2015, 1, 5)) == "B"
        assert timeline.symbol_on(date(2021, 1, 1)) == "C"

    def test_a_delisting_ends_the_timeline(self):
        timeline = IdentityTimeline.from_actions(self.chain(), "A")
        assert timeline.terminated_on == date(2024, 7, 1)
        assert timeline.is_live_on(date(2024, 7, 1))
        assert not timeline.is_live_on(date(2024, 7, 2))

    def test_a_cycle_is_refused_rather_than_followed(self):
        schedule = ActionSchedule.of(
            [
                CorporateAction(date(2020, 1, 1), Kind.TICKER_CHANGE, "A", new_symbol="B"),
                CorporateAction(date(2021, 1, 1), Kind.TICKER_CHANGE, "B", new_symbol="A"),
            ]
        )
        with pytest.raises(DataIntegrityError, match="cycle"):
            IdentityTimeline.from_actions(schedule, "A")

    def test_an_acquisition_records_its_successor(self):
        schedule = ActionSchedule.of(
            [CorporateAction(date(2011, 5, 6), Kind.ACQUISITION, "X", new_symbol="BIGCO")]
        )
        timeline = IdentityTimeline.from_actions(schedule, "X")
        assert timeline.terminated is not None
        assert timeline.terminated.successor == "BIGCO"


class TestValidation:
    def test_a_clean_adjustment_reports_nothing(self):
        chunk = walk("2026-01-01", 200, 100.0)
        series = AdjustmentSeries.of(
            [AdjustmentFactor(datetime(2026, 3, 1, tzinfo=UTC), price_ratio=0.5, volume_ratio=2.0)],
            method=AdjustmentMethod.BACKWARD_RATIO,
        )
        adjusted = AdjustedSeries.raw(chunk).apply(series)
        assert validate_adjustment(adjusted, chunk).is_clean

    def test_a_difference_adjustment_below_zero_is_a_warning_not_a_failure(self):
        chunk = flat_series("2026-01-01", 10, 5.0)
        series = AdjustmentSeries.of(
            [AdjustmentFactor(datetime(2026, 1, 5, tzinfo=UTC), price_offset=-50.0)],
            method=AdjustmentMethod.BACKWARD_DIFFERENCE,
        )
        adjusted = AdjustedSeries.raw(chunk).apply(series)
        report = validate_adjustment(adjusted, chunk)
        assert report.is_valid
        assert any(finding.check == "positivity" for finding in report.findings)

    def test_a_factor_outside_the_span_is_reported(self):
        chunk = flat_series("2026-01-01", 5, 100.0)
        series = AdjustmentSeries.of(
            [AdjustmentFactor(datetime(2030, 1, 1, tzinfo=UTC), price_ratio=0.5)],
            method=AdjustmentMethod.BACKWARD_RATIO,
        )
        adjusted = AdjustedSeries.raw(chunk).apply(series)
        report = validate_adjustment(adjusted, chunk)
        assert any(finding.check == "factor_coverage" for finding in report.findings)

    def test_a_mismatched_length_is_fatal(self):
        chunk = flat_series("2026-01-01", 5, 100.0)
        report = validate_adjustment(AdjustedSeries.raw(chunk), chunk.slice(0, 3))
        assert not report.is_valid


class TestPipeline:
    def test_an_equity_preparation_is_usable_and_reversible(self):
        chunk = walk("2026-01-01", 120, 100.0)
        schedule = ActionSchedule.of(
            [
                CorporateAction(date(2026, 2, 1), Kind.CASH_DIVIDEND, "ACME", cash_amount=0.5),
                CorporateAction(date(2026, 3, 1), Kind.STOCK_SPLIT, "ACME", terms_new=2.0),
            ]
        )
        result = prepare_equity(chunk, schedule)
        assert result.is_usable
        assert result.spec.symbol == "ACME"
        assert np.allclose(result.unadjusted().close, chunk.close, atol=1e-9)
        assert len(result.report.audit) == 2

    def test_the_spec_fingerprint_covers_every_input(self):
        chunk = walk("2026-01-01", 60, 100.0)
        schedule = ActionSchedule.of(
            [CorporateAction(date(2026, 2, 1), Kind.STOCK_SPLIT, "ACME", terms_new=2.0)]
        )
        first = prepare_equity(chunk, schedule).spec
        second = prepare_equity(chunk, schedule).spec
        assert first.fingerprint() == second.fingerprint()

        different = prepare_equity(
            chunk, schedule, PreparationSpec("ACME", policy=AdjustmentPolicy.price_return())
        ).spec
        assert different.fingerprint() != first.fingerprint()

    def test_a_series_fingerprint_changes_with_the_data(self):
        first = walk("2026-01-01", 40, 100.0, seed=1)
        second = walk("2026-01-01", 40, 100.0, seed=2)
        assert series_fingerprint(first) == series_fingerprint(first)
        assert series_fingerprint(first) != series_fingerprint(second)

    def test_an_ambiguous_schedule_refuses_to_guess_the_symbol(self):
        chunk = flat_series("2026-01-01", 5, 100.0)
        schedule = ActionSchedule.of(
            [
                CorporateAction(date(2026, 1, 3), Kind.STOCK_SPLIT, "A", terms_new=2.0),
                CorporateAction(date(2026, 1, 3), Kind.STOCK_SPLIT, "B", terms_new=2.0),
            ]
        )
        with pytest.raises(ValidationError, match="exactly one symbol"):
            prepare_equity(chunk, schedule)

    def test_a_futures_preparation_reports_one_record_per_roll(self):
        spec = get_specification("ES")
        quotes = [
            ContractQuotes(
                spec.contract_for(ContractMonth(2026, month)),
                walk("2026-01-01", 360, 4000.0 + 25.0 * index, seed=index + 1),
            )
            for index, month in enumerate((3, 6, 9, 12))
        ]
        result = prepare_continuous(
            quotes, PreparationSpec("ES", roll=RollRule(trigger=RollTrigger.TRADING_DAYS))
        )
        assert result.is_usable
        assert result.continuous is not None
        assert len(result.report.audit) == len(result.continuous.calendar)
        assert result.report.is_complete

    def test_a_preparation_that_adjusts_nothing_still_reports(self):
        chunk = flat_series("2026-01-01", 5, 100.0)
        schedule = ActionSchedule.of(
            [CorporateAction(date(2026, 1, 3), Kind.STOCK_SPLIT, "ACME", terms_new=2.0)]
        )
        result = prepare_equity(chunk, schedule, PreparationSpec("ACME", adjust=False))
        assert result.is_usable
        assert result.report.method == "none"
        assert np.array_equal(result.chunk.close, chunk.close)

    def test_an_identity_timeline_appears_only_when_the_schedule_has_one(self):
        chunk = flat_series("2026-01-01", 5, 100.0)
        plain = ActionSchedule.of(
            [CorporateAction(date(2026, 1, 3), Kind.STOCK_SPLIT, "ACME", terms_new=2.0)]
        )
        assert prepare_equity(chunk, plain).identity is None

        renamed = plain.merge(
            ActionSchedule.of(
                [CorporateAction(date(2026, 1, 4), Kind.TICKER_CHANGE, "ACME", new_symbol="NEWCO")]
            )
        )
        result = prepare_equity(chunk, renamed, PreparationSpec("ACME"))
        assert result.identity is not None
        assert result.identity.current == "NEWCO"


class TestRenderingAndRecords:
    """The reporting surface, which is what a researcher actually reads.

    Every value in this package renders two ways: `describe()` for a run
    manifest and `lines()` or `__str__` for a terminal. They are tested because
    a report is a shipped artefact - a `describe()` that raised on the one
    series with no factors would fail a study at the moment it was writing down
    its results, which is the worst available moment.
    """

    @staticmethod
    def prepared() -> tuple[BarChunk, ActionSchedule]:
        """An equity series with one of every price-affecting action kind."""
        chunk = walk("2026-01-01", 200, 100.0)
        schedule = ActionSchedule.of(
            [
                CorporateAction(date(2026, 1, 20), Kind.CASH_DIVIDEND, "ACME", cash_amount=0.4),
                CorporateAction(date(2026, 2, 10), Kind.SPECIAL_DIVIDEND, "ACME", cash_amount=1.2),
                CorporateAction(date(2026, 3, 2), Kind.STOCK_SPLIT, "ACME", terms_new=2.0),
                CorporateAction(
                    date(2026, 3, 20), Kind.BONUS_ISSUE, "ACME", terms_new=6.0, terms_old=5.0
                ),
                CorporateAction(
                    date(2026, 4, 5),
                    Kind.RIGHTS_ISSUE,
                    "ACME",
                    terms_new=5.0,
                    terms_old=4.0,
                    subscription_price=30.0,
                ),
                CorporateAction(date(2026, 5, 1), Kind.SPINOFF, "ACME", cash_amount=1.0),
            ]
        )
        return (chunk, schedule)

    def test_every_action_kind_renders_and_describes(self):
        _, schedule = self.prepared()
        for action in schedule:
            assert action.action_id == action.describe()["action_id"]
            assert action.symbol in str(action)
        assert len(schedule.lines()) == len(schedule)
        assert ActionSchedule().lines() == ["no corporate actions"]
        described = schedule.describe()
        assert described["count"] == len(schedule)
        assert set(described["kinds"]) == {action.kind.value for action in schedule}

    def test_a_schedule_can_be_looked_up_by_identifier(self):
        _, schedule = self.prepared()
        wanted = schedule.actions[0]
        assert schedule.get(wanted.action_id) == wanted
        with pytest.raises(NotFoundError, match="no such action"):
            schedule.get("nonesuch")

    def test_every_price_affecting_kind_produces_a_factor(self):
        chunk, schedule = self.prepared()
        result = factors_from_actions(schedule, chunk)
        assert len(result.series) == len(schedule)
        assert result.is_complete
        assert result.describe()["complete"] is True
        report = result.report("ACME", len(chunk))
        assert "ACME" in report.summary()
        assert len(report.lines()) > len(schedule)

    def test_an_adjustment_series_describes_itself_when_empty_and_when_not(self):
        empty = AdjustmentSeries()
        assert empty.describe()["factors"] == 0
        assert empty.describe()["first_effective"] is None
        assert empty.span is None
        with pytest.raises(ValidationError, match="corrects nothing"):
            empty.forward()

        factor = AdjustmentFactor(
            datetime(2026, 3, 1, tzinfo=UTC),
            price_ratio=0.5,
            price_offset=1.0,
            volume_ratio=2.0,
            reason="2-for-1",
        )
        series = AdjustmentSeries.of([factor], method=AdjustmentMethod.BACKWARD_RATIO)
        assert "x0.5" in str(factor)
        assert "2-for-1" in str(factor)
        assert series.describe()["factors"] == 1
        assert factor.invert_price(factor.apply_price(10.0)) == pytest.approx(10.0)

    def test_an_identity_factor_renders_as_no_change(self):
        assert "no change" in str(AdjustmentFactor(datetime(2026, 1, 1, tzinfo=UTC)))

    def test_an_adjusted_series_describes_its_passes(self):
        chunk = flat_series("2026-01-01", 6, 100.0)
        first = AdjustmentSeries.of(
            [AdjustmentFactor(datetime(2026, 1, 3, tzinfo=UTC), price_ratio=0.5)],
            method=AdjustmentMethod.BACKWARD_RATIO,
        )
        second = AdjustmentSeries.of(
            [AdjustmentFactor(datetime(2026, 1, 5, tzinfo=UTC), price_ratio=0.25)],
            method=AdjustmentMethod.BACKWARD_RATIO,
        )
        adjusted = AdjustedSeries.raw(chunk).apply(first).apply(second)
        assert adjusted.is_adjusted
        assert adjusted.describe()["passes"] == 2
        assert len(adjusted.composed()) == 2
        assert np.allclose(adjusted.unadjusted().close, chunk.close, atol=1e-9)
        assert np.array_equal(adjusted.volume, adjusted.chunk.volume)

    def test_an_empty_adjustment_pass_is_still_recorded(self):
        chunk = flat_series("2026-01-01", 3, 100.0)
        adjusted = AdjustedSeries.raw(chunk).apply(AdjustmentSeries())
        assert len(adjusted.applied) == 1
        assert np.array_equal(adjusted.chunk.close, chunk.close)

    def test_contract_records_render(self):
        spec = get_specification("GC")
        contract = spec.contract_for(ContractMonth(2026, 12))
        assert contract.symbol in str(contract)
        assert contract.long_symbol.endswith("2026")
        assert contract.describe()["first_notice"] is not None
        assert spec.describe()["cycle"] == "monthly"
        assert "physically settled" in " ".join(spec.notes).lower()

        series = expiration_calendar("GC", 2026, 2026)
        described = series.describe()
        assert described["count"] == 12
        assert described["first"] == "GCF26"
        assert series.get("GCZ26") == contract
        with pytest.raises(NotFoundError, match="no such contract"):
            series.get("GCZ99")
        assert len(list(iter(series))) == 12
        assert set(series.by_symbol()) == {entry.symbol for entry in series}

    def test_expiration_rule_descriptions_are_sentences(self):
        assert NthWeekdayExpiry(nth=3, weekday=4).describe() == (
            "the 3rd Friday of the delivery month"
        )
        assert NthWeekdayExpiry(nth=-1, weekday=0).describe().startswith("the last Monday")
        assert "1 trading day" in NthWeekdayExpiry(trading_days_before=1).describe()
        assert DayOfMonthExpiry(day=-1).describe().startswith("the 1st-last calendar day")
        assert "1 month before delivery" in DayOfMonthExpiry(day=25, month_offset=-1).describe()
        assert "1 month after delivery" in DayOfMonthExpiry(day=1, month_offset=1).describe()

    def test_an_explicit_expiration_table_falls_back_or_refuses(self):
        calendar = get_calendar("CMES")
        stated = {ContractMonth(2026, 12): date(2026, 12, 18)}
        table = ExplicitExpiry(stated)
        assert table.expiry_for(ContractMonth(2026, 12), calendar) == date(2026, 12, 18)
        assert "stated table" in table.describe()
        with pytest.raises(NotFoundError, match="no expiration is stated"):
            table.expiry_for(ContractMonth(2027, 3), calendar)

        with_fallback = ExplicitExpiry(stated, fallback=NthWeekdayExpiry(nth=3, weekday=4))
        assert with_fallback.expiry_for(ContractMonth(2027, 3), calendar) == date(2027, 3, 19)
        assert "falling back" in with_fallback.describe()

    def test_a_specification_can_be_registered_and_refuses_a_collision(self):
        spec = ContractSpecification(
            root="TFIX",
            name="Fixture",
            exchange="TEST",
            calendar="CMES",
            cycle=DeliveryCycle.QUARTERLY,
            expiry=NthWeekdayExpiry(nth=1, weekday=0),
        )
        register_specification(spec, replace=True)
        assert get_specification("TFIX").name == "Fixture"
        with pytest.raises(ValidationError, match="already registered"):
            register_specification(spec)
        register_specification(spec, replace=True)

    def test_roll_records_render(self):
        quotes = TestRollDetection.pair(15)
        calendar = detect_rolls(quotes, RollRule(trigger=RollTrigger.VOLUME))
        event = calendar.events[0]
        assert "->" in str(event)
        assert event.describe()["trigger"] == "volume"
        assert "roll calendar" in calendar.lines()[0]
        assert calendar.describe()["root"] == "ES"
        assert "roll" in str(calendar.rule)
        assert calendar.rule.describe()["trigger"] == "volume"
        assert calendar.contract_at(event.first_new) == event.incoming
        assert calendar.contract_at(event.last_old) == event.outgoing
        assert calendar.statistics().describe()["events"] == 1

    def test_an_empty_roll_calendar_answers_every_question(self):
        calendar = RollCalendar(root="ES", rule=RollRule(), events=(), contracts=())
        assert calendar.contract_at(datetime(2026, 1, 1, tzinfo=UTC)) is None
        assert calendar.statistics().summary().startswith("0 roll")
        assert calendar.describe()["events"] == []

    def test_a_roll_factor_is_refused_for_a_forward_method(self):
        calendar = detect_rolls(TestRollDetection.pair(15), RollRule(trigger=RollTrigger.VOLUME))
        event = calendar.events[0]
        assert event.factor(AdjustmentMethod.NONE) is None
        with pytest.raises(ValidationError, match="backward method"):
            event.factor(AdjustmentMethod.FORWARD_RATIO)

    def test_a_continuous_series_describes_itself(self):
        series = build_continuous(
            TestContinuousSeries.quotes(), RollRule(trigger=RollTrigger.TRADING_DAYS)
        )
        described = series.describe()
        assert described["root"] == "ES"
        assert len(described["segments"]) == len(series.contracts)
        assert series.contract_at_bar(0) == series.contracts[0]
        assert series.contract_at(series.chunk.start) is not None
        with pytest.raises(ValidationError, match="outside the series"):
            series.contract_at_bar(len(series))

    def test_an_empty_continuous_series_answers_every_question(self):
        empty = build_continuous([], RollRule())
        assert empty.segments() == ()
        assert empty.adjustment().method is AdjustmentMethod.NONE
        assert empty.describe()["bars"] == 0
        assert empty.contract_at(datetime(2026, 1, 1, tzinfo=UTC)) is None

    def test_a_misaligned_contract_index_is_refused(self):
        series = build_continuous(
            TestContinuousSeries.quotes(2), RollRule(trigger=RollTrigger.TRADING_DAYS)
        )
        with pytest.raises(ValidationError, match="one entry per bar"):
            ContinuousSeries(
                root=series.root,
                adjusted=series.adjusted,
                contract_index=series.contract_index[:-1],
                contracts=series.contracts,
                calendar=series.calendar,
            )
        with pytest.raises(ValidationError, match="outside the contract list"):
            ContinuousSeries(
                root=series.root,
                adjusted=series.adjusted,
                contract_index=np.full(len(series), 99, dtype="int32"),
                contracts=series.contracts,
                calendar=series.calendar,
            )

    def test_identity_records_render(self):
        timeline = IdentityTimeline.from_actions(TestIdentity.chain(), "A")
        assert len(timeline) == 3
        assert " to " in str(timeline.periods[0])
        assert timeline.periods[0].describe()["start"] is None
        assert timeline.terminated is not None
        assert "delisting" in str(timeline.terminated)
        assert timeline.terminated.describe()["successor"] == ""
        assert not timeline.terminated.has_successor
        assert timeline.describe()["aliases"] == ["A", "B", "C"]
        assert len(timeline.lines()) == 4
        assert timeline.period_on(date(2016, 1, 1)).symbol == "B"

    def test_a_symbol_period_refuses_an_inverted_range(self):
        with pytest.raises(ValidationError, match="ends before it begins"):
            SymbolPeriod(start=date(2026, 1, 2), end=date(2026, 1, 1), symbol="A")
        with pytest.raises(ValidationError, match="needs a symbol"):
            SymbolPeriod(start=None, end=None, symbol="  ")

    def test_a_non_contiguous_timeline_is_refused(self):
        with pytest.raises(ValidationError, match="contiguous"):
            IdentityTimeline(
                periods=(
                    SymbolPeriod(None, date(2020, 1, 1), "A"),
                    SymbolPeriod(date(2021, 1, 1), None, "B"),
                )
            )
        with pytest.raises(ValidationError, match="revisits a symbol"):
            IdentityTimeline(
                periods=(
                    SymbolPeriod(None, date(2020, 1, 1), "A"),
                    SymbolPeriod(date(2020, 1, 1), None, "A"),
                )
            )
        with pytest.raises(ValidationError, match="at least one"):
            IdentityTimeline(periods=())

    def test_audit_records_render(self):
        record = AdjustmentRecord(
            stage="roll",
            event="ESH26 to ESM26",
            effective=datetime(2026, 3, 13, tzinfo=UTC),
            price_offset=20.0,
            bars_affected=16,
        )
        assert record.changes_prices
        assert "+20" in record.line()
        assert record.describe()["stage"] == "roll"

        audit = AdjustmentAudit().with_record(record)
        assert audit.bars_affected == 16
        assert audit.by_stage() == {"roll": 1}
        assert audit.describe()["records"] == 1
        assert AdjustmentAudit().lines()[0].startswith("no adjustments")
        assert len(AdjustmentAudit().extended([record, record])) == 2
        assert audit.fingerprint() == AdjustmentAudit().with_record(record).fingerprint()
        assert bool(audit)

    def test_a_skip_renders_and_makes_a_report_incomplete(self):
        skip = SkippedAction(
            action_id="abc",
            kind="cash_dividend",
            ex_date=date(2026, 3, 5),
            symbol="ACME",
            reason="no prior bar",
        )
        assert "SKIPPED" in skip.line()
        assert skip.describe()["symbol"] == "ACME"
        report = AdjustmentReport(symbol="ACME", skipped=(skip,), bars=10, method="none")
        assert not report.is_complete
        assert "SKIPPED" in report.summary()
        assert report.describe()["complete"] is False

    def test_validation_records_render(self):
        chunk = flat_series("2026-01-01", 10, 5.0)
        series = AdjustmentSeries.of(
            [AdjustmentFactor(datetime(2026, 1, 5, tzinfo=UTC), price_offset=-50.0)],
            method=AdjustmentMethod.BACKWARD_DIFFERENCE,
        )
        report = validate_adjustment(AdjustedSeries.raw(chunk).apply(series), chunk)
        assert not report.is_clean
        assert "VALID" in report.summary()
        assert len(report.lines()) == 1 + len(report.findings)
        assert report.describe()["valid"] is True
        warning = report.of_severity(ValidationSeverity.WARNING)[0]
        assert "positivity" in warning.line()
        assert warning.describe()["check"] == "positivity"
        assert not ValidationSeverity.WARNING.blocks_use

    def test_a_preparation_result_describes_and_prints(self):
        chunk, schedule = self.prepared()
        result = prepare_equity(chunk, schedule)
        described = result.describe()
        assert described["usable"] is True
        assert described["spec_fingerprint"]
        assert described["continuous"] is None
        assert len(result.lines()) > 1
        assert result.spec.describe()["symbol"] == "ACME"
        assert result.spec.with_sources(source_fingerprint="x").source_fingerprint == "x"

    def test_a_spec_needs_a_symbol(self):
        with pytest.raises(ValidationError, match="needs a symbol"):
            PreparationSpec(symbol="   ")

    def test_a_futures_preparation_without_a_spec_takes_the_root(self):
        result = prepare_continuous(TestContinuousSeries.quotes(2))
        assert result.spec.symbol == "ES"
        with pytest.raises(ValidationError, match="at least one contract"):
            prepare_continuous([])

    def test_a_forward_preparation_anchors_the_earliest_bar(self):
        result = prepare_continuous(
            TestContinuousSeries.quotes(),
            PreparationSpec("ES", roll=RollRule(trigger=RollTrigger.TRADING_DAYS), forward=True),
        )
        assert result.continuous is not None
        assert result.continuous.method.is_forward
        assert result.is_usable

    def test_an_unadjusted_futures_preparation_keeps_the_printed_prices(self):
        result = prepare_continuous(
            TestContinuousSeries.quotes(),
            PreparationSpec("ES", roll=RollRule(trigger=RollTrigger.TRADING_DAYS), adjust=False),
        )
        assert result.continuous is not None
        assert result.continuous.method is AdjustmentMethod.NONE
        assert np.array_equal(result.chunk.close, result.unadjusted().close)

    def test_a_forward_equity_preparation_anchors_the_earliest_bar(self):
        chunk, schedule = self.prepared()
        result = prepare_equity(chunk, schedule, PreparationSpec("ACME", forward=True))
        assert result.is_usable
        assert result.chunk.close[0] == pytest.approx(float(chunk.close[0]), rel=1e-9)
