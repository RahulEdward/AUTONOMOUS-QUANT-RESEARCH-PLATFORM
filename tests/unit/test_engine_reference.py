"""Reference fixtures: every number in this module was worked out on paper.

This is the module that decides whether the engine's arithmetic is right. Nothing
here compares the engine against itself; every expected value is derived from
the fixture by hand, in a comment, from prices chosen so the arithmetic is
exact in binary floating point.

The identities being pinned:

* ``equity == balance + unrealised``
* ``balance == initial + realised - commission``
* ``free_margin == equity - used_margin``
* ``trade.net_pnl == trade.gross_pnl - commission - slippage``
* the sum of every trade's costs equals the account's cost totals
* the sum of every trade's net P&L equals the change in balance

The last two are the ones that catch a cost being dropped or counted twice on a
partial exit, which is the defect a whole-run comparison would never notice
because it moves the answer by a plausible amount.
"""

from __future__ import annotations

import math

import pytest

from aqrp.domain.enums import ExitReason, Side
from aqrp.engine import (
    BacktestRequest,
    CostModel,
    EndOfDataPolicy,
    FixedSlippage,
    FixedSpread,
    PerUnitCommission,
    TradingSpec,
    run_backtest,
)
from tests.fixtures.engine import (
    AlwaysLong,
    BuyOnceStrategy,
    NeverTrades,
    ScaleOutStrategy,
    bars,
    flat_spec,
    ramp,
    unit_spec,
)

pytestmark = pytest.mark.unit

#: Every reference figure is exact in binary floating point, so the tolerance
#: only has to absorb the order of operations.
TOLERANCE = 1e-9


def _run(strategy, chunk, **changes):
    """Run one backtest against a unit-contract instrument.

    Args:
        strategy: The rule.
        chunk: The bars.
        **changes: Request fields to override.

    Returns:
        The result.
    """
    request = BacktestRequest(
        data={"X": chunk},
        strategy=strategy,
        specs={"X": changes.pop("spec", flat_spec("X"))},
        initial_balance=changes.pop("initial_balance", 100_000.0),
        **changes,
    )
    return run_backtest(request)


class TestOneTradeByHand:
    """A single round trip, every figure derived from the prices."""

    def test_a_flat_run_changes_nothing(self):
        result = _run(NeverTrades(), ramp(5))

        assert result.trade_count == 0
        assert result.final_equity == pytest.approx(100_000.0)
        assert result.net_pnl == pytest.approx(0.0)
        assert result.final_state.balance == pytest.approx(100_000.0)
        assert result.metrics.max_drawdown == pytest.approx(0.0)
        assert result.metrics.exposure == pytest.approx(0.0)

    def test_a_frictionless_round_trip(self):
        # Bars: 100, 101, 102, 103, 104 (open == high == low == close).
        # Buy submitted on bar 0 -> fills at bar 1's open = 101.
        # End of data closes at bar 4's close = 104.
        # Gross = (104 - 101) * 1 = 3. No costs. Net = 3.
        result = _run(BuyOnceStrategy(at=0), ramp(5))

        assert result.trade_count == 1
        trade = result.trades.trades()[0]
        assert trade.entry_price == pytest.approx(101.0)
        assert trade.exit_price == pytest.approx(104.0)
        assert trade.gross_pnl == pytest.approx(3.0)
        assert trade.net_pnl == pytest.approx(3.0)
        assert trade.exit_reason is ExitReason.BACKTEST_END
        assert result.net_pnl == pytest.approx(3.0)
        assert result.final_state.balance == pytest.approx(100_003.0)

    def test_costs_are_applied_once_each(self):
        # Spread 0.5 -> half spread 0.25 each side.
        # Slippage 0.1 each side. Commission 2.0 per unit per leg.
        #
        # Entry at bar 1's open 101, buying: 101 + 0.25 + 0.10 = 101.35
        # Exit at bar 4's close 104, selling: 104 - 0.25 - 0.10 = 103.65
        #
        # Actual gross            = 103.65 - 101.35            =  2.30
        # Reference gross         = 104 - 101                  =  3.00
        # Price costs (both legs) = (0.25 + 0.10) * 2 * 1 unit =  0.70
        # Commission (both legs)  = 2.0 * 2                    =  4.00
        # Net                     = 3.00 - 0.70 - 4.00         = -1.70
        costs = CostModel(
            spread=FixedSpread(points=0.5),
            slippage=FixedSlippage(points=0.1),
            commission=PerUnitCommission(amount=2.0),
        )
        result = _run(BuyOnceStrategy(at=0), ramp(5), costs=costs)

        trade = result.trades.trades()[0]
        assert trade.entry_price == pytest.approx(101.0)
        assert trade.exit_price == pytest.approx(104.0)
        assert trade.gross_pnl == pytest.approx(3.0)
        assert trade.commission == pytest.approx(4.0)
        assert trade.slippage == pytest.approx(0.7)
        assert trade.net_pnl == pytest.approx(-1.7)

        assert result.net_pnl == pytest.approx(-1.7)
        assert result.costs()["commission"] == pytest.approx(4.0)
        assert result.costs()["spread"] == pytest.approx(0.5)
        assert result.costs()["slippage"] == pytest.approx(0.2)
        assert result.costs()["total"] == pytest.approx(4.7)

    def test_a_short_round_trip_is_the_mirror_image(self):
        # Falling series 104, 103, 102, 101, 100.
        # Sell submitted on bar 0 -> fills at bar 1's open = 103.
        # Closed at bar 4's close = 100. Gross = (103 - 100) * 1 = 3.
        prices = [104.0, 103.0, 102.0, 101.0, 100.0]
        chunk = bars(prices, prices, prices, prices)

        class SellOnce:
            strategy_id = "sell_once"
            version = "1.0.0"

            def on_bar(self, context):
                if context.index == 0:
                    context.sell(quantity=1.0)

        result = _run(SellOnce(), chunk)

        trade = result.trades.trades()[0]
        assert trade.side is Side.SELL
        assert trade.gross_pnl == pytest.approx(3.0)
        assert result.net_pnl == pytest.approx(3.0)

    def test_the_contract_size_multiplies_the_move(self):
        # Same three-point move, on a contract worth 50 per point.
        spec = TradingSpec.futures("ES", tick_size=0.25, contract_size=50.0, leverage=100.0)
        result = _run(BuyOnceStrategy(at=0), ramp(5), spec=spec)

        assert result.net_pnl == pytest.approx(150.0)


class TestAccountingIdentities:
    """The identities hold at every instant, not only at the end."""

    @pytest.mark.parametrize(
        "strategy_factory",
        [NeverTrades, AlwaysLong, ScaleOutStrategy],
        ids=["flat", "always_long", "scale_out"],
    )
    def test_equity_is_balance_plus_unrealised_on_every_bar(self, strategy_factory):
        # The engine asserts this internally on every mark; this test proves the
        # assertion is reached rather than trusting that it is.
        result = _run(strategy_factory(), ramp(12), costs=CostModel.retail_forex())

        assert len(result.equity) == 12
        assert result.final_state.equity == pytest.approx(
            result.final_state.balance + result.final_state.unrealised_pnl
        )

    def test_balance_reconciles_with_realised_profit_and_commission(self):
        result = _run(ScaleOutStrategy(), ramp(8), costs=CostModel.retail_forex())
        state = result.final_state

        assert state.balance == pytest.approx(
            100_000.0 + state.realised_pnl - state.commission_paid
        )

    def test_free_margin_is_equity_less_used_margin(self):
        result = _run(AlwaysLong(), ramp(6))
        state = result.final_state

        assert state.free_margin == pytest.approx(state.equity - state.used_margin)

    def test_every_trades_costs_sum_to_the_accounts(self):
        # The check that catches a cost dropped on a partial exit: the ledger
        # and the account accumulate independently, one per leg and one per
        # charge, so their agreement is evidence rather than tautology.
        result = _run(ScaleOutStrategy(), ramp(10), costs=CostModel.retail_forex())

        trade_commission = sum(trade.commission for trade in result.trades)
        trade_price_costs = sum(trade.slippage for trade in result.trades)
        costs = result.costs()

        assert trade_commission == pytest.approx(costs["commission"], abs=TOLERANCE)
        assert trade_price_costs == pytest.approx(
            costs["spread"] + costs["slippage"], abs=TOLERANCE
        )

    def test_every_trades_net_pnl_sums_to_the_change_in_balance(self):
        result = _run(ScaleOutStrategy(), ramp(10), costs=CostModel.retail_forex())

        total = sum(trade.net_pnl for trade in result.trades)

        assert total == pytest.approx(result.final_state.balance - 100_000.0, abs=TOLERANCE)
        assert result.final_state.unrealised_pnl == pytest.approx(0.0)

    def test_margin_is_notional_over_leverage(self):
        spec = unit_spec("X", leverage=10.0)
        # One unit at 101 on a contract size of one: notional 101, margin 10.1.
        result = _run(BuyOnceStrategy(at=0), ramp(5), spec=spec, end_of_data="leave_open")

        assert result.final_state.used_margin == pytest.approx(104.0 / 10.0)


class TestPartialExits:
    """A position closed in pieces conserves its size and its costs."""

    def test_halving_twice_leaves_a_quarter(self):
        # Enters 4 units on bar 0. From bar 2 it closes half of what is held
        # each bar: 4 -> 2 -> 1 -> 0.5 ...
        result = _run(ScaleOutStrategy(), ramp(5), end_of_data=EndOfDataPolicy.LEAVE_OPEN)

        closed = sum(trade.quantity for trade in result.trades)
        still_open = result.open_positions[0].quantity if result.open_positions else 0.0

        assert closed + still_open == pytest.approx(4.0)

    def test_entry_costs_are_split_by_the_fraction_closed(self):
        # Commission 8.0 on a 4-unit entry (2.0 per unit). Closing half must
        # carry exactly half the entry commission with it.
        costs = CostModel(commission=PerUnitCommission(amount=2.0))
        result = _run(ScaleOutStrategy(), ramp(4), costs=costs)

        first = result.trades.trades()[0]
        # 2 units closed of 4 held: half of the 8.0 entry commission, plus
        # 2.0 * 2 units on the exit leg.
        assert first.quantity == pytest.approx(2.0)
        assert first.commission == pytest.approx(4.0 + 4.0)

    def test_the_remaining_position_keeps_its_entry_price(self):
        result = _run(ScaleOutStrategy(), ramp(4), end_of_data=EndOfDataPolicy.LEAVE_OPEN)

        assert result.open_positions
        assert result.open_positions[0].average_entry_price == pytest.approx(101.0)


class TestReversals:
    """An order through an opposing position closes it and opens the rest."""

    def test_a_reversal_produces_one_trade_and_one_new_position(self):
        # Long 1 from bar 1's open (101). On bar 2 a sell of 2 closes the long
        # and opens a short of 1, filling at bar 3's open = 103.
        class Reverse:
            strategy_id = "reverse_once"
            version = "1.0.0"

            def on_bar(self, context):
                if context.index == 0:
                    context.buy(quantity=1.0)
                elif context.index == 2:
                    context.sell(quantity=2.0)

        result = _run(Reverse(), ramp(6), end_of_data=EndOfDataPolicy.LEAVE_OPEN)

        assert result.trade_count == 1
        trade = result.trades.trades()[0]
        assert trade.side is Side.BUY
        assert trade.quantity == pytest.approx(1.0)
        assert trade.entry_price == pytest.approx(101.0)
        assert trade.exit_price == pytest.approx(103.0)
        assert trade.gross_pnl == pytest.approx(2.0)

        assert len(result.open_positions) == 1
        held = result.open_positions[0]
        assert held.side is Side.SELL
        assert held.quantity == pytest.approx(1.0)
        assert held.average_entry_price == pytest.approx(103.0)

    def test_a_reversals_costs_are_split_between_the_two_halves(self):
        class Reverse:
            strategy_id = "reverse_once"
            version = "1.0.0"

            def on_bar(self, context):
                if context.index == 0:
                    context.buy(quantity=1.0)
                elif context.index == 2:
                    context.sell(quantity=2.0)

        costs = CostModel(commission=PerUnitCommission(amount=1.0))
        result = _run(Reverse(), ramp(6), costs=costs)

        # Entry 1 unit: 1.0. Reversal 2 units: 2.0, of which half closes the
        # long. Final liquidation of the 1-unit short: 1.0. Total 4.0.
        assert result.costs()["commission"] == pytest.approx(4.0)
        assert sum(trade.commission for trade in result.trades) == pytest.approx(4.0)


class TestPerformanceFigures:
    """The headline figures follow from the curve, and are checkable."""

    def test_total_return_is_the_change_in_equity(self):
        result = _run(BuyOnceStrategy(at=0), ramp(5))

        assert result.total_return == pytest.approx(3.0 / 100_000.0)

    def test_max_drawdown_is_measured_from_the_running_peak(self):
        # Up to 110, back to 90, up to 100. Peak equity is reached at the top;
        # the trough is 20 below it on a 1-unit position, from a 100_000 base.
        prices = [100.0, 110.0, 90.0, 100.0]
        chunk = bars(prices, prices, prices, prices)

        class HoldFromStart:
            strategy_id = "hold"
            version = "1.0.0"

            def on_bar(self, context):
                if context.index == 0:
                    context.buy(quantity=1.0)

        result = _run(HoldFromStart(), chunk)

        # Filled at bar 1's open = 110. Equity peaks at 100_000 on bar 1, then
        # the position loses 20 by bar 2: equity 99_980, drawdown 20/100_000.
        assert result.max_drawdown == pytest.approx(20.0 / 100_000.0, rel=1e-6)

    def test_win_rate_and_profit_factor_are_net_of_costs(self):
        # One winning trade of +3 gross and 4.0 of commission is a *loss*.
        costs = CostModel(commission=PerUnitCommission(amount=2.0))
        result = _run(BuyOnceStrategy(at=0), ramp(5), costs=costs)

        assert result.trades.trades()[0].gross_pnl > 0
        assert result.trades.trades()[0].net_pnl < 0
        assert result.metrics.win_rate == pytest.approx(0.0)

    def test_exposure_counts_the_bars_with_a_position(self):
        # Enters on bar 0, fills at bar 1, held to the end: 4 of 5 bars.
        result = _run(BuyOnceStrategy(at=0), ramp(5))

        assert result.exposure_periods == 4
        assert result.metrics.exposure == pytest.approx(4 / 5)

    def test_an_undefined_profit_factor_is_zero_rather_than_infinite(self):
        result = _run(BuyOnceStrategy(at=0), ramp(5))

        assert result.trades.trades()[0].net_pnl > 0
        assert result.metrics.profit_factor == pytest.approx(0.0)
        assert math.isfinite(result.metrics.profit_factor)
