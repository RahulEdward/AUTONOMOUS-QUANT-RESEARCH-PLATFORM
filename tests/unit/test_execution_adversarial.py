"""Deliberate attempts to break the execution layer.

Two rules are under test throughout, and they are the ones that decide whether a
backtest can be trusted:

**Reject invalid states.** A negative commission, a participation rate above
one, a stochastic model with no seed, a fill larger than the order - each is
refused with a typed error naming the parameter, at the point the mistake is
visible.

**Never silently repair a financial input.** Nothing here is clamped, clipped,
floored or rounded into range. A backtest whose inputs were quietly corrected is
a backtest of a specification nobody wrote, and it looks exactly like one that
was correct.

The distinction the suite keeps insisting on: an invalid *configuration* raises,
and a refused *order* is data. An order too large for its bar produces a
`MatchResult` carrying a `RejectionReason` and lands in the ledger where a
researcher can count it. Raising on that would abort a run over one order a
venue would simply have declined.
"""

from __future__ import annotations

import math
import random
from datetime import UTC, datetime, timedelta

import pytest

from aqrp.core.errors import ValidationError
from aqrp.domain.enums import OrderType, Side, TimeInForce
from aqrp.engine.costs import FixedSlippage, FixedSpread, NoCommission, PerUnitCommission
from aqrp.engine.enums import RejectionReason
from aqrp.engine.specs import ExecutionContext
from aqrp.execution import (
    UNAVAILABLE,
    CommissionTier,
    CompositeLiquidity,
    DurationLatency,
    ExecutionConfigurationError,
    FeeKind,
    FeeSchedule,
    FixedBarLatency,
    FixedFee,
    LinearImpact,
    LiquidityDecision,
    LiquidityFallback,
    MaxOrderSize,
    MaxQuantityPerBar,
    MinimumCommission,
    MinimumVolume,
    NotionalFee,
    OrderStream,
    ParticipationLimit,
    ParticipationSlippage,
    PerUnitFee,
    QuotedSpread,
    RecostingError,
    ReferenceExecutionModel,
    SessionSpread,
    SpreadWindow,
    SquareRootImpact,
    StochasticSlippage,
    SymbolCommission,
    SymbolSpread,
    TieredCommission,
    TimeInForceRules,
    TransactionCostModel,
    UnlimitedLiquidity,
    VolatilitySlippage,
    recost,
)
from tests.fixtures.engine import bars
from tests.fixtures.execution import COUNTING_SPEC, bar, context, order, recorded

pytestmark = pytest.mark.unit


class TestNegativeCostsAreRefused:
    """A cost that pays the strategy to trade is the one thing barred outright."""

    @pytest.mark.parametrize(
        "build",
        [
            pytest.param(lambda: SymbolSpread(spreads={"X": -0.01}, default=0.0), id="spread"),
            pytest.param(lambda: SymbolSpread(spreads={}, default=-0.01), id="spread-default"),
            pytest.param(lambda: VolatilitySlippage(fraction=-0.1), id="volatility-slippage"),
            pytest.param(
                lambda: ParticipationSlippage(coefficient=-1.0), id="participation-slippage"
            ),
            pytest.param(
                lambda: StochasticSlippage(maximum_points=-0.1, seed=1), id="stochastic-slippage"
            ),
            pytest.param(lambda: LinearImpact(coefficient=-0.5), id="linear-impact"),
            pytest.param(lambda: SquareRootImpact(coefficient=-0.5), id="root-impact"),
            pytest.param(
                lambda: MinimumCommission(schedule=NoCommission(), minimum=-1.0), id="commission"
            ),
            pytest.param(
                lambda: CommissionTier(threshold=0.0, per_unit=-1.0), id="commission-tier"
            ),
            pytest.param(
                lambda: FixedFee(kind=FeeKind.EXCHANGE, name="x", amount=-0.1), id="fixed-fee"
            ),
            pytest.param(
                lambda: PerUnitFee(kind=FeeKind.EXCHANGE, name="x", amount=-0.1), id="per-unit-fee"
            ),
            pytest.param(
                lambda: NotionalFee(kind=FeeKind.REGULATORY, name="x", basis_points=-1.0),
                id="notional-fee",
            ),
            pytest.param(
                lambda: QuotedSpread(quotes={("X", 1): -0.5}, fallback=0.1), id="crossed-quote"
            ),
        ],
    )
    def test_a_negative_parameter_is_refused_at_construction(self, build):
        with pytest.raises(ExecutionConfigurationError):
            build()

    @pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
    def test_a_non_finite_parameter_is_refused(self, value):
        with pytest.raises(ExecutionConfigurationError):
            VolatilitySlippage(fraction=value)

    def test_the_message_names_the_parameter_rather_than_the_arithmetic(self):
        with pytest.raises(ExecutionConfigurationError) as caught:
            PerUnitFee(kind=FeeKind.EXCHANGE, name="venue", amount=-0.1)

        assert "venue" in caught.value.context["parameter"]
        assert caught.value.context["value"] == "-0.1"

    def test_a_third_party_model_returning_a_credit_is_caught_at_the_fill(self):
        class PaysTheStrategy:
            def slippage(self, **_kwargs: object) -> float:
                return -5.0

        costs = TransactionCostModel(slippage=PaysTheStrategy())

        with pytest.raises(ExecutionConfigurationError, match="negative or non-finite"):
            costs.breakdown(reference_price=100.0, quantity=1.0, side=Side.BUY, spec=COUNTING_SPEC)

    def test_a_third_party_commission_returning_a_credit_is_caught_too(self):
        class Rebates:
            def commission(self, **_kwargs: object) -> float:
                return -1.0

        costs = TransactionCostModel(commission=Rebates())

        with pytest.raises(ExecutionConfigurationError):
            costs.breakdown(reference_price=100.0, quantity=1.0, side=Side.BUY, spec=COUNTING_SPEC)


class TestExtremeCosts:
    """Very large and very small costs, and the boundary where a price dies."""

    def test_a_zero_spread_is_permitted_and_records_that_it_charged_nothing(self):
        costs = TransactionCostModel(spread=FixedSpread(points=0.0))

        breakdown = costs.breakdown(
            reference_price=100.0, quantity=1.0, side=Side.BUY, spec=COUNTING_SPEC
        )

        assert breakdown.spread_cost == 0.0
        assert breakdown.fill_price == 100.0

    def test_a_spread_that_drives_the_price_below_zero_raises_rather_than_filling(self):
        costs = TransactionCostModel(spread=FixedSpread(points=400.0))

        with pytest.raises(ExecutionConfigurationError, match="zero or below") as caught:
            costs.breakdown(reference_price=100.0, quantity=1.0, side=Side.SELL, spec=COUNTING_SPEC)

        # The context names every component, so the offending one is identifiable
        # without re-running under a debugger.
        assert caught.value.context["reference_price"] == 100.0
        assert caught.value.context["half_spread"] == 200.0

    def test_a_price_driven_exactly_to_zero_is_refused_too(self):
        costs = TransactionCostModel(slippage=FixedSlippage(points=100.0))

        with pytest.raises(ExecutionConfigurationError):
            costs.breakdown(reference_price=100.0, quantity=1.0, side=Side.SELL, spec=COUNTING_SPEC)

    def test_an_enormous_slippage_on_a_buy_is_permitted_because_it_is_adverse(self):
        # A buy filled 1,000 points high is a catastrophic fill and a legitimate
        # one; only a *favourable* extreme is a contradiction.
        costs = TransactionCostModel(slippage=FixedSlippage(points=1_000.0))

        breakdown = costs.breakdown(
            reference_price=100.0, quantity=1.0, side=Side.BUY, spec=COUNTING_SPEC
        )

        assert breakdown.fill_price == pytest.approx(1_100.0)
        assert breakdown.slippage_cost == pytest.approx(1_000.0)

    def test_a_non_finite_reference_price_is_refused(self):
        costs = TransactionCostModel.frictionless()

        for price in (math.nan, math.inf):
            with pytest.raises(ExecutionConfigurationError):
                costs.breakdown(
                    reference_price=price, quantity=1.0, side=Side.BUY, spec=COUNTING_SPEC
                )


class TestImpossibleQuantities:
    """Nothing trades a size that is zero, negative, infinite or not a number."""

    @pytest.mark.parametrize("quantity", [0.0, -1.0, math.nan, math.inf])
    def test_a_costed_fill_needs_a_positive_finite_quantity(self, quantity):
        with pytest.raises(ExecutionConfigurationError, match="positive, finite quantity"):
            TransactionCostModel.frictionless().breakdown(
                reference_price=100.0, quantity=quantity, side=Side.BUY, spec=COUNTING_SPEC
            )

    def test_a_fill_can_never_exceed_the_orders_remaining_quantity(self):
        class OverfillsEverything:
            def capacity(self, **_kwargs: object):
                return LiquidityDecision.of(1e9)

            def fingerprint(self) -> dict[str, object]:
                return {"liquidity": "adversarial"}

        model = ReferenceExecutionModel(liquidity=OverfillsEverything())

        result = model.match(order(quantity=10.0), context())

        # The capacity is a ceiling, never a floor. The order asked for ten.
        assert result.quantity == 10.0

    def test_a_partly_filled_order_never_fills_more_than_what_is_left(self):
        model = ReferenceExecutionModel(liquidity=UnlimitedLiquidity())

        result = model.match(order(quantity=10.0, filled_quantity=7.0), context(is_first_bar=False))

        assert result.quantity == pytest.approx(3.0)

    def test_a_tiny_order_is_priced_rather_than_rounded_away(self):
        breakdown = TransactionCostModel(spread=FixedSpread(points=0.02)).breakdown(
            reference_price=100.0, quantity=1e-8, side=Side.BUY, spec=COUNTING_SPEC
        )

        assert breakdown.quantity == 1e-8
        assert breakdown.spread_cost == pytest.approx(1e-10)


class TestVolumeIsNeverFabricated:
    """Missing volume is a stated policy, not a guess."""

    @pytest.mark.parametrize("volume", [0.0, -1.0, math.nan])
    def test_the_default_fallback_applies_no_constraint(self, volume):
        model = ParticipationLimit(maximum_participation=0.1)

        decision = model.capacity(quantity=100.0, bar=bar(volume=volume), spec=COUNTING_SPEC)

        # IGNORE by default: an FX feed publishing no volume must not silently
        # disable every backtest run against it.
        assert decision.quantity == math.inf
        assert decision.refused is False
        # And it carries no note, deliberately: the constraint did nothing, and
        # annotating every fill of a volume-less feed with "no volume reported"
        # would put a line on every bar of an FX run. The two fallbacks that
        # *change* an outcome are the ones that explain themselves.
        assert decision.note == ""

    @pytest.mark.parametrize("volume", [0.0, math.nan])
    def test_the_refusing_fallback_refuses_and_says_why(self, volume):
        model = ParticipationLimit(
            maximum_participation=0.1, without_volume=LiquidityFallback.REFUSE
        )

        decision = model.capacity(quantity=100.0, bar=bar(volume=volume), spec=COUNTING_SPEC)

        assert decision.refused is True
        assert "no volume" in decision.note

    def test_the_no_fill_fallback_leaves_the_order_resting(self):
        model = ReferenceExecutionModel(
            liquidity=ParticipationLimit(
                maximum_participation=0.1, without_volume=LiquidityFallback.NO_FILL
            )
        )

        result = model.match(order(quantity=10.0), context(bar(volume=0.0)))

        assert result.quantity == 0.0
        assert result.rejection is None

    def test_a_volume_aware_slippage_model_charges_its_stated_fallback(self):
        model = ParticipationSlippage(coefficient=1.0, without_volume=0.05)

        # No volume: the declared fallback, not zero. A model that charged
        # nothing would appear to price size and would not.
        assert model.slippage(price=100.0, quantity=1.0, bar=bar(volume=0.0)) == pytest.approx(0.05)
        assert model.slippage(price=100.0, quantity=1.0, bar=None) == pytest.approx(0.05)

    def test_an_impact_model_without_volume_falls_back_rather_than_dividing_by_zero(self):
        for model in (
            LinearImpact(coefficient=0.5, without_volume=0.02),
            SquareRootImpact(coefficient=0.5, without_volume=0.02),
        ):
            assert model.impact(
                price=100.0, quantity=1e6, bar=bar(volume=0.0), spec=COUNTING_SPEC
            ) == pytest.approx(0.02)


class TestHugeAndTinyOrders:
    """An order far larger than the market, and one far smaller."""

    def test_an_order_past_the_venue_threshold_is_refused_rather_than_trimmed(self):
        model = ReferenceExecutionModel(liquidity=MaxOrderSize(maximum=100.0))

        result = model.match(order(quantity=5_000.0), context())

        # Refused, not filled at 100: "you get part of it" and "this would not
        # have been accepted" are different claims.
        assert result.quantity == 0.0
        assert result.rejection is RejectionReason.INSUFFICIENT_LIQUIDITY
        assert "threshold" in result.note

    def test_a_huge_order_against_a_thin_bar_fills_only_what_traded(self):
        model = ReferenceExecutionModel(liquidity=ParticipationLimit(maximum_participation=0.05))

        result = model.match(order(quantity=1e9), context(bar(volume=100.0)))

        assert result.quantity == pytest.approx(5.0)

    def test_a_thin_bar_below_the_minimum_refuses_the_order(self):
        model = ReferenceExecutionModel(liquidity=MinimumVolume(minimum=1_000.0))

        result = model.match(order(quantity=1.0), context(bar(volume=5.0)))

        assert result.rejection is RejectionReason.INSUFFICIENT_LIQUIDITY
        assert "threshold" in result.note

    def test_composed_constraints_take_the_tightest_and_name_the_binding_one(self):
        model = CompositeLiquidity(
            (
                ParticipationLimit(maximum_participation=0.5),
                MaxQuantityPerBar(maximum=7.0),
            )
        )

        decision = model.capacity(quantity=900.0, bar=bar(volume=1_000.0), spec=COUNTING_SPEC)

        assert decision.quantity == pytest.approx(7.0)
        assert "per bar" in decision.note

    def test_a_refusal_from_any_component_refuses_the_whole(self):
        model = CompositeLiquidity(
            (ParticipationLimit(maximum_participation=0.5), MaxOrderSize(maximum=10.0))
        )

        decision = model.capacity(quantity=900.0, bar=bar(volume=1e9), spec=COUNTING_SPEC)

        assert decision.refused is True


class TestUntradeableBars:
    """A bar that cannot support a fill refuses one, at any size."""

    @pytest.mark.parametrize(
        ("open_", "high", "low", "close"),
        [
            (math.nan, 100.0, 100.0, 100.0),
            (100.0, math.inf, 100.0, 100.0),
            (100.0, 95.0, 105.0, 100.0),
        ],
    )
    def test_a_non_finite_or_inverted_bar_is_refused(self, open_, high, low, close):
        result = ReferenceExecutionModel().match(
            order(), context(bar(open=open_, high=high, low=low, close=close))
        )

        assert result.rejection is RejectionReason.UNTRADEABLE_BAR

    def test_a_zero_range_bar_is_perfectly_tradeable(self):
        result = ReferenceExecutionModel().match(
            order(), context(bar(open=100.0, high=100.0, low=100.0, close=100.0))
        )

        assert result.quantity == 10.0


class TestStochasticModelsRequireASeed:
    """A stochastic cost model that a caller can forget to seed is unusable."""

    def test_the_seed_has_no_default(self):
        with pytest.raises(TypeError):
            StochasticSlippage(maximum_points=0.1)  # type: ignore[call-arg]

    @pytest.mark.parametrize("seed", [-1, 2**32, 2**40])
    def test_a_seed_outside_the_supported_range_is_refused(self, seed):
        with pytest.raises(ValidationError):
            StochasticSlippage(maximum_points=0.1, seed=seed)

    def test_an_inverted_pair_of_bounds_is_refused(self):
        with pytest.raises(ExecutionConfigurationError, match="below its minimum"):
            StochasticSlippage(maximum_points=0.01, minimum_points=0.05, seed=1)

    def test_the_draw_does_not_touch_the_global_random_state(self):
        model = StochasticSlippage(maximum_points=0.1, seed=99)

        random.seed(1234)
        expected = random.random()  # noqa: S311 - probing the global state, not securing anything
        random.seed(1234)
        model.slippage(price=1.0, quantity=1.0, sequence=5)
        actual = random.random()  # noqa: S311 - probing the global state, not securing anything

        assert actual == expected


class TestInvalidRatesAndBounds:
    """A rate outside its interval is refused rather than clipped."""

    @pytest.mark.parametrize("rate", [0.0, -0.1, 1.5, math.nan, math.inf])
    def test_a_participation_rate_outside_zero_to_one_is_refused(self, rate):
        with pytest.raises(ExecutionConfigurationError, match=r"\(0, 1\]"):
            ParticipationLimit(maximum_participation=rate)

    @pytest.mark.parametrize(
        "build",
        [
            pytest.param(
                lambda: VolatilitySlippage(fraction=0.1, floor_points=1.0, cap_points=0.5),
                id="volatility-slippage",
            ),
            pytest.param(
                lambda: ParticipationSlippage(coefficient=0.1, floor_points=1.0, cap_points=0.5),
                id="participation-slippage",
            ),
            pytest.param(
                lambda: LinearImpact(coefficient=0.1, floor_points=1.0, cap_points=0.5),
                id="linear-impact",
            ),
            pytest.param(
                lambda: SquareRootImpact(coefficient=0.1, floor_points=1.0, cap_points=0.5),
                id="root-impact",
            ),
            pytest.param(
                lambda: NotionalFee(
                    kind=FeeKind.OTHER, name="x", basis_points=1.0, minimum=5.0, maximum=1.0
                ),
                id="notional-fee",
            ),
        ],
    )
    def test_a_cap_below_its_floor_is_a_contradiction_and_is_refused(self, build):
        with pytest.raises(ExecutionConfigurationError, match="cannot be satisfied"):
            build()

    @pytest.mark.parametrize("maximum", [0.0, -5.0])
    def test_a_zero_or_negative_size_cap_is_refused(self, maximum):
        with pytest.raises(ExecutionConfigurationError):
            MaxQuantityPerBar(maximum=maximum)
        with pytest.raises(ExecutionConfigurationError):
            MaxOrderSize(maximum=maximum)

    @pytest.mark.parametrize("minute", [-1, 1_440, 5_000, 1.5, True])
    def test_a_spread_window_outside_the_day_is_refused(self, minute):
        with pytest.raises(ExecutionConfigurationError):
            SpreadWindow(start_minute=minute, end_minute=100, points=0.001)


class TestLatencyCreatesNoFakePrecision:
    """Fractional bars are refused; a negative delay is refused."""

    @pytest.mark.parametrize("bars", [-1, 0.5, 1.5, "2", True])
    def test_a_delay_that_is_not_a_whole_non_negative_number_of_bars_is_refused(self, bars):
        with pytest.raises(ExecutionConfigurationError, match="whole number"):
            FixedBarLatency(bars=bars)

    def test_a_negative_duration_is_refused(self):
        with pytest.raises(ExecutionConfigurationError, match="cannot be negative"):
            DurationLatency(delay=timedelta(seconds=-1), bar_duration=timedelta(minutes=1))

    def test_a_zero_bar_duration_is_refused(self):
        with pytest.raises(ExecutionConfigurationError):
            DurationLatency(delay=timedelta(seconds=1), bar_duration=timedelta(0))


class TestTheRemainderRulesCannotBeEvaded:
    """A cancelled remainder never fills. Tested where the engine cannot help."""

    def test_a_cancelled_ioc_remainder_is_refused_on_the_same_bar(self):
        model = ReferenceExecutionModel()
        partly = order(quantity=100.0, time_in_force=TimeInForce.IOC, filled_quantity=40.0)

        # Same index, unlimited liquidity, a bar that would fill it instantly:
        # every reason to fill except the one that matters.
        result = model.match(partly, context(bar(volume=1e9), permits_same_bar=True))

        assert result.quantity == 0.0
        assert result.rejection is RejectionReason.EXPIRED

    def test_a_fill_or_kill_order_never_trades_a_partial_quantity(self):
        model = ReferenceExecutionModel(liquidity=ParticipationLimit(maximum_participation=0.01))

        for volume in (100.0, 1_000.0, 9_999.0):
            result = model.match(
                order(quantity=100.0, time_in_force=TimeInForce.FOK),
                context(bar(volume=volume)),
            )
            assert result.quantity == 0.0
            assert result.rejection is RejectionReason.INSUFFICIENT_LIQUIDITY

    def test_a_gtc_remainder_keeps_its_original_terms_and_is_not_repriced(self):
        model = ReferenceExecutionModel(liquidity=ParticipationLimit(maximum_participation=0.5))
        # A limit at 96 that filled half must still be a limit at 96, so a bar
        # whose low is 97 fills nothing.
        partly = order(
            quantity=100.0,
            order_type=OrderType.LIMIT,
            limit_price=96.0,
            filled_quantity=50.0,
        )

        result = model.match(
            partly,
            context(bar(open=100.0, high=101.0, low=97.0, close=99.0), is_first_bar=False),
        )

        assert result.quantity == 0.0
        assert result.rejection is None

    def test_a_rules_mapping_missing_a_time_in_force_is_refused(self):
        with pytest.raises(ExecutionConfigurationError, match="every time in force"):
            TimeInForceRules({TimeInForce.GTC: None})  # type: ignore[dict-item]


class TestStaleReduceOnlyOrders:
    """The Module 013 fix is preserved: a stale exit cannot open a position."""

    def test_the_execution_model_does_not_bypass_the_engines_revalidation(self):
        # Module 014 supplies fill behaviour; the engine owns the order
        # lifecycle, and the reduce-only re-check lives there deliberately. The
        # model must not short-circuit it - it does not even see the position
        # book, which is the structural reason it cannot.
        fields = set(ExecutionContext.__dataclass_fields__)

        assert "positions" not in fields
        assert "portfolio" not in fields
        assert "account" not in fields

    def test_a_reduce_only_order_matches_normally_and_is_settled_by_the_engine(self):
        result = ReferenceExecutionModel().match(order(reduce_only=True), context())

        # The model returns a match; whether it is *allowed* is the engine's
        # question, asked again at fill time against the live position book.
        assert result.quantity == 10.0


class TestDuplicateAndMalformedStreams:
    """A re-costing refuses what it cannot price rather than guessing."""

    def test_a_stream_naming_an_instrument_with_no_terms_is_refused(self):
        stream = OrderStream(fills=(recorded(symbol="ES"),), specs={"X": COUNTING_SPEC})

        with pytest.raises(RecostingError, match="no trading terms"):
            recost(stream, TransactionCostModel.frictionless())

    def test_a_stream_whose_bars_do_not_cover_a_fill_is_refused(self):
        stream = OrderStream(
            fills=(recorded(index=500),),
            specs={"X": COUNTING_SPEC},
            bars={"X": bars([100.0, 101.0, 102.0])},
        )

        with pytest.raises(RecostingError, match="do not cover"):
            recost(stream, TransactionCostModel.frictionless())

    def test_two_reports_over_different_streams_cannot_be_differenced(self):
        one = recost(
            OrderStream(fills=(recorded(quantity=10.0),), specs={"X": COUNTING_SPEC}),
            TransactionCostModel.frictionless(),
        )
        two = recost(
            OrderStream(fills=(recorded(quantity=20.0),), specs={"X": COUNTING_SPEC}),
            TransactionCostModel.frictionless(),
        )

        assert not one.prices_the_same_decisions_as(two)
        with pytest.raises(RecostingError, match="different order streams"):
            one.difference(two)

    def test_duplicate_fill_identifiers_change_the_streams_identity(self):
        # Two streams that differ only in that one records a leg twice are not
        # the same decisions, and their digests must say so - otherwise a
        # duplicated fill would be silently comparable with the original.
        once = OrderStream(fills=(recorded(sequence=1),), specs={"X": COUNTING_SPEC})
        twice = OrderStream(
            fills=(recorded(sequence=1), recorded(sequence=1)), specs={"X": COUNTING_SPEC}
        )

        assert once.digest() != twice.digest()

    def test_a_stream_with_no_bars_prices_a_model_that_needs_none(self):
        stream = OrderStream(fills=(recorded(),), specs={"X": COUNTING_SPEC})

        report = recost(stream, TransactionCostModel(spread=FixedSpread(points=0.02)))

        assert report.totals()["spread"] == pytest.approx(0.1)


class TestMalformedSchedules:
    """A schedule assembled wrongly fails at construction, not at bar 200,000."""

    def test_a_symbol_schedule_without_a_default_is_refused(self):
        with pytest.raises(ExecutionConfigurationError, match="must declare a default"):
            SymbolCommission(schedules={"ES": PerUnitCommission(amount=1.0)})

    def test_a_symbol_schedule_holding_a_non_model_is_refused(self):
        with pytest.raises(ExecutionConfigurationError, match="not a commission model"):
            SymbolCommission(schedules={"ES": "2.10"}, default=NoCommission())

    def test_a_fee_schedule_holding_a_non_fee_is_refused(self):
        with pytest.raises(ExecutionConfigurationError, match="not a fee model"):
            FeeSchedule((object(),))

    def test_a_minimum_commission_wrapping_a_non_model_is_refused(self):
        with pytest.raises(ExecutionConfigurationError, match="must wrap a commission model"):
            MinimumCommission(schedule=object(), minimum=1.0)

    def test_a_tiered_schedule_with_no_bands_is_refused(self):
        with pytest.raises(ExecutionConfigurationError, match="at least one band"):
            TieredCommission(tiers=())

    def test_a_tiered_schedule_that_does_not_start_at_zero_is_refused(self):
        with pytest.raises(ExecutionConfigurationError, match="must start at zero"):
            TieredCommission(tiers=(CommissionTier(threshold=100.0, per_unit=1.0),))

    def test_two_bands_sharing_a_threshold_are_refused(self):
        with pytest.raises(ExecutionConfigurationError, match="share a threshold"):
            TieredCommission(
                tiers=(
                    CommissionTier(threshold=0.0, per_unit=1.0),
                    CommissionTier(threshold=0.0, per_unit=2.0),
                )
            )


class TestSameBarAndMultipleFills:
    """Repeated matching at one index must not double-fill an order."""

    def test_a_fully_filled_order_is_not_offered_a_second_fill(self):
        model = ReferenceExecutionModel()
        done = order(quantity=10.0, filled_quantity=10.0)

        result = model.match(done, context(permits_same_bar=True))

        # Nothing remains, so nothing trades - and it is not an error.
        assert result.quantity == 0.0
        assert result.rejection is None

    def test_a_same_bar_market_order_fills_at_the_close_not_the_open(self):
        model = ReferenceExecutionModel()
        submitted_now = order(submitted_index=1, activation_index=1)

        result = model.match(
            submitted_now,
            context(
                bar(index=1, open=100.0, high=105.0, low=95.0, close=104.0), permits_same_bar=True
            ),
        )

        assert result.reference_price == 104.0
        assert result.note == "same_bar_close"

    def test_a_later_bar_never_uses_the_same_bar_close_rule(self):
        model = ReferenceExecutionModel()
        submitted_earlier = order(submitted_index=0, activation_index=1)

        result = model.match(
            submitted_earlier,
            context(
                bar(index=1, open=100.0, high=105.0, low=95.0, close=104.0), permits_same_bar=True
            ),
        )

        assert result.reference_price == 100.0
        assert result.note == "market_open"


class TestFingerprintsCannotCollide:
    """Two models that price differently must be distinguishable in a manifest."""

    def test_every_material_setting_changes_the_execution_fingerprint(self):
        base = ReferenceExecutionModel()
        variants = [
            ReferenceExecutionModel(
                gap_policy=__import__("aqrp.execution", fromlist=["GapPolicy"]).GapPolicy.LEVEL
            ),
            ReferenceExecutionModel(liquidity=ParticipationLimit(maximum_participation=0.1)),
            ReferenceExecutionModel(latency=FixedBarLatency(bars=1)),
            ReferenceExecutionModel(name_suffix="venue-b"),
        ]

        for variant in variants:
            assert variant.fingerprint() != base.fingerprint()

    def test_every_cost_component_changes_the_cost_digest(self):
        base = TransactionCostModel()
        variants = [
            TransactionCostModel(spread=FixedSpread(points=0.01)),
            TransactionCostModel(slippage=FixedSlippage(points=0.01)),
            TransactionCostModel(impact=LinearImpact(coefficient=0.1)),
            TransactionCostModel(commission=PerUnitCommission(amount=1.0)),
            TransactionCostModel(
                fees=FeeSchedule((FixedFee(kind=FeeKind.EXCHANGE, name="x", amount=0.1),))
            ),
        ]

        digests = {variant.digest() for variant in variants}
        assert base.digest() not in digests
        assert len(digests) == len(variants)

    def test_a_model_publishing_no_fingerprint_still_leaves_a_trace(self):
        class Anonymous:
            def half_spread(self, **_kwargs: object) -> float:
                return 0.0

        one = TransactionCostModel(spread=Anonymous())
        two = TransactionCostModel()

        # It cannot vanish from the manifest: that would make two incomparable
        # runs produce the same identity.
        assert one.fingerprint()["spread"] == "Anonymous"
        assert one.digest() != two.digest()


class TestQuotedSpreadCarryPolicy:
    """A stale quote is carried only when the caller asked for it."""

    def test_by_default_a_missing_quote_takes_the_fallback(self):
        model = QuotedSpread(quotes={("X", 1): 1.0}, fallback=0.10)

        assert model.half_spread(price=100.0, bar=bar(index=9)) == pytest.approx(0.05)

    def test_carrying_the_last_quote_is_opt_in_and_never_reaches_forward(self):
        model = QuotedSpread(quotes={("X", 1): 1.0, ("X", 8): 3.0}, fallback=0.10, carry_last=True)

        # Bar 5 sees the quote from bar 1, not the one from bar 8.
        assert model.half_spread(price=100.0, bar=bar(index=5)) == pytest.approx(0.5)
        # Bar 0 precedes every quote and falls back rather than reading ahead.
        assert model.half_spread(price=100.0, bar=bar(index=0)) == pytest.approx(0.05)


class TestOneSidedFeesNeedADirection:
    """A one-sided fee with no direction supplied is not charged."""

    def test_a_sell_only_fee_is_not_guessed_at_when_the_side_is_unknown(self):
        fee = NotionalFee(
            kind=FeeKind.REGULATORY, name="sell_only", basis_points=10.0, applies_to=Side.SELL
        )

        assert fee.charge(price=100.0, quantity=1.0, contract_size=1.0, side=Side.SELL) > 0
        assert fee.charge(price=100.0, quantity=1.0, contract_size=1.0, side=Side.BUY) == 0.0
        # No direction: not charged. Guessing would silently double a round
        # trip's cost or halve it, with nothing in the result to say which.
        assert fee.charge(price=100.0, quantity=1.0, contract_size=1.0) == 0.0

    def test_a_schedule_omits_a_fee_it_did_not_levy_rather_than_reporting_a_zero(self):
        schedule = FeeSchedule(
            (
                PerUnitFee(kind=FeeKind.EXCHANGE, name="always", amount=1.0),
                PerUnitFee(kind=FeeKind.REGULATORY, name="sells", amount=1.0, applies_to=Side.SELL),
            )
        )

        charges = schedule.charges(price=100.0, quantity=1.0, contract_size=1.0, side=Side.BUY)

        assert [charge.name for charge in charges] == ["always"]


class TestUnavailableCostsAreNamed:
    """What the module cannot model is stated rather than approximated."""

    def test_the_unmodellable_holding_costs_are_listed_and_reach_the_manifest(self):
        assert any("financing" in entry for entry in UNAVAILABLE)
        assert any("borrow" in entry for entry in UNAVAILABLE)
        assert FeeSchedule().fingerprint()["unavailable"] == list(UNAVAILABLE)

    def test_an_impact_coefficient_has_no_default(self):
        # A shipped constant would carry the authority of a measurement.
        with pytest.raises(TypeError):
            LinearImpact()  # type: ignore[call-arg]
        with pytest.raises(TypeError):
            SquareRootImpact()  # type: ignore[call-arg]


class TestTimestampsStayUtc:
    """A session spread reads a UTC clock and says so."""

    def test_the_band_is_selected_from_the_utc_instant(self):
        model = SessionSpread(
            windows=(SpreadWindow(start_minute=0, end_minute=59, points=1.0),), default=0.0
        )

        assert model.fingerprint()["clock"] == "utc"
        assert model.half_spread(
            price=100.0, bar=bar(timestamp=datetime(2026, 1, 2, 0, 30, tzinfo=UTC))
        ) == pytest.approx(0.5)
        assert model.half_spread(
            price=100.0, bar=bar(timestamp=datetime(2026, 1, 2, 1, 30, tzinfo=UTC))
        ) == pytest.approx(0.0)
