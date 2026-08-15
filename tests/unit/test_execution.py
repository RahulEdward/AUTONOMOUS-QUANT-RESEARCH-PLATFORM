"""Unit tests for each execution and cost model in isolation.

The reference suite proves the arithmetic and the adversarial suite proves the
refusals. This one covers the rest of the surface: identities and fingerprints,
the bounds and fallbacks each model declares, the composition helpers, and the
protocol conformance that lets a Module 014 object drop into a Module 013 slot.

Fingerprints get more attention here than their line count suggests. They are
what a run manifest records, and two runs whose fingerprints collide are two
incomparable results that a report will place in the same table.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

import pytest

from aqrp.core.errors import ValidationError
from aqrp.domain.enums import OrderType, Side, TimeInForce
from aqrp.domain.orders import OrderRequest
from aqrp.engine import BacktestRequest
from aqrp.engine.costs import (
    FixedCommission,
    FixedSlippage,
    FixedSpread,
    NoCommission,
    NoSlippage,
    NoSpread,
    PercentageCommission,
    PerUnitCommission,
    RelativeSpread,
)
from aqrp.engine.enums import RejectionReason
from aqrp.engine.protocols import CommissionModel, ExecutionModel, SlippageModel, SpreadModel
from aqrp.execution import (
    UNLIMITED,
    ChargeSchedule,
    CommissionTier,
    CompositeLiquidity,
    CompositeSlippage,
    CostBreakdown,
    DurationLatency,
    ExecutionProfile,
    ExecutionReason,
    FeeCharge,
    FeeKind,
    FeeSchedule,
    FixedBarLatency,
    FixedFee,
    GapPolicy,
    LinearImpact,
    LiquidityDecision,
    LiquidityFallback,
    MaxOrderSize,
    MaxQuantityPerBar,
    MinimumCommission,
    MinimumVolume,
    NoImpact,
    NotionalFee,
    OrderStream,
    ParticipationLimit,
    ParticipationSlippage,
    PerUnitFee,
    QuotedSpread,
    ReferenceExecutionModel,
    RemainderPolicy,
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
    ZeroLatency,
    digest_of,
    fingerprint_of,
    protocols as mine,
    recost,
)
from aqrp.execution.protocols import FeeModel, LatencyModel, LiquidityModel, MarketImpactModel
from tests.fixtures.engine import AlwaysLong, bars, bars as build
from tests.fixtures.execution import COUNTING_SPEC, ES_SPEC, bar, context, order, recorded

pytestmark = pytest.mark.unit


class TestProtocolsAreReusedRatherThanRedeclared:
    """Module 014 satisfies Module 013's contracts; it does not copy them."""

    def test_the_re_exported_protocols_are_module_013s_own_objects(self):
        assert mine.SpreadModel is SpreadModel
        assert mine.SlippageModel is SlippageModel
        assert mine.CommissionModel is CommissionModel

    @pytest.mark.parametrize(
        "model",
        [
            SymbolSpread(spreads={"X": 0.01}, default=0.01),
            SessionSpread(default=0.01),
            QuotedSpread(fallback=0.01),
        ],
    )
    def test_every_spread_model_satisfies_the_module_013_protocol(self, model):
        assert isinstance(model, SpreadModel)
        assert model.half_spread(price=100.0) >= 0

    @pytest.mark.parametrize(
        "model",
        [
            VolatilitySlippage(fraction=0.1),
            ParticipationSlippage(coefficient=0.1),
            StochasticSlippage(maximum_points=0.1, seed=1),
            CompositeSlippage(),
        ],
    )
    def test_every_slippage_model_satisfies_the_module_013_protocol(self, model):
        assert isinstance(model, SlippageModel)
        assert model.slippage(price=100.0, quantity=1.0) >= 0

    @pytest.mark.parametrize(
        "model",
        [
            SymbolCommission(default=NoCommission()),
            TieredCommission(tiers=(CommissionTier(threshold=0.0, per_unit=1.0),)),
            MinimumCommission(schedule=NoCommission(), minimum=1.0),
            ChargeSchedule(),
        ],
    )
    def test_every_commission_model_satisfies_the_module_013_protocol(self, model):
        assert isinstance(model, CommissionModel)
        assert model.commission(price=100.0, quantity=1.0, contract_size=1.0) >= 0

    def test_the_execution_model_satisfies_the_module_013_protocol(self):
        model = ReferenceExecutionModel()

        assert isinstance(model, ExecutionModel)
        assert model.name
        assert isinstance(model.fingerprint(), dict)

    def test_the_new_protocols_accept_this_modules_implementations(self):
        assert isinstance(PerUnitFee(kind=FeeKind.EXCHANGE, name="x", amount=1.0), FeeModel)
        assert isinstance(LinearImpact(coefficient=0.1), MarketImpactModel)
        assert isinstance(ParticipationLimit(maximum_participation=0.1), LiquidityModel)
        assert isinstance(FixedBarLatency(bars=1), LatencyModel)


class TestFingerprints:
    """Everything that can change a fill appears in a manifest."""

    @pytest.mark.parametrize(
        ("model", "key", "value"),
        [
            (SymbolSpread(spreads={}, default=0.1), "spread", "per_symbol"),
            (SessionSpread(default=0.1), "spread", "session"),
            (QuotedSpread(fallback=0.1), "spread", "quoted"),
            (VolatilitySlippage(fraction=0.1), "slippage", "volatility"),
            (ParticipationSlippage(coefficient=0.1), "slippage", "participation"),
            (StochasticSlippage(maximum_points=0.1, seed=1), "slippage", "stochastic_uniform"),
            (NoImpact(), "impact", "none"),
            (LinearImpact(coefficient=0.1), "impact", "linear"),
            (SquareRootImpact(coefficient=0.1), "impact", "square_root"),
            (SymbolCommission(default=NoCommission()), "commission", "per_symbol"),
            (
                TieredCommission(tiers=(CommissionTier(threshold=0.0, per_unit=1.0),)),
                "commission",
                "tiered",
            ),
            (
                MinimumCommission(schedule=NoCommission(), minimum=1.0),
                "commission",
                "minimum",
            ),
            (UnlimitedLiquidity(), "liquidity", "unlimited"),
            (ParticipationLimit(maximum_participation=0.1), "liquidity", "participation"),
            (MaxQuantityPerBar(maximum=1.0), "liquidity", "max_quantity_per_bar"),
            (MinimumVolume(minimum=1.0), "liquidity", "minimum_volume"),
            (MaxOrderSize(maximum=1.0), "liquidity", "max_order_size"),
            (CompositeLiquidity(()), "liquidity", "composite"),
            (ZeroLatency(), "latency", "zero"),
            (FixedBarLatency(bars=1), "latency", "fixed_bars"),
            (
                DurationLatency(delay=timedelta(seconds=1), bar_duration=timedelta(minutes=1)),
                "latency",
                "duration",
            ),
            (FixedFee(kind=FeeKind.EXCHANGE, name="x", amount=1.0), "fee", "fixed"),
            (PerUnitFee(kind=FeeKind.EXCHANGE, name="x", amount=1.0), "fee", "per_unit"),
            (NotionalFee(kind=FeeKind.EXCHANGE, name="x", basis_points=1.0), "fee", "notional"),
        ],
    )
    def test_every_model_names_itself(self, model, key, value):
        assert model.fingerprint()[key] == value

    def test_a_fee_records_the_side_it_is_levied_on(self):
        both = PerUnitFee(kind=FeeKind.EXCHANGE, name="x", amount=1.0).fingerprint()
        sells = PerUnitFee(
            kind=FeeKind.REGULATORY, name="x", amount=1.0, applies_to=Side.SELL
        ).fingerprint()

        assert both["applies_to"] is None
        assert sells["applies_to"] == "sell"
        assert both != sells

    def test_a_quoted_spread_summarises_rather_than_inlining_a_million_quotes(self):
        model = QuotedSpread(quotes={("X", n): float(n) for n in range(1, 6)}, fallback=0.1)

        printed = model.fingerprint()

        assert printed["quotes"] == 5
        assert printed["minimum"] == 1.0
        assert printed["maximum"] == 5.0

    def test_an_empty_quote_file_reports_no_extremes_rather_than_zero(self):
        printed = QuotedSpread(fallback=0.1).fingerprint()

        assert printed["quotes"] == 0
        assert printed["minimum"] is None

    def test_a_duration_latency_records_the_stated_delay_and_the_bars_it_became(self):
        printed = DurationLatency(
            delay=timedelta(milliseconds=250), bar_duration=timedelta(minutes=1)
        ).fingerprint()

        # Both, because a caller who asked for a millisecond on a daily series
        # and one who asked for a whole bar are running different studies.
        assert printed["delay_seconds"] == 0.25
        assert printed["bars"] == 1

    def test_the_helper_falls_back_to_a_class_name(self):
        assert fingerprint_of(NoSpread(), "spread") == {"spread": "none"}
        assert fingerprint_of(object(), "slippage") == {"slippage": "object"}

    def test_a_model_returning_a_non_mapping_fingerprint_still_leaves_a_trace(self):
        class Odd:
            def fingerprint(self) -> str:
                return "not a mapping"

        assert fingerprint_of(Odd(), "spread") == {"spread": "Odd"}

    def test_a_digest_is_stable_and_order_independent(self):
        assert digest_of({"a": 1, "b": 2}, prefix="x") == digest_of({"b": 2, "a": 1}, prefix="x")
        assert digest_of({"a": 1}, prefix="x").startswith("x-")
        assert digest_of({"a": 1}, prefix="x") != digest_of({"a": 2}, prefix="x")


class TestSpreadModels:
    def test_a_symbol_spread_without_a_bar_cannot_know_the_instrument(self):
        model = SymbolSpread(spreads={"EURUSD": 0.0002}, default=0.0010)

        # The honest answer is the default, not a guess at which entry applies.
        assert model.half_spread(price=1.1) == pytest.approx(0.0005)

    def test_a_session_spread_without_a_bar_takes_the_default(self):
        model = SessionSpread(
            windows=(SpreadWindow(start_minute=0, end_minute=59, points=1.0),), default=0.02
        )

        assert model.half_spread(price=100.0) == pytest.approx(0.01)

    def test_the_first_matching_band_wins_rather_than_the_widest(self):
        model = SessionSpread(
            windows=(
                SpreadWindow(start_minute=0, end_minute=600, points=0.01, label="first"),
                SpreadWindow(start_minute=0, end_minute=600, points=9.99, label="second"),
            ),
            default=0.0,
        )

        assert model.half_spread(
            price=100.0, bar=bar(timestamp=datetime(2026, 1, 2, 5, 0, tzinfo=UTC))
        ) == pytest.approx(0.005)

    def test_a_band_that_does_not_wrap_reports_so(self):
        assert SpreadWindow(start_minute=60, end_minute=120, points=0.0).wraps_midnight is False
        assert SpreadWindow(start_minute=1_380, end_minute=60, points=0.0).wraps_midnight is True

    def test_a_quoted_spread_without_a_bar_takes_the_fallback(self):
        assert QuotedSpread(fallback=0.5).half_spread(price=100.0) == pytest.approx(0.25)


class TestSlippageModels:
    def test_volatility_slippage_uses_the_floor_when_the_bar_has_no_range(self):
        model = VolatilitySlippage(fraction=0.5, floor_points=0.02)

        assert model.slippage(
            price=100.0, quantity=1.0, bar=bar(open=100.0, high=100.0, low=100.0)
        ) == pytest.approx(0.02)
        assert model.slippage(price=100.0, quantity=1.0, bar=None) == pytest.approx(0.02)

    def test_volatility_slippage_is_capped_when_a_cap_is_declared(self):
        model = VolatilitySlippage(fraction=0.5, cap_points=1.0)

        # A violently wide bar is not what a single fill crossed.
        assert model.slippage(
            price=100.0, quantity=1.0, bar=bar(open=100.0, high=200.0, low=50.0)
        ) == pytest.approx(1.0)

    def test_participation_slippage_grows_with_the_orders_share_of_volume(self):
        model = ParticipationSlippage(coefficient=1.0)
        traded = bar(open=100.0, volume=1_000.0)

        small = model.slippage(price=100.0, quantity=10.0, bar=traded)
        large = model.slippage(price=100.0, quantity=100.0, bar=traded)

        assert small == pytest.approx(1.0)
        assert large == pytest.approx(10.0)

    def test_participation_slippage_respects_its_cap(self):
        model = ParticipationSlippage(coefficient=1.0, cap_points=2.0)

        assert model.slippage(
            price=100.0, quantity=100_000.0, bar=bar(volume=1_000.0)
        ) == pytest.approx(2.0)

    def test_a_composite_sums_its_two_components(self):
        model = CompositeSlippage(
            slippage_model=FixedSlippage(points=0.01), impact_model=LinearImpact(coefficient=0.5)
        )

        total = model.slippage(
            price=100.0, quantity=100.0, bar=bar(volume=1_000.0), spec=COUNTING_SPEC
        )

        # 0.01 drift + 100 * 0.1 * 0.5 = 5.0 impact.
        assert total == pytest.approx(5.01)

    def test_a_composite_names_both_components_separately(self):
        printed = CompositeSlippage(
            slippage_model=FixedSlippage(points=0.01), impact_model=LinearImpact(coefficient=0.5)
        ).fingerprint()

        assert printed["slippage"] == "fixed"
        assert printed["impact"] == "linear"

    def test_a_default_composite_charges_nothing(self):
        assert CompositeSlippage().slippage(price=100.0, quantity=1.0) == 0.0


class TestImpactModels:
    def test_no_impact_is_zero_at_any_size(self):
        assert NoImpact().impact(price=100.0, quantity=1e12) == 0.0

    def test_the_square_root_law_grows_with_the_root_of_participation(self):
        model = SquareRootImpact(coefficient=1.0)
        traded = bar(open=100.0, high=101.0, low=99.0, close=100.0, volume=10_000.0)

        # Relative range 2/100 = 0.02. Participation 100/10,000 = 0.01,
        # sqrt = 0.1: 100 * 1.0 * 0.02 * 0.1 = 0.20.
        one = model.impact(price=100.0, quantity=100.0, bar=traded)
        # Four times the size doubles the impact, not quadruples it.
        four = model.impact(price=100.0, quantity=400.0, bar=traded)

        assert one == pytest.approx(0.20)
        assert four == pytest.approx(2.0 * one)

    def test_a_bar_with_no_range_gives_no_volatility_and_falls_to_the_floor(self):
        model = SquareRootImpact(coefficient=1.0, floor_points=0.01)

        assert model.impact(
            price=100.0, quantity=100.0, bar=bar(open=100.0, high=100.0, low=100.0, volume=1e6)
        ) == pytest.approx(0.01)

    def test_a_non_finite_quantity_is_treated_as_unknown_participation(self):
        model = LinearImpact(coefficient=1.0, without_volume=0.05)

        assert model.impact(
            price=100.0, quantity=math.inf, bar=bar(volume=1_000.0)
        ) == pytest.approx(0.05)

    def test_impact_is_capped_when_a_cap_is_declared(self):
        model = LinearImpact(coefficient=1.0, cap_points=3.0)

        assert model.impact(price=100.0, quantity=1e6, bar=bar(volume=1_000.0)) == pytest.approx(
            3.0
        )


class TestCommissionModels:
    def test_a_symbol_schedule_falls_back_to_its_default_for_an_unlisted_symbol(self):
        model = SymbolCommission(
            schedules={"ES": PerUnitCommission(amount=2.0)},
            default=FixedCommission(amount=0.99),
        )

        assert model.commission(
            price=100.0, quantity=5.0, contract_size=1.0, symbol="NQ"
        ) == pytest.approx(0.99)

    def test_an_empty_symbol_selects_the_default(self):
        model = SymbolCommission(
            schedules={"ES": PerUnitCommission(amount=2.0)}, default=NoCommission()
        )

        assert model.commission(price=100.0, quantity=5.0, contract_size=1.0) == 0.0

    def test_a_symbol_schedule_forwards_to_a_nested_symbol_aware_model(self):
        model = SymbolCommission(
            schedules={
                "ES": MinimumCommission(schedule=PerUnitCommission(amount=1.0), minimum=10.0)
            },
            default=NoCommission(),
        )

        assert model.commission(
            price=100.0, quantity=2.0, contract_size=1.0, symbol="ES"
        ) == pytest.approx(10.0)

    def test_a_tiered_schedule_can_charge_on_notional_as_well_as_per_unit(self):
        model = TieredCommission(
            tiers=(CommissionTier(threshold=0.0, per_unit=1.0, basis_points=10.0),)
        )

        # 2 units * 1.00 = 2.00, plus 10 bps of 100 * 2 * 1 = 0.20.
        assert model.commission(price=100.0, quantity=2.0, contract_size=1.0) == pytest.approx(2.2)

    def test_a_tiered_schedule_charges_nothing_for_nothing(self):
        model = TieredCommission(tiers=(CommissionTier(threshold=0.0, per_unit=1.0),))

        assert model.commission(price=100.0, quantity=0.0, contract_size=1.0) == 0.0

    def test_a_symbol_schedule_names_every_entry_in_its_fingerprint(self):
        printed = SymbolCommission(
            schedules={"ES": PerUnitCommission(amount=2.0)}, default=NoCommission()
        ).fingerprint()

        assert printed["schedules"]["ES"]["commission"] == "per_unit"
        assert printed["default"]["commission"] == "none"

    def test_a_minimum_names_the_model_it_wraps(self):
        printed = MinimumCommission(
            schedule=PercentageCommission(basis_points=1.0), minimum=1.0
        ).fingerprint()

        assert printed["minimum"] == 1.0
        assert printed["schedule"]["commission"] == "percentage"


class TestFees:
    def test_a_charge_renders_its_kind_name_and_amount(self):
        charge = FeeCharge(kind=FeeKind.CLEARING, name="clearing", amount=0.25)

        assert charge.to_dict() == {"kind": "clearing", "name": "clearing", "amount": 0.25}

    def test_an_empty_schedule_charges_nothing_and_says_it_is_empty(self):
        schedule = FeeSchedule()

        assert not schedule
        assert schedule.total(price=100.0, quantity=1.0, contract_size=1.0) == 0.0
        assert schedule.charges(price=100.0, quantity=1.0, contract_size=1.0) == ()

    def test_a_populated_schedule_is_truthy(self):
        assert FeeSchedule((FixedFee(kind=FeeKind.EXCHANGE, name="x", amount=1.0),))

    def test_a_schedule_can_be_built_from_any_iterable(self):
        schedule = FeeSchedule.of([FixedFee(kind=FeeKind.EXCHANGE, name="x", amount=1.0)])

        assert schedule.total(price=100.0, quantity=1.0, contract_size=1.0) == 1.0

    def test_a_notional_fee_is_floored_and_capped(self):
        fee = NotionalFee(
            kind=FeeKind.REGULATORY, name="x", basis_points=10.0, minimum=1.0, maximum=5.0
        )

        # Tiny trade: floored at 1.00. Huge trade: capped at 5.00.
        assert fee.charge(price=1.0, quantity=1.0, contract_size=1.0) == pytest.approx(1.0)
        assert fee.charge(price=1e6, quantity=1.0, contract_size=1.0) == pytest.approx(5.0)

    @pytest.mark.parametrize(
        "fee",
        [
            FixedFee(kind=FeeKind.EXCHANGE, name="x", amount=1.0),
            PerUnitFee(kind=FeeKind.EXCHANGE, name="x", amount=1.0),
            NotionalFee(kind=FeeKind.EXCHANGE, name="x", basis_points=10.0),
        ],
    )
    def test_no_fee_is_charged_on_an_order_that_did_not_trade(self, fee):
        assert fee.charge(price=100.0, quantity=0.0, contract_size=1.0) == 0.0

    def test_a_fee_without_a_name_is_still_reported_under_its_kind(self):
        schedule = FeeSchedule((FixedFee(kind=FeeKind.OTHER, amount=1.0),))

        charges = schedule.charges(price=100.0, quantity=1.0, contract_size=1.0)

        assert charges[0].name == "other"


class TestLiquidityModels:
    def test_an_unconstrained_decision_reports_an_infinite_capacity(self):
        assert LiquidityDecision.unlimited().quantity == UNLIMITED
        assert (
            UnlimitedLiquidity().capacity(quantity=1e9, bar=bar(), spec=COUNTING_SPEC).quantity
            == UNLIMITED
        )

    def test_a_capacity_is_never_negative(self):
        assert LiquidityDecision.of(-5.0).quantity == 0.0

    def test_a_refusal_carries_its_reason(self):
        decision = LiquidityDecision.refuse("too big")

        assert decision.refused is True
        assert decision.quantity == 0.0
        assert decision.note == "too big"

    def test_a_thin_bar_can_be_configured_to_rest_rather_than_refuse(self):
        model = MinimumVolume(minimum=1_000.0, when_below=LiquidityFallback.NO_FILL)

        decision = model.capacity(quantity=1.0, bar=bar(volume=5.0), spec=COUNTING_SPEC)

        assert decision.refused is False
        assert decision.quantity == 0.0

    def test_a_thick_enough_bar_imposes_no_constraint(self):
        model = MinimumVolume(minimum=10.0)

        assert (
            model.capacity(quantity=1.0, bar=bar(volume=1_000.0), spec=COUNTING_SPEC).quantity
            == UNLIMITED
        )

    def test_a_minimum_volume_model_handles_a_bar_with_no_volume_by_policy(self):
        ignoring = MinimumVolume(minimum=10.0, without_volume=LiquidityFallback.IGNORE)
        refusing = MinimumVolume(minimum=10.0, without_volume=LiquidityFallback.REFUSE)

        assert (
            ignoring.capacity(quantity=1.0, bar=bar(volume=0.0), spec=COUNTING_SPEC).quantity
            == UNLIMITED
        )
        assert refusing.capacity(quantity=1.0, bar=bar(volume=0.0), spec=COUNTING_SPEC).refused

    def test_an_order_within_the_threshold_is_unconstrained(self):
        assert (
            MaxOrderSize(maximum=100.0)
            .capacity(quantity=50.0, bar=bar(), spec=COUNTING_SPEC)
            .quantity
            == UNLIMITED
        )

    def test_an_empty_composite_constrains_nothing(self):
        assert (
            CompositeLiquidity(()).capacity(quantity=1e9, bar=bar(), spec=COUNTING_SPEC).quantity
            == UNLIMITED
        )

    def test_a_composite_names_each_component_in_its_fingerprint(self):
        printed = CompositeLiquidity(
            (ParticipationLimit(maximum_participation=0.1), MaxOrderSize(maximum=10.0))
        ).fingerprint()

        assert [entry["liquidity"] for entry in printed["models"]] == [
            "participation",
            "max_order_size",
        ]


class TestLatencyModels:
    def test_zero_latency_delays_nothing(self):
        assert ZeroLatency().bars_delayed(order=order(), context=context()) == 0

    def test_a_fixed_delay_is_returned_unchanged(self):
        assert FixedBarLatency(bars=3).bars_delayed(order=order(), context=context()) == 3

    def test_a_duration_delay_reports_the_bars_it_quantised_to(self):
        model = DurationLatency(delay=timedelta(seconds=90), bar_duration=timedelta(minutes=1))

        # 1.5 bars rounds up to 2: rounding down would price a real delay low.
        assert model.bars == 2
        assert model.bars_delayed(order=order(), context=context()) == 2


class TestTimeInForceRules:
    def test_the_default_mapping_covers_every_member(self):
        rules = TimeInForceRules()

        assert {rules.policy_for(tif) for tif in TimeInForce} == {
            RemainderPolicy.REST,
            RemainderPolicy.CANCEL,
            RemainderPolicy.REJECT_PARTIAL,
        }

    def test_partial_fills_are_permitted_except_for_fill_or_kill(self):
        rules = TimeInForceRules()

        assert rules.permits_partial_fill(TimeInForce.GTC)
        assert rules.permits_partial_fill(TimeInForce.DAY)
        assert rules.permits_partial_fill(TimeInForce.IOC)
        assert not rules.permits_partial_fill(TimeInForce.FOK)

    def test_only_immediate_or_cancel_cancels_its_remainder(self):
        rules = TimeInForceRules()

        assert rules.cancels_remainder(TimeInForce.IOC)
        assert not rules.cancels_remainder(TimeInForce.GTC)

    def test_a_venue_may_override_the_mapping_and_the_manifest_records_it(self):
        strict = TimeInForceRules(
            {
                TimeInForce.GTC: RemainderPolicy.CANCEL,
                TimeInForce.DAY: RemainderPolicy.REST,
                TimeInForce.IOC: RemainderPolicy.CANCEL,
                TimeInForce.FOK: RemainderPolicy.REJECT_PARTIAL,
            }
        )

        assert strict.policy_for(TimeInForce.GTC) is RemainderPolicy.CANCEL
        assert strict.fingerprint() != TimeInForceRules().fingerprint()


class TestExecutionReason:
    def test_a_note_written_by_this_module_reads_back(self):
        assert ExecutionReason.from_note("stop_gap: filled at 90") is ExecutionReason.STOP_GAP
        assert ExecutionReason.from_note("market_open") is ExecutionReason.MARKET_OPEN

    def test_a_note_from_another_execution_model_reads_back_as_unknown(self):
        # Module 013 writes free text. Guessing the reason from it would be the
        # same guess the enumeration exists to avoid.
        assert (
            ExecutionReason.from_note("gapped through the level: filled at 90, level was 96")
            is ExecutionReason.UNKNOWN
        )
        assert ExecutionReason.from_note("") is ExecutionReason.UNKNOWN

    def test_every_fill_this_module_produces_carries_a_readable_reason(self):
        cases = [
            (order(), context(bar(open=100.0)), ExecutionReason.MARKET_OPEN),
            (
                order(order_type=OrderType.LIMIT, limit_price=96.0),
                context(bar(open=100.0, high=101.0, low=95.0, close=99.0)),
                ExecutionReason.LIMIT_LEVEL,
            ),
            (
                order(side=Side.SELL, order_type=OrderType.STOP, stop_price=96.0),
                context(bar(open=100.0, high=101.0, low=95.0, close=99.0)),
                ExecutionReason.STOP_LEVEL,
            ),
            (
                order(side=Side.SELL, order_type=OrderType.STOP, stop_price=96.0),
                context(bar(open=90.0, high=92.0, low=88.0, close=91.0)),
                ExecutionReason.STOP_GAP,
            ),
            (
                order(order_type=OrderType.STOP_LIMIT, stop_price=104.0, limit_price=105.0),
                context(bar(open=100.0, high=106.0, low=99.0, close=105.0)),
                ExecutionReason.STOP_LIMIT,
            ),
        ]

        for working, where, expected in cases:
            result = ReferenceExecutionModel().match(working, where)
            assert result.filled, expected
            assert ExecutionReason.from_note(result.note) is expected


class TestTheExecutionModelsOwnSurface:
    def test_a_named_variant_is_distinguishable_in_a_manifest(self):
        assert ReferenceExecutionModel().name == "reference"
        assert ReferenceExecutionModel(name_suffix="venue-b").name == "reference-venue-b"

    def test_a_stop_that_never_triggered_leaves_the_order_working(self):
        result = ReferenceExecutionModel().match(
            order(side=Side.SELL, order_type=OrderType.STOP, stop_price=90.0),
            context(bar(open=100.0, high=101.0, low=99.0, close=100.0)),
        )

        assert result.quantity == 0.0
        assert result.rejection is None

    def test_a_stop_limit_whose_stop_did_not_trigger_does_not_fill(self):
        result = ReferenceExecutionModel().match(
            order(order_type=OrderType.STOP_LIMIT, stop_price=110.0, limit_price=111.0),
            context(bar(open=100.0, high=101.0, low=99.0, close=100.0)),
        )

        assert result.quantity == 0.0

    def test_a_stop_limit_whose_limit_was_not_reached_does_not_fill(self):
        # The stop at 101 triggers on a bar reaching 105, but a buy limit at 99
        # needs the price to come back down and this bar's low is 99.5.
        result = ReferenceExecutionModel().match(
            order(order_type=OrderType.STOP_LIMIT, stop_price=101.0, limit_price=99.0),
            context(bar(open=100.0, high=105.0, low=99.5, close=104.0)),
        )

        assert result.quantity == 0.0

    @pytest.mark.parametrize(
        ("order_type", "missing"),
        [
            (OrderType.LIMIT, "limit_price"),
            (OrderType.STOP, "stop_price"),
            (OrderType.STOP_LIMIT, "stop_price"),
        ],
    )
    def test_an_order_type_cannot_reach_the_model_without_the_level_it_needs(
        self, order_type, missing
    ):
        # The model guards against a missing level and can never see one: the
        # domain refuses to construct the request at all. Asserted here so the
        # guard is known to be defence in depth rather than the only defence -
        # if this ever stops raising, the model's `None` branches start
        # mattering and are already correct.
        with pytest.raises(ValidationError):
            OrderRequest(symbol="X", side=Side.BUY, quantity=1.0, order_type=order_type)
        assert missing in {"limit_price", "stop_price"}

    def test_an_immediate_or_cancel_order_that_can_fill_nothing_is_cancelled(self):
        model = ReferenceExecutionModel(
            liquidity=ParticipationLimit(
                maximum_participation=0.1, without_volume=LiquidityFallback.NO_FILL
            )
        )

        result = model.match(order(time_in_force=TimeInForce.IOC), context(bar(volume=0.0)))

        assert result.rejection is RejectionReason.EXPIRED
        assert "nothing could be filled" in result.note

    def test_a_gtc_order_that_can_fill_nothing_simply_rests(self):
        model = ReferenceExecutionModel(
            liquidity=ParticipationLimit(
                maximum_participation=0.1, without_volume=LiquidityFallback.NO_FILL
            )
        )

        result = model.match(order(), context(bar(volume=0.0)))

        assert result.quantity == 0.0
        assert result.rejection is None


class TestCostBreakdown:
    def test_it_renders_every_line_rather_than_a_summary(self):
        breakdown = TransactionCostModel(
            spread=FixedSpread(points=0.02),
            slippage=FixedSlippage(points=0.01),
            commission=PerUnitCommission(amount=1.0),
            fees=FeeSchedule((PerUnitFee(kind=FeeKind.EXCHANGE, name="exch", amount=0.1),)),
        ).breakdown(reference_price=100.0, quantity=2.0, side=Side.BUY, spec=COUNTING_SPEC)

        rendered = breakdown.to_dict()

        assert set(rendered) >= {
            "reference_price",
            "executable_price",
            "fill_price",
            "spread_cost",
            "slippage_cost",
            "impact_cost",
            "gross_price_impact",
            "commission",
            "fees",
            "fee_total",
            "total_cost",
            "net_execution_value",
        }
        assert rendered["fees"][0]["name"] == "exch"

    def test_a_zero_cost_breakdown_has_no_price_impact_at_all(self):
        breakdown = CostBreakdown(
            symbol="X",
            side=Side.BUY,
            quantity=1.0,
            contract_size=1.0,
            reference_price=100.0,
            executable_price=100.0,
            fill_price=100.0,
        )

        assert breakdown.price_cost == 0.0
        assert breakdown.charges == 0.0
        assert breakdown.gross_price_impact == 0.0
        assert breakdown.net_execution_value == pytest.approx(-100.0)


class TestChargeSchedule:
    def test_it_splits_the_commission_from_the_fees(self):
        schedule = ChargeSchedule(
            commission_model=PerUnitCommission(amount=2.0),
            fees=FeeSchedule((PerUnitFee(kind=FeeKind.EXCHANGE, name="exch", amount=0.5),)),
        )

        commission, fees = schedule.split(price=100.0, quantity=3.0, contract_size=1.0)

        assert commission == pytest.approx(6.0)
        assert [charge.amount for charge in fees] == [pytest.approx(1.5)]
        assert schedule.commission(price=100.0, quantity=3.0, contract_size=1.0) == pytest.approx(
            7.5
        )

    def test_it_names_both_components_in_its_fingerprint(self):
        printed = ChargeSchedule(
            commission_model=PerUnitCommission(amount=2.0),
            fees=FeeSchedule((PerUnitFee(kind=FeeKind.EXCHANGE, name="exch", amount=0.5),)),
        ).fingerprint()

        assert printed["commission"] == "per_unit"
        assert printed["fees"][0]["name"] == "exch"


class TestTransactionCostModelComposition:
    def test_it_builds_a_module_013_bundle_with_both_channels_composed(self):
        costs = TransactionCostModel(
            spread=FixedSpread(points=0.02),
            slippage=FixedSlippage(points=0.01),
            impact=LinearImpact(coefficient=0.1),
            commission=PerUnitCommission(amount=1.0),
            fees=FeeSchedule((PerUnitFee(kind=FeeKind.EXCHANGE, name="exch", amount=0.1),)),
        )

        bundle = costs.to_cost_model()

        assert isinstance(bundle.slippage, CompositeSlippage)
        assert isinstance(bundle.commission, ChargeSchedule)
        assert bundle.spread is costs.spread

    def test_the_charge_channel_is_assembled_once_and_handed_out_unchanged(self):
        # ADR-0019 pays for one signature resolution per run. A `charges()` that
        # rebuilt the schedule would pay it per call, which is where the
        # per-fill cost crept back in during development.
        costs = TransactionCostModel(commission=PerUnitCommission(amount=1.0))

        assert costs.charges() is costs.charges()
        assert costs.to_cost_model().commission is costs.charges()
        assert costs.charges().commission(
            price=100.0, quantity=2.0, contract_size=1.0
        ) == pytest.approx(2.0)

    def test_the_frictionless_model_charges_nothing_and_is_still_a_named_choice(self):
        costs = TransactionCostModel.frictionless()

        assert costs.fingerprint()["spread"] == "none"
        assert costs.fingerprint()["impact"] == "none"
        assert costs.digest().startswith("costs-")

    def test_relative_and_absolute_spreads_both_compose(self):
        for spread in (FixedSpread(points=0.02), RelativeSpread(basis_points=2.0)):
            breakdown = TransactionCostModel(spread=spread).breakdown(
                reference_price=100.0, quantity=1.0, side=Side.BUY, spec=COUNTING_SPEC
            )
            assert breakdown.spread_cost > 0

    def test_a_no_slippage_model_composes_without_charging(self):
        breakdown = TransactionCostModel(slippage=NoSlippage()).breakdown(
            reference_price=100.0, quantity=1.0, side=Side.BUY, spec=ES_SPEC
        )

        assert breakdown.slippage_cost == 0.0


class TestExecutionProfile:
    def test_it_carries_both_models_and_one_identity(self):
        profile = ExecutionProfile(
            execution=ReferenceExecutionModel(gap_policy=GapPolicy.LEVEL),
            costs=TransactionCostModel(spread=FixedSpread(points=0.02)),
        )

        printed = profile.fingerprint()

        assert printed["execution"]["gap_policy"] == "level"
        assert printed["costs"]["spread"] == "fixed"
        assert profile.digest().startswith("exec-")

    def test_changing_either_half_changes_the_profiles_identity(self):
        base = ExecutionProfile.frictionless()
        other_execution = ExecutionProfile(
            execution=ReferenceExecutionModel(latency=FixedBarLatency(bars=1))
        )
        other_costs = ExecutionProfile(costs=TransactionCostModel(spread=FixedSpread(points=0.02)))

        assert base.digest() != other_execution.digest()
        assert base.digest() != other_costs.digest()

    def test_applying_it_returns_a_new_request_and_leaves_the_original_alone(self):
        request = BacktestRequest(data={"X": bars([100.0, 101.0])}, strategy=AlwaysLong())
        profile = ExecutionProfile(costs=TransactionCostModel(spread=FixedSpread(points=0.02)))

        configured = profile.apply(request)

        assert configured is not request
        assert configured.costs.fingerprint()["spread"] == "fixed"
        assert request.costs.fingerprint()["spread"] == "none"


class TestOrderStreamAndReport:
    def test_an_empty_stream_is_falsy_and_has_a_stable_digest(self):
        stream = OrderStream(fills=(), specs={})

        assert not stream
        assert len(stream) == 0
        assert stream.symbols == ()
        assert stream.digest() == OrderStream(fills=(), specs={}).digest()

    def test_a_stream_lists_the_instruments_it_traded(self):
        stream = OrderStream(
            fills=(recorded(symbol="B"), recorded(sequence=2, symbol="A")),
            specs={"A": COUNTING_SPEC, "B": COUNTING_SPEC},
        )

        assert stream.symbols == ("A", "B")

    def test_a_stream_with_bars_supplies_them_to_a_volume_aware_model(self):
        stream = OrderStream(
            fills=(recorded(index=1, quantity=10.0),),
            specs={"X": COUNTING_SPEC},
            bars={"X": build([100.0, 100.0, 100.0], volumes=[50.0, 50.0, 50.0])},
        )

        report = recost(stream, TransactionCostModel(impact=LinearImpact(coefficient=1.0)))

        # Participation 10/50 = 0.2; impact 100 * 0.2 * 1.0 = 20.0 a unit.
        assert report.totals()["impact"] == pytest.approx(20.0 * 10.0)

    def test_a_report_over_no_fills_totals_to_zero_everywhere(self):
        report = recost(OrderStream(fills=(), specs={}), TransactionCostModel.frictionless())

        assert len(report) == 0
        assert set(report.totals().values()) == {0.0}
        assert report.fees_by_kind() == {}

    def test_a_costed_fill_renders_its_decision_and_its_costs_together(self):
        report = recost(
            OrderStream(fills=(recorded(quantity=10.0),), specs={"X": COUNTING_SPEC}),
            TransactionCostModel(spread=FixedSpread(points=0.02)),
        )

        rendered = report.fills[0].to_dict()

        assert rendered["quantity"] == 10.0
        assert rendered["costs"]["spread_cost"] == pytest.approx(0.1)

    def test_a_report_cannot_be_compared_with_one_over_an_empty_stream(self):
        real = recost(
            OrderStream(fills=(recorded(),), specs={"X": COUNTING_SPEC}),
            TransactionCostModel.frictionless(),
        )
        empty = recost(OrderStream(fills=(), specs={}), TransactionCostModel.frictionless())

        assert not real.prices_the_same_decisions_as(empty)
