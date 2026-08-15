"""Reference fixtures: seventeen cases whose every figure is derived by hand.

Each test states the arithmetic in a comment before asserting it, and the
arithmetic is worked from the fixture's prices rather than from a run of the
code. That is the whole value of the file: a reference test whose expected value
came out of the model under test proves only that the model is consistent with
itself, which it would be if every sign were inverted.

The seventeen are the ones Module 014's charter names, in its order.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from aqrp.domain.enums import OrderType, Side, TimeInForce
from aqrp.engine.costs import (
    FixedSlippage,
    FixedSpread,
    NoCommission,
    PercentageCommission,
    PercentageSlippage,
    PerUnitCommission,
)
from aqrp.engine.enums import RejectionReason
from aqrp.engine.execution import ImmediateExecutionModel
from aqrp.execution import (
    DEFAULT_REMAINDER_POLICIES,
    CommissionTier,
    DurationLatency,
    ExecutionReason,
    FeeKind,
    FixedBarLatency,
    GapPolicy,
    LinearImpact,
    MinimumCommission,
    OrderStream,
    ParticipationLimit,
    PerUnitFee,
    QuotedSpread,
    ReferenceExecutionModel,
    RemainderPolicy,
    SessionSpread,
    SpreadWindow,
    StochasticSlippage,
    SymbolCommission,
    TieredCommission,
    TransactionCostModel,
    recost,
)
from aqrp.execution.fees import FeeSchedule
from aqrp.execution.slippage import CompositeSlippage
from tests.fixtures.execution import COUNTING_SPEC, ES_SPEC, bar, context, order, recorded

pytestmark = pytest.mark.unit


class TestOneZeroCostMarketOrder:
    """1. A market order with no costs fills at the reference price exactly."""

    def test_the_fill_price_is_the_reference_price(self):
        costs = TransactionCostModel.frictionless()

        breakdown = costs.breakdown(
            reference_price=100.0, quantity=10.0, side=Side.BUY, spec=COUNTING_SPEC
        )

        # No spread, no slippage, no impact: 100.00 in, 100.00 out.
        assert breakdown.reference_price == 100.0
        assert breakdown.executable_price == 100.0
        assert breakdown.fill_price == 100.0
        assert breakdown.total_cost == 0.0
        # A buy of 10 at 100 with contract size 1 costs 1,000 of cash.
        assert breakdown.net_execution_value == pytest.approx(-1_000.0)

    def test_the_execution_model_fills_at_the_bars_open(self):
        result = ReferenceExecutionModel().match(order(quantity=10.0), context(bar(open=100.0)))

        assert result.quantity == 10.0
        assert result.reference_price == 100.0
        assert result.note == str(ExecutionReason.MARKET_OPEN)


class TestTwoFixedSpread:
    """2. A fixed spread costs half on each side, so a round trip costs one."""

    def test_a_buy_pays_half_the_spread_above_the_reference(self):
        costs = TransactionCostModel(spread=FixedSpread(points=0.02))

        breakdown = costs.breakdown(
            reference_price=100.0, quantity=10.0, side=Side.BUY, spec=COUNTING_SPEC
        )

        # Full spread 0.02 -> half 0.01. Buy fills at 100 + 0.01 = 100.01.
        # Cost: 0.01 * 10 * 1 = 0.10.
        assert breakdown.half_spread == pytest.approx(0.01)
        assert breakdown.fill_price == pytest.approx(100.01)
        assert breakdown.spread_cost == pytest.approx(0.10)

    def test_a_sell_pays_half_the_spread_below_the_reference(self):
        costs = TransactionCostModel(spread=FixedSpread(points=0.02))

        breakdown = costs.breakdown(
            reference_price=100.0, quantity=10.0, side=Side.SELL, spec=COUNTING_SPEC
        )

        # Sell fills at 100 - 0.01 = 99.99, and the cost is the same magnitude.
        assert breakdown.fill_price == pytest.approx(99.99)
        assert breakdown.spread_cost == pytest.approx(0.10)

    def test_a_round_trip_costs_exactly_one_full_spread(self):
        costs = TransactionCostModel(spread=FixedSpread(points=0.02))

        entry = costs.breakdown(
            reference_price=100.0, quantity=10.0, side=Side.BUY, spec=COUNTING_SPEC
        )
        exit_ = costs.breakdown(
            reference_price=100.0, quantity=10.0, side=Side.SELL, spec=COUNTING_SPEC
        )

        # 0.10 + 0.10 = 0.20 = one full spread on ten units.
        assert entry.spread_cost + exit_.spread_cost == pytest.approx(0.20)
        assert entry.spread_cost + exit_.spread_cost == pytest.approx(0.02 * 10.0)


class TestThreeFixedSlippage:
    """3. Fixed slippage moves the fill further from the reference, adversely."""

    def test_slippage_is_applied_after_the_spread_and_always_against_the_trade(self):
        costs = TransactionCostModel(
            spread=FixedSpread(points=0.02), slippage=FixedSlippage(points=0.03)
        )

        buy = costs.breakdown(
            reference_price=100.0, quantity=10.0, side=Side.BUY, spec=COUNTING_SPEC
        )
        sell = costs.breakdown(
            reference_price=100.0, quantity=10.0, side=Side.SELL, spec=COUNTING_SPEC
        )

        # Buy:  executable 100 + 0.01 = 100.01, fill 100.01 + 0.03 = 100.04.
        # Sell: executable 100 - 0.01 =  99.99, fill  99.99 - 0.03 =  99.96.
        assert buy.executable_price == pytest.approx(100.01)
        assert buy.fill_price == pytest.approx(100.04)
        assert sell.fill_price == pytest.approx(99.96)
        # Slippage cost: 0.03 * 10 * 1 = 0.30, both directions.
        assert buy.slippage_cost == pytest.approx(0.30)
        assert sell.slippage_cost == pytest.approx(0.30)


class TestFourPercentageSlippage:
    """4. Percentage slippage scales with the price."""

    def test_the_move_is_basis_points_of_the_reference_price(self):
        costs = TransactionCostModel(slippage=PercentageSlippage(basis_points=2.0))

        cheap = costs.breakdown(
            reference_price=100.0, quantity=1.0, side=Side.BUY, spec=COUNTING_SPEC
        )
        dear = costs.breakdown(
            reference_price=400.0, quantity=1.0, side=Side.BUY, spec=COUNTING_SPEC
        )

        # 2 bps of 100 = 100 * 0.0002 = 0.02; of 400 = 0.08. Four times the
        # price, four times the slippage.
        assert cheap.slippage_points == pytest.approx(0.02)
        assert dear.slippage_points == pytest.approx(0.08)
        assert dear.slippage_points == pytest.approx(4.0 * cheap.slippage_points)


class TestFiveCommissionPerUnit:
    """5. A per-unit commission charges per contract, not per unit of underlying."""

    def test_the_charge_is_the_rate_times_the_quantity(self):
        costs = TransactionCostModel(commission=PerUnitCommission(amount=2.10))

        breakdown = costs.breakdown(
            reference_price=5_000.0, quantity=3.0, side=Side.BUY, spec=ES_SPEC
        )

        # 2.10 per contract * 3 contracts = 6.30. The contract size of 50 does
        # not enter: the charge is per contract, not per index point.
        assert breakdown.commission == pytest.approx(6.30)
        assert breakdown.total_cost == pytest.approx(6.30)


class TestSixPercentageCommission:
    """6. A percentage commission charges on notional, contract size included."""

    def test_the_charge_is_basis_points_of_the_traded_notional(self):
        costs = TransactionCostModel(commission=PercentageCommission(basis_points=10.0))

        breakdown = costs.breakdown(
            reference_price=100.0, quantity=2.0, side=Side.BUY, spec=COUNTING_SPEC
        )

        # Notional 100 * 2 * 1 = 200. 10 bps of 200 = 200 * 0.001 = 0.20.
        assert breakdown.commission == pytest.approx(0.20)

    def test_the_contract_size_multiplies_the_notional(self):
        costs = TransactionCostModel(commission=PercentageCommission(basis_points=1.0))

        breakdown = costs.breakdown(
            reference_price=5_000.0, quantity=2.0, side=Side.BUY, spec=ES_SPEC
        )

        # Notional 5,000 * 2 * 50 = 500,000. 1 bp = 500,000 * 0.0001 = 50.00.
        assert breakdown.commission == pytest.approx(50.0)


class TestSevenMinimumCommission:
    """7. A floor applies to any model, and never to an order that did not trade."""

    def test_a_small_order_pays_the_floor_and_a_large_one_pays_the_rate(self):
        costs = TransactionCostModel(
            commission=MinimumCommission(
                schedule=PercentageCommission(basis_points=10.0), minimum=1.00
            )
        )

        small = costs.breakdown(
            reference_price=100.0, quantity=2.0, side=Side.BUY, spec=COUNTING_SPEC
        )
        large = costs.breakdown(
            reference_price=100.0, quantity=50.0, side=Side.BUY, spec=COUNTING_SPEC
        )

        # Small: 10 bps of 200 = 0.20, floored to 1.00.
        # Large: 10 bps of 5,000 = 5.00, above the floor and charged in full.
        assert small.commission == pytest.approx(1.00)
        assert large.commission == pytest.approx(5.00)

    def test_a_zero_quantity_order_pays_nothing_at_all(self):
        model = MinimumCommission(schedule=PercentageCommission(basis_points=10.0), minimum=1.00)

        assert model.commission(price=100.0, quantity=0.0, contract_size=1.0) == 0.0


class TestEightPartialFill:
    """8. A liquidity cap fills part of an order and leaves the rest working."""

    def test_the_bar_absorbs_the_participation_cap_and_no_more(self):
        model = ReferenceExecutionModel(liquidity=ParticipationLimit(maximum_participation=0.10))

        result = model.match(order(quantity=500.0), context(bar(open=100.0, volume=1_000.0)))

        # 10% of 1,000 traded = 100 available; the order wanted 500.
        assert result.quantity == pytest.approx(100.0)
        assert result.reference_price == 100.0
        assert result.rejection is None
        assert "partial fill" in result.note

    def test_the_remainder_fills_on_the_next_bar_at_that_bars_open(self):
        model = ReferenceExecutionModel(liquidity=ParticipationLimit(maximum_participation=0.10))
        working = order(quantity=500.0, filled_quantity=100.0)

        later = model.match(
            working, context(bar(index=2, open=101.0, volume=9_000.0), is_first_bar=False)
        )

        # 10% of 9,000 = 900 available, 400 still wanted: the rest fills, at the
        # later bar's open rather than at the first bar's price.
        assert later.quantity == pytest.approx(400.0)
        assert later.reference_price == 101.0


class TestNineImmediateOrCancelRemainder:
    """9. An IOC remainder is cancelled and can never trade again."""

    def test_the_first_bar_fills_what_it_can(self):
        model = ReferenceExecutionModel(liquidity=ParticipationLimit(maximum_participation=0.10))

        result = model.match(
            order(quantity=500.0, time_in_force=TimeInForce.IOC),
            context(bar(volume=1_000.0)),
        )

        assert result.quantity == pytest.approx(100.0)

    def test_the_remainder_is_refused_rather_than_left_working(self):
        model = ReferenceExecutionModel(liquidity=ParticipationLimit(maximum_participation=0.10))
        partly = order(quantity=500.0, time_in_force=TimeInForce.IOC, filled_quantity=100.0)

        # Deliberately offered a bar that could absorb everything, and on the
        # same index - the same-bar path the engine's expiry sweep cannot reach.
        result = model.match(partly, context(bar(volume=1_000_000.0), permits_same_bar=True))

        assert result.quantity == 0.0
        assert result.rejection is RejectionReason.EXPIRED
        assert "immediate-or-cancel" in result.note


class TestTenFillOrKillRejection:
    """10. A FOK order fills in full or not at all."""

    def test_a_bar_that_cannot_absorb_the_whole_order_refuses_it(self):
        model = ReferenceExecutionModel(liquidity=ParticipationLimit(maximum_participation=0.10))

        result = model.match(
            order(quantity=500.0, time_in_force=TimeInForce.FOK),
            context(bar(volume=1_000.0)),
        )

        # 100 available against 500 wanted: nothing trades.
        assert result.quantity == 0.0
        assert result.rejection is RejectionReason.INSUFFICIENT_LIQUIDITY
        assert "fill-or-kill" in result.note

    def test_a_bar_that_can_absorb_it_fills_the_whole_order(self):
        model = ReferenceExecutionModel(liquidity=ParticipationLimit(maximum_participation=0.10))

        result = model.match(
            order(quantity=500.0, time_in_force=TimeInForce.FOK),
            context(bar(volume=10_000.0)),
        )

        # 10% of 10,000 = 1,000 available against 500 wanted.
        assert result.quantity == pytest.approx(500.0)
        assert result.rejection is None


class TestElevenDayExpiry:
    """11. A DAY order rests, and its day is the UTC calendar day."""

    def test_a_day_order_rests_rather_than_being_cancelled(self):
        assert DEFAULT_REMAINDER_POLICIES[TimeInForce.DAY] is RemainderPolicy.REST

    def test_a_partly_filled_day_order_keeps_working(self):
        model = ReferenceExecutionModel(liquidity=ParticipationLimit(maximum_participation=0.50))
        partly = order(quantity=100.0, time_in_force=TimeInForce.DAY, filled_quantity=50.0)

        result = model.match(partly, context(bar(index=2, volume=1_000.0), is_first_bar=False))

        # 50 still wanted, 500 available: the remainder fills rather than being
        # cancelled the way an IOC's would be.
        assert result.quantity == pytest.approx(50.0)
        assert result.rejection is None

    def test_the_day_boundary_is_recorded_as_the_utc_calendar_day(self):
        # The convention is on the run rather than in a document someone has to
        # remember, and it is Module 013's - inherited, not re-decided.
        assert ReferenceExecutionModel().fingerprint()["day_boundary"] == "utc_calendar_day"


class TestTwelveGapThroughAStop:
    """12. A stop gapped through fills at the open, which is worse."""

    def test_a_sell_stop_gapped_through_fills_at_the_open(self):
        model = ReferenceExecutionModel()
        # Previous close 100, this bar opens at 90 - straight through a stop at
        # 96, which never traded.
        gapped = bar(open=90.0, high=92.0, low=88.0, close=91.0)

        result = model.match(
            order(side=Side.SELL, quantity=10.0, order_type=OrderType.STOP, stop_price=96.0),
            context(gapped, previous_close=100.0),
        )

        # The fill is the open, 90.00 - six points worse than the level.
        assert result.reference_price == pytest.approx(90.0)
        assert result.note.startswith(str(ExecutionReason.STOP_GAP))

    def test_the_optimistic_policy_fills_at_the_level_and_says_so(self):
        model = ReferenceExecutionModel(gap_policy=GapPolicy.LEVEL)
        gapped = bar(open=90.0, high=92.0, low=88.0, close=91.0)

        result = model.match(
            order(side=Side.SELL, quantity=10.0, order_type=OrderType.STOP, stop_price=96.0),
            context(gapped, previous_close=100.0),
        )

        # The whole six points of gap risk removed - which is why the model's
        # fingerprint records that its gaps are not conservative.
        assert result.reference_price == pytest.approx(96.0)
        assert model.fingerprint()["conservative_gaps"] is False
        assert ReferenceExecutionModel().fingerprint()["conservative_gaps"] is True

    def test_the_difference_between_the_two_policies_is_the_gap_itself(self):
        honest = ReferenceExecutionModel().match(
            order(side=Side.SELL, order_type=OrderType.STOP, stop_price=96.0),
            context(bar(open=90.0, high=92.0, low=88.0, close=91.0)),
        )
        optimistic = ReferenceExecutionModel(gap_policy=GapPolicy.LEVEL).match(
            order(side=Side.SELL, order_type=OrderType.STOP, stop_price=96.0),
            context(bar(open=90.0, high=92.0, low=88.0, close=91.0)),
        )

        assert optimistic.reference_price - honest.reference_price == pytest.approx(6.0)


class TestThirteenGapThroughALimit:
    """13. A limit gapped through fills at the open, which is better."""

    def test_a_buy_limit_gapped_through_keeps_the_better_price(self):
        model = ReferenceExecutionModel()
        # A buy limit at 96 on a bar that opened at 90: the limit promised "96
        # or better", and 90 is better.
        result = model.match(
            order(side=Side.BUY, quantity=10.0, order_type=OrderType.LIMIT, limit_price=96.0),
            context(bar(open=90.0, high=92.0, low=88.0, close=91.0), previous_close=100.0),
        )

        assert result.reference_price == pytest.approx(90.0)
        assert result.note.startswith(str(ExecutionReason.LIMIT_GAP))

    def test_a_limit_touched_but_not_gapped_fills_at_its_level(self):
        result = ReferenceExecutionModel().match(
            order(side=Side.BUY, quantity=10.0, order_type=OrderType.LIMIT, limit_price=96.0),
            context(bar(open=100.0, high=101.0, low=95.0, close=99.0)),
        )

        assert result.reference_price == pytest.approx(96.0)
        assert result.note == str(ExecutionReason.LIMIT_LEVEL)

    def test_a_bar_that_never_reached_the_limit_does_not_fill(self):
        result = ReferenceExecutionModel().match(
            order(side=Side.BUY, quantity=10.0, order_type=OrderType.LIMIT, limit_price=96.0),
            context(bar(open=100.0, high=101.0, low=97.0, close=99.0)),
        )

        # Still working: no fill and no rejection.
        assert result.quantity == 0.0
        assert result.rejection is None

    def test_the_gap_policy_does_not_touch_limits(self):
        # The better-price rule is arithmetic, not a policy: a limit order is a
        # promise about the worst price. Both policies agree.
        for policy in (GapPolicy.OPEN, GapPolicy.LEVEL):
            result = ReferenceExecutionModel(gap_policy=policy).match(
                order(side=Side.BUY, order_type=OrderType.LIMIT, limit_price=96.0),
                context(bar(open=90.0, high=92.0, low=88.0, close=91.0)),
            )
            assert result.reference_price == pytest.approx(90.0)


class TestFourteenLongExecution:
    """14. A long round trip: entry above, exit below, costs on both legs."""

    def test_the_full_economics_of_a_long_round_trip_are_hand_checkable(self):
        costs = TransactionCostModel(
            spread=FixedSpread(points=0.02),
            slippage=FixedSlippage(points=0.01),
            commission=PerUnitCommission(amount=0.50),
        )

        entry = costs.breakdown(
            reference_price=100.0, quantity=10.0, side=Side.BUY, spec=COUNTING_SPEC
        )
        exit_ = costs.breakdown(
            reference_price=110.0, quantity=10.0, side=Side.SELL, spec=COUNTING_SPEC
        )

        # Entry: 100 + 0.01 (half spread) + 0.01 (slip) = 100.02, paid.
        # Exit:  110 - 0.01              - 0.01        = 109.98, received.
        assert entry.fill_price == pytest.approx(100.02)
        assert exit_.fill_price == pytest.approx(109.98)
        # Gross on the reference prices: (110 - 100) * 10 = 100.00.
        # Realised on the fill prices:   (109.98 - 100.02) * 10 = 99.60.
        realised = (exit_.fill_price - entry.fill_price) * 10.0
        assert realised == pytest.approx(99.60)
        # Every cost, both legs: price friction 0.02 * 10 * 2 = 0.40,
        # commission 0.50 * 10 * 2 = 10.00.
        assert entry.price_cost + exit_.price_cost == pytest.approx(0.40)
        assert entry.commission + exit_.commission == pytest.approx(10.00)
        # And the two agree: 100.00 gross - 0.40 friction = 99.60 realised.
        assert 100.0 - (entry.price_cost + exit_.price_cost) == pytest.approx(realised)


class TestFifteenShortExecution:
    """15. A short round trip costs exactly what the equivalent long costs."""

    def test_the_short_leg_prices_mirror_the_long_leg_prices(self):
        costs = TransactionCostModel(
            spread=FixedSpread(points=0.02),
            slippage=FixedSlippage(points=0.01),
            commission=PerUnitCommission(amount=0.50),
        )

        entry = costs.breakdown(
            reference_price=110.0, quantity=10.0, side=Side.SELL, spec=COUNTING_SPEC
        )
        exit_ = costs.breakdown(
            reference_price=100.0, quantity=10.0, side=Side.BUY, spec=COUNTING_SPEC
        )

        # Sell entry at 110 - 0.02 = 109.98; buy exit at 100 + 0.02 = 100.02.
        assert entry.fill_price == pytest.approx(109.98)
        assert exit_.fill_price == pytest.approx(100.02)
        # Realised: (109.98 - 100.02) * 10 = 99.60 - identical to the long.
        assert (entry.fill_price - exit_.fill_price) * 10.0 == pytest.approx(99.60)

    def test_a_short_and_a_long_over_the_same_prices_pay_identical_costs(self):
        costs = TransactionCostModel(
            spread=FixedSpread(points=0.02),
            slippage=FixedSlippage(points=0.01),
            commission=PerUnitCommission(amount=0.50),
        )

        long_total = sum(
            costs.breakdown(
                reference_price=price, quantity=10.0, side=side, spec=COUNTING_SPEC
            ).total_cost
            for price, side in ((100.0, Side.BUY), (110.0, Side.SELL))
        )
        short_total = sum(
            costs.breakdown(
                reference_price=price, quantity=10.0, side=side, spec=COUNTING_SPEC
            ).total_cost
            for price, side in ((110.0, Side.SELL), (100.0, Side.BUY))
        )

        assert long_total == pytest.approx(short_total)


class TestSixteenRecosting:
    """16. One order stream, two cost models, two sets of economics."""

    def test_the_same_stream_under_a_dearer_model_costs_more_and_decides_the_same(self):
        stream = OrderStream(
            fills=(
                recorded(sequence=1, side=Side.BUY, quantity=10.0, reference_price=100.0),
                recorded(sequence=2, side=Side.SELL, quantity=10.0, reference_price=110.0),
            ),
            specs={"X": COUNTING_SPEC},
        )

        cheap = recost(stream, TransactionCostModel(spread=FixedSpread(points=0.02)))
        dear = recost(stream, TransactionCostModel(spread=FixedSpread(points=0.10)))

        # Cheap: half spread 0.01 * 10 * 2 legs = 0.20.
        # Dear:  half spread 0.05 * 10 * 2 legs = 1.00. Five times, exactly.
        assert cheap.totals()["spread"] == pytest.approx(0.20)
        assert dear.totals()["spread"] == pytest.approx(1.00)
        assert dear.totals()["spread"] == pytest.approx(5.0 * cheap.totals()["spread"])
        # And the decisions did not move.
        assert cheap.prices_the_same_decisions_as(dear)
        assert cheap.stream_digest == dear.stream_digest
        assert cheap.cost_digest != dear.cost_digest

    def test_the_difference_is_reported_component_by_component(self):
        stream = OrderStream(
            fills=(recorded(quantity=10.0, reference_price=100.0),), specs={"X": COUNTING_SPEC}
        )

        dear = recost(stream, TransactionCostModel(commission=PerUnitCommission(amount=1.0)))
        free = recost(stream, TransactionCostModel.frictionless())

        # 1.00 per unit on 10 units = 10.00, and nothing else moved.
        assert dear.difference(free)["commission"] == pytest.approx(10.0)
        assert dear.difference(free)["spread"] == pytest.approx(0.0)


class TestSeventeenDeterministicStochasticExecution:
    """17. A seeded draw is reproducible and is bounded and one-sided."""

    def test_the_same_seed_and_sequence_produce_the_same_draw(self):
        model = StochasticSlippage(maximum_points=0.10, seed=20260813)

        first = [model.slippage(price=100.0, quantity=1.0, sequence=n) for n in range(20)]
        again = [model.slippage(price=100.0, quantity=1.0, sequence=n) for n in range(20)]

        assert first == again

    def test_a_different_seed_produces_a_different_stream(self):
        one = StochasticSlippage(maximum_points=0.10, seed=1)
        two = StochasticSlippage(maximum_points=0.10, seed=2)

        assert [one.slippage(price=1.0, quantity=1.0, sequence=n) for n in range(20)] != [
            two.slippage(price=1.0, quantity=1.0, sequence=n) for n in range(20)
        ]

    def test_every_draw_is_within_the_declared_bounds_and_never_favourable(self):
        model = StochasticSlippage(maximum_points=0.10, minimum_points=0.01, seed=7)

        draws = [model.slippage(price=100.0, quantity=1.0, sequence=n) for n in range(500)]

        assert all(0.01 <= draw <= 0.10 for draw in draws)
        # One-sided by construction: no draw improves a fill.
        assert min(draws) >= 0.0

    def test_the_seed_is_part_of_the_models_identity(self):
        one = StochasticSlippage(maximum_points=0.10, seed=1).fingerprint()
        two = StochasticSlippage(maximum_points=0.10, seed=2).fingerprint()

        assert one != two
        assert one["seed"] == 1


class TestTheReferenceModelReproducesModule013:
    """The equivalence claim, asserted rather than stated in a docstring."""

    @pytest.mark.parametrize(
        ("order_type", "limit_price", "stop_price", "side"),
        [
            (OrderType.MARKET, None, None, Side.BUY),
            (OrderType.MARKET, None, None, Side.SELL),
            (OrderType.LIMIT, 96.0, None, Side.BUY),
            (OrderType.LIMIT, 104.0, None, Side.SELL),
            (OrderType.STOP, None, 104.0, Side.BUY),
            (OrderType.STOP, None, 96.0, Side.SELL),
            (OrderType.STOP_LIMIT, 96.0, 104.0, Side.BUY),
            (OrderType.STOP_LIMIT, 104.0, 96.0, Side.SELL),
        ],
    )
    @pytest.mark.parametrize(
        ("open_", "high", "low", "close"),
        [
            (100.0, 105.0, 95.0, 102.0),
            (90.0, 92.0, 88.0, 91.0),
            (110.0, 112.0, 108.0, 111.0),
            (100.0, 100.0, 100.0, 100.0),
        ],
    )
    def test_it_matches_the_immediate_model_under_its_defaults(
        self, order_type, limit_price, stop_price, side, open_, high, low, close
    ):
        working = order(
            side=side, order_type=order_type, limit_price=limit_price, stop_price=stop_price
        )
        where = context(bar(open=open_, high=high, low=low, close=close), previous_close=100.0)

        theirs = ImmediateExecutionModel().match(working, where)
        mine = ReferenceExecutionModel().match(working, where)

        assert mine.quantity == theirs.quantity
        assert mine.reference_price == theirs.reference_price
        assert mine.rejection is theirs.rejection


class TestLatencyIsWholeBars:
    """Latency is expressed in the unit the data has, and nothing finer."""

    def test_an_order_does_not_trade_before_its_delay_has_elapsed(self):
        model = ReferenceExecutionModel(latency=FixedBarLatency(bars=2))

        on_time = model.match(order(activation_index=1), context(bar(index=1)))
        too_soon = model.match(order(activation_index=1), context(bar(index=2)))
        due = model.match(order(activation_index=1), context(bar(index=3), is_first_bar=False))

        assert on_time.quantity == 0.0
        assert too_soon.quantity == 0.0
        assert due.quantity == 10.0

    def test_a_sub_bar_delay_costs_a_whole_bar_rather_than_nothing(self):
        # 250ms on a one-minute bar cannot be represented; rounding it down to
        # zero would be the flattering direction, so it costs one whole bar.
        assert (
            DurationLatency(
                delay=timedelta(milliseconds=250), bar_duration=timedelta(minutes=1)
            ).bars
            == 1
        )
        # An exact multiple is not rounded up by floating-point error.
        assert (
            DurationLatency(delay=timedelta(minutes=3), bar_duration=timedelta(minutes=1)).bars == 3
        )
        # And zero stays zero.
        assert DurationLatency(delay=timedelta(0), bar_duration=timedelta(minutes=1)).bars == 0


class TestFeesAreSeparateFromCommission:
    """A fee and a commission are separately checkable, by construction."""

    def test_each_charge_is_reported_under_its_own_name_and_kind(self):
        costs = TransactionCostModel(
            commission=PerUnitCommission(amount=2.10),
            fees=FeeSchedule(
                (
                    PerUnitFee(kind=FeeKind.EXCHANGE, name="exchange", amount=1.20),
                    PerUnitFee(kind=FeeKind.CLEARING, name="clearing", amount=0.30),
                    PerUnitFee(
                        kind=FeeKind.REGULATORY, name="sell_only", amount=0.05, applies_to=Side.SELL
                    ),
                )
            ),
        )

        buy = costs.breakdown(reference_price=5_000.0, quantity=2.0, side=Side.BUY, spec=ES_SPEC)
        sell = costs.breakdown(reference_price=5_000.0, quantity=2.0, side=Side.SELL, spec=ES_SPEC)

        # Buy: commission 4.20, fees 2.40 + 0.60 = 3.00. The sell-only levy is
        # not charged and is not reported as a zero.
        assert buy.commission == pytest.approx(4.20)
        assert buy.fee_total == pytest.approx(3.00)
        assert [charge.name for charge in buy.fees] == ["exchange", "clearing"]
        # Sell: the same, plus 0.05 * 2 = 0.10.
        assert sell.fee_total == pytest.approx(3.10)
        assert [charge.name for charge in sell.fees] == ["exchange", "clearing", "sell_only"]
        # And the two are never netted into one figure.
        assert buy.total_cost == pytest.approx(7.20)

    def test_the_engine_channel_carries_the_sum_the_breakdown_decomposes(self):
        costs = TransactionCostModel(
            commission=PerUnitCommission(amount=2.10),
            fees=FeeSchedule((PerUnitFee(kind=FeeKind.EXCHANGE, name="exchange", amount=1.20),)),
        )

        breakdown = costs.breakdown(
            reference_price=5_000.0, quantity=2.0, side=Side.BUY, spec=ES_SPEC
        )
        charged = costs.to_cost_model().charge(
            price=breakdown.fill_price, quantity=2.0, contract_size=50.0, symbol="ES", side=Side.BUY
        )

        # One number to the engine; two lines to the reader. 4.20 + 2.40 = 6.60.
        assert charged == pytest.approx(6.60)
        assert breakdown.commission + breakdown.fee_total == pytest.approx(charged)


class TestMarketImpactRidesTheSlippageChannel:
    """Impact is a price effect and is reported apart from slippage."""

    def test_the_two_components_sum_in_the_channel_and_split_in_the_breakdown(self):
        costs = TransactionCostModel(
            slippage=FixedSlippage(points=0.01),
            impact=LinearImpact(coefficient=0.5),
        )
        traded = bar(open=100.0, volume=2_000.0)

        breakdown = costs.breakdown(
            reference_price=100.0,
            quantity=200.0,
            side=Side.BUY,
            spec=COUNTING_SPEC,
            bar=traded,
        )

        # Participation 200 / 2,000 = 0.10; impact 100 * 0.10 * 0.5 = 5.00.
        assert breakdown.impact_points == pytest.approx(5.0)
        assert breakdown.slippage_points == pytest.approx(0.01)
        # The engine sees one adjustment: 0.01 + 5.00 = 5.01.
        channel = CompositeSlippage(
            slippage_model=FixedSlippage(points=0.01), impact_model=LinearImpact(coefficient=0.5)
        )
        assert channel.slippage(
            price=100.0, quantity=200.0, bar=traded, spec=COUNTING_SPEC, side=Side.BUY
        ) == pytest.approx(5.01)

    def test_impact_grows_with_size_and_slippage_does_not(self):
        costs = TransactionCostModel(
            slippage=FixedSlippage(points=0.01), impact=LinearImpact(coefficient=0.5)
        )
        traded = bar(open=100.0, volume=2_000.0)

        small = costs.breakdown(
            reference_price=100.0, quantity=20.0, side=Side.BUY, spec=COUNTING_SPEC, bar=traded
        )
        large = costs.breakdown(
            reference_price=100.0, quantity=200.0, side=Side.BUY, spec=COUNTING_SPEC, bar=traded
        )

        # Ten times the size, ten times the impact, the same slippage. That
        # separation is the whole reason the two are not one number.
        assert large.impact_points == pytest.approx(10.0 * small.impact_points)
        assert large.slippage_points == pytest.approx(small.slippage_points)


class TestTheBreakdownIsInternallyConsistent:
    """The two prices and the three components must agree."""

    @pytest.mark.parametrize("side", [Side.BUY, Side.SELL])
    @pytest.mark.parametrize("quantity", [1.0, 7.5, 1_000.0])
    def test_the_gross_price_impact_equals_the_summed_components(self, side, quantity):
        costs = TransactionCostModel(
            spread=FixedSpread(points=0.04),
            slippage=FixedSlippage(points=0.02),
            impact=LinearImpact(coefficient=0.25),
        )

        breakdown = costs.breakdown(
            reference_price=100.0,
            quantity=quantity,
            side=side,
            spec=ES_SPEC,
            bar=bar(open=100.0, volume=5_000.0),
        )

        # Computed from the prices, and computed from the components. If a
        # component were applied with the wrong sign these would disagree, and
        # nothing else in the breakdown would look wrong.
        assert breakdown.gross_price_impact == pytest.approx(breakdown.price_cost)

    @pytest.mark.parametrize("side", [Side.BUY, Side.SELL])
    def test_the_net_execution_value_reconciles_with_the_notional(self, side):
        costs = TransactionCostModel(
            spread=FixedSpread(points=0.02), commission=PerUnitCommission(amount=1.0)
        )

        breakdown = costs.breakdown(
            reference_price=100.0, quantity=10.0, side=side, spec=COUNTING_SPEC
        )

        expected = -side.sign * breakdown.notional - breakdown.commission
        assert breakdown.net_execution_value == pytest.approx(expected)
        # A buy takes cash out; a sell brings it in. Charges always reduce it.
        assert (breakdown.net_execution_value < 0) is (side is Side.BUY)


class TestSymbolSpecificSchedules:
    """One book, two instruments, two schedules - through the Module 013 seam."""

    def test_a_per_symbol_commission_charges_each_instrument_its_own_rate(self):
        costs = TransactionCostModel(
            commission=SymbolCommission(
                schedules={"ES": PerUnitCommission(amount=2.10)}, default=NoCommission()
            )
        )

        futures = costs.breakdown(
            reference_price=5_000.0, quantity=3.0, side=Side.BUY, spec=ES_SPEC
        )
        equity = costs.breakdown(
            reference_price=100.0, quantity=3.0, side=Side.BUY, spec=COUNTING_SPEC
        )

        assert futures.commission == pytest.approx(6.30)
        assert equity.commission == pytest.approx(0.0)

    def test_the_engines_charge_channel_forwards_the_instrument(self):
        bundle = TransactionCostModel(
            commission=SymbolCommission(
                schedules={"ES": PerUnitCommission(amount=2.10)}, default=NoCommission()
            )
        ).to_cost_model()

        # The seam ADR-0019 opened, exercised end to end.
        assert bundle.charge(
            price=5_000.0, quantity=3.0, contract_size=50.0, symbol="ES"
        ) == pytest.approx(6.30)
        assert bundle.charge(price=100.0, quantity=3.0, contract_size=1.0, symbol="X") == 0.0


class TestTieredCommission:
    """The whole order is charged at the band its size falls in."""

    def test_each_band_charges_the_whole_order_at_its_own_rate(self):
        model = TieredCommission(
            tiers=(
                CommissionTier(threshold=0.0, per_unit=2.50),
                CommissionTier(threshold=100.0, per_unit=1.50),
                CommissionTier(threshold=1_000.0, per_unit=0.75),
            )
        )

        # 10 units in the first band: 10 * 2.50 = 25.00.
        assert model.commission(price=100.0, quantity=10.0, contract_size=1.0) == pytest.approx(
            25.0
        )
        # 200 units in the second: 200 * 1.50 = 300.00 - the whole order, not
        # 100 at 2.50 plus 100 at 1.50.
        assert model.commission(price=100.0, quantity=200.0, contract_size=1.0) == pytest.approx(
            300.0
        )
        # Exactly on a threshold takes the cheaper band: 1,000 * 0.75 = 750.00.
        assert model.commission(price=100.0, quantity=1_000.0, contract_size=1.0) == pytest.approx(
            750.0
        )

    def test_the_bands_may_be_declared_in_any_order(self):
        forwards = TieredCommission(
            tiers=(
                CommissionTier(threshold=0.0, per_unit=2.50),
                CommissionTier(threshold=100.0, per_unit=1.50),
            )
        )
        backwards = TieredCommission(
            tiers=(
                CommissionTier(threshold=100.0, per_unit=1.50),
                CommissionTier(threshold=0.0, per_unit=2.50),
            )
        )

        for quantity in (1.0, 99.0, 100.0, 5_000.0):
            assert forwards.commission(
                price=100.0, quantity=quantity, contract_size=1.0
            ) == backwards.commission(price=100.0, quantity=quantity, contract_size=1.0)


class TestSessionAndQuotedSpreads:
    """Time-dependent and recorded spreads, with the arithmetic in view."""

    def test_a_session_band_applies_inside_its_window_and_not_outside(self):
        model = SessionSpread(
            windows=(
                SpreadWindow(start_minute=1_380, end_minute=120, points=0.0008, label="overnight"),
            ),
            default=0.0002,
        )

        overnight = bar(timestamp=datetime(2026, 1, 2, 23, 30, tzinfo=UTC))
        midday = bar(timestamp=datetime(2026, 1, 2, 12, 0, tzinfo=UTC))
        after_midnight = bar(timestamp=datetime(2026, 1, 3, 1, 0, tzinfo=UTC))

        # 23:30 is minute 1,410, inside a band that wraps midnight.
        assert model.half_spread(price=1.1, bar=overnight) == pytest.approx(0.0004)
        # 01:00 is minute 60, still inside it.
        assert model.half_spread(price=1.1, bar=after_midnight) == pytest.approx(0.0004)
        # Midday is outside, and takes the default.
        assert model.half_spread(price=1.1, bar=midday) == pytest.approx(0.0001)

    def test_a_recorded_quote_is_read_back_for_the_bar_it_covers(self):
        model = QuotedSpread(quotes={("X", 7): 0.50, ("X", 8): 0.10}, fallback=0.25)

        assert model.half_spread(price=100.0, bar=bar(index=7)) == pytest.approx(0.25)
        assert model.half_spread(price=100.0, bar=bar(index=8)) == pytest.approx(0.05)
        # A bar with no recorded quote takes the declared fallback, which is
        # required rather than defaulted to zero.
        assert model.half_spread(price=100.0, bar=bar(index=9)) == pytest.approx(0.125)
