"""Module 015's surface: state, accounting, exposure, limits and decisions.

Organised by the question each group answers rather than by source file, so a
failure names the behaviour that broke rather than the module it lives in.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from aqrp.domain.enums import Side
from aqrp.engine.specs import TradingSpec
from aqrp.portfolio import (
    CashEvent,
    CorrelationEstimate,
    DailyRiskTracker,
    DayBoundary,
    DrawdownTracker,
    EventStream,
    ExposureReport,
    FixedNotionalSizing,
    FixedQuantitySizing,
    HedgingBook,
    HistoricalRates,
    InstrumentMetadata,
    InstrumentRegistry,
    MarginReport,
    MarkEvent,
    MissingRatePolicy,
    NettingBook,
    NotionalMargin,
    OrderDirection,
    PercentEquitySizing,
    PortfolioConfig,
    PortfolioEngine,
    PortfolioIntegrityError,
    PortfolioSnapshot,
    PositionModel,
    ReturnWindow,
    RiskAuditTrail,
    RiskConfigurationError,
    RiskDecision,
    RiskLimits,
    RiskPerTradeSizing,
    RiskState,
    RuleResult,
    RuleSeverity,
    SizingRequest,
    SpecLeverageMargin,
    StaticCorrelation,
    StaticRates,
    TradingDay,
    Valuation,
    ValuationUnavailableError,
    assess,
    build_book,
    build_rules,
    classify_direction,
    compute_margin,
    portfolio_risk,
    project,
    safe_ratio,
)
from aqrp.portfolio.drawdown import DrawdownReport
from aqrp.portfolio.rules import RULE_ORDER
from tests.fixtures.portfolio import (
    ES,
    EURO,
    GEARED,
    START,
    UNIT,
    UNIT_B,
    at,
    config,
    fill,
    mark,
    portfolio,
    proposal,
    registry,
)

pytestmark = pytest.mark.unit


class TestTheConfigurationRefusesWhatItCannotMean:
    """Invalid limits are refused at construction; nothing is clamped."""

    @pytest.mark.parametrize(
        "limit",
        [
            "max_position_quantity",
            "max_position_notional",
            "max_instrument_exposure",
            "max_group_exposure",
            "max_gross_exposure",
            "max_net_exposure",
            "max_leverage",
            "max_capital_allocation",
        ],
    )
    @pytest.mark.parametrize("value", [-1.0, 0.0, math.nan, math.inf])
    def test_a_positive_limit_refuses_anything_that_is_not_one(self, limit, value):
        with pytest.raises(RiskConfigurationError):
            RiskLimits(**{limit: value})

    @pytest.mark.parametrize(
        "limit",
        [
            "max_concentration",
            "max_order_risk",
            "max_portfolio_risk",
            "max_daily_loss",
            "max_drawdown",
        ],
    )
    @pytest.mark.parametrize("value", [-0.1, 0.0, 1.5, math.nan])
    def test_a_fractional_limit_refuses_anything_outside_zero_to_one(self, limit, value):
        with pytest.raises(RiskConfigurationError):
            RiskLimits(**{limit: value})

    @pytest.mark.parametrize("count", [0, -3])
    def test_the_position_count_must_be_a_positive_whole_number(self, count):
        with pytest.raises(RiskConfigurationError):
            RiskLimits(max_open_positions=count)

    @pytest.mark.parametrize("buffer", [-0.1, 1.0, 1.5, math.nan])
    def test_the_margin_buffer_must_lie_below_one(self, buffer):
        with pytest.raises(RiskConfigurationError):
            RiskLimits(margin_buffer=buffer)

    def test_a_valid_limit_is_kept_exactly_as_given(self):
        # The point of refusing rather than clamping: 1.0 stays 1.0.
        assert RiskLimits(max_drawdown=1.0).max_drawdown == 1.0
        assert RiskLimits(max_gross_exposure=12.5).max_gross_exposure == 12.5

    def test_an_unset_limit_produces_no_rule(self):
        assert [rule.rule for rule in build_rules(RiskLimits())] == [
            "margin",
            "complete_valuation",
        ]

    def test_configured_names_only_what_was_set(self):
        limits = RiskLimits(max_leverage=3.0, max_open_positions=4)

        assert limits.configured() == ("max_leverage", "max_open_positions")

    def test_every_configurable_limit_has_a_rule_that_enforces_it(self):
        # The one failure mode of a risk configuration nobody notices: a limit
        # that exists in the configuration and is enforced by nothing, whose
        # symptom is that every order passes.
        enforced = {name for name, _ in RULE_ORDER}
        declared = set(RiskLimits().configured()) | {
            name
            for name in dir(RiskLimits)
            if name.startswith("max_") and not name.startswith("__")
        }

        assert declared <= enforced, f"limits with no rule: {sorted(declared - enforced)}"

    def test_capital_must_be_positive_and_finite(self):
        for capital in (0.0, -1.0, math.nan, math.inf):
            with pytest.raises(RiskConfigurationError):
                PortfolioConfig(initial_capital=capital)

    def test_the_fingerprint_covers_everything_that_changes_a_decision(self):
        base = config(UNIT)
        stricter = config(UNIT, limits=RiskLimits(max_leverage=2.0))

        assert base.fingerprint() != stricter.fingerprint()

    def test_two_portfolios_differing_only_in_their_label_fingerprint_alike(self):
        assert config(UNIT).fingerprint() == config(UNIT).with_(name="second").fingerprint()


class TestInstrumentMetadataIsDeclaredNeverInferred:
    def test_an_undeclared_group_reports_unknown(self):
        assert InstrumentMetadata(spec=UNIT).group == "unknown"

    def test_a_blank_group_is_refused_rather_than_treated_as_unknown(self):
        with pytest.raises(RiskConfigurationError):
            InstrumentMetadata(spec=UNIT, group="   ")

    def test_an_undeclared_instrument_is_refused_not_defaulted(self):
        with pytest.raises(PortfolioIntegrityError):
            registry(UNIT).require("NOPE")

    def test_two_specifications_for_one_symbol_are_refused(self):
        with pytest.raises(RiskConfigurationError):
            InstrumentRegistry.of(
                InstrumentMetadata(spec=UNIT, group="a"),
                InstrumentMetadata(spec=UNIT, group="b"),
            )

    def test_the_same_specification_twice_is_not_a_conflict(self):
        assert (
            len(InstrumentRegistry.of(InstrumentMetadata(spec=UNIT), InstrumentMetadata(spec=UNIT)))
            == 1
        )

    def test_groups_and_currencies_are_reported_sorted(self):
        book = registry(UNIT, ES, groups={"ES": "index"})

        assert book.groups() == ("index", "unknown")
        assert book.currencies() == ("USD",)


class TestEventsAreOrderedAndUnique:
    def test_a_stale_event_is_refused(self):
        stream = EventStream()
        stream.add(mark(index=5, days=5))

        with pytest.raises(PortfolioIntegrityError, match="out of order"):
            stream.add(mark(index=4, days=4))

    def test_several_events_may_share_one_bar(self):
        stream = EventStream()
        stream.add(fill(fill_id="a", index=3))
        stream.add(fill(fill_id="b", index=3))
        stream.add(mark(index=3))

        assert len(stream) == 3

    def test_a_duplicate_fill_is_refused(self):
        stream = EventStream()
        stream.add(fill(fill_id="a"))

        with pytest.raises(PortfolioIntegrityError, match="applied twice"):
            stream.add(fill(fill_id="a"))

    def test_a_duplicate_cash_movement_is_refused(self):
        stream = EventStream()
        movement = CashEvent(cash_id="c1", timestamp=START, index=0, amount=10.0)
        stream.add(movement)

        with pytest.raises(PortfolioIntegrityError, match="applied twice"):
            stream.add(movement)

    def test_marking_twice_at_one_instant_is_allowed(self):
        # Idempotent, and normal: a bar is re-marked after its fills settle.
        stream = EventStream()
        stream.add(mark(index=0))
        stream.add(mark(index=0))

        assert len(stream) == 2

    @pytest.mark.parametrize("quantity", [0.0, -1.0, math.nan, math.inf])
    def test_an_unusable_quantity_is_refused(self, quantity):
        with pytest.raises(PortfolioIntegrityError):
            fill(quantity=quantity)

    @pytest.mark.parametrize("price", [0.0, -100.0, math.nan, math.inf])
    def test_an_unusable_price_is_refused(self, price):
        with pytest.raises(PortfolioIntegrityError):
            fill(price=price)

    def test_a_negative_cost_is_refused(self):
        # A negative cost is a credit, and a credit makes every strategy that
        # traded look profitable.
        with pytest.raises(PortfolioIntegrityError):
            fill(commission=-1.0)

    def test_a_blank_identifier_is_refused(self):
        with pytest.raises(PortfolioIntegrityError):
            fill(fill_id="  ")

    @pytest.mark.parametrize("price", [0.0, -1.0, math.nan])
    def test_an_unusable_marking_price_is_refused(self, price):
        with pytest.raises(PortfolioIntegrityError):
            MarkEvent(timestamp=START, index=0, prices={"UNIT": price})

    def test_a_non_finite_cash_movement_is_refused(self):
        with pytest.raises(PortfolioIntegrityError):
            CashEvent(cash_id="c", timestamp=START, index=0, amount=math.nan)


class TestNettingIsTheDefaultModel:
    def test_a_buy_and_a_sell_modify_one_position(self):
        book = NettingBook()
        book.apply(fill(fill_id="a", quantity=10.0, price=100.0), UNIT)
        book.apply(fill(fill_id="b", side=Side.SELL, quantity=4.0, price=110.0, is_exit=True), UNIT)

        assert book.signed_quantity("UNIT") == 6.0
        assert len(book) == 1

    def test_a_partial_close_realises_only_its_own_share(self):
        book = NettingBook()
        book.apply(fill(fill_id="a", quantity=10.0, price=100.0), UNIT)
        closed = book.apply(
            fill(fill_id="b", side=Side.SELL, quantity=4.0, price=110.0, is_exit=True), UNIT
        )

        # 4 units * 10 points * contract size 1.
        assert closed[0].realised_cash == pytest.approx(40.0)
        assert closed[0].fully_closed is False

    def test_a_reversal_closes_and_reopens_in_one_leg(self):
        book = NettingBook()
        book.apply(fill(fill_id="a", quantity=10.0, price=100.0), UNIT)
        closed = book.apply(
            fill(fill_id="b", side=Side.SELL, quantity=15.0, price=110.0, is_exit=True), UNIT
        )

        assert closed[0].quantity == 10.0
        assert closed[0].realised_cash == pytest.approx(100.0)
        assert book.signed_quantity("UNIT") == -5.0

    def test_a_full_close_leaves_the_book_empty(self):
        book = NettingBook()
        book.apply(fill(fill_id="a", quantity=10.0, price=100.0), UNIT)
        book.apply(
            fill(fill_id="b", side=Side.SELL, quantity=10.0, price=110.0, is_exit=True), UNIT
        )

        assert len(book) == 0
        assert book.signed_quantity("UNIT") == 0.0

    def test_scaling_in_reweights_the_average_entry(self):
        book = NettingBook()
        book.apply(fill(fill_id="a", quantity=10.0, price=100.0), UNIT)
        book.apply(fill(fill_id="b", quantity=10.0, price=110.0), UNIT)

        assert book.positions()[0].average_entry_price == pytest.approx(105.0)

    def test_exposure_is_signed_by_direction(self):
        book = NettingBook()
        book.apply(fill(fill_id="a", side=Side.SELL, quantity=10.0, price=100.0), UNIT)

        assert book.instrument_exposure(prices={"UNIT": 100.0}) == {"UNIT": -1_000.0}


class TestHedgingIsASeparatePolicy:
    def test_two_opposing_legs_coexist(self):
        book = HedgingBook()
        book.apply(fill(fill_id="a", quantity=10.0, price=100.0), UNIT)
        book.apply(fill(fill_id="b", side=Side.SELL, quantity=10.0, price=105.0), UNIT)

        assert len(book) == 2
        assert book.signed_quantity("UNIT") == 0.0
        assert book.gross_quantity("UNIT") == 20.0

    def test_margin_is_charged_on_both_legs(self):
        # The whole reason a portfolio must know which model it is using.
        book = HedgingBook()
        book.apply(fill(fill_id="a", quantity=10.0, price=100.0), UNIT)
        book.apply(fill(fill_id="b", side=Side.SELL, quantity=10.0, price=100.0), UNIT)

        assert book.used_margin(prices={"UNIT": 100.0}) == pytest.approx(2_000.0)

    def test_exposure_nets_across_legs_even_though_margin_does_not(self):
        book = HedgingBook()
        book.apply(fill(fill_id="a", quantity=10.0, price=100.0), UNIT)
        book.apply(fill(fill_id="b", side=Side.SELL, quantity=10.0, price=100.0), UNIT)

        assert book.instrument_exposure(prices={"UNIT": 100.0}) == {"UNIT": 0.0}

    def test_an_exit_closes_the_oldest_leg_first(self):
        book = HedgingBook()
        book.apply(fill(fill_id="a", quantity=10.0, price=100.0), UNIT)
        book.apply(fill(fill_id="b", quantity=10.0, price=120.0), UNIT)
        closed = book.apply(
            fill(fill_id="c", side=Side.SELL, quantity=10.0, price=130.0, is_exit=True), UNIT
        )

        # First in: entered at 100, so 30 points on 10 units.
        assert closed[0].realised_cash == pytest.approx(300.0)
        assert book.gross_quantity("UNIT") == 10.0

    def test_an_exit_larger_than_the_book_is_refused_rather_than_reversing(self):
        book = HedgingBook()
        book.apply(fill(fill_id="a", quantity=10.0, price=100.0), UNIT)

        with pytest.raises(PortfolioIntegrityError, match="exceeds the opposing exposure"):
            book.apply(
                fill(fill_id="b", side=Side.SELL, quantity=15.0, price=100.0, is_exit=True), UNIT
            )

    def test_an_unknown_model_is_refused(self):
        with pytest.raises(PortfolioIntegrityError):
            build_book("both")


class TestTheAccountingIdentitiesHold:
    def test_equity_is_balance_plus_unrealised(self):
        book = portfolio(UNIT)
        book.apply(fill(quantity=10.0, price=100.0, commission=5.0))
        snapshot = book.mark(mark({"UNIT": 110.0}))

        assert snapshot.unrealised_pnl == pytest.approx(100.0)
        assert snapshot.balance == pytest.approx(99_995.0)
        assert snapshot.equity == pytest.approx(100_095.0)
        snapshot.check()

    def test_balance_reconciles_with_realised_profit_less_commission(self):
        book = portfolio(UNIT)
        book.apply(fill(fill_id="a", quantity=10.0, price=100.0, commission=5.0))
        book.apply(
            fill(
                fill_id="b",
                side=Side.SELL,
                quantity=10.0,
                price=110.0,
                commission=5.0,
                is_exit=True,
            )
        )
        snapshot = book.mark(mark({"UNIT": 110.0}, index=1, days=1))

        assert snapshot.realised_pnl == pytest.approx(100.0)
        assert snapshot.commission_paid == pytest.approx(10.0)
        assert snapshot.balance == pytest.approx(100_090.0)
        snapshot.check()

    def test_available_capital_is_equity_less_used_capital(self):
        book = portfolio(UNIT)
        book.apply(fill(quantity=10.0, price=100.0))
        snapshot = book.mark(mark({"UNIT": 100.0}))

        assert snapshot.used_capital == pytest.approx(1_000.0)
        assert snapshot.available_capital == pytest.approx(snapshot.equity - 1_000.0)

    def test_portfolio_value_is_equity_under_another_name(self):
        snapshot = portfolio(UNIT).mark(mark())

        assert snapshot.portfolio_value == snapshot.equity

    def test_a_broken_identity_is_caught_at_the_snapshot(self):
        broken = PortfolioSnapshot(
            timestamp=START,
            index=0,
            initial_capital=100.0,
            balance=100.0,
            equity=250.0,
            unrealised_pnl=0.0,
        )

        with pytest.raises(PortfolioIntegrityError, match="equity != balance"):
            broken.check()

    @pytest.mark.parametrize("value", [math.nan, math.inf])
    def test_a_non_finite_figure_is_caught(self, value):
        broken = PortfolioSnapshot(
            timestamp=START,
            index=0,
            initial_capital=100.0,
            balance=value,
            equity=value,
            unrealised_pnl=0.0,
        )

        with pytest.raises(PortfolioIntegrityError):
            broken.check()

    def test_a_deposit_is_not_profit(self):
        book = portfolio(UNIT)
        book.apply(CashEvent(cash_id="d1", timestamp=START, index=0, amount=50_000.0))
        snapshot = book.mark(mark())

        assert snapshot.equity == pytest.approx(150_000.0)
        assert snapshot.external_cash == pytest.approx(50_000.0)
        assert snapshot.net_pnl == pytest.approx(0.0)
        assert snapshot.total_return == pytest.approx(0.0)
        snapshot.check()

    def test_the_snapshot_converts_to_the_domain_model_with_a_matching_equity(self):
        book = portfolio(UNIT)
        book.apply(fill(quantity=10.0, price=100.0))
        snapshot = book.mark(mark({"UNIT": 110.0}))
        domain = snapshot.to_domain()

        domain.check_identity(snapshot.equity)
        assert domain.gross_exposure == pytest.approx(1_100.0)

    def test_a_hedged_book_refuses_to_become_a_netted_snapshot(self):
        book = portfolio(UNIT, position_model=PositionModel.HEDGING)
        book.apply(fill(fill_id="a", quantity=10.0, price=100.0))
        book.apply(fill(fill_id="b", side=Side.SELL, quantity=5.0, price=100.0))
        snapshot = book.mark(mark())

        with pytest.raises(PortfolioIntegrityError, match="hedged book"):
            snapshot.to_domain()


class TestExposureIsAggregatedEveryWayALimitNeeds:
    def test_gross_and_net_differ_for_a_market_neutral_book(self):
        book = portfolio(UNIT, UNIT_B)
        book.apply(fill(fill_id="a", symbol="UNIT", quantity=10.0, price=100.0))
        book.apply(fill(fill_id="b", symbol="UNITB", side=Side.SELL, quantity=10.0, price=100.0))
        exposure = book.mark(mark({"UNIT": 100.0, "UNITB": 100.0})).exposure

        assert exposure.gross == pytest.approx(2_000.0)
        assert exposure.net == pytest.approx(0.0)
        assert exposure.long == pytest.approx(1_000.0)
        assert exposure.short == pytest.approx(1_000.0)

    def test_grouped_exposure_uses_declared_labels_and_an_unknown_bucket(self):
        book = portfolio(UNIT, UNIT_B, groups={"UNIT": "tech"})
        book.apply(fill(fill_id="a", symbol="UNIT", quantity=10.0, price=100.0))
        book.apply(fill(fill_id="b", symbol="UNITB", quantity=5.0, price=100.0))
        exposure = book.mark(mark({"UNIT": 100.0, "UNITB": 100.0})).exposure

        assert exposure.by_group == {"tech": 1_000.0, "unknown": 500.0}

    def test_concentration_is_the_largest_share_of_gross(self):
        report = ExposureReport(
            equity=1_000.0,
            gross=1_000.0,
            gross_by_instrument={"A": 750.0, "B": 250.0},
        )

        assert report.largest_instrument_fraction == pytest.approx(0.75)

    def test_the_herfindahl_index_reads_as_an_effective_position_count(self):
        equal = ExposureReport(
            equity=1.0,
            gross=400.0,
            gross_by_instrument={"A": 100.0, "B": 100.0, "C": 100.0, "D": 100.0},
        )

        assert equal.herfindahl == pytest.approx(0.25)
        assert 1.0 / equal.herfindahl == pytest.approx(4.0)

    def test_one_position_gives_a_herfindahl_of_one(self):
        report = ExposureReport(equity=1.0, gross=100.0, gross_by_instrument={"A": 100.0})

        assert report.herfindahl == pytest.approx(1.0)

    def test_an_empty_book_has_no_concentration_rather_than_a_division(self):
        report = ExposureReport(equity=1_000.0)

        assert report.herfindahl == 0.0
        assert report.largest_instrument_fraction == 0.0

    def test_leverage_is_zero_rather_than_infinite_at_zero_equity(self):
        report = ExposureReport(equity=0.0, gross=5_000.0, net=5_000.0)

        assert report.gross_leverage == 0.0
        assert report.net_leverage == 0.0

    def test_net_leverage_is_absolute_so_a_short_book_cannot_slip_through(self):
        short = ExposureReport(equity=1_000.0, gross=3_000.0, net=-3_000.0)

        assert short.net_leverage == pytest.approx(3.0)

    @pytest.mark.parametrize(
        ("numerator", "denominator", "expected"),
        [(150.0, 100.0, 1.5), (1.0, 0.0, 0.0), (1.0, -1.0, 0.0), (math.nan, 1.0, 0.0)],
    )
    def test_every_ratio_routes_through_one_guard(self, numerator, denominator, expected):
        assert safe_ratio(numerator, denominator) == expected


class TestMarginIsIntegratedNotInvented:
    def test_the_default_model_is_module_013s_arithmetic(self):
        assert SpecLeverageMargin().initial(quantity=2.0, price=5_000.0, spec=ES) == pytest.approx(
            ES.margin_required(2.0, 5_000.0)
        )

    def test_maintenance_defaults_to_the_initial_requirement(self):
        model = SpecLeverageMargin()
        arguments = {"quantity": 2.0, "price": 5_000.0, "spec": ES}

        assert model.maintenance(**arguments) == model.initial(**arguments)

    @pytest.mark.parametrize("ratio", [0.0, -0.5, 1.5, math.nan])
    def test_an_impossible_maintenance_ratio_is_refused(self, ratio):
        with pytest.raises(RiskConfigurationError):
            SpecLeverageMargin(maintenance_ratio=ratio)

    def test_maintenance_may_not_exceed_the_initial_requirement(self):
        with pytest.raises(RiskConfigurationError):
            NotionalMargin(initial_fraction=0.1, maintenance_fraction=0.2)

    def test_the_notional_model_charges_its_declared_share(self):
        model = NotionalMargin(initial_fraction=0.1, maintenance_fraction=0.07)

        assert model.initial(quantity=2.0, price=5_000.0, spec=ES) == pytest.approx(50_000.0)
        assert model.maintenance(quantity=2.0, price=5_000.0, spec=ES) == pytest.approx(35_000.0)

    def test_utilisation_and_margin_level_are_different_questions(self):
        report = MarginReport(equity=100_000.0, used=40_000.0, maintenance=25_000.0)

        assert report.utilisation == pytest.approx(0.4)
        assert report.margin_level == pytest.approx(4.0)

    def test_a_deficit_is_reported_and_nothing_is_liquidated(self):
        report = MarginReport(equity=10_000.0, used=40_000.0, maintenance=25_000.0)

        assert report.is_deficient is True
        assert report.free == pytest.approx(-30_000.0)

    def test_a_flat_account_has_no_margin_level_rather_than_an_infinity(self):
        assert (
            compute_margin((), prices={}, model=SpecLeverageMargin(), equity=100.0).margin_level
            == 0.0
        )


class TestDrawdownComesFromTheEquityCurve:
    def test_the_peak_only_rises(self):
        tracker = DrawdownTracker(initial_equity=100.0, at=START)
        tracker.observe(equity=90.0, at=at(1))
        tracker.observe(equity=80.0, at=at(2))

        assert tracker.peak_equity == 100.0
        assert tracker.report().fraction == pytest.approx(0.2)

    def test_the_deepest_decline_records_its_peak_and_its_trough(self):
        tracker = DrawdownTracker(initial_equity=100.0, at=START)
        tracker.observe(equity=200.0, at=at(1))
        tracker.observe(equity=100.0, at=at(3))
        tracker.observe(equity=250.0, at=at(6))

        report = tracker.report()
        assert report.max_fraction == pytest.approx(0.5)
        assert report.max_absolute == pytest.approx(100.0)
        assert report.peak_to_trough == timedelta(days=2)
        assert report.recovery == timedelta(days=3)

    def test_an_unrecovered_decline_has_no_recovery_duration(self):
        tracker = DrawdownTracker(initial_equity=100.0, at=START)
        tracker.observe(equity=60.0, at=at(1))

        assert tracker.report().recovery is None
        assert tracker.report().in_drawdown is True

    def test_drawdown_does_not_depend_on_the_trade_count(self):
        # One open position that halved is a 50% drawdown having closed nothing.
        book = portfolio(UNIT)
        book.apply(fill(quantity=1_000.0, price=100.0))
        book.mark(mark({"UNIT": 100.0}))
        snapshot = book.mark(mark({"UNIT": 50.0}, index=1, days=1))

        assert book.trades() == ()
        assert snapshot.drawdown.fraction == pytest.approx(0.5)

    def test_a_never_positive_peak_reports_no_drawdown_rather_than_dividing(self):
        tracker = DrawdownTracker(initial_equity=0.0, at=START)
        tracker.observe(equity=-10.0, at=at(1))

        assert tracker.report().fraction == 0.0


class TestTheTradingDayIsDeclared:
    def test_the_default_is_the_utc_calendar_day(self):
        assert TradingDay().key(datetime(2026, 3, 4, 23, 59, tzinfo=UTC)) == "2026-03-04"
        assert TradingDay().key(datetime(2026, 3, 5, 0, 1, tzinfo=UTC)) == "2026-03-05"

    def test_an_offset_moves_the_boundary_without_changing_the_timezone(self):
        day = TradingDay(boundary=DayBoundary.UTC_OFFSET, offset=timedelta(hours=-5))

        assert day.key(datetime(2026, 3, 4, 23, 30, tzinfo=UTC)) == "2026-03-05"

    def test_an_offset_supplied_to_the_calendar_convention_is_refused(self):
        with pytest.raises(RiskConfigurationError):
            TradingDay(offset=timedelta(hours=1))

    def test_an_offset_of_a_whole_day_or_more_is_refused(self):
        with pytest.raises(RiskConfigurationError):
            TradingDay(boundary=DayBoundary.UTC_OFFSET, offset=timedelta(days=1))

    def test_the_day_resets_at_the_boundary(self):
        tracker = DailyRiskTracker(day=TradingDay(), initial_equity=100.0, at=START)
        tracker.observe(equity=90.0, at=at(0.5))
        assert tracker.report().loss_fraction == pytest.approx(0.1)

        tracker.observe(equity=90.0, at=at(1))
        assert tracker.report().loss == 0.0
        assert tracker.report().days_observed == 2

    def test_the_day_opens_at_the_first_equity_seen_inside_it(self):
        # Not the previous day's close: a weekend gap would otherwise be charged
        # to Monday.
        tracker = DailyRiskTracker(day=TradingDay(), initial_equity=100.0, at=START)
        tracker.observe(equity=80.0, at=at(3))

        assert tracker.report().starting_equity == 80.0
        assert tracker.report().loss == 0.0

    def test_the_intraday_fall_is_reported_separately_from_the_fall_from_the_open(self):
        tracker = DailyRiskTracker(day=TradingDay(), initial_equity=100.0, at=START)
        tracker.observe(equity=110.0, at=at(0.2))
        tracker.observe(equity=100.0, at=at(0.4))

        report = tracker.report()
        assert report.loss_fraction == pytest.approx(0.0)
        assert report.intraday_loss_fraction == pytest.approx(10.0 / 110.0)


class TestOrdersAreClassifiedBeforeTheyAreJudged:
    @pytest.mark.parametrize(
        ("signed", "held", "expected"),
        [
            (1.0, 0.0, OrderDirection.INCREASING),
            (1.0, 5.0, OrderDirection.INCREASING),
            (-1.0, -5.0, OrderDirection.INCREASING),
            (-1.0, 5.0, OrderDirection.REDUCING),
            (-5.0, 5.0, OrderDirection.REDUCING),
            (-6.0, 5.0, OrderDirection.INCREASING),
            (0.0, 5.0, OrderDirection.NEUTRAL),
        ],
    )
    def test_the_classification_matches_what_the_order_leaves_behind(self, signed, held, expected):
        assert classify_direction(signed_quantity=signed, current_quantity=held) is expected

    def test_a_reversal_is_risk_increasing(self):
        # The classification a halt depends on: reading a reversal as a
        # reduction lets a halted account flip from long to short.
        assert (
            classify_direction(signed_quantity=-10.0, current_quantity=4.0)
            is OrderDirection.INCREASING
        )

    def test_an_order_with_no_stop_reports_unmeasurable_risk_rather_than_zero(self):
        assert proposal().stop_risk() is None

    def test_a_stop_on_the_wrong_side_is_not_a_stop(self):
        assert proposal(side=Side.BUY, price=100.0, stop_loss=110.0).stop_risk() is None

    def test_stop_risk_is_distance_times_size_times_contract_size(self):
        order = proposal(spec=ES, symbol="ES", price=5_000.0, quantity=2.0, stop_loss=4_980.0)

        assert order.stop_risk() == pytest.approx(2_000.0)

    @pytest.mark.parametrize("quantity", [-1.0, math.nan])
    def test_an_unusable_proposal_is_refused(self, quantity):
        with pytest.raises(PortfolioIntegrityError):
            proposal(quantity=quantity)

    def test_a_zero_quantity_proposal_is_permitted_and_classifies_as_neutral(self):
        # A sizer that declined is a decision the audit trail should record.
        assert proposal(quantity=0.0).direction(0.0) is OrderDirection.NEUTRAL


class TestRiskIsEvaluatedOnTheProjectedPortfolio:
    def test_the_prompts_example_is_refused(self):
        # Current exposure 80%, order +30%, limit 100%. On a geared instrument,
        # so the arithmetic margin check is not what refuses it.
        book = portfolio(GEARED, limits=RiskLimits(max_gross_exposure=1.0))
        book.apply(fill(symbol="GEAR", quantity=800.0, price=100.0))
        book.mark(mark({"GEAR": 100.0}))

        decision = book.evaluate(proposal(symbol="GEAR", spec=GEARED, quantity=300.0, price=100.0))

        assert decision.approved is False
        assert decision.breached_rule == "max_gross_exposure"
        rule = decision.rejection
        assert rule.current == pytest.approx(0.8)
        assert rule.projected == pytest.approx(1.1)
        assert rule.limit == pytest.approx(1.0)

    def test_the_same_order_passes_when_the_current_state_alone_is_read(self):
        # The control for the test above: the current state is inside the limit.
        book = portfolio(GEARED, limits=RiskLimits(max_gross_exposure=1.0))
        book.apply(fill(symbol="GEAR", quantity=800.0, price=100.0))
        snapshot = book.mark(mark({"GEAR": 100.0}))

        assert snapshot.exposure.gross_leverage < 1.0
        assert snapshot.risk_state is not RiskState.RESTRICTED

    def test_an_order_landing_exactly_on_the_limit_is_allowed(self):
        book = portfolio(GEARED, limits=RiskLimits(max_gross_exposure=1.0))
        book.apply(fill(symbol="GEAR", quantity=800.0, price=100.0))
        book.mark(mark({"GEAR": 100.0}))

        assert (
            book.evaluate(
                proposal(symbol="GEAR", spec=GEARED, quantity=200.0, price=100.0)
            ).approved
            is True
        )

    def test_the_projection_carries_both_values_for_every_rule(self):
        book = portfolio(UNIT, limits=RiskLimits(max_leverage=5.0, max_open_positions=3))
        decision = book.evaluate(proposal(quantity=10.0))

        for result in decision.results:
            assert result.rule
            assert result.unit

    def test_a_reduction_is_never_refused_by_an_exposure_limit(self):
        book = portfolio(UNIT, limits=RiskLimits(max_gross_exposure=0.01))
        book.apply(fill(quantity=800.0, price=100.0))
        book.mark(mark({"UNIT": 100.0}))

        decision = book.evaluate(proposal(side=Side.SELL, quantity=800.0, price=100.0))

        assert decision.direction is OrderDirection.REDUCING
        assert decision.approved is True

    def test_the_projected_position_count_grows_only_for_a_new_instrument(self):
        book = portfolio(UNIT, UNIT_B, limits=RiskLimits(max_open_positions=1))
        book.apply(fill(symbol="UNIT", quantity=10.0, price=100.0))
        book.mark(mark({"UNIT": 100.0, "UNITB": 100.0}))

        assert book.evaluate(proposal(symbol="UNIT", quantity=10.0)).approved is True
        assert book.evaluate(proposal(symbol="UNITB", quantity=10.0, spec=UNIT_B)).approved is False

    def test_the_hedged_projection_counts_a_new_leg(self):
        book = portfolio(
            UNIT, limits=RiskLimits(max_open_positions=1), position_model=PositionModel.HEDGING
        )
        book.apply(fill(symbol="UNIT", quantity=10.0, price=100.0))
        book.mark(mark({"UNIT": 100.0}))

        assert book.evaluate(proposal(symbol="UNIT", quantity=10.0)).approved is False

    def test_declared_costs_reduce_the_projected_equity(self):
        book = portfolio(UNIT, limits=RiskLimits(max_gross_exposure=1.0))
        book.mark(mark({"UNIT": 100.0}))
        snapshot = book.snapshot()
        projected = project(
            proposal(quantity=1_000.0, price=100.0, estimated_cost=5_000.0),
            snapshot=snapshot,
            config=book.config,
        )

        assert projected.projected_equity == pytest.approx(snapshot.equity - 5_000.0)
        assert projected.projected_gross_fraction > 1.0


class TestEveryLimitIsIndependentlyEnforced:
    def test_maximum_position_size(self):
        book = portfolio(UNIT, limits=RiskLimits(max_position_quantity=100.0))
        assert book.evaluate(proposal(quantity=101.0)).breached_rule == "max_position_quantity"
        assert book.evaluate(proposal(quantity=100.0)).approved is True

    def test_maximum_position_notional(self):
        book = portfolio(UNIT, limits=RiskLimits(max_position_notional=10_000.0))
        assert (
            book.evaluate(proposal(quantity=101.0, price=100.0)).breached_rule
            == "max_position_notional"
        )

    def test_maximum_instrument_exposure(self):
        book = portfolio(UNIT, limits=RiskLimits(max_instrument_exposure=0.1))
        assert (
            book.evaluate(proposal(quantity=200.0, price=100.0)).breached_rule
            == "max_instrument_exposure"
        )

    def test_maximum_group_exposure(self):
        book = portfolio(UNIT, limits=RiskLimits(max_group_exposure=0.05), groups={"UNIT": "tech"})
        decision = book.evaluate(proposal(quantity=100.0, price=100.0))

        assert decision.breached_rule == "max_group_exposure"
        assert "tech" in decision.rejection.detail

    def test_maximum_net_exposure(self):
        book = portfolio(UNIT, limits=RiskLimits(max_net_exposure=0.5))
        assert (
            book.evaluate(proposal(quantity=1_000.0, price=100.0)).breached_rule
            == "max_net_exposure"
        )

    def test_maximum_leverage(self):
        book = portfolio(ES, limits=RiskLimits(max_leverage=2.0))
        decision = book.evaluate(proposal(symbol="ES", spec=ES, quantity=2.0, price=5_000.0))

        assert decision.breached_rule == "max_leverage"
        assert decision.rejection.projected == pytest.approx(5.0)

    def test_maximum_capital_allocation(self):
        book = portfolio(UNIT, limits=RiskLimits(max_capital_allocation=0.1))
        assert (
            book.evaluate(proposal(quantity=200.0, price=100.0)).breached_rule
            == "max_capital_allocation"
        )

    def test_maximum_open_positions(self):
        book = portfolio(UNIT, UNIT_B, limits=RiskLimits(max_open_positions=1))
        book.apply(fill(symbol="UNIT", quantity=1.0, price=100.0))
        book.mark(mark({"UNIT": 100.0, "UNITB": 100.0}))

        assert (
            book.evaluate(proposal(symbol="UNITB", spec=UNIT_B, quantity=1.0)).breached_rule
            == "max_open_positions"
        )

    def test_maximum_concentration(self):
        # Two equal positions are 50% each, inside the cap; tripling one takes
        # it to 75%, past it.
        book = portfolio(UNIT, UNIT_B, limits=RiskLimits(max_concentration=0.6))
        book.apply(fill(fill_id="a", symbol="UNIT", quantity=10.0, price=100.0))
        book.apply(fill(fill_id="b", symbol="UNITB", quantity=10.0, price=100.0))
        book.mark(mark({"UNIT": 100.0, "UNITB": 100.0}))

        # Inside the cap and inside the warning band, which refuses nothing.
        assert book.state is RiskState.WARNING
        decision = book.evaluate(proposal(symbol="UNIT", quantity=20.0))

        assert decision.breached_rule == "max_concentration"
        assert decision.rejection.current == pytest.approx(0.5)
        assert decision.rejection.projected == pytest.approx(0.75)

    def test_maximum_daily_loss(self):
        book = portfolio(UNIT, limits=RiskLimits(max_daily_loss=0.02))
        book.apply(fill(quantity=1_000.0, price=100.0))
        book.mark(mark({"UNIT": 100.0}))
        book.mark(mark({"UNIT": 95.0}, index=1))

        decision = book.evaluate(proposal(quantity=1.0))
        assert decision.approved is False
        assert book.state is RiskState.HALTED

    def test_maximum_drawdown(self):
        book = portfolio(UNIT, limits=RiskLimits(max_drawdown=0.1))
        book.apply(fill(quantity=1_000.0, price=100.0))
        book.mark(mark({"UNIT": 100.0}))
        book.mark(mark({"UNIT": 80.0}, index=1, days=1))

        assert book.state is RiskState.HALTED
        assert "max_drawdown" in book.assessment.breached

    def test_maximum_order_risk(self):
        book = portfolio(UNIT, limits=RiskLimits(max_order_risk=0.01))
        allowed = book.evaluate(proposal(quantity=10.0, price=100.0, stop_loss=95.0))
        refused = book.evaluate(
            proposal(order_id="o2", quantity=1_000.0, price=100.0, stop_loss=95.0)
        )

        assert allowed.approved is True
        assert refused.breached_rule == "max_order_risk"

    def test_maximum_order_risk_is_unmeasurable_without_a_stop(self):
        book = portfolio(UNIT, limits=RiskLimits(max_order_risk=0.01))
        decision = book.evaluate(proposal(quantity=10.0, price=100.0))

        assert decision.approved is False
        assert decision.unmeasurable == ("max_order_risk",)

    def test_maximum_portfolio_risk_sums_the_book_and_the_order(self):
        book = portfolio(UNIT, limits=RiskLimits(max_portfolio_risk=0.02))
        book.apply(fill(quantity=100.0, price=100.0, stop_loss=90.0))
        book.mark(mark({"UNIT": 100.0}))

        # Open risk is 100 units * 10 points = 1,000, which is 1% of equity.
        allowed = book.evaluate(proposal(quantity=50.0, price=100.0, stop_loss=90.0))
        refused = book.evaluate(
            proposal(order_id="o2", quantity=200.0, price=100.0, stop_loss=90.0)
        )

        assert allowed.approved is True
        assert refused.breached_rule == "max_portfolio_risk"

    def test_maximum_portfolio_risk_is_unmeasurable_with_an_unprotected_position(self):
        book = portfolio(UNIT, limits=RiskLimits(max_portfolio_risk=0.5))
        book.apply(fill(quantity=100.0, price=100.0))
        book.mark(mark({"UNIT": 100.0}))

        decision = book.evaluate(proposal(quantity=1.0, price=100.0, stop_loss=90.0))

        assert decision.approved is False
        assert "max_portfolio_risk" in decision.unmeasurable

    def test_insufficient_margin(self):
        book = portfolio(UNIT, capital=1_000.0)
        decision = book.evaluate(proposal(quantity=100.0, price=100.0))

        assert decision.breached_rule == "margin"

    def test_the_margin_buffer_holds_capital_back(self):
        book = portfolio(UNIT, capital=1_000.0, limits=RiskLimits(margin_buffer=0.5))

        assert book.evaluate(proposal(quantity=6.0, price=100.0)).breached_rule == "margin"
        assert book.evaluate(proposal(order_id="o2", quantity=5.0, price=100.0)).approved is True


class TestRiskStatesAreDeterministic:
    def test_a_portfolio_with_no_limits_is_always_normal(self):
        book = portfolio(UNIT)
        book.apply(fill(quantity=900.0, price=100.0))

        assert book.mark(mark({"UNIT": 1.0}, index=1)).risk_state is RiskState.NORMAL

    def test_a_loss_limit_halts_and_a_shape_limit_restricts(self):
        halting = assess(_snapshot_with(drawdown=0.5), RiskLimits(max_drawdown=0.2))
        restricting = assess(
            _snapshot_with(gross=3_000.0, equity=1_000.0), RiskLimits(max_gross_exposure=1.0)
        )

        assert halting.state is RiskState.HALTED
        assert restricting.state is RiskState.RESTRICTED

    def test_the_warning_band_refuses_nothing(self):
        assessment = assess(
            _snapshot_with(gross=850.0, equity=1_000.0), RiskLimits(max_gross_exposure=1.0)
        )

        assert assessment.state is RiskState.WARNING
        assert assessment.breached == ()
        assert assessment.warnings == ("max_gross_exposure",)

    def test_a_breached_limit_is_not_also_a_warning(self):
        assessment = assess(
            _snapshot_with(gross=3_000.0, equity=1_000.0), RiskLimits(max_gross_exposure=1.0)
        )

        assert assessment.warnings == ()

    def test_the_same_snapshot_and_limits_always_give_the_same_state(self):
        snapshot = _snapshot_with(gross=1_500.0, equity=1_000.0)
        limits = RiskLimits(max_gross_exposure=1.0)

        assert assess(snapshot, limits) == assess(snapshot, limits)

    def test_the_state_has_no_hysteresis(self):
        # Crossing a limit and coming back leaves no memory of the excursion.
        book = portfolio(UNIT, limits=RiskLimits(max_gross_exposure=1.0))
        book.apply(fill(quantity=2_000.0, price=100.0))
        book.mark(mark({"UNIT": 100.0}))
        assert book.state is RiskState.RESTRICTED

        book.apply(
            fill(fill_id="b", side=Side.SELL, quantity=1_900.0, price=100.0, is_exit=True, index=1)
        )
        book.mark(mark({"UNIT": 100.0}, index=1))

        assert book.state is RiskState.NORMAL

    @pytest.mark.parametrize(
        ("state", "direction", "expected"),
        [
            (RiskState.NORMAL, OrderDirection.INCREASING, True),
            (RiskState.WARNING, OrderDirection.INCREASING, True),
            (RiskState.RESTRICTED, OrderDirection.INCREASING, False),
            (RiskState.RESTRICTED, OrderDirection.REDUCING, True),
            (RiskState.RESTRICTED, OrderDirection.NEUTRAL, True),
            (RiskState.HALTED, OrderDirection.INCREASING, False),
            (RiskState.HALTED, OrderDirection.REDUCING, True),
            (RiskState.HALTED, OrderDirection.NEUTRAL, False),
        ],
    )
    def test_what_each_state_permits(self, state, direction, expected):
        assert state.permits(direction) is expected

    def test_a_halt_can_be_configured_to_trap_positions_and_says_so(self):
        assert (
            RiskState.HALTED.permits(OrderDirection.REDUCING, reducing_when_halted=False) is False
        )

    def test_the_states_rank_in_severity_order(self):
        ranks = [
            state.rank
            for state in (
                RiskState.NORMAL,
                RiskState.WARNING,
                RiskState.RESTRICTED,
                RiskState.HALTED,
            )
        ]

        assert ranks == sorted(ranks)


class TestAHaltStopsRiskAndNotProtectiveExits:
    def test_a_halted_portfolio_refuses_an_increase(self):
        book = _halted_portfolio()

        decision = book.evaluate(proposal(quantity=1.0))

        assert decision.approved is False
        assert decision.breached_rule == "risk_state"
        assert "halted" in decision.reason

    def test_a_halted_portfolio_allows_a_reduction(self):
        book = _halted_portfolio()

        decision = book.evaluate(proposal(side=Side.SELL, quantity=100.0, price=80.0))

        assert decision.direction is OrderDirection.REDUCING
        assert decision.approved is True

    def test_a_halted_portfolio_allows_a_full_close(self):
        book = _halted_portfolio()

        assert (
            book.evaluate(proposal(side=Side.SELL, quantity=1_000.0, price=80.0)).approved is True
        )

    def test_a_halted_portfolio_refuses_a_reversal(self):
        # A reversal ends with exposure the other way; letting it through would
        # let a halted account double down.
        book = _halted_portfolio()

        assert (
            book.evaluate(proposal(side=Side.SELL, quantity=2_000.0, price=80.0)).approved is False
        )

    def test_trapping_positions_is_possible_only_when_configured(self):
        book = _halted_portfolio(allow_reducing_when_halted=False)

        assert book.evaluate(proposal(side=Side.SELL, quantity=100.0, price=80.0)).approved is False


class TestSizingConsumesInputsAndProducesNoSignal:
    def test_fixed_quantity_ignores_the_account(self):
        assert FixedQuantitySizing(3.0).size(_sizing()).quantity == 3.0

    def test_fixed_notional_divides_by_the_unit_notional(self):
        assert FixedNotionalSizing(50_000.0).size(_sizing(price=200.0)).quantity == pytest.approx(
            250.0
        )

    def test_percent_equity_deploys_notional_not_margin(self):
        # At 0.5 of a 100,000 account the position is 50,000 of notional,
        # whatever leverage would permit.
        request = _sizing(price=200.0, spec=ES)

        assert PercentEquitySizing(0.5).size(request).quantity == pytest.approx(5.0)

    def test_risk_per_trade_sizes_to_the_stop(self):
        request = _sizing(price=5_000.0, spec=ES, stop_loss=4_980.0)

        assert RiskPerTradeSizing(0.01).size(request).quantity == pytest.approx(1.0)

    def test_risk_per_trade_declines_without_a_stop_and_says_why(self):
        result = RiskPerTradeSizing(0.01).size(_sizing())

        assert result.available is False
        assert result.quantity == 0.0
        assert "no stop loss" in result.reason

    def test_risk_per_trade_declines_when_the_stop_sits_at_the_entry(self):
        result = RiskPerTradeSizing(0.01).size(_sizing(price=100.0, stop_loss=100.0))

        assert result.available is False
        assert "unbounded size" in result.reason

    def test_a_sizer_declines_at_zero_equity_rather_than_dividing(self):
        assert PercentEquitySizing(0.5).size(_sizing(equity=0.0)).available is False

    @pytest.mark.parametrize("fraction", [0.0, -0.1, 1.5, math.nan])
    def test_an_impossible_fraction_is_refused(self, fraction):
        with pytest.raises(RiskConfigurationError):
            PercentEquitySizing(fraction)

    def test_a_size_is_rounded_down_to_the_venue_grid(self):
        result = FixedQuantitySizing(3.7).size(_sizing(spec=ES)).to_venue_grid(ES)

        assert result.quantity == 3.0
        assert result.rounded is True

    def test_a_size_below_the_minimum_becomes_unavailable_rather_than_rounding_up(self):
        result = FixedQuantitySizing(0.4).size(_sizing(spec=ES)).to_venue_grid(ES)

        assert result.available is False

    def test_no_sizer_can_see_what_happened_before(self):
        # The structural guarantee against a martingale: the request carries no
        # history, so a sizer cannot find out there has been a loss.
        fields = set(SizingRequest.__dataclass_fields__)

        assert fields == {
            "symbol",
            "side",
            "price",
            "spec",
            "equity",
            "free_margin",
            "stop_loss",
            "current_quantity",
        }


class TestValuationIsNeverFabricated:
    def test_a_same_currency_conversion_never_consults_a_source(self):
        conversion = Valuation(currency="USD").convert(100.0, currency="USD", at=START)

        assert conversion.available is True
        assert conversion.rate == 1.0

    def test_a_missing_rate_reports_unavailable_by_default(self):
        conversion = Valuation(currency="USD").convert(100.0, currency="JPY", at=START)

        assert conversion.available is False
        assert conversion.amount == 0.0

    def test_a_missing_rate_can_be_configured_to_raise(self):
        valuation = Valuation(currency="USD", policy=MissingRatePolicy.REJECT)

        with pytest.raises(ValuationUnavailableError):
            valuation.convert(100.0, currency="JPY", at=START)

    def test_an_assumed_parity_is_flagged_as_assumed(self):
        valuation = Valuation(currency="USD", policy=MissingRatePolicy.ASSUME_PARITY)
        conversion = valuation.convert(100.0, currency="JPY", at=START)

        assert conversion.available is True
        assert conversion.assumed is True

    def test_a_static_table_answers_both_directions(self):
        source = StaticRates({("EUR", "USD"): 1.25})

        assert source.rate(base="EUR", quote="USD", at=START) == 1.25
        assert source.rate(base="USD", quote="EUR", at=START) == 0.8

    @pytest.mark.parametrize("rate", [0.0, -1.0, math.nan, math.inf])
    def test_an_impossible_rate_is_refused(self, rate):
        with pytest.raises(RiskConfigurationError):
            StaticRates({("EUR", "USD"): rate})

    def test_a_historical_source_reads_as_of_the_instant_and_never_later(self):
        source = HistoricalRates(
            "EUR", "USD", observations=[(START, 1.10), (at(2), 1.20), (at(4), 1.30)]
        )

        assert source.rate(base="EUR", quote="USD", at=at(1)) == 1.10
        assert source.rate(base="EUR", quote="USD", at=at(3)) == 1.20
        assert source.rate(base="EUR", quote="USD", at=at(-1)) is None

    def test_a_historical_source_refuses_two_observations_at_one_instant(self):
        with pytest.raises(RiskConfigurationError):
            HistoricalRates("EUR", "USD", observations=[(START, 1.1), (START, 1.2)])

    def test_an_unvaluable_position_is_named_and_excluded(self):
        book = portfolio(EURO, valuation=Valuation(currency="USD"))
        book.apply(fill(symbol="EUROX", quantity=10.0, price=100.0))
        exposure = book.mark(mark({"EUROX": 100.0})).exposure

        assert exposure.unvaluable == ("EUROX",)
        assert exposure.gross == 0.0
        assert exposure.is_complete is False

    def test_an_unvaluable_book_refuses_new_risk(self):
        book = portfolio(EURO, valuation=Valuation(currency="USD"))
        book.apply(fill(symbol="EUROX", quantity=10.0, price=100.0))
        book.mark(mark({"EUROX": 100.0}))

        decision = book.evaluate(proposal(symbol="EUROX", spec=EURO, quantity=1.0))

        assert decision.approved is False
        assert "complete_valuation" in {decision.breached_rule, *decision.evaluated}

    def test_a_supplied_rate_converts_the_exposure(self):
        book = portfolio(
            EURO,
            valuation=Valuation(currency="USD", source=StaticRates({("EUR", "USD"): 1.2})),
        )
        book.apply(fill(symbol="EUROX", quantity=10.0, price=100.0))
        exposure = book.mark(mark({"EUROX": 100.0})).exposure

        assert exposure.gross == pytest.approx(1_200.0)
        assert exposure.is_complete is True

    def test_the_configuration_names_currencies_no_source_can_reach(self):
        assert config(EURO).unreachable_currencies() == ("EUR",)
        assert config(UNIT).is_single_currency is True


class TestCorrelationIsMeasuredOrReportedMissing:
    def test_no_source_means_no_portfolio_variance(self):
        report = portfolio_risk(weights={"A": 1.0}, source=None)

        assert report.available is False
        assert report.volatility == 0.0
        assert "no correlation source" in report.reason

    def test_too_few_observations_means_unavailable_rather_than_zero(self):
        window = ReturnWindow(size=64, minimum_observations=30)
        for day in range(5):
            window.observe(prices={"A": 100.0 + day}, at=at(day))

        estimate = window.estimate(("A",))
        assert estimate.available is False
        assert "30 required" in estimate.reason

    def test_an_unseen_instrument_is_named_rather_than_dropped(self):
        window = ReturnWindow(size=8, minimum_observations=2)
        for day in range(4):
            window.observe(prices={"A": 100.0 + day}, at=at(day))

        assert "B" in window.estimate(("A", "B")).reason

    def test_an_observed_estimate_says_it_was_observed(self):
        window = ReturnWindow(size=16, minimum_observations=2)
        for day, price in enumerate([100.0, 101.0, 99.0, 102.0, 103.0]):
            window.observe(prices={"A": price, "B": price * 3}, at=at(day))

        assert window.estimate(("A", "B")).source == "observed"

    def test_a_configured_estimate_says_it_was_configured(self):
        source = StaticCorrelation(
            symbols=("A", "B"), volatilities=(0.02, 0.01), correlations=((1.0, 0.5), (0.5, 1.0))
        )

        assert source.estimate(("A", "B")).source == "configured"

    def test_the_components_sum_to_the_portfolio_volatility(self):
        source = StaticCorrelation(
            symbols=("A", "B"), volatilities=(0.02, 0.03), correlations=((1.0, 0.4), (0.4, 1.0))
        )
        report = portfolio_risk(weights={"A": 0.6, "B": -0.3}, source=source)

        assert report.available is True
        assert sum(entry.component for entry in report.contributions) == pytest.approx(
            report.volatility
        )
        assert sum(entry.fraction for entry in report.contributions) == pytest.approx(1.0)

    def test_a_hedge_reduces_the_variance_rather_than_adding_to_it(self):
        source = StaticCorrelation(
            symbols=("A", "B"), volatilities=(0.02, 0.02), correlations=((1.0, 1.0), (1.0, 1.0))
        )
        hedged = portfolio_risk(weights={"A": 0.5, "B": -0.5}, source=source)
        aligned = portfolio_risk(weights={"A": 0.5, "B": 0.5}, source=source)

        assert hedged.volatility == pytest.approx(0.0, abs=1e-12)
        assert aligned.volatility == pytest.approx(0.02)

    @pytest.mark.parametrize(
        "matrix",
        [
            ((1.0, 1.5), (1.5, 1.0)),
            ((0.9, 0.5), (0.5, 1.0)),
            ((1.0, 0.5), (0.4, 1.0)),
        ],
    )
    def test_an_impossible_correlation_matrix_is_refused(self, matrix):
        with pytest.raises(RiskConfigurationError):
            StaticCorrelation(symbols=("A", "B"), volatilities=(0.1, 0.1), correlations=matrix)

    def test_a_shape_mismatch_is_refused(self):
        with pytest.raises(RiskConfigurationError):
            StaticCorrelation(symbols=("A", "B"), volatilities=(0.1,), correlations=((1.0,),))

    def test_a_constant_price_correlates_with_nothing_rather_than_dividing(self):
        estimate = CorrelationEstimate(
            symbols=("A",),
            covariance=np.zeros((1, 1)),
            source="observed",
            observations=5,
        )

        assert estimate.correlation().shape == (0, 0) or estimate.correlation()[0, 0] == 0.0


class TestEveryDecisionIsAuditable:
    def test_a_refusal_names_the_rule_the_values_and_the_limit(self):
        book = portfolio(GEARED, limits=RiskLimits(max_leverage=1.0))
        book.apply(fill(symbol="GEAR", quantity=500.0, price=100.0))
        book.mark(mark({"GEAR": 100.0}))

        decision = book.evaluate(
            proposal(symbol="GEAR", spec=GEARED, quantity=1_000.0, price=100.0)
        )
        payload = decision.to_dict()

        assert payload["approved"] is False
        assert payload["breached_rule"] == "max_leverage"
        assert payload["order"]["order_id"] == "o1"
        assert payload["projection"]["projected_gross"] > payload["projection"]["gross"]
        assert payload["snapshot"]["equity"] > 0
        assert any(entry["rule"] == "max_leverage" for entry in payload["results"])

    def test_a_decision_never_says_only_that_risk_failed(self):
        book = portfolio(GEARED, limits=RiskLimits(max_leverage=1.0))
        decision = book.evaluate(
            proposal(symbol="GEAR", spec=GEARED, quantity=1_500.0, price=100.0)
        )

        assert decision.reason
        assert decision.rejection.limit == 1.0
        assert decision.rejection.projected > decision.rejection.limit

    def test_the_snapshot_on_a_decision_does_not_change_afterwards(self):
        book = portfolio(UNIT)
        decision = book.evaluate(proposal(quantity=1.0))
        before = decision.snapshot.equity

        book.apply(fill(quantity=100.0, price=100.0, commission=500.0))
        book.mark(mark({"UNIT": 90.0}, index=1))

        assert decision.snapshot.equity == before

    def test_the_trail_counts_exactly_even_when_it_retains_little(self):
        trail = RiskAuditTrail(retain=2)
        for index in range(10):
            trail.record(
                RiskDecision(
                    order_id=f"o{index}",
                    symbol="UNIT",
                    timestamp=START,
                    approved=index % 2 == 0,
                    reason="max_leverage" if index % 2 else "",
                )
            )

        assert len(trail) == 2
        assert trail.counts() == {"evaluated": 10, "approved": 5, "rejected": 5}
        assert trail.rejection_reasons() == {"max_leverage": 5}

    def test_decisions_can_be_found_by_order(self):
        book = portfolio(UNIT)
        book.evaluate(proposal(order_id="alpha", quantity=1.0))
        book.evaluate(proposal(order_id="beta", quantity=1.0))

        assert len(book.audit.for_order("alpha")) == 1

    def test_every_rule_evaluated_appears_in_the_record_even_when_it_passed(self):
        book = portfolio(UNIT, limits=RiskLimits(max_leverage=10.0, max_open_positions=5))
        decision = book.evaluate(proposal(quantity=1.0))

        assert "max_leverage" in decision.evaluated
        assert "max_open_positions" in decision.evaluated
        assert decision.approved is True

    def test_a_rule_reports_its_headroom_and_utilisation(self):
        result = RuleResult(
            rule="max_gross_exposure",
            passed=True,
            severity=RuleSeverity.RESTRICT,
            current=0.5,
            projected=0.8,
            limit=1.0,
        )

        assert result.headroom == pytest.approx(0.2)
        assert result.utilisation == pytest.approx(0.8)
        assert result.is_warning(0.8) is True


class TestTheEngineRefusesWhatItCannotAccountFor:
    def test_a_fill_in_an_undeclared_instrument_is_refused(self):
        book = portfolio(UNIT)

        with pytest.raises(PortfolioIntegrityError, match="no metadata"):
            book.apply(fill(symbol="OTHER"))

    def test_a_duplicate_fill_is_refused_before_it_moves_anything(self):
        book = portfolio(UNIT)
        book.apply(fill(fill_id="a", quantity=10.0, price=100.0))

        with pytest.raises(PortfolioIntegrityError):
            book.apply(fill(fill_id="a", quantity=10.0, price=100.0))

        assert book.mark(mark({"UNIT": 100.0})).signed_quantity("UNIT") == 10.0

    def test_a_stale_mark_is_refused(self):
        book = portfolio(UNIT)
        book.mark(mark(index=5, days=5))

        with pytest.raises(PortfolioIntegrityError, match="out of order"):
            book.mark(mark(index=2, days=2))

    def test_zero_equity_produces_zero_leverage_rather_than_an_infinity(self):
        book = portfolio(UNIT, capital=1_000.0)
        book.apply(fill(quantity=10.0, price=100.0))
        book.mark(mark({"UNIT": 100.0}))
        snapshot = book.mark(mark({"UNIT": 0.01}, index=1, days=1))

        assert math.isfinite(snapshot.equity)
        assert math.isfinite(snapshot.exposure.gross_leverage)

    def test_negative_equity_refuses_new_risk_under_a_leverage_limit(self):
        book = portfolio(UNIT, capital=1_000.0, limits=RiskLimits(max_leverage=5.0))
        book.apply(fill(quantity=100.0, price=100.0))
        book.mark(mark({"UNIT": 100.0}))
        book.mark(mark({"UNIT": 1.0}, index=1, days=1))

        assert book.snapshot().equity < 0
        assert book.evaluate(proposal(quantity=1.0, price=1.0)).approved is False

    def test_a_flat_book_reports_a_complete_valuation(self):
        assert portfolio(UNIT).mark(mark()).is_complete is True


class TestReproducibility:
    def test_two_portfolios_over_one_stream_agree_field_for_field(self):
        events = _event_stream()
        first = portfolio(UNIT, UNIT_B, limits=RiskLimits(max_gross_exposure=5.0))
        second = portfolio(UNIT, UNIT_B, limits=RiskLimits(max_gross_exposure=5.0))

        left = first.replay(events)
        right = second.replay(events)

        assert left.to_dict() == right.to_dict()

    def test_replaying_the_same_stream_reproduces_every_risk_decision(self):
        events = _event_stream()
        orders = [proposal(order_id=f"o{i}", quantity=10.0 * (i + 1)) for i in range(5)]

        def run() -> list[dict[str, object]]:
            book = portfolio(UNIT, UNIT_B, limits=RiskLimits(max_gross_exposure=2.0))
            book.replay(events)
            return [book.evaluate(order).to_dict() for order in orders]

        assert run() == run()

    def test_the_fingerprint_changes_when_a_limit_does(self):
        base = portfolio(UNIT).fingerprint()
        stricter = portfolio(UNIT, limits=RiskLimits(max_leverage=2.0)).fingerprint()

        assert base != stricter

    def test_the_fingerprint_changes_when_the_position_model_does(self):
        netting = portfolio(UNIT).fingerprint()
        hedging = portfolio(UNIT, position_model=PositionModel.HEDGING).fingerprint()

        assert netting != hedging

    def test_the_snapshot_orders_every_collection_deterministically(self):
        book = portfolio(UNIT, UNIT_B)
        book.apply(fill(fill_id="b", symbol="UNITB", quantity=1.0, price=100.0))
        book.apply(fill(fill_id="a", symbol="UNIT", quantity=1.0, price=100.0))
        snapshot = book.mark(mark({"UNIT": 100.0, "UNITB": 100.0}))

        symbols = [position.symbol for position in snapshot.positions]
        assert symbols == sorted(symbols)
        assert list(snapshot.exposure.by_instrument) == sorted(snapshot.exposure.by_instrument)


# --- helpers -----------------------------------------------------------------


def _snapshot_with(
    *, equity: float = 1_000.0, gross: float = 0.0, drawdown: float = 0.0
) -> PortfolioSnapshot:
    """Return a snapshot carrying only the figures a state assessment reads."""
    return PortfolioSnapshot(
        timestamp=START,
        index=0,
        initial_capital=equity,
        balance=equity,
        equity=equity,
        exposure=ExposureReport(
            equity=equity,
            gross=gross,
            net=gross,
            gross_by_instrument={"UNIT": gross} if gross else {},
        ),
        drawdown=DrawdownReport(
            equity=equity * (1 - drawdown),
            peak_equity=equity,
            peak_at=START,
            max_fraction=drawdown,
        ),
    )


def _halted_portfolio(*, allow_reducing_when_halted: bool = True) -> PortfolioEngine:
    """Return a portfolio halted by its drawdown limit, holding a long position."""
    book = portfolio(
        UNIT,
        limits=RiskLimits(max_drawdown=0.1, allow_reducing_when_halted=allow_reducing_when_halted),
    )
    book.apply(fill(quantity=1_000.0, price=100.0))
    book.mark(mark({"UNIT": 100.0}))
    book.mark(mark({"UNIT": 80.0}, index=1, days=1))
    assert book.state is RiskState.HALTED
    return book


def _sizing(
    *,
    price: float = 100.0,
    spec: TradingSpec = UNIT,
    equity: float = 100_000.0,
    stop_loss: float | None = None,
) -> SizingRequest:
    """Return a sizing request over the fixture instruments."""
    return SizingRequest(
        symbol=spec.symbol,
        side=Side.BUY,
        price=price,
        spec=spec,
        equity=equity,
        free_margin=equity,
        stop_loss=stop_loss,
    )


def _event_stream() -> list[object]:
    """Return a fixed multi-instrument event stream, for the replay tests."""
    return [
        fill(fill_id="f1", symbol="UNIT", quantity=100.0, price=100.0, commission=1.0, index=0),
        mark({"UNIT": 101.0, "UNITB": 50.0}, index=0),
        fill(fill_id="f2", symbol="UNITB", side=Side.SELL, quantity=40.0, price=50.0, index=1),
        mark({"UNIT": 103.0, "UNITB": 49.0}, index=1, days=1),
        fill(
            fill_id="f3",
            symbol="UNIT",
            side=Side.SELL,
            quantity=60.0,
            price=104.0,
            is_exit=True,
            index=2,
        ),
        mark({"UNIT": 104.0, "UNITB": 52.0}, index=2, days=2),
    ]
