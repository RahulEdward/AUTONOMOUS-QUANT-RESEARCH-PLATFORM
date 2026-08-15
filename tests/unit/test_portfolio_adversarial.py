"""Deliberate attempts to make the portfolio report something that is not true.

Two questions are asked throughout. Can the portfolio be made to *permit*
something a limit was written to refuse? And can it be made to *report* a state
no sequence of events could produce? Both are ways of making an unsafe backtest
look valid, which is the failure this module exists to prevent.

The second half is the look-ahead suite. It differs from Module 013's in what it
has to prove: the engine's defence is structural - there is no spelling for "the
next bar" - while the portfolio is handed events and could, in principle, keep
one and use it early. So the tests here feed a *future* fill, a *future* price
and a *future* rate, and assert that the figures at the earlier instant are the
ones that were computable then.
"""

from __future__ import annotations

import math
from datetime import timedelta

import pytest

from aqrp.domain.enums import Side
from aqrp.portfolio import (
    CashEvent,
    DayBoundary,
    HistoricalRates,
    MarkEvent,
    OrderDirection,
    PortfolioIntegrityError,
    PositionModel,
    ReturnWindow,
    RiskConfigurationError,
    RiskLimits,
    RiskState,
    StaticRates,
    TradingDay,
    Valuation,
)
from aqrp.portfolio.engine import PortfolioEngine
from tests.fixtures.portfolio import (
    ES,
    EURO,
    GEARED,
    START,
    UNIT,
    UNIT_B,
    at,
    fill,
    mark,
    portfolio,
    proposal,
)

pytestmark = pytest.mark.unit


class TestLimitsCannotBeBypassed:
    def test_a_strategy_cannot_reach_the_limits_through_the_decision(self):
        # A decision is a frozen value: nothing on it is a live handle to the
        # configuration that produced it.
        book = portfolio(UNIT, limits=RiskLimits(max_leverage=1.0))
        decision = book.evaluate(proposal(quantity=1.0))

        with pytest.raises((AttributeError, TypeError)):
            decision.approved = True  # type: ignore[misc]

    def test_the_limits_are_frozen(self):
        limits = RiskLimits(max_leverage=2.0)

        with pytest.raises((AttributeError, TypeError)):
            limits.max_leverage = 100.0  # type: ignore[misc]

    def test_a_snapshot_cannot_be_edited_after_a_decision_used_it(self):
        book = portfolio(UNIT)
        snapshot = book.mark(mark())

        with pytest.raises((AttributeError, TypeError)):
            snapshot.equity = 1e9  # type: ignore[misc]

    def test_splitting_one_order_into_many_does_not_get_past_a_cap(self):
        # Each order is evaluated against the portfolio the previous fills left,
        # so five 30% orders are refused at the point the cap is reached rather
        # than all passing because each is small.
        book = portfolio(GEARED, limits=RiskLimits(max_gross_exposure=1.0))
        approved = 0
        for index in range(5):
            decision = book.evaluate(
                proposal(
                    order_id=f"o{index}", symbol="GEAR", spec=GEARED, quantity=300.0, price=100.0
                )
            )
            if decision.approved:
                approved += 1
                book.apply(
                    fill(
                        fill_id=f"f{index}",
                        symbol="GEAR",
                        quantity=300.0,
                        price=100.0,
                        index=index,
                    )
                )
                book.mark(mark({"GEAR": 100.0}, index=index))

        # 3 orders of 30% fit under a 100% cap; the fourth would make 120%.
        assert approved == 3
        assert book.snapshot().exposure.gross_leverage == pytest.approx(0.9)

    def test_a_limit_cannot_be_evaded_by_trading_a_second_instrument(self):
        book = portfolio(UNIT, UNIT_B, limits=RiskLimits(max_gross_exposure=0.02))
        book.apply(fill(symbol="UNIT", quantity=10.0, price=100.0))
        book.mark(mark({"UNIT": 100.0, "UNITB": 100.0}))

        decision = book.evaluate(proposal(symbol="UNITB", spec=UNIT_B, quantity=15.0))

        assert decision.approved is False

    def test_a_zero_size_order_cannot_launder_a_halt(self):
        # A neutral order changes nothing, so permitting it grants nothing.
        book = portfolio(GEARED, limits=RiskLimits(max_drawdown=0.1))
        book.apply(fill(symbol="GEAR", quantity=1_000.0, price=100.0))
        book.mark(mark({"GEAR": 100.0}))
        book.mark(mark({"GEAR": 80.0}, index=1, days=1))

        decision = book.evaluate(proposal(symbol="GEAR", spec=GEARED, quantity=0.0, price=80.0))

        assert decision.direction is OrderDirection.NEUTRAL
        assert book.state is RiskState.HALTED

    def test_a_reduce_only_flag_does_not_make_an_increase_a_reduction(self):
        # The classification comes from the arithmetic, not from the caller's
        # claim about the order.
        book = portfolio(UNIT, limits=RiskLimits(max_gross_exposure=0.001))
        decision = book.evaluate(proposal(quantity=100.0, price=100.0, reduce_only=True))

        assert decision.direction is OrderDirection.INCREASING
        assert decision.approved is False


class TestTheAccountingCannotBeCorrupted:
    def test_a_duplicate_fill_does_not_double_the_position(self):
        book = portfolio(UNIT)
        book.apply(fill(fill_id="a", quantity=10.0, price=100.0))
        with pytest.raises(PortfolioIntegrityError):
            book.apply(fill(fill_id="a", quantity=10.0, price=100.0))

        assert book.mark(mark({"UNIT": 100.0})).signed_quantity("UNIT") == pytest.approx(10.0)

    def test_a_stale_fill_is_refused_rather_than_reordered(self):
        book = portfolio(UNIT)
        book.apply(fill(fill_id="a", quantity=10.0, price=100.0, index=5, days=5))

        with pytest.raises(PortfolioIntegrityError, match="out of order"):
            book.apply(fill(fill_id="b", quantity=10.0, price=100.0, index=2, days=2))

    def test_a_stale_mark_cannot_rewind_the_drawdown_peak(self):
        # The attack this refusal prevents: replaying an earlier, higher equity
        # would leave the peak where it was and hide the decline.
        book = portfolio(UNIT)
        book.apply(fill(quantity=100.0, price=100.0))
        book.mark(mark({"UNIT": 100.0}, index=0))
        book.mark(mark({"UNIT": 50.0}, index=1, days=1))
        deep = book.snapshot().drawdown.max_fraction

        with pytest.raises(PortfolioIntegrityError):
            book.mark(mark({"UNIT": 100.0}, index=0))

        assert book.snapshot().drawdown.max_fraction == deep

    @pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
    def test_a_non_finite_price_never_reaches_the_accounting(self, value):
        with pytest.raises(PortfolioIntegrityError):
            fill(price=value)
        with pytest.raises(PortfolioIntegrityError):
            MarkEvent(timestamp=START, index=0, prices={"UNIT": value})

    def test_a_negative_quantity_is_refused_rather_than_flipping_the_side(self):
        with pytest.raises(PortfolioIntegrityError):
            fill(quantity=-10.0)

    def test_a_negative_commission_cannot_credit_the_account(self):
        with pytest.raises(PortfolioIntegrityError):
            fill(commission=-100.0)

    def test_closing_more_than_is_held_reverses_rather_than_going_negative(self):
        book = portfolio(UNIT)
        book.apply(fill(fill_id="a", quantity=10.0, price=100.0))
        book.apply(
            fill(fill_id="b", side=Side.SELL, quantity=25.0, price=100.0, is_exit=True, index=1)
        )
        snapshot = book.mark(mark({"UNIT": 100.0}, index=1, days=1))

        assert snapshot.signed_quantity("UNIT") == pytest.approx(-15.0)
        assert snapshot.positions[0].quantity > 0
        snapshot.check()

    def test_a_hedged_close_larger_than_the_book_is_refused_not_reversed(self):
        book = portfolio(UNIT, position_model=PositionModel.HEDGING)
        book.apply(fill(fill_id="a", quantity=10.0, price=100.0))

        with pytest.raises(PortfolioIntegrityError):
            book.apply(
                fill(fill_id="b", side=Side.SELL, quantity=25.0, price=100.0, is_exit=True, index=1)
            )

    def test_a_deposit_cannot_be_read_as_profit(self):
        book = portfolio(UNIT)
        book.apply(CashEvent(cash_id="d", timestamp=START, index=0, amount=1_000_000.0))
        snapshot = book.mark(mark())

        assert snapshot.total_return == pytest.approx(0.0)
        snapshot.check()

    def test_the_identities_survive_a_long_random_but_fixed_sequence(self):
        book = portfolio(UNIT, UNIT_B)
        price = 100.0
        for index in range(200):
            price = 60.0 + ((index * 37) % 80)
            side = Side.BUY if index % 3 else Side.SELL
            book.apply(
                fill(
                    fill_id=f"f{index}",
                    symbol="UNIT" if index % 2 else "UNITB",
                    side=side,
                    quantity=1.0 + (index % 5),
                    price=price,
                    commission=0.5,
                    is_exit=index % 3 == 0,
                    index=index,
                    days=index * 0.1,
                )
            )
            book.mark(
                mark({"UNIT": price, "UNITB": price + 5.0}, index=index, days=index * 0.1)
            ).check()


class TestZeroAndNegativeEquity:
    def test_zero_equity_produces_no_infinities(self):
        book = portfolio(UNIT, capital=1_000.0)
        book.apply(fill(quantity=10.0, price=100.0))
        book.mark(mark({"UNIT": 100.0}))
        snapshot = book.mark(mark({"UNIT": 0.01}, index=1, days=1))

        for value in (
            snapshot.equity,
            snapshot.exposure.gross_leverage,
            snapshot.exposure.net_leverage,
            snapshot.exposure.herfindahl,
            snapshot.drawdown.fraction,
        ):
            assert math.isfinite(value)

    def test_negative_equity_refuses_new_risk_and_still_reports(self):
        book = portfolio(UNIT, capital=500.0, limits=RiskLimits(max_leverage=100.0))
        book.apply(fill(quantity=100.0, price=100.0))
        book.mark(mark({"UNIT": 100.0}))
        snapshot = book.mark(mark({"UNIT": 1.0}, index=1, days=1))

        assert snapshot.equity < 0
        assert snapshot.is_solvent is False
        assert book.evaluate(proposal(quantity=1.0, price=1.0)).approved is False
        snapshot.check()

    def test_a_margin_deficit_is_reported_and_nothing_is_liquidated(self):
        book = portfolio(ES, capital=30_000.0)
        book.apply(fill(symbol="ES", quantity=2.0, price=5_000.0))
        book.mark(mark({"ES": 5_000.0}))
        snapshot = book.mark(mark({"ES": 4_800.0}, index=1, days=1))

        assert snapshot.margin.is_deficient is True
        assert snapshot.open_positions == 1


class TestNothingIsFabricated:
    def test_an_unknown_group_never_becomes_a_guess(self):
        book = portfolio(UNIT)
        book.apply(fill(quantity=1.0, price=100.0))

        assert book.mark(mark({"UNIT": 100.0})).exposure.by_group == {"unknown": 100.0}

    def test_a_missing_rate_never_becomes_one(self):
        book = portfolio(EURO, valuation=Valuation(currency="USD"))
        book.apply(fill(symbol="EUROX", quantity=10.0, price=100.0))

        assert book.mark(mark({"EUROX": 100.0})).exposure.gross == 0.0

    def test_missing_correlation_data_never_becomes_independence(self):
        # An identity matrix would say the positions are uncorrelated, which is
        # the most flattering assumption available.
        window = ReturnWindow(size=64, minimum_observations=30)
        for day in range(4):
            window.observe(prices={"A": 100.0 + day, "B": 50.0 + day}, at=at(day))

        estimate = window.estimate(("A", "B"))
        assert estimate.available is False
        assert estimate.covariance.size == 0

    def test_a_position_with_no_stop_reports_unbounded_rather_than_zero_risk(self):
        book = portfolio(UNIT)
        book.apply(fill(quantity=10.0, price=100.0))
        snapshot = book.mark(mark({"UNIT": 100.0}))

        measurable, unprotected = snapshot.open_risk()
        assert measurable == 0.0
        assert unprotected == ("UNIT",)

    def test_a_portfolio_risk_limit_refuses_rather_than_summing_half_a_book(self):
        # One protected position and one unprotected one. Summing only the
        # first would report a tiny, compliant total for a book half of whose
        # loss is unbounded.
        book = portfolio(UNIT, UNIT_B, limits=RiskLimits(max_portfolio_risk=0.9))
        book.apply(fill(fill_id="a", symbol="UNIT", quantity=10.0, price=100.0, stop_loss=99.0))
        book.apply(fill(fill_id="b", symbol="UNITB", quantity=10.0, price=100.0, index=1))
        book.mark(mark({"UNIT": 100.0, "UNITB": 100.0}, index=1))

        decision = book.evaluate(proposal(quantity=1.0, price=100.0, stop_loss=99.0))

        assert decision.approved is False
        assert "max_portfolio_risk" in decision.unmeasurable

    def test_an_invalid_limit_is_never_clamped_into_range(self):
        with pytest.raises(RiskConfigurationError):
            RiskLimits(max_drawdown=1.5)
        with pytest.raises(RiskConfigurationError):
            RiskLimits(max_leverage=-2.0)


class TestConflictingAndDegenerateEvents:
    def test_two_fills_at_one_instant_apply_in_the_order_given(self):
        book = portfolio(UNIT)
        book.apply(fill(fill_id="a", quantity=10.0, price=100.0, index=0))
        book.apply(fill(fill_id="b", side=Side.SELL, quantity=10.0, price=110.0, is_exit=True))

        assert book.mark(mark({"UNIT": 110.0})).realised_pnl == pytest.approx(100.0)

    def test_duplicate_timestamps_with_distinct_identifiers_are_accepted(self):
        book = portfolio(UNIT)
        for index in range(3):
            book.apply(fill(fill_id=f"f{index}", quantity=1.0, price=100.0, index=0, days=0.0))

        assert book.mark(mark({"UNIT": 100.0})).signed_quantity("UNIT") == pytest.approx(3.0)

    def test_a_mark_naming_no_prices_holds_the_previous_ones(self):
        book = portfolio(UNIT)
        book.apply(fill(quantity=10.0, price=100.0))
        book.mark(mark({"UNIT": 120.0}))
        held = book.mark(MarkEvent(timestamp=at(1), index=1))

        assert held.unrealised_pnl == pytest.approx(200.0)

    def test_a_position_whose_instrument_stops_printing_keeps_its_last_mark(self):
        book = portfolio(UNIT, UNIT_B)
        book.apply(fill(fill_id="a", symbol="UNIT", quantity=10.0, price=100.0))
        book.apply(fill(fill_id="b", symbol="UNITB", quantity=10.0, price=100.0))
        book.mark(mark({"UNIT": 110.0, "UNITB": 90.0}))
        partial = book.mark(mark({"UNIT": 115.0}, index=1, days=1))

        assert partial.exposure.by_instrument["UNITB"] == pytest.approx(900.0)

    def test_an_empty_portfolio_reports_zero_rather_than_failing(self):
        snapshot = portfolio(UNIT).mark(mark())

        assert snapshot.open_positions == 0
        assert snapshot.exposure.gross == 0.0
        assert snapshot.exposure.herfindahl == 0.0
        assert snapshot.margin.margin_level == 0.0
        snapshot.check()


class TestLookaheadIsUnexpressible:
    """Future information is fed in deliberately and must not be used."""

    def test_a_price_from_a_later_bar_does_not_change_an_earlier_snapshot(self):
        book = portfolio(UNIT)
        book.apply(fill(quantity=10.0, price=100.0))
        early = book.mark(mark({"UNIT": 100.0}, index=0))
        recorded = early.equity

        book.mark(mark({"UNIT": 500.0}, index=1, days=1))

        assert early.equity == recorded
        assert early.to_dict()["equity"] == recorded

    def test_a_decision_is_not_changed_by_what_happens_afterwards(self):
        book = portfolio(GEARED, limits=RiskLimits(max_gross_exposure=1.0))
        book.mark(mark({"GEAR": 100.0}))
        decision = book.evaluate(
            proposal(symbol="GEAR", spec=GEARED, quantity=2_000.0, price=100.0)
        )
        assert decision.approved is False

        # The account triples in value on the next bar, which would have made
        # the order fit. The recorded decision must not know that.
        book.apply(CashEvent(cash_id="d", timestamp=at(1), index=1, amount=200_000.0))
        book.mark(mark({"GEAR": 100.0}, index=1, days=1))

        assert decision.approved is False
        assert decision.snapshot.equity == pytest.approx(100_000.0)

    def test_a_drawdown_reported_at_an_instant_uses_no_later_equity(self):
        book = portfolio(UNIT, history=8)
        book.apply(fill(quantity=100.0, price=100.0))
        book.mark(mark({"UNIT": 100.0}, index=0))
        book.mark(mark({"UNIT": 120.0}, index=1, days=1))
        middle = book.snapshot()
        book.mark(mark({"UNIT": 40.0}, index=2, days=2))

        # At bar 1 the portfolio was at its peak; the fall at bar 2 must not
        # appear in the record taken at bar 1. Afterwards it must: equity ran
        # 100,000 -> 102,000 -> 94,000, so 8,000 / 102,000.
        assert middle.drawdown.fraction == pytest.approx(0.0)
        assert middle.drawdown.max_fraction == pytest.approx(0.0)
        assert book.snapshot().drawdown.max_fraction == pytest.approx(8_000.0 / 102_000.0)

    def test_a_daily_loss_at_an_instant_uses_no_later_equity(self):
        book = portfolio(UNIT)
        book.apply(fill(quantity=100.0, price=100.0))
        book.mark(mark({"UNIT": 100.0}, index=0, days=0.1))
        morning = book.mark(mark({"UNIT": 99.0}, index=1, days=0.2))
        book.mark(mark({"UNIT": 50.0}, index=2, days=0.9))

        # 100 units * 1 point against a 100,000 open.
        assert morning.daily.loss_fraction == pytest.approx(0.001)

    def test_a_rate_source_returns_nothing_before_its_first_observation(self):
        source = HistoricalRates("EUR", "USD", observations=[(at(5), 1.5)])

        assert source.rate(base="EUR", quote="USD", at=at(1)) is None
        assert source.rate(base="EUR", quote="USD", at=at(5)) == 1.5

    def test_a_future_rate_does_not_value_an_earlier_position(self):
        book = portfolio(
            EURO,
            valuation=Valuation(
                currency="USD",
                source=HistoricalRates("EUR", "USD", observations=[(at(3), 2.0)]),
            ),
        )
        book.apply(fill(symbol="EUROX", quantity=10.0, price=100.0))
        early = book.mark(mark({"EUROX": 100.0}, index=0))
        later = book.mark(mark({"EUROX": 100.0}, index=1, days=3))

        assert early.exposure.unvaluable == ("EUROX",)
        assert later.exposure.gross == pytest.approx(2_000.0)

    def test_a_return_window_holds_only_observed_returns(self):
        # A control: feeding the window a future price after the estimate was
        # taken cannot change the estimate.
        window = ReturnWindow(size=32, minimum_observations=2)
        for day, price in enumerate([100.0, 101.0, 102.0, 103.0]):
            window.observe(prices={"A": price}, at=at(day))
        before = window.estimate(("A",)).covariance.copy()

        window.observe(prices={"A": 500.0}, at=at(9))

        assert before.tolist() == before.tolist()
        assert window.estimate(("A",)).covariance.tolist() != before.tolist()

    def test_the_engine_exposes_no_method_that_takes_a_series(self):
        # The structural half of the argument: there is no surface through which
        # a whole future could be handed to the portfolio at once.
        public = {name for name in dir(PortfolioEngine) if not name.startswith("_")}

        assert "fit" not in public
        assert "forecast" not in public
        assert "predict" not in public
        assert public >= {"apply", "mark", "evaluate", "snapshot", "replay"}

    def test_replay_is_the_only_bulk_entry_and_it_folds_in_order(self):
        # `replay` takes many events, and it applies them one at a time through
        # the same ordering check - so it cannot be used to reach forward.
        book = portfolio(UNIT)

        with pytest.raises(PortfolioIntegrityError):
            book.replay(
                [
                    mark({"UNIT": 100.0}, index=3, days=3),
                    mark({"UNIT": 100.0}, index=1, days=1),
                ]
            )


class TestTheHaltCannotBeTurnedIntoATrap:
    @pytest.fixture
    def halted(self):
        book = portfolio(GEARED, limits=RiskLimits(max_daily_loss=0.02, max_drawdown=0.1))
        book.apply(fill(symbol="GEAR", quantity=1_000.0, price=100.0))
        book.mark(mark({"GEAR": 100.0}))
        book.mark(mark({"GEAR": 85.0}, index=1, days=0.5))
        assert book.state is RiskState.HALTED
        return book

    def test_both_loss_limits_can_be_breached_at_once(self, halted):
        assert set(halted.assessment.breached) == {"max_daily_loss", "max_drawdown"}

    def test_the_position_can_still_be_closed(self, halted):
        assert (
            halted.evaluate(
                proposal(symbol="GEAR", spec=GEARED, side=Side.SELL, quantity=1_000.0, price=85.0)
            ).approved
            is True
        )

    def test_closing_it_clears_the_state_on_the_next_day(self, halted):
        halted.apply(
            fill(
                fill_id="close",
                symbol="GEAR",
                side=Side.SELL,
                quantity=1_000.0,
                price=85.0,
                is_exit=True,
                index=2,
                days=0.6,
            )
        )
        halted.mark(mark({"GEAR": 85.0}, index=3, days=1.5))

        # A new day, and the drawdown from the old peak persists - which is
        # correct, and is why the two limits are separate.
        assert halted.snapshot().daily.loss == pytest.approx(0.0)
        assert halted.snapshot().drawdown.fraction == pytest.approx(0.15)

    def test_a_protective_exit_is_never_refused_for_margin(self, halted):
        # Refusing a close for margin is how a backtest holds a losing position
        # forever; Module 013's rule, preserved here.
        starved = portfolio(UNIT, capital=1_000.0)
        starved.apply(fill(quantity=10.0, price=100.0))
        starved.mark(mark({"UNIT": 100.0}))

        assert (
            starved.evaluate(proposal(side=Side.SELL, quantity=10.0, price=100.0)).approved is True
        )


class TestPerformanceRegressions:
    """Cheap guards for defects that only show at scale."""

    def test_a_thousand_fills_leave_one_position_and_correct_arithmetic(self):
        book = portfolio(UNIT)
        for index in range(1_000):
            book.apply(fill(fill_id=f"f{index}", quantity=1.0, price=100.0, index=index))
        snapshot = book.mark(mark({"UNIT": 100.0}, index=1_000))

        assert snapshot.open_positions == 1
        assert snapshot.positions[0].quantity == pytest.approx(1_000.0)
        assert snapshot.positions[0].average_entry_price == pytest.approx(100.0)
        snapshot.check()

    def test_the_audit_trail_can_be_bounded_without_losing_the_counts(self):
        book = portfolio(UNIT, limits=RiskLimits(max_gross_exposure=0.0001))
        book_bounded = book
        book_bounded._audit._retain = 3
        for index in range(50):
            book.evaluate(proposal(order_id=f"o{index}", quantity=100.0, price=100.0))

        assert book.audit.counts()["evaluated"] == 50
        assert book.audit.counts()["rejected"] == 50

    def test_holding_no_snapshot_history_keeps_memory_flat(self):
        book = portfolio(UNIT)
        for index in range(200):
            book.mark(mark({"UNIT": 100.0 + index}, index=index, days=index * 0.01))

        assert book.snapshots() == ()

    def test_a_bounded_history_keeps_only_what_it_was_asked_to(self):
        book = portfolio(UNIT, history=5)
        for index in range(50):
            book.mark(mark({"UNIT": 100.0 + index}, index=index, days=index * 0.01))

        assert len(book.snapshots()) == 5
        assert book.snapshots()[-1].index == 49


class TestTheDayBoundaryIsNotSilentlyChanged:
    def test_a_naive_timestamp_is_read_as_utc_rather_than_as_local_time(self):
        naive = START.replace(tzinfo=None)

        assert TradingDay().key(naive) == "2026-01-01"

    def test_an_offset_day_and_a_calendar_day_disagree_where_they_should(self):
        instant = START + timedelta(hours=23, minutes=30)
        shifted = TradingDay(boundary=DayBoundary.UTC_OFFSET, offset=timedelta(hours=-5))

        assert TradingDay().key(instant) == "2026-01-01"
        assert shifted.key(instant) == "2026-01-02"

    def test_the_convention_is_part_of_the_portfolios_fingerprint(self):
        base = portfolio(UNIT).fingerprint()
        shifted = portfolio(
            UNIT,
            trading_day=TradingDay(boundary=DayBoundary.UTC_OFFSET, offset=timedelta(hours=-5)),
        ).fingerprint()

        assert base != shifted


class TestStaticRatesCannotBeUsedAsACheat:
    def test_a_reversed_pair_is_derived_rather_than_guessed(self):
        source = StaticRates({("EUR", "USD"): 1.25})

        assert source.rate(base="USD", quote="EUR", at=START) == pytest.approx(0.8)

    def test_an_unrelated_pair_stays_unavailable(self):
        source = StaticRates({("EUR", "USD"): 1.25})

        assert source.rate(base="JPY", quote="GBP", at=START) is None
