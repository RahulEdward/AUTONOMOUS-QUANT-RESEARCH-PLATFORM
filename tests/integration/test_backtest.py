"""End-to-end backtests, across the modules the engine is built on.

The unit suite runs the engine against hand-built four-bar fixtures. This one
runs it the way a study will: a year of bars, real indicators from Module 012
computed through Module 011's kernels, real trading terms, real costs, several
instruments on one timeline, and the result written out and read back.

What these tests protect is the *seam*. Every one of them would still pass if
the engine's arithmetic were wrong and would fail if the wiring were - an
indicator column misaligned by one row, a session-anchored computation reading
the wrong timezone, a multi-instrument timeline that dropped an instant.
"""

from __future__ import annotations

import json

import numpy as np
import pytest

from aqrp.domain.enums import ExitReason
from aqrp.engine import (
    BacktestRequest,
    CostModel,
    EndOfDataPolicy,
    IndicatorMode,
    MarginCheck,
    MaxOpenPositions,
    PerUnitCommission,
    RiskControls,
    RiskPerTradeSizer,
    TradingSpec,
    TrailingStop,
    run_backtest,
)
from tests.fixtures.engine import bars, flat_spec, wave

pytestmark = pytest.mark.integration


def _minutes(count: int, *, seed: int = 20260812, start: float = 1.1000) -> object:
    """Build a plausible minute series from a seeded random walk.

    Args:
        count: How many bars.
        seed: Root seed, so the fixture is identical on every machine.
        start: The opening price.

    Returns:
        A chunk with a realistic shape - drifting, mean-reverting, with a range
        on every bar rather than the single-point bars the unit fixtures use.
    """
    generator = np.random.default_rng(seed)
    steps = generator.normal(0.0, 0.0004, size=count)
    closes = start + np.cumsum(steps)
    opens = np.concatenate(([start], closes[:-1]))
    spread = np.abs(generator.normal(0.0, 0.0003, size=count))
    highs = np.maximum(opens, closes) + spread
    lows = np.minimum(opens, closes) - spread
    volumes = generator.integers(50, 500, size=count).astype(float)
    return bars(
        opens.tolist(),
        highs.tolist(),
        lows.tolist(),
        closes.tolist(),
        volumes.tolist(),
        start="2026-01-05T00:00",
        freq="m",
    )


class Crossover:
    """A moving-average crossover, written the way a study would write one."""

    strategy_id = "sma_crossover"
    version = "1.0.0"

    def __init__(self, *, fast: str, slow: str) -> None:
        """Name the two columns it reads.

        Args:
            fast: The fast average's column name.
            slow: The slow average's column name.
        """
        self.fast = fast
        self.slow = slow

    def on_bar(self, context) -> None:
        """Hold long while the fast average is above the slow one."""
        indicators = context.indicators()
        fast = indicators[self.fast]
        slow = indicators[self.slow]
        if not fast.is_finite or not slow.is_finite:
            return
        if fast.value > slow.value and not context.is_long():
            context.buy()
        elif fast.value < slow.value and context.is_long():
            context.close()


def _crossover_request():
    """Build the realistic single-instrument request the class below shares."""
    return BacktestRequest(
        data={"EURUSD": _minutes(5_000)},
        strategy=Crossover(fast="indicator_sma_10", slow="indicator_sma_30"),
        specs={"EURUSD": TradingSpec.forex("EURUSD")},
        indicators=(("sma", {"period": 10}), ("sma", {"period": 30})),
        costs=CostModel.retail_forex(),
        sizer=RiskPerTradeSizer(risk_fraction=0.01, fallback=0.1),
        initial_balance=10_000.0,
        periods_per_year=525_600,
        name="crossover-eurusd",
    )


@pytest.fixture(scope="module")
def result():
    """Run a crossover over a year of minute bars, once for the whole class."""
    return run_backtest(_crossover_request())


class TestARealisticSingleInstrumentRun:
    """One instrument, real indicators, real costs."""

    def test_it_replays_every_bar(self, result):
        assert result.bars_processed == 5_000
        assert len(result.equity) == 5_000

    def test_it_trades(self, result):
        assert result.trade_count > 5
        assert len(result.fills) >= result.trade_count

    def test_every_cost_component_was_charged(self, result):
        costs = result.costs()

        assert costs["commission"] > 0
        assert costs["spread"] > 0
        assert costs["slippage"] > 0
        assert costs["total"] == pytest.approx(
            costs["commission"] + costs["spread"] + costs["slippage"]
        )

    def test_the_ledgers_reconcile_with_the_account(self, result):
        assert result.costs()["commission"] == pytest.approx(result.final_state.commission_paid)
        assert sum(trade.net_pnl for trade in result.trades) == pytest.approx(
            result.final_state.balance - 10_000.0, abs=1e-6
        )

    def test_the_equity_curve_is_finite_throughout(self, result):
        assert np.isfinite(result.equity.equity).all()
        assert np.isfinite(result.equity.drawdown).all()
        assert (result.equity.drawdown >= 0).all()

    def test_the_metrics_are_within_their_declared_bounds(self, result):
        assert 0.0 <= result.metrics.win_rate <= 1.0
        assert 0.0 <= result.metrics.max_drawdown <= 1.0
        assert 0.0 <= result.metrics.exposure <= 1.0
        assert result.metrics.periods_per_year == 525_600

    def test_the_manifest_identifies_the_whole_specification(self, result):
        manifest = result.manifest.to_dict()

        assert manifest["strategy"]["strategy_id"] == "sma_crossover"
        assert manifest["cost_model"]["spread"] == "fixed"
        assert manifest["sizer"]["sizer"] == "risk_per_trade"
        assert manifest["instruments"]["EURUSD"]["contract_size"] == 100_000.0
        assert manifest["configuration"]["columns"]["indicators"]["EURUSD"]

    def test_the_result_serialises_and_reads_back(self, result):
        payload = json.loads(result.to_json())

        assert payload["summary"]["fingerprint"] == result.fingerprint
        assert payload["summary"]["bars"] == 5_000

    def test_rerunning_the_same_request_is_identical(self, result):
        again = run_backtest(_crossover_request())

        assert again.fingerprint == result.fingerprint
        assert again.equity.equity.tolist() == result.equity.equity.tolist()


class TestBracketedTrading:
    """Stops, targets and trails over a realistic series."""

    def test_a_bracketed_rule_exits_by_every_route(self):
        chunk = _minutes(3_000)

        class Bracketed:
            strategy_id = "bracketed"
            version = "1.0.0"

            def on_bar(self, context):
                if context.has_position():
                    return
                close = context.market.close
                if not close.is_ready(20):
                    return
                if close.value < float(np.mean(close.window(20))):
                    context.buy(
                        quantity=0.1,
                        stop_loss=close.value - 0.0015,
                        take_profit=close.value + 0.0020,
                    )

        result = run_backtest(
            BacktestRequest(
                data={"EURUSD": chunk},
                strategy=Bracketed(),
                specs={"EURUSD": TradingSpec.forex("EURUSD")},
                costs=CostModel.retail_forex(),
                initial_balance=10_000.0,
            )
        )

        reasons = set(result.trades.exit_reasons())

        assert result.trade_count > 5
        assert {str(ExitReason.STOP_LOSS), str(ExitReason.TAKE_PROFIT)} <= reasons

    def test_a_trailing_stop_run_completes_and_reconciles(self):
        chunk = _minutes(2_000)

        class Trailed:
            strategy_id = "trailed"
            version = "1.0.0"

            def on_bar(self, context):
                if not context.has_position() and context.index % 200 == 0:
                    context.buy(quantity=0.1, trailing=TrailingStop(distance=0.0010))

        result = run_backtest(
            BacktestRequest(
                data={"EURUSD": chunk},
                strategy=Trailed(),
                specs={"EURUSD": TradingSpec.forex("EURUSD")},
                costs=CostModel.retail_forex(),
                initial_balance=10_000.0,
            )
        )

        assert str(ExitReason.TRAILING_STOP) in result.trades.exit_reasons()
        assert sum(trade.net_pnl for trade in result.trades) == pytest.approx(
            result.final_state.balance - 10_000.0, abs=1e-6
        )


class TestSeveralInstruments:
    """Three instruments on one timeline, with a position limit."""

    def test_a_three_instrument_run_holds_within_its_limit(self):
        data = {
            "EURUSD": _minutes(2_000, seed=1),
            "GBPUSD": _minutes(2_000, seed=2, start=1.27),
            "USDJPY": _minutes(2_000, seed=3, start=150.0),
        }

        class BuysTheWeakest:
            strategy_id = "buys_the_weakest"
            version = "1.0.0"

            def on_bar(self, context):
                if context.index % 100:
                    return
                for symbol in context.symbols:
                    view = context.market_for(symbol)
                    if not view.has_bar or context.has_position(symbol):
                        continue
                    closes = view.close
                    if closes.is_ready(50) and closes.value < float(np.mean(closes.window(50))):
                        context.buy(symbol, quantity=0.1)

        result = run_backtest(
            BacktestRequest(
                data=data,
                strategy=BuysTheWeakest(),
                specs={symbol: TradingSpec.forex(symbol) for symbol in data},
                costs=CostModel.retail_forex(),
                risk=RiskControls.of(MaxOpenPositions(count=2), MarginCheck()),
                initial_balance=50_000.0,
                end_of_data=EndOfDataPolicy.LEAVE_OPEN,
            )
        )

        assert result.bars_processed == 2_000
        assert len(result.open_positions) <= 2
        assert "risk_limit" in result.orders.rejection_reasons()

    def test_instruments_with_different_calendars_share_one_timeline(self):
        # One instrument trades every bar, the other only every second bar.
        every = wave(60)
        alternate = wave(60).take(np.arange(0, 60, 2, dtype=np.intp))

        seen = {"every": 0, "alternate": 0}

        class Counts:
            strategy_id = "counts"
            version = "1.0.0"

            def on_bar(self, context):
                seen["every"] += int(context.market_for("A").has_bar)
                seen["alternate"] += int(context.market_for("B").has_bar)

        result = run_backtest(
            BacktestRequest(
                data={"A": every, "B": alternate},
                strategy=Counts(),
                specs={symbol: flat_spec(symbol) for symbol in ("A", "B")},
            )
        )

        assert result.bars_processed == 60
        assert seen["every"] == 60
        assert seen["alternate"] == 30


class TestIndicatorModesAgree:
    """The two indicator modes are two arguments for the same guarantee."""

    def test_a_bounded_window_indicator_gives_the_same_run_either_way(self):
        chunk = _minutes(600)
        request = BacktestRequest(
            data={"EURUSD": chunk},
            strategy=Crossover(fast="indicator_sma_10", slow="indicator_sma_30"),
            specs={"EURUSD": TradingSpec.forex("EURUSD")},
            indicators=(("sma", {"period": 10}), ("sma", {"period": 30})),
            costs=CostModel(commission=PerUnitCommission(amount=1.0)),
            initial_balance=10_000.0,
        )

        precomputed = run_backtest(request)
        streamed = run_backtest(request.with_(indicator_mode=IndicatorMode.STREAMED))

        assert precomputed.trade_count == streamed.trade_count
        assert precomputed.equity.equity == pytest.approx(streamed.equity.equity, abs=1e-9)
        assert precomputed.fingerprint != streamed.fingerprint

    def test_a_convergent_indicator_says_that_it_only_converges(self):
        chunk = _minutes(400)
        result = run_backtest(
            BacktestRequest(
                data={"EURUSD": chunk},
                strategy=Crossover(fast="indicator_ema_12", slow="indicator_ema_26"),
                specs={"EURUSD": TradingSpec.forex("EURUSD")},
                indicators=(("ema", {"period": 12}), ("ema", {"period": 26})),
                indicator_mode=IndicatorMode.STREAMED,
                initial_balance=10_000.0,
            )
        )

        assert any("convergent" in warning for warning in result.warnings)


class TestFeaturesAsWellAsIndicators:
    """A strategy may read Module 011's features directly."""

    def test_a_feature_column_is_readable_and_aligned(self):
        chunk = _minutes(500)
        seen: list[float] = []

        class ReadsAFeature:
            strategy_id = "reads_a_feature"
            version = "1.0.0"

            def on_bar(self, context):
                seen.append(context.features()["returns_log_1"].value)

        result = run_backtest(
            BacktestRequest(
                data={"EURUSD": chunk},
                strategy=ReadsAFeature(),
                specs={"EURUSD": TradingSpec.forex("EURUSD")},
                features=("returns.log",),
            )
        )

        assert len(seen) == 500
        assert np.isnan(seen[0])
        assert np.isfinite(seen[-1])
        assert result.manifest.configuration["columns"]["features"]["EURUSD"]
