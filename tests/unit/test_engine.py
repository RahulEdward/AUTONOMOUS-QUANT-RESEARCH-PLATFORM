"""Unit tests for the backtest engine's components.

Each class here exercises one part in isolation: the cursor and the views, the
trading terms, the cost models, the sizers, the risk controls, the order book,
the position book, the account, the execution model, the metrics and the
manifest. The end-to-end behaviour is in ``test_engine_reference.py`` (the
arithmetic), ``test_engine_lookahead.py`` (the leakage defences) and
``test_engine_adversarial.py`` (the attempts to break it).

The determinism tests at the end are the ones that protect the platform's first
commitment: the same request must produce the same result, byte for byte, on
every run - and two different requests must be *distinguishable*, which is the
half people forget.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

import numpy as np
import pytest

from aqrp.core.errors import ValidationError
from aqrp.domain.chunks import BarChunk
from aqrp.domain.enums import ExitReason, OrderStatus, OrderType, PriceField, Side
from aqrp.domain.orders import OrderRequest
from aqrp.engine import (
    Account,
    BacktestRequest,
    ColumnViews,
    CostModel,
    EndOfDataPolicy,
    FillTiming,
    FixedCommission,
    FixedFractionSizer,
    FixedQuantitySizer,
    FixedSlippage,
    FixedSpread,
    ImmediateExecutionModel,
    IndicatorMode,
    IntrabarPolicy,
    LookaheadError,
    MarginCheck,
    MarketDataError,
    MarketView,
    MaxDrawdownLimit,
    MaxLeverageLimit,
    MaxOpenPositions,
    NoCommission,
    NoSlippage,
    NoSpread,
    OrderBook,
    PercentageCommission,
    PercentageSlippage,
    PerUnitCommission,
    PositionBook,
    RandomSlippage,
    RejectionReason,
    RelativeSpread,
    ReplayCursor,
    RiskContext,
    RiskControls,
    RiskPerTradeSizer,
    RunManifest,
    SeriesView,
    SizingContext,
    SuggestedSizer,
    TickSlippage,
    TradingSpec,
    TrailingStop,
    WorkingOrder,
    align_dataset,
    hash_chunk,
    run_backtest,
    validate_strategy,
)
from aqrp.engine.columns import ColumnEngine
from aqrp.engine.execution import resolve_intrabar, touch_price
from aqrp.engine.metrics import (
    annualised_return,
    compute_trade_statistics,
    drawdown_duration,
    sharpe_ratio,
    sortino_ratio,
)
from aqrp.engine.positions import EnginePosition
from aqrp.engine.request import align_dataset as _align
from aqrp.engine.specs import BarSnapshot, ExecutionContext
from tests.fixtures.engine import (
    AlwaysLong,
    BuyOnceStrategy,
    NeverTrades,
    ReversingStrategy,
    bars,
    flat_spec,
    ramp,
    unit_spec,
    wave,
)

pytestmark = pytest.mark.unit

MOMENT = datetime(2026, 1, 1, tzinfo=UTC)


def _snapshot(**overrides) -> BarSnapshot:
    """Build a bar snapshot with sensible defaults."""
    defaults = {
        "symbol": "X",
        "index": 0,
        "timestamp": MOMENT,
        "open": 100.0,
        "high": 110.0,
        "low": 90.0,
        "close": 105.0,
        "volume": 1_000.0,
    }
    return BarSnapshot(**{**defaults, **overrides})


class TestReplayCursor:
    def test_it_starts_before_the_first_instant(self):
        cursor = ReplayCursor(length=3)

        assert cursor.index == -1
        assert cursor.visited == 0
        assert not cursor.is_started

    def test_it_refuses_to_advance_past_the_end(self):
        cursor = ReplayCursor(length=1)
        cursor.advance()

        assert cursor.is_finished
        with pytest.raises(MarketDataError, match="past the end"):
            cursor.advance()

    def test_a_negative_length_is_refused(self):
        with pytest.raises(MarketDataError, match="negative length"):
            ReplayCursor(length=-1)

    def test_an_empty_replay_is_finished_before_it_starts(self):
        cursor = ReplayCursor(length=0)

        assert cursor.is_finished
        assert not cursor.is_started


class TestSeriesView:
    def test_a_misaligned_column_is_refused(self):
        cursor = ReplayCursor(length=3)

        with pytest.raises(MarketDataError, match="one value per replay instant"):
            SeriesView("bad", np.zeros(2), cursor)

    def test_a_zero_window_is_refused(self):
        cursor = ReplayCursor(length=3)
        view = SeriesView("x", np.arange(3.0), cursor)
        cursor.advance()

        with pytest.raises(ValueError, match="must be positive"):
            view.window(0)

    def test_is_finite_is_false_during_a_warm_up(self):
        cursor = ReplayCursor(length=2)
        view = SeriesView("x", np.array([np.nan, 1.0]), cursor)
        cursor.advance()

        assert view.is_finite is False
        cursor.advance()
        assert view.is_finite is True

    def test_is_finite_is_false_before_the_replay_starts(self):
        cursor = ReplayCursor(length=2)
        view = SeriesView("x", np.array([1.0, 2.0]), cursor)

        assert view.is_finite is False

    def test_the_repr_says_how_much_is_readable(self):
        cursor = ReplayCursor(length=4)
        view = SeriesView("x", np.arange(4.0), cursor)
        cursor.advance()

        assert "1/4" in repr(view)


class TestColumnViews:
    def test_an_unknown_column_names_what_is_available(self):
        cursor = ReplayCursor(length=1)
        views = ColumnViews({"rsi": SeriesView("rsi", np.zeros(1), cursor)})

        with pytest.raises(KeyError, match="available: rsi"):
            _ = views["macd"]

    def test_it_iterates_in_sorted_order(self):
        cursor = ReplayCursor(length=1)
        views = ColumnViews(
            {name: SeriesView(name, np.zeros(1), cursor) for name in ("c", "a", "b")}
        )

        assert list(views) == ["a", "b", "c"]
        assert views.names() == ("a", "b", "c")
        assert len(views) == 3


class TestTradingSpec:
    def test_margin_is_notional_over_leverage(self):
        spec = TradingSpec.forex("EURUSD", leverage=30.0)

        assert spec.margin_required(1.0, 1.2) == pytest.approx(1.2 * 100_000 / 30)

    def test_rounding_snaps_down_to_the_step(self):
        spec = TradingSpec.futures("ES", tick_size=0.25, contract_size=50.0)

        assert spec.round_quantity(3.99) == pytest.approx(3.0)
        assert spec.round_quantity(0.3) == pytest.approx(0.0)

    def test_rounding_survives_a_binary_float_step(self):
        # 0.3 / 0.1 is 2.9999999999999996; flooring that would trade one step
        # less than the caller asked for.
        spec = TradingSpec(instrument=unit_spec("X").instrument, size_step=0.1)

        assert spec.round_quantity(0.3) == pytest.approx(0.3)

    def test_an_unusable_leverage_is_refused(self):
        with pytest.raises(ValidationError, match="positive, finite"):
            TradingSpec(instrument=unit_spec("X").instrument, leverage=0.0)

    def test_a_negative_size_is_refused(self):
        with pytest.raises(ValidationError, match="cannot be negative"):
            TradingSpec(instrument=unit_spec("X").instrument, minimum_size=-1.0)

    def test_a_maximum_below_the_minimum_is_refused(self):
        with pytest.raises(ValidationError, match="below the minimum"):
            TradingSpec(instrument=unit_spec("X").instrument, minimum_size=2.0, maximum_size=1.0)

    def test_the_fingerprint_covers_everything_that_changes_a_fill(self):
        spec = TradingSpec.forex("EURUSD")
        other = TradingSpec.forex("EURUSD", leverage=10.0)

        assert spec.fingerprint() != other.fingerprint()
        assert spec.fingerprint()["contract_size"] == 100_000.0

    @pytest.mark.parametrize(
        ("quantity", "expected"),
        [
            (0.0, RejectionReason.ZERO_QUANTITY),
            (-1.0, RejectionReason.ZERO_QUANTITY),
            (float("nan"), RejectionReason.ZERO_QUANTITY),
            (0.001, RejectionReason.BELOW_MINIMUM_SIZE),
            (1.0, None),
        ],
    )
    def test_tradeability_names_the_reason(self, quantity, expected):
        spec = TradingSpec.futures("ES", tick_size=0.25, contract_size=50.0)

        assert spec.is_tradeable(quantity) is expected


class TestBarSnapshot:
    def test_a_non_finite_bar_is_untradeable(self):
        assert not _snapshot(close=float("nan")).is_tradeable

    def test_an_inverted_bar_is_untradeable(self):
        assert not _snapshot(high=90.0, low=110.0).is_tradeable

    def test_zero_volume_alone_does_not_disqualify(self):
        assert _snapshot(volume=0.0).is_tradeable

    def test_it_knows_its_own_direction(self):
        assert _snapshot(open=100.0, close=105.0).is_up_bar
        assert not _snapshot(open=105.0, close=100.0).is_up_bar

    def test_contains_tests_the_range(self):
        bar = _snapshot()

        assert bar.contains(100.0)
        assert not bar.contains(120.0)


class TestCostModels:
    @pytest.mark.parametrize(
        ("model", "expected"),
        [
            (NoSpread(), 0.0),
            (FixedSpread(points=0.002), 0.001),
            (RelativeSpread(basis_points=10.0), 0.05),
        ],
    )
    def test_half_spreads(self, model, expected):
        assert model.half_spread(price=100.0) == pytest.approx(expected)

    @pytest.mark.parametrize(
        ("model", "expected"),
        [
            (NoSlippage(), 0.0),
            (FixedSlippage(points=0.5), 0.5),
            (PercentageSlippage(basis_points=10.0), 0.1),
        ],
    )
    def test_slippage_models(self, model, expected):
        assert model.slippage(price=100.0, quantity=1.0) == pytest.approx(expected)

    def test_tick_slippage_needs_an_instrument_to_mean_anything(self):
        model = TickSlippage(ticks=2.0)

        assert model.slippage(price=100.0, quantity=1.0) == pytest.approx(0.0)
        assert model.slippage(
            price=100.0,
            quantity=1.0,
            spec=TradingSpec.futures("ES", tick_size=0.25, contract_size=50.0),
        ) == pytest.approx(0.5)

    @pytest.mark.parametrize(
        ("model", "expected"),
        [
            (NoCommission(), 0.0),
            (FixedCommission(amount=5.0), 5.0),
            (PerUnitCommission(amount=2.0), 4.0),
            (PerUnitCommission(amount=2.0, minimum=10.0), 10.0),
            (PercentageCommission(basis_points=10.0), 0.2),
        ],
    )
    def test_commission_models(self, model, expected):
        assert model.commission(price=100.0, quantity=2.0, contract_size=1.0) == pytest.approx(
            expected
        )

    def test_no_commission_is_charged_on_a_zero_fill(self):
        assert FixedCommission(amount=5.0).commission(
            price=1.0, quantity=0.0, contract_size=1.0
        ) == pytest.approx(0.0)
        assert PercentageCommission(basis_points=10.0).commission(
            price=1.0, quantity=0.0, contract_size=1.0
        ) == pytest.approx(0.0)

    def test_random_slippage_is_a_pure_function_of_seed_and_sequence(self):
        model = RandomSlippage(maximum_points=1.0, seed=7)

        first = model.slippage(price=1.0, quantity=1.0, sequence=3)
        again = model.slippage(price=1.0, quantity=1.0, sequence=3)
        other = model.slippage(price=1.0, quantity=1.0, sequence=4)

        assert first == again
        assert first != other
        assert 0.0 <= first <= 1.0

    def test_a_different_seed_gives_a_different_draw(self):
        one = RandomSlippage(maximum_points=1.0, seed=1).slippage(price=1.0, quantity=1.0)
        two = RandomSlippage(maximum_points=1.0, seed=2).slippage(price=1.0, quantity=1.0)

        assert one != two

    def test_the_bundles_fingerprint_distinguishes_its_components(self):
        one = CostModel(spread=FixedSpread(points=0.1))
        two = CostModel(spread=FixedSpread(points=0.2))

        assert one.fingerprint() != two.fingerprint()
        assert CostModel.frictionless().fingerprint()["spread"] == "none"

    def test_a_model_without_a_fingerprint_still_leaves_a_trace(self):
        class Bespoke:
            def half_spread(self, *, price, bar=None):
                return 0.0

        assert CostModel(spread=Bespoke()).fingerprint()["spread"] == "Bespoke"

    def test_the_retail_preset_charges_on_every_axis(self):
        costs = CostModel.retail_forex()

        assert costs.half_spread(price=1.1) > 0
        assert costs.slip(price=1.1, quantity=1.0) > 0
        assert costs.charge(price=1.1, quantity=1.0, contract_size=100_000.0) > 0


class TestSizers:
    def _context(self, **overrides) -> SizingContext:
        defaults = {
            "symbol": "X",
            "side": Side.BUY,
            "price": 100.0,
            "spec": unit_spec("X"),
            "equity": 100_000.0,
            "free_margin": 100_000.0,
        }
        return SizingContext(**{**defaults, **overrides})

    def test_fixed_quantity_ignores_the_account(self):
        assert FixedQuantitySizer(quantity=3.0).size(self._context()) == pytest.approx(3.0)

    def test_a_non_positive_fixed_quantity_is_refused(self):
        with pytest.raises(ValidationError, match="positive, finite"):
            FixedQuantitySizer(quantity=0.0)

    def test_the_suggested_sizer_falls_back_when_nothing_was_proposed(self):
        assert SuggestedSizer(fallback=2.0).size(self._context()) == pytest.approx(2.0)
        assert SuggestedSizer().size(self._context(suggested_quantity=7.0)) == pytest.approx(7.0)

    def test_a_fixed_fraction_deploys_that_share_of_equity_as_notional(self):
        assert FixedFractionSizer(fraction=0.25).size(self._context()) == pytest.approx(250.0)

    def test_a_fixed_fraction_declines_when_equity_is_gone(self):
        assert FixedFractionSizer(fraction=0.5).size(self._context(equity=0.0)) == pytest.approx(
            0.0
        )

    def test_a_fraction_outside_the_unit_interval_is_refused(self):
        with pytest.raises(ValidationError, match=r"\(0, 1\]"):
            FixedFractionSizer(fraction=1.5)

    def test_risk_per_trade_needs_a_stop(self):
        sizer = RiskPerTradeSizer(risk_fraction=0.01)

        assert sizer.size(self._context()) == pytest.approx(0.0)
        assert sizer.size(self._context(stop_loss=95.0)) == pytest.approx(200.0)

    def test_a_stop_at_the_entry_gives_no_risk_to_size_against(self):
        sizer = RiskPerTradeSizer(risk_fraction=0.01, fallback=1.0)

        assert sizer.size(self._context(stop_loss=100.0)) == pytest.approx(1.0)

    def test_every_sizer_publishes_a_fingerprint(self):
        for sizer in (
            FixedQuantitySizer(),
            SuggestedSizer(),
            FixedFractionSizer(),
            RiskPerTradeSizer(),
        ):
            assert "sizer" in sizer.fingerprint()
            assert sizer.name


class TestRiskControls:
    def _context(self, **overrides) -> RiskContext:
        defaults = {
            "symbol": "X",
            "side": Side.BUY,
            "quantity": 1.0,
            "price": 100.0,
            "spec": unit_spec("X"),
            "equity": 10_000.0,
            "balance": 10_000.0,
            "free_margin": 10_000.0,
            "used_margin": 0.0,
            "open_positions": 0,
        }
        return RiskContext(**{**defaults, **overrides})

    def test_the_margin_check_never_refuses_a_close(self):
        context = self._context(side=Side.SELL, quantity=1.0, current_quantity=1.0, free_margin=0.0)

        assert MarginCheck().check(context) is None

    def test_the_margin_check_refuses_what_cannot_be_funded(self):
        context = self._context(quantity=1_000.0, free_margin=100.0)

        assert MarginCheck().check(context) is RejectionReason.INSUFFICIENT_MARGIN

    def test_a_buffer_holds_some_margin_back(self):
        context = self._context(quantity=100.0, free_margin=10_000.0)

        assert MarginCheck().check(context) is None
        assert MarginCheck(buffer=0.5).check(context) is RejectionReason.INSUFFICIENT_MARGIN

    def test_the_position_count_limit_permits_adding_to_what_is_held(self):
        control = MaxOpenPositions(count=1)

        assert control.check(self._context(open_positions=1)) is RejectionReason.RISK_LIMIT
        assert control.check(self._context(open_positions=1, current_quantity=1.0)) is None

    def test_a_count_below_one_is_refused(self):
        with pytest.raises(ValidationError, match="at least one"):
            MaxOpenPositions(count=0)

    def test_the_leverage_limit_measures_gross_notional(self):
        control = MaxLeverageLimit(multiple=2.0)

        assert control.check(self._context(quantity=100.0, gross_exposure=0.0)) is None
        assert (
            control.check(self._context(quantity=300.0, gross_exposure=0.0))
            is RejectionReason.RISK_LIMIT
        )

    def test_the_leverage_limit_refuses_an_insolvent_account(self):
        control = MaxLeverageLimit(multiple=2.0)

        assert control.check(self._context(equity=0.0)) is RejectionReason.RISK_LIMIT

    def test_the_drawdown_limit_stops_new_exposure_only(self):
        control = MaxDrawdownLimit(fraction=0.2)

        assert control.check(self._context(drawdown=0.3)) is RejectionReason.RISK_LIMIT
        assert (
            control.check(self._context(drawdown=0.3, side=Side.SELL, current_quantity=1.0)) is None
        )

    def test_the_first_refusal_wins(self):
        controls = RiskControls.of(MaxOpenPositions(count=1), MarginCheck())

        assert (
            controls.check(self._context(open_positions=1, free_margin=0.0))
            is RejectionReason.RISK_LIMIT
        )

    def test_the_default_is_the_margin_check_and_nothing_else(self):
        controls = RiskControls.default()

        assert controls.names() == ("margin",)

    def test_the_fingerprint_preserves_application_order(self):
        controls = RiskControls.of(MaxOpenPositions(count=2), MarginCheck())

        assert [entry["control"] for entry in controls.fingerprint()] == [
            "max_open_positions",
            "margin",
        ]


class TestOrderBook:
    def _request(self, **overrides) -> OrderRequest:
        defaults = {"symbol": "X", "side": Side.BUY, "quantity": 1.0}
        return OrderRequest(**{**defaults, **overrides})

    def test_identifiers_are_assigned_in_submission_order(self):
        book = OrderBook()
        first = book.submit(self._request(), submitted_index=0, activation_index=1)
        second = book.submit(self._request(), submitted_index=0, activation_index=1)

        assert (first.order_id, second.order_id) == ("sim-000001", "sim-000002")
        assert [order.sequence for order in book.live(1)] == [1, 2]

    def test_a_cancelled_order_is_no_longer_live(self):
        book = OrderBook()
        order = book.submit(self._request(), submitted_index=0, activation_index=1)

        assert book.cancel(order.order_id, RejectionReason.CANCELLED)
        assert book.live(1) == ()
        assert book.cancellation_reason(order.order_id) is RejectionReason.CANCELLED

    def test_cancelling_twice_is_not_an_error(self):
        book = OrderBook()
        order = book.submit(self._request(), submitted_index=0, activation_index=1)
        book.cancel(order.order_id, RejectionReason.CANCELLED)

        assert book.cancel(order.order_id, RejectionReason.CANCELLED) is False
        assert book.cancel("nonexistent", RejectionReason.CANCELLED) is False

    def test_cancelling_by_symbol_leaves_other_symbols_alone(self):
        book = OrderBook()
        book.submit(self._request(), submitted_index=0, activation_index=1)
        keep = book.submit(self._request(symbol="Y"), submitted_index=0, activation_index=1)

        cancelled = book.cancel_for_symbol("X", RejectionReason.CANCELLED)

        assert len(cancelled) == 1
        assert book.get(keep.order_id).status is OrderStatus.ACCEPTED

    def test_an_expiring_order_expires_after_its_activation_bar(self):
        book = OrderBook()
        order = book.submit(
            self._request(time_in_force="ioc"), submitted_index=0, activation_index=1
        )

        assert not order.has_expired(1)
        assert order.has_expired(2)

    def test_a_partial_fill_reweights_the_average(self):
        order = WorkingOrder(
            order_id="sim-1",
            sequence=1,
            request=self._request(quantity=2.0),
            submitted_index=0,
            activation_index=1,
        )

        half = order.with_fill(1.0, 100.0)
        full = half.with_fill(1.0, 102.0)

        assert half.status is OrderStatus.PARTIALLY_FILLED
        assert full.status is OrderStatus.FILLED
        assert full.average_fill_price == pytest.approx(101.0)

    def test_the_repr_reports_the_outstanding_count(self):
        book = OrderBook()
        book.submit(self._request(), submitted_index=0, activation_index=1)

        assert "outstanding=1" in repr(book)


class TestTouchPrice:
    def test_a_sell_stop_below_the_range_is_not_touched(self):
        assert touch_price(_snapshot(), 80.0, side=Side.SELL, is_stop=True) is None

    def test_a_buy_stop_above_the_range_is_not_touched(self):
        assert touch_price(_snapshot(), 120.0, side=Side.BUY, is_stop=True) is None

    def test_a_buy_stop_inside_the_range_fills_at_the_level(self):
        assert touch_price(_snapshot(), 105.0, side=Side.BUY, is_stop=True) == pytest.approx(105.0)

    def test_a_buy_stop_gapped_through_fills_at_the_open(self):
        bar = _snapshot(open=115.0, high=120.0, low=112.0, close=118.0)

        assert touch_price(bar, 105.0, side=Side.BUY, is_stop=True) == pytest.approx(115.0)

    def test_a_sell_limit_fills_at_its_level_or_better(self):
        assert touch_price(_snapshot(), 108.0, side=Side.SELL, is_stop=False) == pytest.approx(
            108.0
        )
        gapped = _snapshot(open=115.0, high=120.0, low=112.0, close=118.0)
        assert touch_price(gapped, 108.0, side=Side.SELL, is_stop=False) == pytest.approx(115.0)

    def test_a_buy_limit_fills_at_its_level_or_better(self):
        assert touch_price(_snapshot(), 95.0, side=Side.BUY, is_stop=False) == pytest.approx(95.0)
        gapped = _snapshot(open=85.0, high=88.0, low=80.0, close=86.0)
        assert touch_price(gapped, 95.0, side=Side.BUY, is_stop=False) == pytest.approx(85.0)

    def test_a_non_finite_level_is_never_touched(self):
        assert touch_price(_snapshot(), float("nan"), side=Side.BUY, is_stop=True) is None


class TestResolveIntrabar:
    @pytest.mark.parametrize(
        ("policy", "expected"),
        [
            (IntrabarPolicy.WORST_CASE, True),
            (IntrabarPolicy.BEST_CASE, False),
        ],
    )
    def test_the_stated_policies(self, policy, expected):
        stop_first, note = resolve_intrabar(
            _snapshot(), stop_price=95.0, target_price=108.0, side=Side.BUY, policy=policy
        )

        assert stop_first is expected
        assert note

    def test_bar_direction_inverts_for_a_short(self):
        up_bar = _snapshot(open=100.0, close=105.0)

        long_first, _ = resolve_intrabar(
            up_bar,
            stop_price=95.0,
            target_price=108.0,
            side=Side.BUY,
            policy=IntrabarPolicy.BAR_DIRECTION,
        )
        short_first, _ = resolve_intrabar(
            up_bar,
            stop_price=108.0,
            target_price=95.0,
            side=Side.SELL,
            policy=IntrabarPolicy.BAR_DIRECTION,
        )

        assert long_first is True
        assert short_first is False

    def test_the_conservative_policies_are_labelled(self):
        assert IntrabarPolicy.WORST_CASE.is_conservative
        assert IntrabarPolicy.REJECT.is_conservative
        assert not IntrabarPolicy.BEST_CASE.is_conservative


class TestExecutionModel:
    def _order(self, **overrides) -> WorkingOrder:
        defaults = {
            "order_id": "sim-1",
            "sequence": 1,
            "request": OrderRequest(symbol="X", side=Side.BUY, quantity=1.0, **overrides),
            "submitted_index": 0,
            "activation_index": 1,
        }
        return WorkingOrder(**defaults)

    def _context(self, **overrides) -> ExecutionContext:
        defaults = {
            "bar": _snapshot(index=1),
            "spec": unit_spec("X"),
            "is_first_bar": True,
        }
        return ExecutionContext(**{**defaults, **overrides})

    def test_a_market_order_fills_at_the_open_on_its_first_bar(self):
        result = ImmediateExecutionModel().match(self._order(), self._context())

        assert result.reference_price == pytest.approx(100.0)
        assert result.quantity == pytest.approx(1.0)

    def test_a_market_order_does_not_fill_on_a_later_bar(self):
        result = ImmediateExecutionModel().match(self._order(), self._context(is_first_bar=False))

        assert not result.filled
        assert result.rejection is None

    def test_participation_caps_the_fill(self):
        model = ImmediateExecutionModel(max_participation=0.0005)
        result = model.match(self._order(), self._context())

        assert result.quantity == pytest.approx(0.5)

    def test_an_untradeable_bar_is_refused_by_name(self):
        result = ImmediateExecutionModel().match(
            self._order(), self._context(bar=_snapshot(close=float("nan")))
        )

        assert result.rejection is RejectionReason.UNTRADEABLE_BAR

    def test_a_stop_limit_needs_both_levels_touched(self):
        order = self._order(order_type=OrderType.STOP_LIMIT, stop_price=105.0, limit_price=106.0)
        reached = ImmediateExecutionModel().match(order, self._context())

        assert reached.filled

        far = self._order(order_type=OrderType.STOP_LIMIT, stop_price=105.0, limit_price=99.0)
        assert ImmediateExecutionModel().match(far, self._context()).filled

    def test_the_fingerprint_records_the_models_parameters(self):
        assert ImmediateExecutionModel(require_volume=True).fingerprint() == {
            "execution": "immediate",
            "require_volume": True,
            "max_participation": None,
        }

    def test_a_gap_is_explained_in_the_note(self):
        order = self._order(order_type=OrderType.STOP, stop_price=95.0)
        gapped = _snapshot(index=1, open=90.0, high=92.0, low=88.0, close=91.0)
        order = WorkingOrder(
            order_id="sim-1",
            sequence=1,
            request=OrderRequest(
                symbol="X", side=Side.SELL, quantity=1.0, order_type=OrderType.STOP, stop_price=95.0
            ),
            submitted_index=0,
            activation_index=1,
        )

        result = ImmediateExecutionModel().match(order, self._context(bar=gapped))

        assert "gapped" in result.note


class TestPositionBookAndAccount:
    def test_a_partial_close_keeps_the_entry_price(self):
        book = PositionBook()
        spec = unit_spec("X")
        book.open(
            symbol="X",
            side=Side.BUY,
            quantity=4.0,
            price=100.0,
            reference_price=100.0,
            commission=8.0,
            spread=0.0,
            slippage=0.0,
            timestamp=MOMENT,
            index=0,
            spec=spec,
        )

        closed = book.close(
            symbol="X",
            quantity=1.0,
            price=110.0,
            reference_price=110.0,
            commission=2.0,
            spread=0.0,
            slippage=0.0,
            timestamp=MOMENT,
            exit_reason=ExitReason.SIGNAL,
        )

        assert closed.realised_cash == pytest.approx(10.0)
        assert closed.trade.commission == pytest.approx(2.0 + 2.0)
        assert book.get("X").quantity == pytest.approx(3.0)
        assert book.get("X").open_commission == pytest.approx(6.0)

    def test_scaling_in_reweights_both_averages(self):
        book = PositionBook()
        spec = unit_spec("X")
        for price in (100.0, 110.0):
            book.open(
                symbol="X",
                side=Side.BUY,
                quantity=1.0,
                price=price,
                reference_price=price - 1.0,
                commission=0.0,
                spread=0.0,
                slippage=0.0,
                timestamp=MOMENT,
                index=0,
                spec=spec,
            )

        position = book.get("X")

        assert position.average_entry_price == pytest.approx(105.0)
        assert position.average_reference_price == pytest.approx(104.0)

    def test_the_book_iterates_in_symbol_order(self):
        book = PositionBook()
        spec = unit_spec("X")
        for symbol in ("C", "A", "B"):
            book.open(
                symbol=symbol,
                side=Side.BUY,
                quantity=1.0,
                price=100.0,
                reference_price=100.0,
                commission=0.0,
                spread=0.0,
                slippage=0.0,
                timestamp=MOMENT,
                index=0,
                spec=spec,
            )

        assert book.symbols() == ("A", "B", "C")

    def test_a_position_with_no_price_marks_at_its_own_entry(self):
        book = PositionBook()
        book.open(
            symbol="X",
            side=Side.BUY,
            quantity=1.0,
            price=100.0,
            reference_price=100.0,
            commission=0.0,
            spread=0.0,
            slippage=0.0,
            timestamp=MOMENT,
            index=0,
            spec=unit_spec("X"),
        )

        assert book.unrealised(prices={}) == pytest.approx(0.0)

    def test_the_account_tracks_the_peak_and_the_drawdown(self):
        account = Account(initial_balance=1_000.0)

        account.mark(unrealised=200.0)
        assert account.peak_equity == pytest.approx(1_200.0)
        assert account.drawdown(1_080.0) == pytest.approx(0.1)

    def test_price_costs_are_recorded_but_not_deducted_twice(self):
        # They are already inside the executed price, so deducting them from
        # cash as well would charge them twice.
        account = Account(initial_balance=1_000.0)
        account.record_price_costs(spread=5.0, slippage=2.0)

        assert account.balance == pytest.approx(1_000.0)
        assert account.spread_paid == pytest.approx(5.0)
        assert account.total_costs == pytest.approx(7.0)

    def test_a_non_positive_initial_balance_is_refused(self):
        with pytest.raises(Exception, match="positive, finite"):
            Account(initial_balance=0.0)


class TestTrailingStopLevels:
    def test_a_relative_trail_scales_with_the_extreme(self):
        trail = TrailingStop(distance=0.1, relative=True)

        assert trail.level(extreme=100.0, side=Side.BUY) == pytest.approx(90.0)
        assert trail.level(extreme=100.0, side=Side.SELL) == pytest.approx(110.0)

    def test_activation_is_measured_from_the_entry(self):
        trail = TrailingStop(distance=1.0, activation=5.0)

        assert not trail.is_active(entry=100.0, extreme=103.0, side=Side.BUY)
        assert trail.is_active(entry=100.0, extreme=105.0, side=Side.BUY)
        assert trail.is_active(entry=100.0, extreme=95.0, side=Side.SELL)

    def test_a_trail_never_loosens_a_fixed_stop(self):
        position = EnginePosition(
            symbol="X",
            side=Side.BUY,
            quantity=1.0,
            average_entry_price=100.0,
            average_reference_price=100.0,
            entry_time=MOMENT,
            entry_index=0,
            spec=unit_spec("X"),
            stop_loss=98.0,
            trailing=TrailingStop(distance=10.0),
            extreme_price=100.0,
        )

        # The trail would put the stop at 90, which is looser than the fixed 98.
        assert position.effective_stop() == pytest.approx(98.0)


class TestMetrics:
    def test_an_empty_return_series_has_no_ratio(self):
        assert sharpe_ratio(np.zeros(0)) == pytest.approx(0.0)
        assert sortino_ratio(np.zeros(0)) == pytest.approx(0.0)

    def test_a_series_with_no_dispersion_has_no_sharpe(self):
        assert sharpe_ratio(np.full(10, 0.01)) == pytest.approx(0.0)

    def test_a_series_with_no_losses_has_no_sortino(self):
        assert sortino_ratio(np.array([0.01, 0.02, 0.03])) == pytest.approx(0.0)

    def test_an_account_wiped_out_cannot_be_annualised(self):
        assert annualised_return(-1.0, periods=252) == pytest.approx(0.0)
        assert annualised_return(0.1, periods=0) == pytest.approx(0.0)

    def test_drawdown_duration_counts_the_longest_underwater_run(self):
        assert drawdown_duration(np.array([0.0, 0.1, 0.1, 0.0, 0.2, 0.2, 0.2])) == 3
        assert drawdown_duration(np.zeros(5)) == 0

    def test_trade_statistics_of_nothing_are_zero(self):
        stats = compute_trade_statistics([])

        assert stats.total_trades == 0
        assert stats.gross_profit == pytest.approx(0.0)

    def test_trade_statistics_count_streaks(self):
        result = run_backtest(
            BacktestRequest(
                data={"X": wave(120)},
                strategy=ReversingStrategy(period=4),
                specs={"X": flat_spec("X")},
            )
        )
        stats = result.trade_statistics

        assert stats.total_trades == len(result.trades)
        assert stats.winning_trades + stats.losing_trades == stats.total_trades
        assert stats.max_consecutive_wins >= 1 or stats.winning_trades == 0


class TestAlignment:
    def test_one_instrument_is_projected_onto_itself(self):
        chunk = ramp(5)
        aligned = align_dataset({"X": chunk})

        assert len(aligned) == 5
        assert aligned.alive["X"].all()
        assert aligned.chunks["X"] == chunk

    def test_the_timeline_is_the_union_of_every_instant(self):
        a = ramp(4)
        b = ramp(4).take(np.array([1, 3], dtype=np.intp))
        aligned = align_dataset({"A": a, "B": b})

        assert len(aligned) == 4
        assert aligned.alive["B"].tolist() == [False, True, False, True]

    def test_a_column_is_projected_by_the_source_index(self):
        a = ramp(4)
        b = ramp(4).take(np.array([1, 3], dtype=np.intp))
        aligned = align_dataset({"A": a, "B": b})

        projected = aligned.project("B", np.array([10.0, 20.0]))

        # Forward-filled from the last bar at or before each instant. Instant 2
        # carries B's first value because B did not trade at instant 2, and
        # instant 0 carries it because B had not started - which `alive` records
        # separately so nothing trades against it.
        assert projected.tolist() == [10.0, 10.0, 10.0, 20.0]
        assert aligned.alive["B"].tolist() == [False, True, False, True]

    def test_a_misaligned_column_is_refused(self):
        aligned = align_dataset({"X": ramp(4)})

        with pytest.raises(MarketDataError, match="one value per original bar"):
            aligned.project("X", np.zeros(3))

    def test_the_span_is_reported_as_iso_strings(self):
        aligned = align_dataset({"X": ramp(3)})

        assert aligned.span == ("2026-01-01T00:00:00", "2026-01-03T00:00:00")


class TestDeterminism:
    """The same request produces the same result; different requests differ."""

    def _request(self, **changes) -> BacktestRequest:
        return BacktestRequest(
            data={"X": wave(150)},
            strategy=changes.pop("strategy", AlwaysLong()),
            specs={"X": flat_spec("X")},
            costs=changes.pop("costs", CostModel.retail_forex()),
            **changes,
        )

    def test_two_runs_of_one_request_are_identical(self):
        first = run_backtest(self._request())
        second = run_backtest(self._request())

        assert first.fingerprint == second.fingerprint
        assert first.equity.equity.tolist() == second.equity.equity.tolist()
        assert first.equity.balance.tolist() == second.equity.balance.tolist()
        assert [trade.trade_id for trade in first.trades] == [
            trade.trade_id for trade in second.trades
        ]
        assert first.costs() == second.costs()

    def test_a_stochastic_cost_model_is_reproducible_from_the_seed(self):
        costs = CostModel(slippage=RandomSlippage(maximum_points=0.3, seed=99))
        first = run_backtest(self._request(costs=costs, seed=99))
        second = run_backtest(self._request(costs=costs, seed=99))

        assert first.equity.equity.tolist() == second.equity.equity.tolist()
        assert first.costs()["slippage"] > 0

    @pytest.mark.parametrize(
        "change",
        [
            {"initial_balance": 50_000.0},
            {"intrabar": IntrabarPolicy.BEST_CASE},
            {"fill_timing": FillTiming.SAME_BAR_CLOSE},
            {"end_of_data": EndOfDataPolicy.LEAVE_OPEN},
            {"seed": 7},
            {"periods_per_year": 365},
            {"costs": CostModel.frictionless()},
            {"indicator_mode": IndicatorMode.STREAMED},
        ],
    )
    def test_any_change_that_can_move_a_number_changes_the_fingerprint(self, change):
        base = run_backtest(self._request())
        changed = run_backtest(self._request(**change))

        assert base.fingerprint != changed.fingerprint

    def test_a_different_dataset_changes_the_fingerprint(self):
        base = run_backtest(self._request())
        other = run_backtest(
            BacktestRequest(
                data={"X": wave(150, amplitude=6.0)},
                strategy=AlwaysLong(),
                specs={"X": flat_spec("X")},
                costs=CostModel.retail_forex(),
            )
        )

        assert base.fingerprint != other.fingerprint

    def test_one_corrected_price_changes_the_dataset_hash(self):
        # The change a reproducibility check most needs to catch: nothing else
        # about the run looks different, and the result is not the same.
        chunk = ramp(50)
        edited = chunk.to_arrays()
        closes = edited["close"].copy()
        closes[25] += 0.01
        altered = BarChunk.from_arrays(
            edited["timestamp"],
            edited["open"],
            edited["high"],
            edited["low"],
            closes,
            edited["volume"],
        )

        assert hash_chunk(chunk) != hash_chunk(altered)

    def test_the_manifest_names_the_fields_two_runs_differ_in(self):
        base = run_backtest(self._request()).manifest
        changed = run_backtest(self._request(initial_balance=1_234.0)).manifest

        assert "configuration" in base.differences(changed)

    def test_the_interpreter_version_is_recorded_but_not_fingerprinted(self):
        manifest = RunManifest(seed=1)
        moved = RunManifest(seed=1, python_version="9.9.9", numpy_version="9.9.9")

        assert manifest.fingerprint() == moved.fingerprint()
        assert manifest.to_dict()["python_version"]

    def test_the_manifest_round_trips_through_json(self):
        manifest = run_backtest(self._request()).manifest
        payload = json.loads(manifest.to_json())

        assert payload["engine_version"]
        assert payload["strategy"]["strategy_id"] == "always_long"
        assert payload["dataset_rows"] == {"X": 150}

    def test_the_manifest_is_built_before_the_run(self):
        # Its dataset hash covers the data as supplied; a manifest assembled at
        # the end could record what the run turned out to use instead.
        chunk = wave(40)
        result = run_backtest(
            BacktestRequest(data={"X": chunk}, strategy=AlwaysLong(), specs={"X": flat_spec("X")})
        )

        assert result.manifest.dataset_hashes == {"X": hash_chunk(chunk)}


class TestStrategyValidation:
    def test_a_complete_strategy_passes(self):
        validate_strategy(AlwaysLong())

    def test_a_non_callable_on_bar_is_refused(self):
        class Broken:
            strategy_id = "broken"
            version = "1.0.0"
            on_bar = "not a function"

        with pytest.raises(Exception, match="not callable"):
            validate_strategy(Broken())

    def test_optional_hooks_are_recorded_and_called(self):
        seen: list[str] = []

        class Hooked:
            strategy_id = "hooked"
            version = "1.0.0"

            def on_start(self, context):
                seen.append("start")

            def on_bar(self, context):
                if context.index == 0:
                    context.buy(quantity=1.0)

            def on_trade(self, context, trade):
                seen.append("trade")

            def on_finish(self, context):
                seen.append("finish")

        result = run_backtest(
            BacktestRequest(data={"X": ramp(5)}, strategy=Hooked(), specs={"X": flat_spec("X")})
        )

        assert seen[0] == "start"
        assert "finish" in seen
        assert "trade" in seen
        assert result.manifest.strategy["hooks"] == ["on_start", "on_trade", "on_finish"]

    def test_a_strategy_that_raises_is_wrapped_with_the_bar_it_raised_on(self):
        class Explodes:
            strategy_id = "explodes"
            version = "1.0.0"

            def on_bar(self, context):
                if context.index == 2:
                    message = "deliberate"
                    raise RuntimeError(message)

        with pytest.raises(Exception, match="raised while processing a bar") as caught:
            run_backtest(BacktestRequest(data={"X": ramp(5)}, strategy=Explodes()))

        assert caught.value.context["index"] == 2

    def test_a_hook_that_raises_names_the_hook(self):
        class Explodes:
            strategy_id = "explodes"
            version = "1.0.0"

            def on_bar(self, context): ...

            def on_finish(self, context):
                message = "deliberate"
                raise RuntimeError(message)

        with pytest.raises(Exception, match="raised in on_finish") as caught:
            run_backtest(BacktestRequest(data={"X": ramp(5)}, strategy=Explodes()))

        assert caught.value.context["hook"] == "on_finish"

    def test_a_strategy_warning_reaches_the_result(self):
        class Warns:
            strategy_id = "warns"
            version = "1.0.0"

            def on_bar(self, context):
                if context.index == 0:
                    context.warn("something a reader should know")

        result = run_backtest(
            BacktestRequest(data={"X": ramp(4)}, strategy=Warns(), specs={"X": flat_spec("X")})
        )

        assert "something a reader should know" in result.warnings


class TestResultSurface:
    def test_the_summary_reports_costs_and_rejections_alongside_the_return(self):
        result = run_backtest(
            BacktestRequest(
                data={"X": ramp(6)},
                strategy=BuyOnceStrategy(at=0),
                specs={"X": flat_spec("X")},
                costs=CostModel.retail_forex(),
                name="demo",
            )
        )
        summary = result.summary()

        assert summary["name"] == "demo"
        assert set(summary["costs"]) == {"commission", "spread", "slippage", "total"}
        assert "orders" in summary
        assert "rejections" in summary
        assert "exit_reasons" in summary

    def test_the_lines_include_the_warnings(self):
        result = run_backtest(BacktestRequest(data={"X": ramp(6)}, strategy=NeverTrades()))

        rendered = "\n".join(result.lines())

        assert "no transaction costs" in rendered
        assert "warning" in rendered

    def test_the_result_renders_as_json(self):
        result = run_backtest(
            BacktestRequest(data={"X": ramp(6)}, strategy=AlwaysLong(), specs={"X": flat_spec("X")})
        )
        payload = json.loads(result.to_json())

        assert payload["summary"]["bars"] == 6
        assert payload["manifest"]["engine_version"]

    def test_the_equity_curve_exposes_its_columns(self):
        result = run_backtest(
            BacktestRequest(data={"X": ramp(6)}, strategy=AlwaysLong(), specs={"X": flat_spec("X")})
        )
        columns = result.equity.to_arrays()

        assert set(columns) == {"timestamp", "equity", "balance", "drawdown", "exposure"}
        assert len(result.equity.returns()) == 5

    def test_the_period_is_the_first_and_last_instant(self):
        result = run_backtest(BacktestRequest(data={"X": ramp(6)}, strategy=NeverTrades()))
        period = result.period()

        assert period is not None
        assert period[0].isoformat() == "2026-01-01T00:00:00+00:00"
        assert period[1].isoformat() == "2026-01-06T00:00:00+00:00"


class TestRequestSurface:
    def test_with_replaces_a_field_and_leaves_the_rest(self):
        base = BacktestRequest(data={"X": ramp(4)}, strategy=NeverTrades())
        changed = base.with_(initial_balance=5_000.0)

        assert changed.initial_balance == pytest.approx(5_000.0)
        assert changed.strategy is base.strategy

    def test_terms_for_an_unknown_symbol_are_refused(self):
        with pytest.raises(Exception, match="not in the data"):
            BacktestRequest(
                data={"X": ramp(4)}, strategy=NeverTrades(), specs={"Y": flat_spec("Y")}
            )

    def test_a_defaulted_specification_is_reported(self):
        request = BacktestRequest(data={"X": ramp(4)}, strategy=NeverTrades())

        assert request.defaulted_specs() == ("X",)
        assert request.spec_for("X").contract_size == pytest.approx(1.0)

    def test_the_result_warns_when_a_specification_was_defaulted(self):
        result = run_backtest(BacktestRequest(data={"X": ramp(4)}, strategy=NeverTrades()))

        assert any("no trading terms" in warning for warning in result.warnings)

    def test_a_bad_annualisation_convention_is_refused(self):
        with pytest.raises(Exception, match="periods per year"):
            BacktestRequest(data={"X": ramp(4)}, strategy=NeverTrades(), periods_per_year=0)

    def test_the_configuration_records_every_policy(self):
        request = BacktestRequest(data={"X": ramp(4)}, strategy=NeverTrades())
        configuration = request.configuration()

        assert configuration["fill_timing"] == "next_bar_open"
        assert configuration["intrabar"] == "worst_case"
        assert configuration["end_of_data"] == "close"


class TestMarketViewSurface:
    """The parts of the market view a strategy reaches for less often.

    Covered deliberately rather than incidentally: this is the class that makes
    look-ahead impossible, and a branch of it nothing exercises is a branch
    nothing would notice going wrong.
    """

    def _view(self, *, alive=None) -> MarketView:
        chunk = bars(
            [100.0, 101.0, 102.0],
            [110.0, 111.0, 112.0],
            [90.0, 91.0, 92.0],
            [105.0, 106.0, 107.0],
            [10.0, 20.0, 30.0],
        )
        cursor = ReplayCursor(length=3)
        return MarketView("X", chunk, cursor, alive=alive), cursor

    def test_a_misaligned_chunk_is_refused(self):
        cursor = ReplayCursor(length=5)

        with pytest.raises(MarketDataError, match="one bar per replay instant"):
            MarketView("X", ramp(3), cursor)

    def test_nothing_is_readable_before_the_replay_starts(self):
        view, _ = self._view()

        assert view.has_bar is False
        assert len(view) == 0
        with pytest.raises(LookaheadError, match="before the replay"):
            _ = view.timestamp
        with pytest.raises(LookaheadError, match="before the replay"):
            view.bar()
        with pytest.raises(LookaheadError, match="before the replay"):
            view.price(PriceField.CLOSE)

    @pytest.mark.parametrize(
        ("field", "expected"),
        [
            (PriceField.OPEN, 100.0),
            (PriceField.HIGH, 110.0),
            (PriceField.LOW, 90.0),
            (PriceField.CLOSE, 105.0),
            (PriceField.TYPICAL, (110.0 + 90.0 + 105.0) / 3.0),
            (PriceField.MEDIAN, 100.0),
            (PriceField.WEIGHTED, (110.0 + 90.0 + 2 * 105.0) / 4.0),
        ],
    )
    def test_every_price_field_reads_the_current_bar_only(self, field, expected):
        view, cursor = self._view()
        cursor.advance()

        assert view.price(field) == pytest.approx(expected)

    def test_the_bar_is_a_validated_domain_object(self):
        view, cursor = self._view()
        cursor.advance()
        cursor.advance()
        bar = view.bar()

        assert bar.open == pytest.approx(101.0)
        assert bar.high == pytest.approx(111.0)
        assert bar.volume == pytest.approx(20.0)
        assert bar.timestamp.isoformat() == "2026-01-02T00:00:00+00:00"

    def test_has_bar_reads_the_alive_mask(self):
        view, cursor = self._view(alive=np.array([True, False, True]))

        cursor.advance()
        assert view.has_bar is True
        cursor.advance()
        assert view.has_bar is False
        cursor.advance()
        assert view.has_bar is True

    def test_the_repr_says_how_much_is_readable(self):
        view, cursor = self._view()
        cursor.advance()

        assert "readable=1/3" in repr(view)
        assert "'X'" in repr(view)

    def test_the_index_tracks_the_cursor(self):
        view, cursor = self._view()

        assert view.index == -1
        cursor.advance()
        assert view.index == 0

    def test_the_column_views_carry_the_symbol_in_their_names(self):
        view, cursor = self._view()
        cursor.advance()

        assert view.close.name == "X.close"
        with pytest.raises(LookaheadError, match=r"X\.close"):
            _ = view.close[1]


class TestColumnEngineSurface:
    """The column builder's error paths and its fingerprints."""

    def _aligned(self, count: int = 60):
        return _align({"X": wave(count)})

    def test_an_unknown_indicator_is_refused_by_name(self):
        aligned = self._aligned()
        cursor = ReplayCursor(length=len(aligned))

        with pytest.raises(Exception, match="could not be built") as caught:
            ColumnEngine(aligned=aligned, cursor=cursor, indicators=("not_an_indicator",))

        assert caught.value.context["symbol"] == "X"

    def test_an_unknown_feature_is_refused_by_name(self):
        aligned = self._aligned()
        cursor = ReplayCursor(length=len(aligned))

        with pytest.raises(Exception, match="could not be built"):
            ColumnEngine(aligned=aligned, cursor=cursor, features=("not.a.feature",))

    def test_a_run_with_no_columns_serves_empty_views(self):
        aligned = self._aligned()
        cursor = ReplayCursor(length=len(aligned))
        columns = ColumnEngine(aligned=aligned, cursor=cursor)

        assert len(columns.indicators("X")) == 0
        assert len(columns.features("X")) == 0
        assert columns.fingerprints()["indicators"] == {}

    def test_the_fingerprint_records_the_mode_and_the_pipelines(self):
        aligned = self._aligned()
        cursor = ReplayCursor(length=len(aligned))
        columns = ColumnEngine(aligned=aligned, cursor=cursor, indicators=("rsi",))
        fingerprints = columns.fingerprints()

        assert fingerprints["mode"] == "precomputed"
        assert fingerprints["indicators"]["X"]
        assert "ColumnEngine" in repr(columns)

    def test_a_streamed_run_reports_an_inexact_indicator(self):
        aligned = self._aligned()
        cursor = ReplayCursor(length=len(aligned))
        columns = ColumnEngine(
            aligned=aligned,
            cursor=cursor,
            indicators=("ema",),
            mode=IndicatorMode.STREAMED,
        )

        assert any("convergent" in warning for warning in columns.warnings)
