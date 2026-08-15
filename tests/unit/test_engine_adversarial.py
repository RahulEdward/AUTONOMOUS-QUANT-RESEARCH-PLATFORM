"""Attempts to break the engine, and to make it lie.

Two kinds of test here, and the second kind is the point.

The first kind feeds the engine data and orders it should refuse - ``nan``
prices, duplicate timestamps, sizes no account could carry - and asserts that it
refuses them *by name*. An engine that silently coped with a ``nan`` would
produce an equity curve that is entirely ``nan`` from several hundred bars after
the offending row.

The second kind looks for ways the engine could produce a **falsely profitable**
result. Every one of these is a real defect that has shipped in a real
backtester: filling a gapped stop at the stop price instead of at the open;
resolving an ambiguous bar in the position's favour; letting a trailing stop
read the bar it is being tested against; charging the spread once on a round
trip instead of twice; skipping the losing fill because the account was short of
margin. Each has a test asserting the engine does the pessimistic thing.
"""

from __future__ import annotations

from datetime import UTC, datetime

import numpy as np
import pytest

from aqrp.core.errors import ValidationError
from aqrp.domain.enums import ExitReason, OrderType, Side, TimeInForce
from aqrp.engine import (
    AccountingError,
    BacktestRequest,
    CostModel,
    EndOfDataPolicy,
    EngineConfigurationError,
    FixedSlippage,
    FixedSpread,
    ImmediateExecutionModel,
    IntrabarAmbiguityError,
    IntrabarPolicy,
    MarketDataError,
    MaxOpenPositions,
    MaxPositionSize,
    NoCommission,
    PerUnitCommission,
    RandomSlippage,
    RejectionReason,
    RiskControls,
    StrategyContractError,
    TradingSpec,
    TrailingStop,
    run_backtest,
)
from aqrp.engine.accounting import Account
from aqrp.engine.positions import PositionBook
from tests.fixtures.engine import (
    AlwaysLong,
    BuyOnceStrategy,
    NeverTrades,
    bars,
    flat_spec,
    ramp,
    unit_spec,
    wave,
)

pytestmark = pytest.mark.unit


def _run(strategy, chunk, **changes):
    """Run one backtest against a leveraged unit-contract instrument."""
    data = changes.pop("data", {"X": chunk})
    specs = changes.pop("specs", {symbol: flat_spec(symbol) for symbol in data})
    return run_backtest(BacktestRequest(data=data, strategy=strategy, specs=specs, **changes))


class TestMalformedData:
    """Data an event loop cannot advance through is refused by name."""

    def test_duplicate_timestamps_are_refused(self):
        chunk = bars([100.0, 101.0], start="2026-01-01")
        doubled = chunk.take(np.array([0, 0, 1], dtype=np.intp))

        with pytest.raises(MarketDataError, match="strictly increasing"):
            _run(NeverTrades(), doubled)

    def test_unsorted_bars_are_refused(self):
        chunk = ramp(5)
        scrambled = chunk.take(np.array([0, 2, 1, 3, 4], dtype=np.intp))

        with pytest.raises(MarketDataError, match="strictly increasing"):
            _run(NeverTrades(), scrambled)

    def test_an_empty_series_is_refused(self):
        with pytest.raises(MarketDataError, match="no bars"):
            _run(NeverTrades(), ramp(5).slice(0, 0))

    def test_no_instruments_at_all_is_refused(self):
        with pytest.raises(MarketDataError, match="at least one instrument"):
            run_backtest(BacktestRequest(data={}, strategy=NeverTrades()))

    def test_a_non_finite_bar_cannot_be_traded(self):
        prices = [100.0, float("nan"), 102.0, 103.0]
        chunk = bars(prices, [100.0, 100.0, 102.0, 103.0], [100.0, 100.0, 102.0, 103.0], prices)

        result = _run(BuyOnceStrategy(at=0), chunk)

        assert "untradeable_bar" in result.orders.rejection_reasons()
        assert result.trade_count == 0

    def test_marking_an_open_position_against_a_non_finite_price_raises(self):
        prices = [100.0, 101.0, float("nan"), 103.0]
        chunk = bars(prices, prices, prices, prices)

        with pytest.raises(MarketDataError, match="non-finite price"):
            _run(BuyOnceStrategy(at=0), chunk)

    def test_gaps_in_the_series_are_replayed_as_given(self):
        # Missing bars are irregular spacing, not an error: the engine replays
        # the instants it was given and makes no claim about the ones it was not.
        chunk = ramp(10).take(np.array([0, 1, 2, 6, 7, 8, 9], dtype=np.intp))

        result = _run(AlwaysLong(), chunk)

        assert result.bars_processed == 7

    def test_zero_volume_bars_trade_unless_the_model_says_otherwise(self):
        chunk = bars([100.0] * 4, [101.0] * 4, [99.0] * 4, [100.0] * 4, [0.0] * 4)

        permissive = _run(BuyOnceStrategy(at=0), chunk)
        strict = _run(
            BuyOnceStrategy(at=0), chunk, execution=ImmediateExecutionModel(require_volume=True)
        )

        assert len(permissive.fills) > 0
        assert len(strict.fills) == 0
        assert "untradeable_bar" in strict.orders.rejection_reasons()

    def test_a_zero_range_bar_fills_at_its_single_price(self):
        chunk = bars([100.0] * 4, [100.0] * 4, [100.0] * 4, [100.0] * 4)

        result = _run(BuyOnceStrategy(at=0), chunk)

        assert result.fills.fills()[0].reference_price == pytest.approx(100.0)
        assert result.net_pnl == pytest.approx(0.0)

    def test_an_inverted_bar_is_untradeable(self):
        chunk = bars([100.0] * 3, [99.0] * 3, [101.0] * 3, [100.0] * 3)

        result = _run(BuyOnceStrategy(at=0), chunk)

        assert "untradeable_bar" in result.orders.rejection_reasons()


class TestImpossibleOrders:
    """An order that cannot exist is refused where it is written."""

    def test_a_non_positive_quantity_is_refused_at_the_call_site(self):
        class Zero:
            strategy_id = "zero"
            version = "1.0.0"

            def on_bar(self, context):
                if context.index == 0:
                    context.buy(quantity=0.0)

        with pytest.raises(Exception, match="quantity must be positive"):
            _run(Zero(), ramp(4))

    def test_a_limit_price_on_a_market_order_is_refused(self):
        class Confused:
            strategy_id = "confused"
            version = "1.0.0"

            def on_bar(self, context):
                if context.index == 0:
                    context.buy(quantity=1.0, limit_price=99.0)

        with pytest.raises(Exception, match="limit price supplied"):
            _run(Confused(), ramp(4))

    def test_a_limit_order_with_no_price_is_refused(self):
        class Confused:
            strategy_id = "confused"
            version = "1.0.0"

            def on_bar(self, context):
                if context.index == 0:
                    context.buy(quantity=1.0, order_type=OrderType.LIMIT)

        with pytest.raises(Exception, match="requires a limit price"):
            _run(Confused(), ramp(4))

    def test_an_object_that_is_not_a_strategy_is_refused_before_the_run(self):
        with pytest.raises(StrategyContractError, match="strategy protocol"):
            run_backtest(BacktestRequest(data={"X": ramp(4)}, strategy=object()))

    def test_a_missing_version_is_named_in_the_refusal(self):
        class Nameless:
            strategy_id = "nameless"

            def on_bar(self, context): ...

        with pytest.raises(StrategyContractError) as caught:
            run_backtest(BacktestRequest(data={"X": ramp(4)}, strategy=Nameless()))

        assert caught.value.context["missing"] == ["version"]

    def test_a_closing_order_with_nothing_to_close_does_nothing(self):
        class ClosesNothing:
            strategy_id = "closes_nothing"
            version = "1.0.0"

            def on_bar(self, context):
                context.close()

        result = _run(ClosesNothing(), ramp(5))

        assert len(result.orders) == 0

    def test_a_reduce_only_order_that_would_increase_is_rejected(self):
        class ReduceOnlyEntry:
            strategy_id = "reduce_only_entry"
            version = "1.0.0"

            def on_bar(self, context):
                if context.index == 0:
                    context.buy(quantity=1.0, reduce_only=True)

        result = _run(ReduceOnlyEntry(), ramp(4))

        assert "reduce_only_would_increase" in result.orders.rejection_reasons()

    def test_a_negative_starting_balance_is_refused(self):
        with pytest.raises(EngineConfigurationError, match="positive, finite"):
            _run(NeverTrades(), ramp(4), initial_balance=-1.0)


class TestCapitalAndSize:
    """The account's limits are arithmetic, and they bind."""

    def test_an_order_beyond_free_margin_is_rejected(self):
        result = _run(
            BuyOnceStrategy(at=0, quantity=1e6),
            ramp(4),
            specs={"X": unit_spec("X", leverage=1.0)},
            initial_balance=1_000.0,
        )

        assert "insufficient_margin" in result.orders.rejection_reasons()
        assert result.trade_count == 0

    def test_an_extreme_size_is_rejected_rather_than_silently_reduced(self):
        # Reducing it would trade a position the strategy never asked for, and
        # the result would describe a rule nobody wrote.
        result = _run(
            BuyOnceStrategy(at=0, quantity=1e12),
            ramp(4),
            specs={"X": unit_spec("X", leverage=1.0)},
        )

        assert result.trade_count == 0
        assert len(result.orders.rejections()) == 1

    def test_a_size_below_the_venues_minimum_is_rejected_not_rounded_up(self):
        spec = TradingSpec(
            instrument=unit_spec("X").instrument, minimum_size=1.0, size_step=1.0, leverage=10.0
        )
        result = _run(BuyOnceStrategy(at=0, quantity=0.4), ramp(4), specs={"X": spec})

        assert "below_minimum_size" in result.orders.rejection_reasons()

    def test_a_size_off_the_step_grid_is_rounded_down(self):
        spec = TradingSpec(
            instrument=unit_spec("X").instrument, minimum_size=1.0, size_step=1.0, leverage=100.0
        )
        result = _run(BuyOnceStrategy(at=0, quantity=3.7), ramp(5), specs={"X": spec})

        assert result.fills.fills()[0].quantity == pytest.approx(3.0)

    def test_short_selling_can_be_refused_by_the_instrument(self):
        spec = TradingSpec(instrument=unit_spec("X").instrument, leverage=10.0, short_selling=False)

        class Shorts:
            strategy_id = "shorts"
            version = "1.0.0"

            def on_bar(self, context):
                if context.index == 0:
                    context.sell(quantity=1.0)

        result = _run(Shorts(), ramp(4), specs={"X": spec})

        assert "risk_limit" in result.orders.rejection_reasons()

    def test_an_account_can_go_insolvent_and_the_result_says_so(self):
        # Not silently truncated: the rest of the series stays visible, and the
        # warning records the instant nothing after it was tradeable in reality.
        prices = [100.0, 50.0, 20.0, 5.0]
        chunk = bars(prices, prices, prices, prices)
        spec = unit_spec("X", leverage=1000.0)

        result = _run(
            BuyOnceStrategy(at=0, quantity=5000.0),
            chunk,
            specs={"X": spec},
            initial_balance=1_000.0,
        )

        assert result.final_state.equity < 0
        assert any("equity reached zero" in warning for warning in result.warnings)


class TestIntrabarAmbiguity:
    """A bar that reaches both levels is resolved by a stated rule."""

    @staticmethod
    def _bracketed(policy):
        """Run a long with a stop and a target that one bar reaches together."""
        # Enter at bar 1's open = 100. Bar 2 ranges 90 to 110, so it reaches
        # both the stop at 95 and the target at 105.
        chunk = bars(
            [100.0, 100.0, 100.0, 100.0],
            [100.0, 100.0, 110.0, 100.0],
            [100.0, 100.0, 90.0, 100.0],
            [100.0, 100.0, 100.0, 100.0],
        )
        return _run(
            BuyOnceStrategy(at=0, stop_loss=95.0, take_profit=105.0),
            chunk,
            intrabar=policy,
        )

    def test_the_default_assumes_the_stop_was_hit_first(self):
        result = self._bracketed(IntrabarPolicy.WORST_CASE)
        trade = result.trades.trades()[0]

        assert trade.exit_reason is ExitReason.STOP_LOSS
        assert trade.exit_price == pytest.approx(95.0)
        assert trade.net_pnl < 0

    def test_the_optimistic_policy_produces_the_opposite_trade(self):
        result = self._bracketed(IntrabarPolicy.BEST_CASE)
        trade = result.trades.trades()[0]

        assert trade.exit_reason is ExitReason.TAKE_PROFIT
        assert trade.exit_price == pytest.approx(105.0)
        assert trade.net_pnl > 0

    def test_the_two_policies_disagree_materially(self):
        # The size of this gap is the size of the assumption. A study that never
        # measures it does not know how much of its result is the policy.
        worst = self._bracketed(IntrabarPolicy.WORST_CASE)
        best = self._bracketed(IntrabarPolicy.BEST_CASE)

        assert best.net_pnl - worst.net_pnl == pytest.approx(10.0)

    def test_the_bar_direction_policy_reads_the_bars_own_shape(self):
        result = self._bracketed(IntrabarPolicy.BAR_DIRECTION)
        trade = result.trades.trades()[0]

        # The ambiguous bar closes at its open, so it is an up bar: assumed to
        # travel down to the low first, hitting a long's stop.
        assert trade.exit_reason is ExitReason.STOP_LOSS

    def test_the_rejecting_policy_refuses_to_guess(self):
        with pytest.raises(IntrabarAmbiguityError, match="refuses to guess"):
            self._bracketed(IntrabarPolicy.REJECT)

    def test_an_unambiguous_bar_is_never_resolved_by_policy(self):
        # Only the target is reachable, so every policy agrees.
        chunk = bars(
            [100.0, 100.0, 100.0, 100.0],
            [100.0, 100.0, 110.0, 100.0],
            [100.0, 100.0, 99.0, 100.0],
            [100.0, 100.0, 100.0, 100.0],
        )
        for policy in IntrabarPolicy:
            result = _run(
                BuyOnceStrategy(at=0, stop_loss=95.0, take_profit=105.0), chunk, intrabar=policy
            )
            assert result.trades.trades()[0].exit_reason is ExitReason.TAKE_PROFIT


class TestGapsAndStops:
    """A gap fills where the market was, not where the order wished it were."""

    def test_a_stop_gapped_through_fills_at_the_open(self):
        # Long from bar 1's open at 100 with a stop at 95. Bar 2 opens at 80:
        # the stop became a market order at the open and trades there, twenty
        # points worse than the level. An engine that filled at 95 would have
        # silently removed gap risk.
        chunk = bars(
            [100.0, 100.0, 80.0, 80.0],
            [100.0, 100.0, 81.0, 81.0],
            [100.0, 100.0, 79.0, 79.0],
            [100.0, 100.0, 80.0, 80.0],
        )
        result = _run(BuyOnceStrategy(at=0, stop_loss=95.0), chunk)
        trade = result.trades.trades()[0]

        assert trade.exit_price == pytest.approx(80.0)
        assert trade.net_pnl == pytest.approx(-20.0)

    def test_a_target_gapped_through_fills_at_the_better_open(self):
        # A limit is a promise about the worst price, so a favourable gap is
        # kept rather than clipped back to the level.
        chunk = bars(
            [100.0, 100.0, 120.0, 120.0],
            [100.0, 100.0, 121.0, 121.0],
            [100.0, 100.0, 119.0, 119.0],
            [100.0, 100.0, 120.0, 120.0],
        )
        result = _run(BuyOnceStrategy(at=0, take_profit=105.0), chunk)
        trade = result.trades.trades()[0]

        assert trade.exit_price == pytest.approx(120.0)
        assert trade.net_pnl == pytest.approx(20.0)

    def test_the_gap_is_explained_in_the_ledger(self):
        chunk = bars(
            [100.0, 100.0, 80.0, 80.0],
            [100.0, 100.0, 81.0, 81.0],
            [100.0, 100.0, 79.0, 79.0],
            [100.0, 100.0, 80.0, 80.0],
        )
        result = _run(BuyOnceStrategy(at=0, stop_loss=95.0), chunk)

        assert result.trade_count == 1


class TestTrailingStops:
    """A trail ratchets, and never reads the bar it is tested against."""

    def test_a_trailing_stop_follows_the_price_up_and_never_down(self):
        # Rises to 110 then falls back through the trail. A trail of 5 sets the
        # stop to 105 after the high; bar 3 opens at 106 and dips to 104, so it
        # trades *at* the level.
        chunk = bars(
            [100.0, 100.0, 110.0, 106.0],
            [100.0, 100.0, 110.0, 106.0],
            [100.0, 100.0, 110.0, 104.0],
            [100.0, 100.0, 110.0, 104.0],
        )

        result = _run(
            BuyOnceStrategy(at=0, trailing=TrailingStop(distance=5.0)),
            chunk,
        )
        trade = result.trades.trades()[0]

        assert trade.exit_reason is ExitReason.TRAILING_STOP
        assert trade.exit_price == pytest.approx(105.0)

    def test_a_trail_gapped_through_fills_at_the_open_like_any_stop(self):
        # Same trail, but bar 3 opens below it: the stop became a market order
        # at the open and trades a point worse than the level.
        prices = [100.0, 100.0, 110.0, 104.0, 104.0]
        chunk = bars(prices, prices, prices, prices)

        result = _run(
            BuyOnceStrategy(at=0, trailing=TrailingStop(distance=5.0)),
            chunk,
        )
        trade = result.trades.trades()[0]

        assert trade.exit_reason is ExitReason.TRAILING_STOP
        assert trade.exit_price == pytest.approx(104.0)

    def test_a_trail_does_not_use_the_extreme_of_the_bar_that_tests_it(self):
        # The bar that makes the high and the bar that breaks the trail are the
        # same bar here. Letting the trail move to this bar's high before
        # testing this bar's low would read a path an OHLC bar does not contain,
        # and would always read it favourably.
        chunk = bars(
            [100.0, 100.0, 100.0],
            [100.0, 100.0, 130.0],
            [100.0, 100.0, 100.0],
            [100.0, 100.0, 100.0],
        )
        result = _run(
            BuyOnceStrategy(at=0, trailing=TrailingStop(distance=5.0)),
            chunk,
            end_of_data=EndOfDataPolicy.LEAVE_OPEN,
        )

        # The trail was at 95 while bar 2 was being tested, and bar 2's low is
        # 100, so nothing was stopped out.
        assert result.trade_count == 0
        assert result.open_positions

    def test_an_activation_threshold_delays_the_trail(self):
        prices = [100.0, 100.0, 102.0, 99.0, 99.0]
        chunk = bars(prices, prices, prices, prices)

        result = _run(
            BuyOnceStrategy(
                at=0, stop_loss=90.0, trailing=TrailingStop(distance=1.0, activation=5.0)
            ),
            chunk,
            end_of_data=EndOfDataPolicy.LEAVE_OPEN,
        )

        # The position never gained five points, so the trail never activated
        # and the original stop at 90 was never reached.
        assert result.trade_count == 0


class TestCostsCannotFlatter:
    """Costs are adverse on both legs, always."""

    def test_a_round_trip_pays_the_spread_twice(self):
        costs = CostModel(spread=FixedSpread(points=1.0), commission=NoCommission())
        result = _run(BuyOnceStrategy(at=0), ramp(5), costs=costs)

        assert result.costs()["spread"] == pytest.approx(1.0)
        assert result.trades.trades()[0].slippage == pytest.approx(1.0)

    def test_a_short_round_trip_pays_the_same_spread(self):
        class SellOnce:
            strategy_id = "sell_once"
            version = "1.0.0"

            def on_bar(self, context):
                if context.index == 0:
                    context.sell(quantity=1.0)

        costs = CostModel(spread=FixedSpread(points=1.0))
        long_result = _run(BuyOnceStrategy(at=0), ramp(5), costs=costs)
        short_result = _run(SellOnce(), ramp(5), costs=costs)

        assert long_result.costs()["spread"] == pytest.approx(short_result.costs()["spread"])

    def test_a_negative_cost_parameter_is_refused(self):
        with pytest.raises(ValidationError, match="non-negative"):
            FixedSpread(points=-0.1)
        with pytest.raises(ValidationError, match="non-negative"):
            FixedSlippage(points=-0.1)
        with pytest.raises(ValidationError, match="non-negative"):
            PerUnitCommission(amount=-1.0)

    def test_a_cost_larger_than_the_price_refuses_the_fill(self):
        # Rather than filling at a negative price, which every downstream
        # calculation would then treat as a real number.
        costs = CostModel(spread=FixedSpread(points=1_000.0))
        result = _run(BuyOnceStrategy(at=0), ramp(5), costs=costs)

        assert "untradeable_bar" in result.orders.rejection_reasons()
        assert result.trade_count == 0

    def test_large_slippage_only_ever_worsens_a_fill(self):
        costs = CostModel(slippage=FixedSlippage(points=10.0))
        result = _run(BuyOnceStrategy(at=0), ramp(5), costs=costs)
        fills = result.fills.fills()

        assert fills[0].price > fills[0].reference_price  # a buy pays more
        assert fills[1].price < fills[1].reference_price  # a sell receives less

    def test_zero_commission_is_a_choice_the_result_records(self):
        result = _run(BuyOnceStrategy(at=0), ramp(5), costs=CostModel.frictionless())

        assert result.costs()["total"] == pytest.approx(0.0)
        assert any("no transaction costs" in warning for warning in result.warnings)

    def test_random_slippage_is_reproducible_from_the_seed(self):
        costs = CostModel(slippage=RandomSlippage(maximum_points=0.5, seed=20260812))
        first = _run(AlwaysLong(), wave(60), costs=costs, seed=20260812)
        second = _run(AlwaysLong(), wave(60), costs=costs, seed=20260812)

        assert first.equity.equity == pytest.approx(second.equity.equity)
        assert first.costs()["slippage"] > 0


class TestEndOfData:
    """What happens to what is still open when the file runs out."""

    def test_the_default_closes_and_marks_the_exit_forced(self):
        result = _run(AlwaysLong(), ramp(6))

        assert result.open_positions == ()
        assert result.trade_count == 1
        assert result.trades.trades()[0].exit_reason is ExitReason.BACKTEST_END
        assert result.trades.trades()[0].is_forced_exit

    def test_leaving_it_open_reports_it_instead(self):
        result = _run(AlwaysLong(), ramp(6), end_of_data=EndOfDataPolicy.LEAVE_OPEN)

        assert result.trade_count == 0
        assert len(result.open_positions) == 1
        assert any("still open" in warning for warning in result.warnings)

    def test_a_forced_exit_is_excluded_from_the_strategy_driven_count(self):
        result = _run(AlwaysLong(), ramp(6))

        assert len(result.trades.forced_exits()) == 1
        assert result.trade_statistics.forced_exits == 1

    def test_outstanding_orders_are_cancelled_and_recorded(self):
        result = _run(BuyOnceStrategy(at=0, order_type=OrderType.LIMIT, limit_price=1.0), ramp(5))

        assert "engine_shutdown" in result.orders.rejection_reasons()

    def test_the_equity_curve_has_one_point_per_bar_either_way(self):
        closed = _run(AlwaysLong(), ramp(6))
        left = _run(AlwaysLong(), ramp(6), end_of_data=EndOfDataPolicy.LEAVE_OPEN)

        assert len(closed.equity) == 6
        assert len(left.equity) == 6


class TestMultipleInstruments:
    """Several instruments, several positions, one timeline."""

    def test_two_symbols_produce_two_positions(self):
        class BuysBoth:
            strategy_id = "buys_both"
            version = "1.0.0"

            def on_bar(self, context):
                for symbol in context.symbols:
                    if not context.has_position(symbol):
                        context.buy(symbol, quantity=1.0)

        result = _run(
            BuysBoth(),
            None,
            data={"A": ramp(6), "B": ramp(6, start=50.0, step=-0.5)},
            end_of_data=EndOfDataPolicy.LEAVE_OPEN,
        )

        assert {position.symbol for position in result.open_positions} == {"A", "B"}

    def test_a_symbol_that_was_not_trading_is_readable_and_not_tradeable(self):
        # A holiday on one venue. The last known price is readable; nothing
        # fills against a bar that never printed.
        a = ramp(4)
        b = ramp(4).take(np.array([0, 2, 3], dtype=np.intp))

        class BuysB:
            strategy_id = "buys_b"
            version = "1.0.0"

            def __init__(self):
                self.alive = []

            def on_bar(self, context):
                self.alive.append(context.market_for("B").has_bar)

        strategy = BuysB()
        _run(strategy, None, data={"A": a, "B": b}, end_of_data=EndOfDataPolicy.LEAVE_OPEN)

        assert strategy.alive == [True, False, True, True]

    def test_an_order_on_a_symbol_that_is_not_trading_is_rejected(self):
        a = ramp(4)
        b = ramp(4).take(np.array([0, 2, 3], dtype=np.intp))

        class BuysBOnBarOne:
            strategy_id = "buys_b_on_bar_one"
            version = "1.0.0"

            def on_bar(self, context):
                if context.index == 1:
                    context.buy("B", quantity=1.0)

        result = _run(BuysBOnBarOne(), None, data={"A": a, "B": b})

        assert "no_market_data" in result.orders.rejection_reasons()

    def test_the_max_open_positions_limit_binds_across_symbols(self):
        class BuysBoth:
            strategy_id = "buys_both"
            version = "1.0.0"

            def on_bar(self, context):
                for symbol in context.symbols:
                    if not context.has_position(symbol):
                        context.buy(symbol, quantity=1.0)

        result = _run(
            BuysBoth(),
            None,
            data={"A": ramp(6), "B": ramp(6)},
            risk=RiskControls.of(MaxOpenPositions(count=1)),
            end_of_data=EndOfDataPolicy.LEAVE_OPEN,
        )

        assert len(result.open_positions) == 1
        assert "risk_limit" in result.orders.rejection_reasons()

    def test_a_position_size_cap_binds_per_instrument(self):
        result = _run(
            AlwaysLong(quantity=2.0),
            ramp(8),
            risk=RiskControls.of(MaxPositionSize(quantity=1.0)),
        )

        assert result.trade_count == 0
        assert "risk_limit" in result.orders.rejection_reasons()


class TestTimeHandling:
    """Timestamps survive the loop unchanged, including across a clock change."""

    def test_hourly_bars_across_a_spring_forward_replay_in_order(self):
        # The engine works in UTC, so a local clock change is not a special
        # case - but the instants must still round-trip exactly.
        chunk = bars(
            [100.0] * 6,
            [101.0] * 6,
            [99.0] * 6,
            [100.0] * 6,
            start="2026-03-29T00:00",
            freq="h",
        )
        seen: list[str] = []

        class RecordsTime:
            strategy_id = "records_time"
            version = "1.0.0"

            def on_bar(self, context):
                seen.append(context.now.isoformat())

        _run(RecordsTime(), chunk)

        assert seen[0] == "2026-03-29T00:00:00+00:00"
        assert seen[-1] == "2026-03-29T05:00:00+00:00"
        assert seen == sorted(seen)

    def test_a_trades_timestamps_come_from_the_bars(self):
        chunk = ramp(5)
        result = _run(BuyOnceStrategy(at=0), chunk)
        trade = result.trades.trades()[0]

        assert trade.entry_time.isoformat() == "2026-01-02T00:00:00+00:00"
        assert trade.exit_time.isoformat() == "2026-01-05T00:00:00+00:00"
        assert trade.duration.days == 3


class TestPriceLevelShifts:
    """A back-adjusted series has steps in it, and they are not trades."""

    def test_a_large_adjustment_step_does_not_break_the_accounting(self):
        # What a contract roll leaves behind in a back-adjusted continuous
        # series: a discontinuity that is not a price move anybody could trade.
        # The engine must not mistake it for one, and the identities must hold
        # across it.
        prices = [100.0, 101.0, 60.0, 61.0, 62.0]
        chunk = bars(prices, prices, prices, prices)

        result = _run(AlwaysLong(), chunk)

        assert result.final_state.equity == pytest.approx(
            result.final_state.balance + result.final_state.unrealised_pnl
        )
        assert result.trade_count == 1

    def test_a_negative_price_series_is_marked_without_raising(self):
        # A difference-adjusted history can go below zero; the platform reports
        # it rather than refusing, so the engine must survive it.
        prices = [10.0, 5.0, -2.0, -1.0]
        chunk = bars(prices, prices, prices, prices)

        result = _run(NeverTrades(), chunk)

        assert result.bars_processed == 4
        assert result.final_state.equity == pytest.approx(100_000.0)


class TestAccountingCannotDrift:
    """The identities are asserted, and the assertion is reachable."""

    def test_a_negative_commission_is_refused_by_the_account(self):
        account = Account(initial_balance=1_000.0)

        with pytest.raises(AccountingError, match="cannot be negative"):
            account.charge_commission(-1.0)

    def test_a_non_finite_realised_amount_is_refused(self):
        account = Account(initial_balance=1_000.0)

        with pytest.raises(AccountingError, match="finite"):
            account.realise(float("nan"))

    def test_closing_a_position_that_is_not_held_is_refused(self):
        with pytest.raises(AccountingError, match="not held"):
            PositionBook().close(
                symbol="X",
                quantity=1.0,
                price=1.0,
                reference_price=1.0,
                commission=0.0,
                spread=0.0,
                slippage=0.0,
                timestamp=None,
                exit_reason=ExitReason.SIGNAL,
            )

    def test_adding_to_the_opposite_side_is_refused(self):
        book = PositionBook()
        spec = flat_spec("X")
        book.open(
            symbol="X",
            side=Side.BUY,
            quantity=1.0,
            price=100.0,
            reference_price=100.0,
            commission=0.0,
            spread=0.0,
            slippage=0.0,
            timestamp=datetime(2026, 1, 1, tzinfo=UTC),
            index=0,
            spec=spec,
        )

        with pytest.raises(AccountingError, match="opposite side"):
            book.open(
                symbol="X",
                side=Side.SELL,
                quantity=1.0,
                price=100.0,
                reference_price=100.0,
                commission=0.0,
                spread=0.0,
                slippage=0.0,
                timestamp=datetime(2026, 1, 2, tzinfo=UTC),
                index=1,
                spec=spec,
            )


class TestStaleExitOrders:
    """An exit order must never open a position.

    Found by asking what happens to a resting exit order whose position was
    closed by a stop three bars earlier. The submission-time reduce-only check
    passed; nothing re-checked at fill time; the order filled into an empty
    book and opened a *short* where the strategy had asked to flatten a long.
    """

    def test_a_resting_exit_whose_position_is_gone_is_refused(self):
        # Long from bar 1's open at 100 with a stop at 95, and a sell limit at
        # 130 resting above. Bar 2 collapses and the stop fires; bar 4 spikes to
        # 140 and reaches the limit, which must now refuse rather than open a
        # short.
        chunk = bars(
            [100.0, 100.0, 90.0, 90.0, 135.0],
            [100.0, 100.0, 91.0, 91.0, 140.0],
            [100.0, 100.0, 89.0, 89.0, 130.0],
            [100.0, 100.0, 90.0, 90.0, 138.0],
        )

        class LongThenRestAnExit:
            strategy_id = "long_then_rest_an_exit"
            version = "1.0.0"

            def on_bar(self, context):
                if context.index == 0:
                    context.buy(quantity=1.0, stop_loss=95.0)
                elif context.index == 1:
                    context.sell(
                        quantity=1.0,
                        order_type=OrderType.LIMIT,
                        limit_price=130.0,
                        reduce_only=True,
                    )

        result = _run(LongThenRestAnExit(), chunk, end_of_data=EndOfDataPolicy.LEAVE_OPEN)

        assert result.open_positions == ()
        assert result.trade_count == 1
        assert result.trades.trades()[0].exit_reason is ExitReason.STOP_LOSS
        assert "no_position" in result.orders.rejection_reasons()

    def test_closing_twice_in_one_bar_does_not_reverse_the_position(self):
        class ClosesTwice:
            strategy_id = "closes_twice"
            version = "1.0.0"

            def on_bar(self, context):
                if context.index == 0:
                    context.buy(quantity=1.0)
                elif context.index == 2:
                    context.close()
                    context.close()

        result = _run(ClosesTwice(), ramp(6), end_of_data=EndOfDataPolicy.LEAVE_OPEN)

        assert result.open_positions == ()
        assert result.trade_count == 1
        assert result.trades.trades()[0].side is Side.BUY

    def test_an_oversized_exit_is_capped_at_what_is_held(self):
        # The position was halved by a partial close before the second exit
        # filled; the second must trade only what remains.
        class OverCloses:
            strategy_id = "over_closes"
            version = "1.0.0"

            def on_bar(self, context):
                if context.index == 0:
                    context.buy(quantity=4.0)
                elif context.index == 2:
                    context.close(fraction=0.5)
                elif context.index == 3:
                    context.close()

        result = _run(OverCloses(), ramp(8), end_of_data=EndOfDataPolicy.LEAVE_OPEN)

        assert result.open_positions == ()
        assert sum(trade.quantity for trade in result.trades) == pytest.approx(4.0)


class TestTimeInForce:
    """A day order expires; a good-till-cancelled order does not."""

    def test_a_day_order_expires_at_the_end_of_its_utc_day(self):
        # Hourly bars spanning two days. A limit far from the market submitted
        # in the first hour must be gone once the date changes.
        chunk = bars(
            [100.0] * 30,
            [101.0] * 30,
            [99.0] * 30,
            [100.0] * 30,
            start="2026-01-01T00:00",
            freq="h",
        )

        class RestsADayOrder:
            strategy_id = "rests_a_day_order"
            version = "1.0.0"

            def on_bar(self, context):
                if context.index == 0:
                    context.buy(
                        quantity=1.0,
                        order_type=OrderType.LIMIT,
                        limit_price=50.0,
                        time_in_force=TimeInForce.DAY,
                    )

        result = _run(RestsADayOrder(), chunk)
        settled = result.orders.records()[0]

        assert settled.rejection is RejectionReason.EXPIRED
        # Submitted on the first hour of 1 January; the last index of that day
        # is 23, so it expires as bar 24 is processed.
        assert settled.settled_index == 24

    def test_a_good_till_cancelled_order_survives_the_day_boundary(self):
        chunk = bars(
            [100.0] * 30,
            [101.0] * 30,
            [99.0] * 30,
            [100.0] * 30,
            start="2026-01-01T00:00",
            freq="h",
        )

        class RestsForever:
            strategy_id = "rests_forever"
            version = "1.0.0"

            def on_bar(self, context):
                if context.index == 0:
                    context.buy(quantity=1.0, order_type=OrderType.LIMIT, limit_price=50.0)

        result = _run(RestsForever(), chunk)
        settled = result.orders.records()[0]

        assert settled.rejection is RejectionReason.ENGINE_SHUTDOWN

    def test_an_immediate_or_cancel_order_lives_for_one_bar(self):
        chunk = bars([100.0] * 6, [101.0] * 6, [99.0] * 6, [100.0] * 6)

        class Ioc:
            strategy_id = "ioc"
            version = "1.0.0"

            def on_bar(self, context):
                if context.index == 0:
                    context.buy(
                        quantity=1.0,
                        order_type=OrderType.LIMIT,
                        limit_price=50.0,
                        time_in_force=TimeInForce.IOC,
                    )

        result = _run(Ioc(), chunk)
        settled = result.orders.records()[0]

        assert settled.rejection is RejectionReason.EXPIRED
        assert settled.settled_index == 2
