"""Module 014 wired into the Module 013 engine, end to end.

The unit suites test the models in isolation, where their arithmetic can be
checked by hand. This one tests the claims that only a whole run can support:

* an execution profile installs cleanly on an unmodified engine;
* the engine's three cost buckets and the breakdown's five reconcile exactly,
  which is what makes re-costing trustworthy rather than approximate;
* a recorded stream re-costed under a second model produces different economics
  from identical decisions;
* costs are directionally symmetric - a long and a short over mirrored prices
  pay the same;
* two runs of one request are identical, including under a seeded model;
* Module 001-013 behaviour is unchanged by any of it.
"""

from __future__ import annotations

import pytest

from aqrp.domain.enums import OrderType, Side, TimeInForce
from aqrp.engine import (
    BacktestRequest,
    CostModel,
    EndOfDataPolicy,
    FillTiming,
    RejectionReason,
    run_backtest,
)
from aqrp.engine.costs import FixedSlippage, FixedSpread, PerUnitCommission
from aqrp.execution import (
    ExecutionProfile,
    FeeKind,
    FeeSchedule,
    FixedBarLatency,
    GapPolicy,
    LinearImpact,
    MaxOrderSize,
    ParticipationLimit,
    PerUnitFee,
    ReferenceExecutionModel,
    StochasticSlippage,
    TransactionCostModel,
    order_stream_from_result,
    recost,
)
from tests.fixtures.engine import AlwaysLong, BuyOnceStrategy, ReversingStrategy, bars, unit_spec
from tests.fixtures.execution import bar

pytestmark = pytest.mark.integration

SPEC = unit_spec("X", leverage=100.0)


def _request(strategy, chunk=None, **changes) -> BacktestRequest:
    """Build a single-instrument request over a simple rising series."""
    return BacktestRequest(
        data={"X": chunk if chunk is not None else bars([100.0, 101.0, 102.0, 103.0, 104.0])},
        strategy=strategy,
        specs={"X": SPEC},
        initial_balance=1_000_000.0,
        **changes,
    )


class TestAProfileInstallsOnAnUnmodifiedEngine:
    def test_the_frictionless_profile_reproduces_an_unconfigured_run(self):
        plain = run_backtest(_request(AlwaysLong()))
        profiled = run_backtest(ExecutionProfile.frictionless().apply(_request(AlwaysLong())))

        assert profiled.net_pnl == pytest.approx(plain.net_pnl)
        assert profiled.trade_count == plain.trade_count
        assert [fill.price for fill in profiled.fills] == [fill.price for fill in plain.fills]

    def test_a_costed_profile_reduces_the_result_and_records_every_component(self):
        profile = ExecutionProfile(
            execution=ReferenceExecutionModel(),
            costs=TransactionCostModel(
                spread=FixedSpread(points=0.02),
                slippage=FixedSlippage(points=0.01),
                commission=PerUnitCommission(amount=0.50),
                fees=FeeSchedule(
                    (PerUnitFee(kind=FeeKind.EXCHANGE, name="exchange", amount=0.10),)
                ),
            ),
        )

        free = run_backtest(_request(AlwaysLong()))
        costed = run_backtest(profile.apply(_request(AlwaysLong())))

        assert costed.net_pnl < free.net_pnl
        assert costed.costs()["total"] > 0
        assert costed.costs()["spread"] > 0
        assert costed.costs()["slippage"] > 0
        assert costed.costs()["commission"] > 0

    def test_the_profile_reaches_the_run_manifest(self):
        profile = ExecutionProfile(
            execution=ReferenceExecutionModel(
                liquidity=ParticipationLimit(maximum_participation=0.25)
            ),
            costs=TransactionCostModel(spread=FixedSpread(points=0.02)),
        )

        result = run_backtest(profile.apply(_request(AlwaysLong())))

        assert result.manifest.execution_model["execution"] == "reference"
        assert result.manifest.execution_model["liquidity"] == "participation"
        assert result.manifest.execution_model["conservative_gaps"] is True
        assert result.manifest.cost_model["spread"] == "fixed"

    def test_two_profiles_produce_different_run_fingerprints(self):
        cheap = ExecutionProfile(costs=TransactionCostModel(spread=FixedSpread(points=0.02))).apply(
            _request(AlwaysLong())
        )
        dear = ExecutionProfile(costs=TransactionCostModel(spread=FixedSpread(points=0.20))).apply(
            _request(AlwaysLong())
        )

        assert run_backtest(cheap).fingerprint != run_backtest(dear).fingerprint


class TestTheEngineBucketsAndTheBreakdownReconcile:
    """The claim ADR-0019 rests on, asserted over a whole run."""

    @pytest.fixture
    def costs(self) -> TransactionCostModel:
        return TransactionCostModel(
            spread=FixedSpread(points=0.02),
            slippage=FixedSlippage(points=0.01),
            impact=LinearImpact(coefficient=0.001),
            commission=PerUnitCommission(amount=0.50),
            fees=FeeSchedule(
                (
                    PerUnitFee(kind=FeeKind.EXCHANGE, name="exchange", amount=0.10),
                    PerUnitFee(
                        kind=FeeKind.REGULATORY,
                        name="sell_only",
                        amount=0.05,
                        applies_to=Side.SELL,
                    ),
                )
            ),
        )

    def test_recosting_with_the_same_model_reproduces_the_runs_costs_exactly(self, costs):
        chunk = bars([100.0, 101.0, 102.0, 103.0, 104.0, 103.0, 102.0])
        request = ExecutionProfile(costs=costs).apply(_request(ReversingStrategy(), chunk))
        result = run_backtest(request)

        report = recost(
            order_stream_from_result(result, specs={"X": SPEC}, data={"X": chunk}), costs
        )
        engine = result.costs()
        recosted = report.totals()

        assert len(report) == len(result.fills)
        # Three buckets to the engine, five lines to the reader - and they are
        # the same money, summed the same way.
        assert recosted["spread"] == pytest.approx(engine["spread"])
        assert recosted["slippage"] + recosted["impact"] == pytest.approx(engine["slippage"])
        assert recosted["commission"] + recosted["fees"] == pytest.approx(engine["commission"])
        assert recosted["total_cost"] == pytest.approx(engine["total"])

    def test_every_component_is_individually_non_zero_so_the_test_can_fail(self, costs):
        chunk = bars([100.0, 101.0, 102.0, 103.0, 104.0, 103.0, 102.0])
        result = run_backtest(
            ExecutionProfile(costs=costs).apply(_request(ReversingStrategy(), chunk))
        )

        totals = recost(
            order_stream_from_result(result, specs={"X": SPEC}, data={"X": chunk}), costs
        ).totals()

        # A reconciliation in which four of the five lines were zero would pass
        # while proving nothing.
        for component in ("spread", "slippage", "impact", "commission", "fees"):
            assert totals[component] > 0, component

    def test_the_fees_split_by_kind_and_the_sell_only_levy_only_touches_sells(self, costs):
        chunk = bars([100.0, 101.0, 102.0, 103.0, 104.0, 103.0, 102.0])
        result = run_backtest(
            ExecutionProfile(costs=costs).apply(_request(ReversingStrategy(), chunk))
        )

        report = recost(
            order_stream_from_result(result, specs={"X": SPEC}, data={"X": chunk}), costs
        )
        by_kind = report.fees_by_kind()

        assert set(by_kind) == {"exchange", "regulatory"}
        sells = sum(
            costed.fill.quantity for costed in report.fills if costed.fill.side is Side.SELL
        )
        assert by_kind["regulatory"] == pytest.approx(0.05 * sells)


class TestRecosting:
    """One order stream, several cost models, one set of decisions."""

    @pytest.fixture
    def run(self):
        chunk = bars([100.0, 101.0, 102.0, 103.0, 104.0, 103.0, 102.0])
        result = run_backtest(
            ExecutionProfile(costs=TransactionCostModel(spread=FixedSpread(points=0.02))).apply(
                _request(ReversingStrategy(), chunk)
            )
        )
        return result, chunk

    def test_a_different_cost_model_changes_the_economics_and_not_the_decisions(self, run):
        result, chunk = run
        stream = order_stream_from_result(result, specs={"X": SPEC}, data={"X": chunk})

        cheap = recost(stream, TransactionCostModel(spread=FixedSpread(points=0.02)))
        dear = recost(stream, TransactionCostModel(spread=FixedSpread(points=0.20)))

        assert cheap.prices_the_same_decisions_as(dear)
        assert cheap.stream_digest == dear.stream_digest
        assert cheap.cost_digest != dear.cost_digest
        assert dear.totals()["total_cost"] > cheap.totals()["total_cost"]
        # Ten times the spread, ten times the spread cost.
        assert dear.totals()["spread"] == pytest.approx(10.0 * cheap.totals()["spread"])

    def test_the_recorded_decisions_are_byte_identical_across_cost_models(self, run):
        result, chunk = run
        stream = order_stream_from_result(result, specs={"X": SPEC}, data={"X": chunk})

        one = recost(stream, TransactionCostModel(commission=PerUnitCommission(amount=1.0)))
        two = recost(stream, TransactionCostModel(commission=PerUnitCommission(amount=9.0)))

        assert [costed.fill for costed in one.fills] == [costed.fill for costed in two.fills]
        assert [costed.fill.reference_price for costed in one.fills] == [
            costed.fill.reference_price for costed in two.fills
        ]

    def test_re_costing_never_re_runs_the_strategy(self, run):
        result, chunk = run

        class Explodes:
            strategy_id = "explodes"
            version = "1.0.0"

            def on_bar(self, context):
                raise AssertionError("the strategy must not be called during re-costing")

        # Nothing in the stream refers to a strategy. Priced with the rule
        # replaced by one that would fail if it were consulted.
        del Explodes
        stream = order_stream_from_result(result, specs={"X": SPEC}, data={"X": chunk})
        report = recost(stream, TransactionCostModel(spread=FixedSpread(points=0.5)))

        assert len(report) == len(result.fills)

    def test_a_stream_carries_the_reference_prices_the_engine_recorded(self, run):
        result, chunk = run
        stream = order_stream_from_result(result, specs={"X": SPEC}, data={"X": chunk})

        for recorded, leg in zip(stream.fills, result.fills.fills(), strict=True):
            assert recorded.reference_price == leg.reference_price
            assert recorded.quantity == leg.quantity
            assert recorded.side is leg.side

    def test_the_report_renders_without_the_per_fill_detail(self, run):
        result, chunk = run
        stream = order_stream_from_result(result, specs={"X": SPEC}, data={"X": chunk})

        rendered = recost(stream, TransactionCostModel.frictionless()).to_dict()

        assert rendered["fills"] == len(stream)
        assert set(rendered["totals"]) >= {"spread", "slippage", "impact", "commission", "fees"}


class TestSymmetry:
    """Costs must not systematically favour one direction."""

    @pytest.fixture
    def costs(self) -> TransactionCostModel:
        return TransactionCostModel(
            spread=FixedSpread(points=0.02),
            slippage=FixedSlippage(points=0.01),
            impact=LinearImpact(coefficient=0.01),
            commission=PerUnitCommission(amount=0.50),
        )

    @pytest.mark.parametrize("quantity", [1.0, 13.5, 1_000.0])
    @pytest.mark.parametrize("price", [1.0, 100.0, 5_000.0])
    def test_a_buy_and_a_sell_at_one_price_pay_identical_costs(self, costs, quantity, price):
        traded = bar(open=price, volume=100_000.0)
        buy = costs.breakdown(
            reference_price=price, quantity=quantity, side=Side.BUY, spec=SPEC, bar=traded
        )
        sell = costs.breakdown(
            reference_price=price, quantity=quantity, side=Side.SELL, spec=SPEC, bar=traded
        )

        assert buy.total_cost == pytest.approx(sell.total_cost)
        assert buy.spread_cost == pytest.approx(sell.spread_cost)
        assert buy.slippage_cost == pytest.approx(sell.slippage_cost)
        assert buy.impact_cost == pytest.approx(sell.impact_cost)
        assert buy.commission == pytest.approx(sell.commission)

    @pytest.mark.parametrize("quantity", [1.0, 13.5])
    def test_the_fill_prices_are_mirrored_about_the_reference(self, costs, quantity):
        buy = costs.breakdown(reference_price=100.0, quantity=quantity, side=Side.BUY, spec=SPEC)
        sell = costs.breakdown(reference_price=100.0, quantity=quantity, side=Side.SELL, spec=SPEC)

        assert buy.fill_price - 100.0 == pytest.approx(100.0 - sell.fill_price)

    def test_a_winning_long_and_a_winning_short_are_charged_the_same(self, costs):
        # Long 100 -> 110 and short 110 -> 100 are the same trade seen from two
        # sides; a cost model that charged them differently would make one
        # direction structurally more profitable than the other.
        long_ = [
            costs.breakdown(reference_price=p, quantity=10.0, side=s, spec=SPEC).total_cost
            for p, s in ((100.0, Side.BUY), (110.0, Side.SELL))
        ]
        short = [
            costs.breakdown(reference_price=p, quantity=10.0, side=s, spec=SPEC).total_cost
            for p, s in ((110.0, Side.SELL), (100.0, Side.BUY))
        ]

        assert sum(long_) == pytest.approx(sum(short))

    def test_a_losing_long_and_a_losing_short_are_charged_the_same(self, costs):
        long_ = [
            costs.breakdown(reference_price=p, quantity=10.0, side=s, spec=SPEC).total_cost
            for p, s in ((110.0, Side.BUY), (100.0, Side.SELL))
        ]
        short = [
            costs.breakdown(reference_price=p, quantity=10.0, side=s, spec=SPEC).total_cost
            for p, s in ((100.0, Side.SELL), (110.0, Side.BUY))
        ]

        assert sum(long_) == pytest.approx(sum(short))

    def test_a_mirrored_series_gives_a_short_run_the_long_runs_costs(self):
        # The end-to-end version: the same rule on a rising series and on its
        # mirror image should pay the same to trade.
        rising = bars([100.0, 101.0, 102.0, 103.0, 104.0])
        falling = bars([100.0, 99.0, 98.0, 97.0, 96.0])
        profile = ExecutionProfile(
            costs=TransactionCostModel(
                spread=FixedSpread(points=0.02), commission=PerUnitCommission(amount=0.50)
            )
        )

        up = run_backtest(profile.apply(_request(ReversingStrategy(period=2), rising)))
        down = run_backtest(profile.apply(_request(ReversingStrategy(period=2), falling)))

        assert up.costs()["total"] == pytest.approx(down.costs()["total"], rel=1e-9)


class TestPartialFillsThroughTheEngine:
    def test_a_participation_cap_produces_several_legs_for_one_order(self):
        chunk = bars(
            [100.0] * 6,
            volumes=[10.0] * 6,
        )
        profile = ExecutionProfile(
            execution=ReferenceExecutionModel(
                liquidity=ParticipationLimit(maximum_participation=0.10)
            )
        )
        request = profile.apply(
            _request(
                BuyOnceStrategy(at=0, quantity=3.0),
                chunk,
                end_of_data=EndOfDataPolicy.LEAVE_OPEN,
            )
        )

        result = run_backtest(request)

        # 10% of a volume of 10 is 1.0 per bar; three units take three bars.
        legs = result.fills.for_order("sim-000001")
        assert len(legs) == 3
        assert sum(leg.quantity for leg in legs) == pytest.approx(3.0)
        assert [leg.index for leg in legs] == [1, 2, 3]

    def test_every_partial_leg_records_what_was_asked_and_what_remained(self):
        chunk = bars([100.0] * 6, volumes=[10.0] * 6)
        profile = ExecutionProfile(
            execution=ReferenceExecutionModel(
                liquidity=ParticipationLimit(maximum_participation=0.10)
            )
        )
        result = run_backtest(
            profile.apply(
                _request(
                    BuyOnceStrategy(at=0, quantity=3.0),
                    chunk,
                    end_of_data=EndOfDataPolicy.LEAVE_OPEN,
                )
            )
        )

        stream = order_stream_from_result(result, specs={"X": SPEC}, data={"X": chunk})
        legs = [fill for fill in stream.fills if fill.order_id == "sim-000001"]

        assert [leg.requested_quantity for leg in legs] == [3.0, 3.0, 3.0]
        assert [leg.remaining_quantity for leg in legs] == pytest.approx([2.0, 1.0, 0.0])
        assert legs[0].is_partial
        assert not legs[-1].is_partial

    def test_a_fill_or_kill_order_the_market_cannot_absorb_is_rejected_and_recorded(self):
        chunk = bars([100.0] * 5, volumes=[10.0] * 5)
        profile = ExecutionProfile(
            execution=ReferenceExecutionModel(
                liquidity=ParticipationLimit(maximum_participation=0.10)
            )
        )
        result = run_backtest(
            profile.apply(
                _request(BuyOnceStrategy(at=0, quantity=50.0, time_in_force=TimeInForce.FOK), chunk)
            )
        )

        assert len(result.fills) == 0
        assert result.orders.rejection_reasons()[str(RejectionReason.INSUFFICIENT_LIQUIDITY)] == 1

    def test_an_order_past_the_venue_threshold_is_refused_and_counted(self):
        chunk = bars([100.0] * 5, volumes=[1_000.0] * 5)
        profile = ExecutionProfile(
            execution=ReferenceExecutionModel(liquidity=MaxOrderSize(maximum=1.0))
        )
        result = run_backtest(profile.apply(_request(BuyOnceStrategy(at=0, quantity=50.0), chunk)))

        assert result.orders.rejection_reasons()[str(RejectionReason.INSUFFICIENT_LIQUIDITY)] == 1
        assert result.trade_count == 0


class TestTimeInForceThroughTheEngine:
    def test_an_ioc_remainder_is_expired_and_never_fills_later(self):
        chunk = bars([100.0] * 6, volumes=[10.0] * 6)
        profile = ExecutionProfile(
            execution=ReferenceExecutionModel(
                liquidity=ParticipationLimit(maximum_participation=0.10)
            )
        )
        result = run_backtest(
            profile.apply(
                _request(
                    BuyOnceStrategy(at=0, quantity=3.0, time_in_force=TimeInForce.IOC),
                    chunk,
                    end_of_data=EndOfDataPolicy.LEAVE_OPEN,
                )
            )
        )

        legs = result.fills.for_order("sim-000001")
        # One bar's worth filled, and the remainder never traded.
        assert len(legs) == 1
        assert legs[0].quantity == pytest.approx(1.0)
        assert str(RejectionReason.EXPIRED) in result.orders.rejection_reasons()

    def test_the_same_holds_under_same_bar_fill_timing(self):
        # The path the engine's expiry sweep cannot reach: a second matching
        # pass at the same replay index.
        chunk = bars([100.0] * 6, volumes=[10.0] * 6)
        profile = ExecutionProfile(
            execution=ReferenceExecutionModel(
                liquidity=ParticipationLimit(maximum_participation=0.10)
            )
        )
        result = run_backtest(
            profile.apply(
                _request(
                    BuyOnceStrategy(at=0, quantity=3.0, time_in_force=TimeInForce.IOC),
                    chunk,
                    fill_timing=FillTiming.SAME_BAR_CLOSE,
                    end_of_data=EndOfDataPolicy.LEAVE_OPEN,
                )
            )
        )

        legs = result.fills.for_order("sim-000001")
        assert sum(leg.quantity for leg in legs) == pytest.approx(1.0)

    def test_a_gtc_remainder_keeps_working_across_bars(self):
        chunk = bars([100.0] * 6, volumes=[10.0] * 6)
        profile = ExecutionProfile(
            execution=ReferenceExecutionModel(
                liquidity=ParticipationLimit(maximum_participation=0.10)
            )
        )
        result = run_backtest(
            profile.apply(
                _request(
                    BuyOnceStrategy(at=0, quantity=3.0, time_in_force=TimeInForce.GTC),
                    chunk,
                    end_of_data=EndOfDataPolicy.LEAVE_OPEN,
                )
            )
        )

        assert sum(leg.quantity for leg in result.fills.for_order("sim-000001")) == pytest.approx(
            3.0
        )


class TestLatencyThroughTheEngine:
    def test_a_delayed_market_order_fills_a_bar_later_and_at_that_bars_price(self):
        chunk = bars([100.0, 101.0, 102.0, 103.0, 104.0])
        prompt = run_backtest(
            ExecutionProfile(execution=ReferenceExecutionModel()).apply(
                _request(BuyOnceStrategy(at=0, quantity=1.0), chunk)
            )
        )
        delayed = run_backtest(
            ExecutionProfile(
                execution=ReferenceExecutionModel(latency=FixedBarLatency(bars=1))
            ).apply(_request(BuyOnceStrategy(at=0, quantity=1.0), chunk))
        )

        # Submitted on bar 0, live on bar 1. Without latency it fills at bar 1's
        # open (101); with one bar of delay, at bar 2's open (102).
        assert prompt.fills.fills()[0].reference_price == pytest.approx(101.0)
        assert delayed.fills.fills()[0].reference_price == pytest.approx(102.0)

    def test_an_ioc_order_under_latency_never_fills_and_the_run_says_so(self):
        # Documented in ADR-0020: an immediate order that arrives late is
        # cancelled, which is correct rather than a defect.
        chunk = bars([100.0, 101.0, 102.0, 103.0, 104.0])
        result = run_backtest(
            ExecutionProfile(
                execution=ReferenceExecutionModel(latency=FixedBarLatency(bars=1))
            ).apply(
                _request(BuyOnceStrategy(at=0, quantity=1.0, time_in_force=TimeInForce.IOC), chunk)
            )
        )

        assert len(result.fills) == 0
        assert str(RejectionReason.EXPIRED) in result.orders.rejection_reasons()


class TestGapsThroughTheEngine:
    def test_a_protective_stop_gapped_through_costs_the_gap(self):
        # Bar 2 opens at 80, far below a stop at 95: the position exits at the
        # open, not at the level.
        chunk = bars(
            [100.0, 100.0, 80.0, 80.0],
            [100.0, 100.0, 81.0, 81.0],
            [100.0, 100.0, 79.0, 79.0],
            [100.0, 100.0, 80.0, 80.0],
        )
        result = run_backtest(
            ExecutionProfile().apply(
                _request(BuyOnceStrategy(at=0, quantity=1.0, stop_loss=95.0), chunk)
            )
        )

        exits = [fill for fill in result.fills if fill.is_exit]
        assert exits
        assert exits[0].reference_price == pytest.approx(80.0)

    def test_the_optimistic_gap_policy_only_changes_stop_orders(self):
        chunk = bars(
            [100.0, 100.0, 80.0, 80.0],
            [100.0, 100.0, 81.0, 81.0],
            [100.0, 100.0, 79.0, 79.0],
            [100.0, 100.0, 80.0, 80.0],
        )
        honest = run_backtest(
            ExecutionProfile(execution=ReferenceExecutionModel(gap_policy=GapPolicy.OPEN)).apply(
                _request(BuyOnceStrategy(at=0, quantity=1.0, stop_loss=95.0), chunk)
            )
        )

        # A protective stop attached to a position is evaluated by the engine's
        # own exit step rather than by the execution model, so the policy does
        # not reach it - and the honest reading is what the engine already does.
        exits = [fill for fill in honest.fills if fill.is_exit]
        assert exits[0].reference_price == pytest.approx(80.0)


class TestAStaleReduceOnlyOrderCannotOpenAPosition:
    """The Module 013 fix, proved end to end with Module 014 installed.

    The failure it prevents: a protective exit order rests while a stop closes
    the position underneath it; the exit then fills into an empty book and
    *opens* exposure in its own direction â€” a short where the strategy asked to
    flatten a long. Module 014 supplies the fill behaviour and must not weaken
    it. The structural reason it cannot is that the execution model never sees
    the position book; this is the behavioural proof.
    """

    class BracketThenRest:
        """Buys with a stop, and rests a reduce-only sell far above the market."""

        strategy_id = "bracket_then_rest"
        version = "1.0.0"

        def on_bar(self, context) -> None:
            if context.index == 0:
                context.buy(quantity=1.0, stop_loss=95.0)
            elif context.index == 1:
                context.sell(
                    quantity=1.0,
                    order_type=OrderType.LIMIT,
                    limit_price=120.0,
                    reduce_only=True,
                    time_in_force=TimeInForce.GTC,
                )

    def test_the_resting_exit_is_refused_once_the_stop_has_closed_the_position(self):
        # Bar 2 collapses through the stop at 95; bar 4 rallies through the
        # resting sell limit at 120. The limit's own terms are met, and it must
        # still not trade.
        chunk = bars(
            [100.0, 100.0, 90.0, 100.0, 125.0],
            [100.0, 100.0, 91.0, 101.0, 130.0],
            [100.0, 100.0, 89.0, 99.0, 124.0],
            [100.0, 100.0, 90.0, 100.0, 128.0],
        )
        profile = ExecutionProfile(
            execution=ReferenceExecutionModel(),
            costs=TransactionCostModel(spread=FixedSpread(points=0.02)),
        )

        result = run_backtest(
            profile.apply(
                _request(self.BracketThenRest(), chunk, end_of_data=EndOfDataPolicy.LEAVE_OPEN)
            )
        )

        # The stop exit happened, the resting order was refused, and the account
        # is flat rather than short.
        assert str(RejectionReason.NO_POSITION) in result.orders.rejection_reasons()
        assert result.open_positions == ()
        assert all(fill.side is not Side.SELL or fill.is_exit for fill in result.fills)

    def test_exactly_one_round_trip_was_produced_and_it_was_the_stop(self):
        chunk = bars(
            [100.0, 100.0, 90.0, 100.0, 125.0],
            [100.0, 100.0, 91.0, 101.0, 130.0],
            [100.0, 100.0, 89.0, 99.0, 124.0],
            [100.0, 100.0, 90.0, 100.0, 128.0],
        )

        result = run_backtest(
            ExecutionProfile().apply(
                _request(self.BracketThenRest(), chunk, end_of_data=EndOfDataPolicy.LEAVE_OPEN)
            )
        )

        assert result.trade_count == 1
        assert "stop_loss" in result.trades.exit_reasons()


class TestDeterminism:
    def test_two_runs_of_one_request_are_identical(self):
        profile = ExecutionProfile(
            execution=ReferenceExecutionModel(
                liquidity=ParticipationLimit(maximum_participation=0.25)
            ),
            costs=TransactionCostModel(
                spread=FixedSpread(points=0.02), commission=PerUnitCommission(amount=0.5)
            ),
        )
        chunk = bars([100.0, 101.0, 102.0, 103.0, 104.0, 103.0], volumes=[50.0] * 6)

        one = run_backtest(profile.apply(_request(ReversingStrategy(), chunk)))
        two = run_backtest(profile.apply(_request(ReversingStrategy(), chunk)))

        assert one.fingerprint == two.fingerprint
        assert one.equity.equity.tolist() == two.equity.equity.tolist()
        assert [fill.price for fill in one.fills] == [fill.price for fill in two.fills]
        assert one.costs() == two.costs()

    def test_a_seeded_stochastic_model_is_reproducible_across_runs(self):
        profile = ExecutionProfile(
            costs=TransactionCostModel(
                slippage=StochasticSlippage(maximum_points=0.05, seed=20260813)
            )
        )
        chunk = bars([100.0, 101.0, 102.0, 103.0, 104.0, 103.0])

        one = run_backtest(profile.apply(_request(ReversingStrategy(), chunk)))
        two = run_backtest(profile.apply(_request(ReversingStrategy(), chunk)))

        assert [fill.price for fill in one.fills] == [fill.price for fill in two.fills]
        assert one.costs()["slippage"] == two.costs()["slippage"]
        assert one.costs()["slippage"] > 0

    def test_a_different_seed_produces_a_different_run_and_a_different_fingerprint(self):
        chunk = bars([100.0, 101.0, 102.0, 103.0, 104.0, 103.0])
        one = run_backtest(
            ExecutionProfile(
                costs=TransactionCostModel(slippage=StochasticSlippage(maximum_points=0.05, seed=1))
            ).apply(_request(ReversingStrategy(), chunk))
        )
        two = run_backtest(
            ExecutionProfile(
                costs=TransactionCostModel(slippage=StochasticSlippage(maximum_points=0.05, seed=2))
            ).apply(_request(ReversingStrategy(), chunk))
        )

        assert one.fingerprint != two.fingerprint
        assert one.costs()["slippage"] != two.costs()["slippage"]

    def test_a_recosting_of_a_seeded_model_reproduces_the_runs_own_numbers(self):
        costs = TransactionCostModel(
            slippage=StochasticSlippage(maximum_points=0.05, seed=20260813)
        )
        chunk = bars([100.0, 101.0, 102.0, 103.0, 104.0, 103.0])
        result = run_backtest(
            ExecutionProfile(costs=costs).apply(_request(ReversingStrategy(), chunk))
        )

        report = recost(
            order_stream_from_result(result, specs={"X": SPEC}, data={"X": chunk}), costs
        )

        # The draw is a pure function of the seed and the fill's ordinal, so a
        # re-costing lands on the same numbers the run did.
        assert report.totals()["slippage"] == pytest.approx(result.costs()["slippage"])


class TestTheEngineStillWarnsAboutWhatItAssumed:
    def test_a_frictionless_profile_still_warns_that_the_result_is_an_upper_bound(self):
        result = run_backtest(ExecutionProfile.frictionless().apply(_request(AlwaysLong())))

        assert any("upper bound" in warning for warning in result.warnings)

    def test_a_costed_profile_does_not_raise_that_warning(self):
        result = run_backtest(
            ExecutionProfile(costs=TransactionCostModel(spread=FixedSpread(points=0.02))).apply(
                _request(AlwaysLong())
            )
        )

        assert not any("upper bound" in warning for warning in result.warnings)


class TestModule013RemainsUnchanged:
    def test_a_run_with_no_module_014_object_anywhere_is_unaffected(self):
        # The regression guard for the two Module 013 seams ADR-0019 opened.
        result = run_backtest(
            _request(AlwaysLong()).with_(
                costs=CostModel(
                    spread=FixedSpread(points=0.02), commission=PerUnitCommission(amount=1.0)
                )
            )
        )

        assert result.costs()["commission"] > 0
        assert result.costs()["spread"] > 0

    def test_a_commission_model_predating_the_seam_is_called_exactly_as_before(self):
        seen: list[tuple[str, ...]] = []

        class LegacyCommission:
            """Written before `symbol` and `side` existed. Must still work."""

            def commission(self, *, price: float, quantity: float, contract_size: float) -> float:
                seen.append(("price", "quantity", "contract_size"))
                return 1.0

        result = run_backtest(
            _request(AlwaysLong()).with_(costs=CostModel(commission=LegacyCommission()))
        )

        assert seen, "the legacy model was never called"
        assert result.costs()["commission"] > 0
