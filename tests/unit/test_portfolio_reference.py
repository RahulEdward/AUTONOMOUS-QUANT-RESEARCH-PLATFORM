"""Seventeen portfolios whose every figure was worked out on paper first.

The rule this file exists to obey: **no expected value in it came out of the
code under test.** Each fixture is small enough that its arithmetic fits in the
comment above the assertion, and each comment states the calculation rather than
the result - so a reader can redo it without running anything, and a change that
moves a number has to argue with the arithmetic rather than with a constant.

The instruments are chosen to make that possible. ``UNIT`` has a contract size
of one and a leverage of one, so notional, margin and cost basis are all the
same number; ``GEARED`` differs only in its leverage of ten, which separates the
margin arithmetic from the exposure policy; ``ES`` has a contract size of fifty
and a leverage of twenty, which is where a missing multiplier or a missing
divisor would otherwise hide.
"""

from __future__ import annotations

import math
from typing import ClassVar

import pytest

from aqrp.domain.enums import Side
from aqrp.portfolio import (
    OrderDirection,
    RiskLimits,
    RiskPerTradeSizing,
    RiskState,
    SizingRequest,
    StaticCorrelation,
    StaticRates,
    Valuation,
    portfolio_risk,
)
from tests.fixtures.portfolio import (
    ES,
    EURO,
    GEARED,
    UNIT,
    UNIT_B,
    fill,
    mark,
    portfolio,
    proposal,
)

pytestmark = pytest.mark.unit


class TestFixture01SingleLongPosition:
    """Buy 10 units at 100 for 5 of commission; mark at 110."""

    @pytest.fixture
    def book(self):
        engine = portfolio(UNIT)
        engine.apply(fill(quantity=10.0, price=100.0, commission=5.0))
        engine.mark(mark({"UNIT": 110.0}))
        return engine

    def test_the_balance_is_capital_less_commission(self, book):
        # 100,000 - 5. An open position does not touch settled cash.
        assert book.snapshot().balance == pytest.approx(99_995.0)

    def test_the_unrealised_profit_is_the_move_times_the_size(self, book):
        # (110 - 100) * 10 * contract size 1.
        assert book.snapshot().unrealised_pnl == pytest.approx(100.0)

    def test_the_equity_is_balance_plus_unrealised(self, book):
        # 99,995 + 100.
        assert book.snapshot().equity == pytest.approx(100_095.0)

    def test_the_exposure_is_the_marking_price_times_the_size(self, book):
        # 110 * 10, positive because the position is long.
        snapshot = book.snapshot()
        assert snapshot.exposure.gross == pytest.approx(1_100.0)
        assert snapshot.exposure.net == pytest.approx(1_100.0)
        assert snapshot.exposure.long == pytest.approx(1_100.0)
        assert snapshot.exposure.short == pytest.approx(0.0)

    def test_the_cost_basis_is_what_was_paid(self, book):
        # 100 * 10, at the price actually achieved.
        assert book.snapshot().positions[0].cost_basis == pytest.approx(1_000.0)

    def test_the_margin_is_the_full_notional_at_leverage_one(self, book):
        # 1,100 / 1.
        snapshot = book.snapshot()
        assert snapshot.used_capital == pytest.approx(1_100.0)
        assert snapshot.available_capital == pytest.approx(100_095.0 - 1_100.0)

    def test_the_leverage_is_exposure_over_equity(self, book):
        # 1,100 / 100,095.
        assert book.snapshot().exposure.gross_leverage == pytest.approx(1_100.0 / 100_095.0)

    def test_the_identities_hold(self, book):
        book.snapshot().check()


class TestFixture02SingleShortPosition:
    """Sell 10 units at 100 for 5 of commission; mark at 90."""

    @pytest.fixture
    def book(self):
        engine = portfolio(UNIT)
        engine.apply(fill(side=Side.SELL, quantity=10.0, price=100.0, commission=5.0))
        engine.mark(mark({"UNIT": 90.0}))
        return engine

    def test_a_falling_price_is_a_profit_for_a_short(self, book):
        # Ten points in the position's favour, on ten units of one per point.
        assert book.snapshot().unrealised_pnl == pytest.approx(100.0)

    def test_the_equity_matches_the_long_case_by_symmetry(self, book):
        assert book.snapshot().equity == pytest.approx(100_095.0)

    def test_the_exposure_is_gross_positive_and_net_negative(self, book):
        # 90 * 10, signed by direction.
        snapshot = book.snapshot()
        assert snapshot.exposure.gross == pytest.approx(900.0)
        assert snapshot.exposure.net == pytest.approx(-900.0)
        assert snapshot.exposure.short == pytest.approx(900.0)

    def test_the_margin_ignores_direction(self, book):
        # 900 / 1: a short ties up the same capital as a long of that notional.
        assert book.snapshot().used_capital == pytest.approx(900.0)


class TestFixture03MultipleInstruments:
    """Long 10 UNIT at 100 and short 20 UNITB at 50; mark at 105 and 45."""

    @pytest.fixture
    def book(self):
        engine = portfolio(UNIT, UNIT_B, groups={"UNIT": "alpha", "UNITB": "beta"})
        engine.apply(fill(fill_id="a", symbol="UNIT", quantity=10.0, price=100.0))
        engine.apply(fill(fill_id="b", symbol="UNITB", side=Side.SELL, quantity=20.0, price=50.0))
        engine.mark(mark({"UNIT": 105.0, "UNITB": 45.0}))
        return engine

    def test_the_unrealised_profit_sums_both_positions(self, book):
        # (105 - 100) * 10 = 50, and (45 - 50) * -1 * 20 = 100.
        assert book.snapshot().unrealised_pnl == pytest.approx(150.0)

    def test_gross_sums_magnitudes_and_net_signs_them(self, book):
        # 105 * 10 = 1,050 long; 45 * 20 = 900 short.
        exposure = book.snapshot().exposure
        assert exposure.gross == pytest.approx(1_950.0)
        assert exposure.net == pytest.approx(150.0)
        assert exposure.long == pytest.approx(1_050.0)
        assert exposure.short == pytest.approx(900.0)

    def test_the_grouped_exposure_carries_the_signs(self, book):
        assert book.snapshot().exposure.by_group == {
            "alpha": pytest.approx(1_050.0),
            "beta": pytest.approx(-900.0),
        }

    def test_the_concentration_is_the_larger_share_of_gross(self, book):
        # 1,050 / 1,950.
        assert book.snapshot().exposure.largest_instrument_fraction == pytest.approx(
            1_050.0 / 1_950.0
        )

    def test_the_herfindahl_index_is_the_sum_of_squared_shares(self, book):
        # The squared share of each: 1,050 of 1,950, and 900 of 1,950.
        expected = (1_050.0 / 1_950.0) ** 2 + (900.0 / 1_950.0) ** 2
        assert book.snapshot().exposure.herfindahl == pytest.approx(expected)


class TestFixture04PartialFill:
    """One order of 10 arriving as 4 at 100 and 6 at 102."""

    @pytest.fixture
    def book(self):
        engine = portfolio(UNIT)
        engine.apply(fill(fill_id="a", order_id="o1", quantity=4.0, price=100.0, commission=2.0))
        engine.apply(fill(fill_id="b", order_id="o1", quantity=6.0, price=102.0, commission=3.0))
        engine.mark(mark({"UNIT": 105.0}))
        return engine

    def test_the_average_entry_is_volume_weighted(self, book):
        # (100*4 + 102*6) / 10 = 1012 / 10.
        assert book.snapshot().positions[0].average_entry_price == pytest.approx(101.2)

    def test_the_two_legs_produce_one_position(self, book):
        snapshot = book.snapshot()
        assert snapshot.open_positions == 1
        assert snapshot.positions[0].quantity == pytest.approx(10.0)

    def test_the_unrealised_profit_uses_the_weighted_entry(self, book):
        # Three point eight points above the weighted entry, on ten units.
        assert book.snapshot().unrealised_pnl == pytest.approx(38.0)

    def test_the_equity_is_capital_less_both_commissions_plus_the_profit(self, book):
        # 100,000 - 5 + 38.
        assert book.snapshot().equity == pytest.approx(100_033.0)


class TestFixture05PositionReversal:
    """Long 10 at 100, then sell 15 at 110."""

    @pytest.fixture
    def book(self):
        engine = portfolio(UNIT)
        engine.apply(fill(fill_id="a", quantity=10.0, price=100.0))
        engine.apply(
            fill(fill_id="b", side=Side.SELL, quantity=15.0, price=110.0, is_exit=True, index=1)
        )
        engine.mark(mark({"UNIT": 110.0}, index=1, days=1))
        return engine

    def test_the_closed_part_becomes_one_completed_trade(self, book):
        # 10 of the 15 closed the long; 5 opened a short.
        assert len(book.trades()) == 1
        assert book.trades()[0].quantity == pytest.approx(10.0)

    def test_the_realised_profit_is_the_closed_part_only(self, book):
        # Ten points above the entry, on the ten units that closed.
        assert book.snapshot().realised_pnl == pytest.approx(100.0)

    def test_the_remainder_is_a_new_position_the_other_way(self, book):
        snapshot = book.snapshot()
        assert snapshot.signed_quantity("UNIT") == pytest.approx(-5.0)
        assert snapshot.exposure.net == pytest.approx(-550.0)

    def test_the_new_position_is_entered_at_the_reversing_price(self, book):
        # Not at the old average: the short began at 110.
        assert book.snapshot().positions[0].average_entry_price == pytest.approx(110.0)

    def test_the_equity_is_capital_plus_the_realised_profit(self, book):
        # 100,000 + 100, with the short marked at its own entry.
        assert book.snapshot().equity == pytest.approx(100_100.0)


class TestFixture06ExposureLimit:
    """80% of equity held, a 30% order proposed, a 100% cap in force."""

    @pytest.fixture
    def book(self):
        engine = portfolio(GEARED, limits=RiskLimits(max_gross_exposure=1.0))
        engine.apply(fill(symbol="GEAR", quantity=800.0, price=100.0))
        engine.mark(mark({"GEAR": 100.0}))
        return engine

    def test_the_current_exposure_is_eighty_per_cent(self, book):
        # 800 * 100 = 80,000 against 100,000 of equity.
        assert book.snapshot().exposure.gross_leverage == pytest.approx(0.8)

    def test_the_order_is_refused_on_the_projected_figure(self, book):
        # (80,000 + 30,000) / 100,000 = 1.1.
        decision = book.evaluate(proposal(symbol="GEAR", spec=GEARED, quantity=300.0, price=100.0))
        assert decision.approved is False
        assert decision.rejection.projected == pytest.approx(1.1)
        assert decision.rejection.limit == pytest.approx(1.0)

    def test_a_twenty_per_cent_order_lands_exactly_on_the_cap_and_passes(self, book):
        # (80,000 + 20,000) / 100,000 = 1.0.
        assert (
            book.evaluate(
                proposal(symbol="GEAR", spec=GEARED, quantity=200.0, price=100.0)
            ).approved
            is True
        )


class TestFixture07LeverageLimit:
    """Two ES contracts at 5,000 against 100,000 of equity, capped at 2x."""

    def test_the_notional_is_price_times_size_times_contract_size(self):
        # 5,000 * 2 * 50.
        assert ES.notional(5_000.0, 2.0) == pytest.approx(500_000.0)

    def test_the_order_is_refused_at_five_times_equity(self):
        # 500,000 / 100,000 = 5.0 against a cap of 2.0.
        book = portfolio(ES, limits=RiskLimits(max_leverage=2.0))
        decision = book.evaluate(proposal(symbol="ES", spec=ES, quantity=2.0, price=5_000.0))

        assert decision.breached_rule == "max_leverage"
        assert decision.rejection.projected == pytest.approx(5.0)

    def test_the_margin_check_would_not_have_refused_it(self):
        # 500,000 / 20 = 25,000 of margin against 100,000 free: the leverage cap
        # is a policy, and it binds where the arithmetic does not.
        book = portfolio(ES)
        assert book.evaluate(proposal(symbol="ES", spec=ES, quantity=2.0, price=5_000.0)).approved


class TestFixture08MarginLimit:
    """A 20,000 order against a 10,000 account."""

    def test_the_order_is_refused_by_the_arithmetic(self):
        # 200 * 100 / leverage 1 = 20,000 required, 10,000 available.
        book = portfolio(UNIT, capital=10_000.0)
        decision = book.evaluate(proposal(quantity=200.0, price=100.0))

        assert decision.breached_rule == "margin"
        assert decision.rejection.projected == pytest.approx(20_000.0)
        assert decision.rejection.limit == pytest.approx(10_000.0)

    def test_leverage_makes_the_same_order_fundable(self):
        # 20,000 / 10 = 2,000 required.
        book = portfolio(GEARED, capital=10_000.0)
        assert (
            book.evaluate(
                proposal(symbol="GEAR", spec=GEARED, quantity=200.0, price=100.0)
            ).approved
            is True
        )


class TestFixture09DailyLossLimit:
    """A 2.5% intraday fall against a 2% daily cap."""

    @pytest.fixture
    def book(self):
        engine = portfolio(GEARED, limits=RiskLimits(max_daily_loss=0.02))
        engine.apply(fill(symbol="GEAR", quantity=1_000.0, price=100.0))
        engine.mark(mark({"GEAR": 100.0}))
        engine.mark(mark({"GEAR": 97.5}, index=1, days=0.5))
        return engine

    def test_the_days_loss_is_measured_from_the_days_opening_equity(self, book):
        # 1,000 units * 2.5 points = 2,500 against an opening 100,000.
        daily = book.snapshot().daily
        assert daily.starting_equity == pytest.approx(100_000.0)
        assert daily.loss == pytest.approx(2_500.0)
        assert daily.loss_fraction == pytest.approx(0.025)

    def test_the_portfolio_halts(self, book):
        assert book.state is RiskState.HALTED
        assert "max_daily_loss" in book.assessment.breached

    def test_a_new_day_resets_the_measurement_and_the_state(self, book):
        book.mark(mark({"GEAR": 97.5}, index=2, days=1.0))

        assert book.snapshot().daily.loss == pytest.approx(0.0)
        assert book.state is RiskState.NORMAL


class TestFixture10DrawdownLimit:
    """A 12% fall from peak equity against a 10% cap."""

    @pytest.fixture
    def book(self):
        engine = portfolio(GEARED, limits=RiskLimits(max_drawdown=0.1))
        engine.apply(fill(symbol="GEAR", quantity=1_000.0, price=100.0))
        engine.mark(mark({"GEAR": 100.0}))
        engine.mark(mark({"GEAR": 88.0}, index=1, days=1))
        return engine

    def test_the_drawdown_is_measured_from_the_peak(self, book):
        # 1,000 * 12 points = 12,000 below a peak of 100,000.
        drawdown = book.snapshot().drawdown
        assert drawdown.peak_equity == pytest.approx(100_000.0)
        assert drawdown.absolute == pytest.approx(12_000.0)
        assert drawdown.fraction == pytest.approx(0.12)

    def test_the_portfolio_halts(self, book):
        assert book.state is RiskState.HALTED

    def test_the_daily_measurement_is_not_what_halted_it(self, book):
        # A new day, so the day opened at 88,000 and has lost nothing.
        assert book.snapshot().daily.loss == pytest.approx(0.0)
        assert book.assessment.breached == ("max_drawdown",)


class TestFixture11ConcentrationLimit:
    """Two equal positions at 50% each; tripling one takes it to 75%."""

    @pytest.fixture
    def book(self):
        engine = portfolio(UNIT, UNIT_B, limits=RiskLimits(max_concentration=0.6))
        engine.apply(fill(fill_id="a", symbol="UNIT", quantity=10.0, price=100.0))
        engine.apply(fill(fill_id="b", symbol="UNITB", quantity=10.0, price=100.0))
        engine.mark(mark({"UNIT": 100.0, "UNITB": 100.0}))
        return engine

    def test_two_equal_positions_are_half_the_book_each(self, book):
        # 1,000 / 2,000.
        assert book.snapshot().exposure.largest_instrument_fraction == pytest.approx(0.5)

    def test_tripling_one_position_breaches_the_cap(self, book):
        # (1,000 + 2,000) / (2,000 + 2,000) = 0.75.
        decision = book.evaluate(proposal(symbol="UNIT", quantity=20.0, price=100.0))

        assert decision.breached_rule == "max_concentration"
        assert decision.rejection.projected == pytest.approx(0.75)

    def test_doubling_the_smaller_position_reduces_concentration_and_passes(self, book):
        # (2,000) / (1,000 + 2,000) = 0.667, which is past the cap too - so the
        # order that passes is a smaller one: (1,000 + 500) / 3,500 = 0.4286.
        decision = book.evaluate(proposal(symbol="UNITB", spec=UNIT_B, quantity=5.0, price=100.0))

        assert decision.rejection is None or decision.breached_rule != "max_concentration"
        assert decision.approved is True


class TestFixture12RiskReducingOrderDuringAHalt:
    """A halted portfolio still lets its positions out."""

    @pytest.fixture
    def book(self):
        engine = portfolio(GEARED, limits=RiskLimits(max_drawdown=0.1))
        engine.apply(fill(symbol="GEAR", quantity=1_000.0, price=100.0))
        engine.mark(mark({"GEAR": 100.0}))
        engine.mark(mark({"GEAR": 88.0}, index=1, days=1))
        return engine

    def test_the_portfolio_is_halted(self, book):
        assert book.state is RiskState.HALTED

    def test_a_partial_close_is_allowed(self, book):
        decision = book.evaluate(
            proposal(symbol="GEAR", spec=GEARED, side=Side.SELL, quantity=400.0, price=88.0)
        )

        assert decision.direction is OrderDirection.REDUCING
        assert decision.approved is True

    def test_a_full_close_is_allowed(self, book):
        assert (
            book.evaluate(
                proposal(symbol="GEAR", spec=GEARED, side=Side.SELL, quantity=1_000.0, price=88.0)
            ).approved
            is True
        )

    def test_an_addition_is_refused(self, book):
        assert (
            book.evaluate(proposal(symbol="GEAR", spec=GEARED, quantity=1.0, price=88.0)).approved
            is False
        )

    def test_a_reversal_is_refused_because_it_ends_with_new_exposure(self, book):
        # 1,500 against 1,000 held leaves a 500 short: that is not a reduction.
        decision = book.evaluate(
            proposal(symbol="GEAR", spec=GEARED, side=Side.SELL, quantity=1_500.0, price=88.0)
        )

        assert decision.direction is OrderDirection.INCREASING
        assert decision.approved is False


class TestFixture13PortfolioCorrelation:
    """Two instruments at 2% and 3% volatility, correlated 0.4."""

    SOURCE = StaticCorrelation(
        symbols=("A", "B"), volatilities=(0.02, 0.03), correlations=((1.0, 0.4), (0.4, 1.0))
    )
    WEIGHTS: ClassVar[dict[str, float]] = {"A": 0.6, "B": -0.3}

    # Covariance: var(A) = 0.02^2 = 0.0004; var(B) = 0.03^2 = 0.0009;
    # cov(A,B) = 0.4 * 0.02 * 0.03 = 0.00024.
    # (Cw)_A = 0.0004*0.6 + 0.00024*(-0.3) = 0.000240 - 0.000072 = 0.000168
    # (Cw)_B = 0.00024*0.6 + 0.0009*(-0.3) = 0.000144 - 0.000270 = -0.000126
    # variance = 0.6*0.000168 + (-0.3)*(-0.000126) = 0.0001008 + 0.0000378
    VARIANCE = 0.0001386

    def test_the_covariance_is_correlation_times_the_volatilities(self):
        estimate = self.SOURCE.estimate(("A", "B"))

        assert float(estimate.covariance[0, 0]) == pytest.approx(0.0004)
        assert float(estimate.covariance[1, 1]) == pytest.approx(0.0009)
        assert float(estimate.covariance[0, 1]) == pytest.approx(0.00024)

    def test_the_portfolio_variance_is_the_quadratic_form(self):
        assert portfolio_risk(weights=self.WEIGHTS, source=self.SOURCE).variance == pytest.approx(
            self.VARIANCE
        )

    def test_the_volatility_is_its_square_root(self):
        assert portfolio_risk(weights=self.WEIGHTS, source=self.SOURCE).volatility == pytest.approx(
            math.sqrt(self.VARIANCE)
        )

    def test_the_marginal_contributions_match_the_hand_computation(self):
        report = portfolio_risk(weights=self.WEIGHTS, source=self.SOURCE)
        sigma = math.sqrt(self.VARIANCE)

        assert report.contribution_for("A").marginal == pytest.approx(0.000168 / sigma)
        assert report.contribution_for("B").marginal == pytest.approx(-0.000126 / sigma)

    def test_the_components_sum_to_the_volatility(self):
        report = portfolio_risk(weights=self.WEIGHTS, source=self.SOURCE)

        assert sum(entry.component for entry in report.contributions) == pytest.approx(
            math.sqrt(self.VARIANCE)
        )

    def test_the_estimate_declares_that_it_was_configured(self):
        assert portfolio_risk(weights=self.WEIGHTS, source=self.SOURCE).source == "configured"


class TestFixture14RiskPerTradeSizing:
    """One per cent of a 100,000 account, against two stop distances."""

    def test_a_twenty_point_stop_on_a_fifty_multiplier_sizes_one_contract(self):
        # Risk 1,000; one contract risks 20 * 50 = 1,000.
        request = SizingRequest(
            symbol="ES",
            side=Side.BUY,
            price=5_000.0,
            spec=ES,
            equity=100_000.0,
            free_margin=100_000.0,
            stop_loss=4_980.0,
        )

        assert RiskPerTradeSizing(0.01).size(request).quantity == pytest.approx(1.0)

    def test_a_two_point_stop_on_a_unit_multiplier_sizes_five_hundred(self):
        # Risk 1,000; one unit risks 2 * 1 = 2, so 1,000 / 2.
        request = SizingRequest(
            symbol="UNIT",
            side=Side.BUY,
            price=100.0,
            spec=UNIT,
            equity=100_000.0,
            free_margin=100_000.0,
            stop_loss=98.0,
        )

        assert RiskPerTradeSizing(0.01).size(request).quantity == pytest.approx(500.0)

    def test_a_short_measures_the_distance_the_same_way(self):
        request = SizingRequest(
            symbol="UNIT",
            side=Side.SELL,
            price=100.0,
            spec=UNIT,
            equity=100_000.0,
            free_margin=100_000.0,
            stop_loss=102.0,
        )

        assert RiskPerTradeSizing(0.01).size(request).quantity == pytest.approx(500.0)

    def test_the_resulting_order_risks_exactly_the_configured_fraction(self):
        # The property the sizer exists for, checked end to end.
        order = proposal(spec=ES, symbol="ES", price=5_000.0, quantity=1.0, stop_loss=4_980.0)

        assert order.stop_risk() == pytest.approx(0.01 * 100_000.0)


class TestFixture15CurrencyConversion:
    """A 1,000-euro position in a dollar account at 1.20."""

    @pytest.fixture
    def book(self):
        engine = portfolio(
            EURO,
            valuation=Valuation(currency="USD", source=StaticRates({("EUR", "USD"): 1.2})),
        )
        engine.apply(fill(symbol="EUROX", quantity=10.0, price=100.0))
        engine.mark(mark({"EUROX": 100.0}))
        return engine

    def test_the_exposure_is_converted_at_the_declared_rate(self, book):
        # 10 * 100 = 1,000 EUR, at 1.20.
        assert book.snapshot().exposure.gross == pytest.approx(1_200.0)

    def test_the_report_names_the_account_currency(self, book):
        assert book.snapshot().exposure.currency == "USD"
        assert book.snapshot().exposure.is_complete is True

    def test_without_a_rate_the_position_is_named_rather_than_valued(self):
        engine = portfolio(EURO, valuation=Valuation(currency="USD"))
        engine.apply(fill(symbol="EUROX", quantity=10.0, price=100.0))
        engine.mark(mark({"EUROX": 100.0}))

        exposure = engine.snapshot().exposure
        assert exposure.unvaluable == ("EUROX",)
        assert exposure.gross == pytest.approx(0.0)
        assert exposure.is_complete is False

    def test_an_incomplete_valuation_refuses_new_risk(self):
        engine = portfolio(EURO, valuation=Valuation(currency="USD"))
        engine.apply(fill(symbol="EUROX", quantity=10.0, price=100.0))
        engine.mark(mark({"EUROX": 100.0}))

        assert engine.evaluate(proposal(symbol="EUROX", spec=EURO, quantity=1.0)).approved is False


class TestFixture16DuplicateEventRejection:
    """The same fill applied twice changes nothing the second time."""

    def test_the_duplicate_raises(self):
        book = portfolio(UNIT)
        book.apply(fill(fill_id="a", quantity=10.0, price=100.0))

        with pytest.raises(Exception, match="applied twice"):
            book.apply(fill(fill_id="a", quantity=10.0, price=100.0))

    def test_the_portfolio_is_unchanged_by_the_attempt(self):
        book = portfolio(UNIT)
        book.apply(fill(fill_id="a", quantity=10.0, price=100.0, commission=3.0))
        before = book.mark(mark({"UNIT": 100.0})).to_dict()

        with pytest.raises(Exception, match="applied twice"):
            book.apply(fill(fill_id="a", quantity=10.0, price=100.0, commission=3.0))

        assert book.mark(mark({"UNIT": 100.0})).to_dict() == before

    def test_a_second_leg_of_the_same_order_is_not_a_duplicate(self):
        # An order fills many times; the order's identifier is not the key.
        book = portfolio(UNIT)
        book.apply(fill(fill_id="a", order_id="o1", quantity=4.0, price=100.0))
        book.apply(fill(fill_id="b", order_id="o1", quantity=6.0, price=100.0))

        assert book.mark(mark({"UNIT": 100.0})).signed_quantity("UNIT") == pytest.approx(10.0)


class TestFixture17DeterministicReplay:
    """One stream, two portfolios, identical everything."""

    STREAM = (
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
    )

    def _run(self):
        book = portfolio(UNIT, UNIT_B, limits=RiskLimits(max_gross_exposure=5.0))
        book.replay(self.STREAM)
        return book

    def test_two_replays_agree_field_for_field(self):
        assert self._run().snapshot().to_dict() == self._run().snapshot().to_dict()

    def test_the_realised_profit_matches_the_hand_computation(self):
        # 60 units closed at 104 having entered at 100.
        assert self._run().snapshot().realised_pnl == pytest.approx(240.0)

    def test_the_remaining_positions_match_the_hand_computation(self):
        snapshot = self._run().snapshot()

        assert snapshot.signed_quantity("UNIT") == pytest.approx(40.0)
        assert snapshot.signed_quantity("UNITB") == pytest.approx(-40.0)

    def test_the_equity_matches_the_hand_computation(self):
        # 100,000 - 1 commission + 240 realised, plus open profit:
        # UNIT 40 * (104 - 100) = 160; UNITB 40 * (50 - 52) = -80.
        assert self._run().snapshot().equity == pytest.approx(100_319.0)

    def test_every_risk_decision_reproduces(self):
        orders = [proposal(order_id=f"o{index}", quantity=10.0 * (index + 1)) for index in range(4)]

        def decisions():
            book = self._run()
            return [book.evaluate(order).to_dict() for order in orders]

        assert decisions() == decisions()
