"""Measured throughput and memory for the replay loop.

Every assertion here is a **floor an order of magnitude below** what the machine
actually does, for the reason the rest of the performance tier gives: a tight
budget asserted on shared CI hardware fails for reasons that have nothing to do
with the code, and a suite that fails for unrelated reasons stops being read.
The numbers that matter are the ones printed and recorded in
``PROJECT_STATUS.md``; the assertions exist to catch a regression of the kind
that turns a linear loop quadratic.

The assertions with real teeth are in :class:`TestScaling`. Writing this module
found two quadratic paths that no correctness test could see: the order book
re-sorted every order the run had ever produced on every bar, and settling an
order scanned every fill in the run to find its own legs. Both produced
perfectly correct numbers, and both made a hundred-thousand-bar run take
minutes. The scaling tests are what caught them and are what would catch the
next one.
"""

from __future__ import annotations

import time

import numpy as np
import pytest

from aqrp.engine import (
    BacktestRequest,
    CostModel,
    EndOfDataPolicy,
    IndicatorMode,
    TradingSpec,
    run_backtest,
)
from tests.fixtures.engine import AlwaysLong, NeverTrades, ReversingStrategy, bars

pytestmark = pytest.mark.performance

#: Floors, an order of magnitude below the measured rates on an idle
#: development workstation. See the module docstring.
MINIMUM_FLAT_BARS_PER_SECOND = 3_000
MINIMUM_TRADING_BARS_PER_SECOND = 2_000

#: How much worse than linear the loop may scale before the check fails. A
#: quadratic loop over ten times the bars is a hundred times slower; three is
#: comfortably clear of measurement noise and nowhere near that.
LINEARITY_ALLOWANCE = 3.0

#: Bytes per equity point the columnar curve should cost: five float64 columns
#: and one datetime64 column. The allowance is for nothing *else* accumulating
#: per bar, which is the failure this guards against.
MAXIMUM_BYTES_PER_EQUITY_POINT = 64


def _series(count: int, *, seed: int = 20260812):
    """Build a random-walk minute series of a given length."""
    generator = np.random.default_rng(seed)
    closes = 1.10 + np.cumsum(generator.normal(0.0, 0.0004, size=count))
    opens = np.concatenate(([1.10], closes[:-1]))
    spread = np.abs(generator.normal(0.0, 0.0002, size=count))
    return bars(
        opens.tolist(),
        (np.maximum(opens, closes) + spread).tolist(),
        (np.minimum(opens, closes) - spread).tolist(),
        closes.tolist(),
        np.full(count, 100.0).tolist(),
        start="2026-01-05T00:00",
        freq="m",
    )


def _request(count: int, strategy, **changes) -> BacktestRequest:
    """Build a benchmark request over ``count`` bars."""
    return BacktestRequest(
        data={"EURUSD": _series(count)},
        strategy=strategy,
        specs={"EURUSD": TradingSpec.forex("EURUSD")},
        initial_balance=100_000.0,
        end_of_data=EndOfDataPolicy.LEAVE_OPEN,
        **changes,
    )


def _time(request: BacktestRequest):
    """Run a request and return its wall-clock duration and result."""
    started = time.perf_counter()
    result = run_backtest(request)
    return time.perf_counter() - started, result


class TestThroughput:
    """How many bars a second the loop actually replays."""

    def test_a_flat_replay(self, capsys):
        count = 100_000
        elapsed, result = _time(_request(count, NeverTrades()))
        rate = count / elapsed

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"\n  flat replay: {count:,} bars in {elapsed:.2f}s = {rate:,.0f} bars/s"
            )

        assert result.bars_processed == count
        assert rate > MINIMUM_FLAT_BARS_PER_SECOND

    def test_a_replay_holding_one_position_throughout(self, capsys):
        count = 100_000
        elapsed, result = _time(_request(count, AlwaysLong(quantity=0.1)))
        rate = count / elapsed

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"  one position held: {count:,} bars in {elapsed:.2f}s = {rate:,.0f} bars/s"
            )

        assert len(result.open_positions) == 1
        assert rate > MINIMUM_FLAT_BARS_PER_SECOND

    def test_a_replay_that_trades(self, capsys):
        count = 100_000
        elapsed, result = _time(
            _request(count, ReversingStrategy(period=20), costs=CostModel.retail_forex())
        )
        rate = count / elapsed

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"  trading replay: {count:,} bars, {result.trade_count:,} trades "
                f"in {elapsed:.2f}s = {rate:,.0f} bars/s"
            )

        assert result.trade_count > 1_000
        assert rate > MINIMUM_TRADING_BARS_PER_SECOND

    def test_a_replay_with_two_precomputed_indicators(self, capsys):
        count = 100_000
        elapsed, result = _time(
            _request(
                count,
                AlwaysLong(quantity=0.1),
                indicators=(("sma", {"period": 20}), ("rsi", {"period": 14})),
            )
        )
        rate = count / elapsed

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"  with indicators: {count:,} bars in {elapsed:.2f}s = {rate:,.0f} bars/s"
            )

        assert result.bars_processed == count
        assert rate > MINIMUM_FLAT_BARS_PER_SECOND

    def test_trade_processing_throughput(self, capsys):
        # Isolates the per-trade cost from the per-bar cost by trading on every
        # single bar - which is pathological, and is the point.
        count = 20_000
        elapsed, result = _time(
            _request(count, ReversingStrategy(period=1), costs=CostModel.retail_forex())
        )
        per_trade = elapsed / max(result.trade_count, 1)

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"  trade processing: {result.trade_count:,} trades in {elapsed:.2f}s "
                f"= {1 / per_trade:,.0f} trades/s"
            )

        assert result.trade_count > count / 2
        assert per_trade < 0.01


class TestScaling:
    """The shape of the cost curve, which is what a benchmark is really for."""

    def test_the_loop_is_linear_in_the_series(self, capsys):
        small, _ = _time(_request(20_000, ReversingStrategy(period=20)))
        large, _ = _time(_request(200_000, ReversingStrategy(period=20)))
        ratio = large / max(small, 1e-9)

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"  scaling: 20k in {small:.2f}s, 200k in {large:.2f}s, "
                f"ratio {ratio:.1f}x for 10x the bars"
            )

        assert ratio < 10 * LINEARITY_ALLOWANCE

    def test_the_ledgers_do_not_slow_the_loop_down(self, capsys):
        # Settling an order needs its own fills, and finding them by scanning
        # every fill in the run is quadratic in the number of trades. So is
        # asking the order book which orders are live by sorting every order it
        # has ever held. Both shipped in the first draft of this engine; both
        # are invisible to every correctness test; this is what found them.
        small, small_result = _time(
            _request(5_000, ReversingStrategy(period=1), costs=CostModel.retail_forex())
        )
        large, large_result = _time(
            _request(20_000, ReversingStrategy(period=1), costs=CostModel.retail_forex())
        )
        ratio = large / max(small, 1e-9)

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"  ledger scaling: {len(small_result.orders):,} orders in {small:.2f}s, "
                f"{len(large_result.orders):,} in {large:.2f}s, ratio {ratio:.1f}x for 4x"
            )

        assert ratio < 4 * LINEARITY_ALLOWANCE


class TestMemory:
    """A long replay must not hold the whole run in objects."""

    def test_a_large_flat_replay_holds_only_its_columns(self, capsys):
        count = 500_000
        elapsed, result = _time(_request(count, NeverTrades()))
        footprint = sum(column.nbytes for column in result.equity.to_arrays().values())

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"  equity footprint: {count:,} points in {elapsed:.1f}s = "
                f"{footprint / 1024 / 1024:.1f} MiB ({footprint / count:.0f} bytes/bar)"
            )

        assert footprint / count < MAXIMUM_BYTES_PER_EQUITY_POINT

    def test_a_million_bar_replay_completes(self, capsys):
        count = 1_000_000
        elapsed, result = _time(_request(count, NeverTrades()))

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"  one million bars: {elapsed:.1f}s = {count / elapsed:,.0f} bars/s"
            )

        assert result.bars_processed == count
        assert len(result.equity) == count

    def test_the_equity_curve_reads_back_far_faster_than_it_was_built(self, capsys):
        count = 200_000
        elapsed, result = _time(_request(count, NeverTrades()))
        started = time.perf_counter()
        _ = result.equity.returns()
        read_back = time.perf_counter() - started

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"  equity read-back: {count:,} points, replay {elapsed:.2f}s, "
                f"returns {read_back * 1000:.1f}ms"
            )

        assert read_back < elapsed


class TestIndicatorModeCost:
    """The streamed mode's price, measured rather than asserted."""

    def test_streaming_is_slower_and_by_how_much(self, capsys):
        count = 5_000
        request = _request(count, AlwaysLong(quantity=0.1), indicators=("rsi",))

        precomputed, _ = _time(request)
        streamed, _ = _time(request.with_(indicator_mode=IndicatorMode.STREAMED))

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"  indicator mode: precomputed {precomputed:.2f}s, "
                f"streamed {streamed:.2f}s ({streamed / precomputed:.0f}x)"
            )

        # Recorded, not asserted. The ratio is the trade a study makes when it
        # chooses the mode that needs no argument about the computation, and a
        # number that moved would be worth knowing rather than worth failing.
        assert streamed > 0
