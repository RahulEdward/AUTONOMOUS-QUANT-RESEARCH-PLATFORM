"""Look-ahead: the defences, and proof that the detector can fail.

Two independent mechanisms, tested separately because they catch different
things and either one alone would be insufficient.

**The structural defence.** A strategy reads market data through
:class:`~aqrp.engine.view.SeriesView`, which refuses a positive offset. There is
no spelling for "the next bar". This catches every leak that would be written by
accident, and none that is written deliberately.

**The truncation invariant.** Run a strategy on the whole series and again on a
prefix of it; every observation at or before the truncation point must agree to
the documented tolerance. This catches the leaks the API cannot: a rule that
normalises against a statistic of the whole file reads nothing after the current
bar and still depends on every bar in it.

The second mechanism is only worth having if it can fail, so
:class:`~tests.fixtures.engine.WholeSeriesNormaliser` is asserted to fail it.
A leakage suite whose detector has never been observed failing is a leakage
suite that proves nothing.
"""

from __future__ import annotations

import numpy as np
import pytest

from aqrp.domain.enums import OrderType
from aqrp.engine import (
    BacktestRequest,
    EndOfDataPolicy,
    FillTiming,
    IndicatorMode,
    LookaheadError,
    MarketView,
    ReplayCursor,
    SeriesView,
    run_backtest,
)
from tests.fixtures.engine import (
    AlwaysLong,
    BuyOnceStrategy,
    FutureReadingStrategy,
    MeanReversionStrategy,
    RecordingStrategy,
    ReversingStrategy,
    WholeSeriesNormaliser,
    bars,
    flat_spec,
    ramp,
    wave,
)

pytestmark = pytest.mark.unit

#: The documented tolerance for the truncation invariant. Two runs over the same
#: prefix perform the same arithmetic in the same order, so the only slack
#: needed is for the final accumulation.
TOLERANCE = 1e-9


def _run(strategy, chunk, **changes):
    """Run one backtest with everything but the strategy held fixed."""
    return run_backtest(
        BacktestRequest(
            data={"X": chunk},
            strategy=strategy,
            specs={"X": flat_spec("X")},
            end_of_data=changes.pop("end_of_data", EndOfDataPolicy.LEAVE_OPEN),
            **changes,
        )
    )


def _truncate(chunk, count):
    """Return the first ``count`` bars of a chunk."""
    return chunk.slice(0, count)


class TestTheApiRefusesTheFuture:
    """The structural defence, at every entry point that returns a price."""

    def test_a_positive_offset_raises(self):
        cursor = ReplayCursor(length=3)
        view = SeriesView("close", np.array([1.0, 2.0, 3.0]), cursor)
        cursor.advance()

        with pytest.raises(LookaheadError, match="future value"):
            _ = view[1]

    def test_a_positive_offset_raises_even_on_the_first_bar(self):
        cursor = ReplayCursor(length=3)
        view = SeriesView("close", np.array([1.0, 2.0, 3.0]), cursor)
        cursor.advance()

        with pytest.raises(LookaheadError):
            _ = view[3]

    def test_reading_before_the_replay_starts_raises(self):
        cursor = ReplayCursor(length=3)
        view = SeriesView("close", np.array([1.0, 2.0, 3.0]), cursor)

        with pytest.raises(LookaheadError, match="before the replay"):
            _ = view.value

    def test_a_window_never_reaches_past_the_cursor(self):
        cursor = ReplayCursor(length=5)
        view = SeriesView("close", np.array([1.0, 2.0, 3.0, 4.0, 5.0]), cursor)
        for _ in range(3):
            cursor.advance()

        assert view.window(3).tolist() == [1.0, 2.0, 3.0]
        assert view.history().tolist() == [1.0, 2.0, 3.0]
        assert len(view) == 3

    def test_a_window_longer_than_the_history_raises_rather_than_padding(self):
        cursor = ReplayCursor(length=5)
        view = SeriesView("close", np.arange(5.0), cursor)
        cursor.advance()

        with pytest.raises(IndexError, match="needs 3 bars"):
            view.window(3)

    def test_an_offset_before_the_series_raises_rather_than_returning_nan(self):
        # Returning nan would let a rule act on a fabricated value during its
        # warm-up and produce a confident, wrong result.
        cursor = ReplayCursor(length=5)
        view = SeriesView("close", np.arange(5.0), cursor)
        cursor.advance()

        with pytest.raises(IndexError, match="before the start"):
            _ = view[-1]

    def test_the_market_view_exposes_no_route_to_the_underlying_series(self):
        chunk = ramp(10)
        cursor = ReplayCursor(length=10)
        view = MarketView("X", chunk, cursor)
        cursor.advance()

        public = {name for name in dir(view) if not name.startswith("_")}

        assert "chunk" not in public
        assert "values" not in public
        assert public == {
            "bar",
            "close",
            "has_bar",
            "high",
            "index",
            "low",
            "open",
            "price",
            "symbol",
            "timestamp",
            "volume",
        }

    def test_a_strategy_reaching_forward_through_the_context_raises(self):
        class Peeker:
            strategy_id = "peeker"
            version = "1.0.0"

            def on_bar(self, context):
                _ = context.market.close[1]

        with pytest.raises(Exception, match="future value") as caught:
            _run(Peeker(), ramp(5))

        assert isinstance(caught.value.__cause__, LookaheadError)


class TestTheTruncationInvariant:
    """The whole-series run and the prefix run must agree over the prefix."""

    @pytest.mark.parametrize(
        ("factory", "label"),
        [
            (lambda closes: AlwaysLong(), "always_long"),
            (lambda closes: ReversingStrategy(period=5), "reversing"),
            (lambda closes: MeanReversionStrategy(window=10), "mean_reversion"),
            (lambda closes: BuyOnceStrategy(at=3), "buy_once"),
        ],
    )
    def test_an_honest_strategy_agrees_over_the_prefix(self, factory, label):
        del label
        chunk = wave(200)
        closes = chunk.close.tolist()
        cut = 120

        full = _run(factory(closes), chunk)
        prefix = _run(factory(closes[:cut]), _truncate(chunk, cut))

        assert len(prefix.equity) == cut
        assert full.equity.equity[:cut] == pytest.approx(prefix.equity.equity, abs=TOLERANCE)
        assert full.equity.balance[:cut] == pytest.approx(prefix.equity.balance, abs=TOLERANCE)

    def test_the_trades_closed_before_the_cut_are_identical(self):
        chunk = wave(200)
        cut = 120

        full = _run(MeanReversionStrategy(window=10), chunk)
        prefix = _run(MeanReversionStrategy(window=10), _truncate(chunk, cut))

        boundary = prefix.equity.timestamps[-1]
        full_trades = [
            trade
            for trade in full.trades
            if np.datetime64(trade.exit_time.replace(tzinfo=None), "ns") <= boundary
        ]

        assert len(full_trades) == len(prefix.trades)
        for mine, theirs in zip(full_trades, prefix.trades, strict=True):
            assert mine.entry_time == theirs.entry_time
            assert mine.entry_price == pytest.approx(theirs.entry_price, abs=TOLERANCE)
            assert mine.exit_price == pytest.approx(theirs.exit_price, abs=TOLERANCE)
            assert mine.net_pnl == pytest.approx(theirs.net_pnl, abs=TOLERANCE)

    def test_what_the_strategy_was_shown_is_identical_over_the_prefix(self):
        # Compares observations rather than results: a rule that saw the same
        # numbers and traded differently would be a different kind of bug.
        chunk = wave(80)
        cut = 50

        full = RecordingStrategy()
        prefix = RecordingStrategy()
        _run(full, chunk)
        _run(prefix, _truncate(chunk, cut))

        assert full.closes[:cut] == pytest.approx(prefix.closes, abs=TOLERANCE)
        assert full.equities[:cut] == pytest.approx(prefix.equities, abs=TOLERANCE)
        assert full.timestamps[:cut] == prefix.timestamps

    @pytest.mark.parametrize("cut", [20, 55, 99, 150])
    def test_the_invariant_holds_at_every_cut(self, cut):
        chunk = wave(200)

        full = _run(MeanReversionStrategy(window=10), chunk)
        prefix = _run(MeanReversionStrategy(window=10), _truncate(chunk, cut))

        assert full.equity.equity[:cut] == pytest.approx(prefix.equity.equity, abs=TOLERANCE)

    def test_indicator_columns_agree_over_the_prefix(self):
        # A precomputed indicator is built over the whole series. This is the
        # test that the *projection* of it onto the replay does not smuggle a
        # later bar's value into an earlier slot.
        chunk = wave(200)
        cut = 120

        class ReadsRsi:
            strategy_id = "reads_rsi"
            version = "1.0.0"

            def __init__(self):
                self.seen = []

            def on_bar(self, context):
                view = context.indicators()["indicator_rsi_14"]
                self.seen.append(view.value)

        full = ReadsRsi()
        prefix = ReadsRsi()
        _run(full, chunk, indicators=("rsi",))
        _run(prefix, _truncate(chunk, cut), indicators=("rsi",))

        assert np.allclose(
            np.array(full.seen[:cut]), np.array(prefix.seen), equal_nan=True, atol=1e-9
        )


class TestTheDetectorCanFail:
    """The controls. A detector that has never failed detects nothing."""

    def test_a_whole_series_normaliser_breaks_the_invariant(self):
        chunk = wave(200)
        closes = chunk.close.tolist()
        cut = 120

        full = _run(WholeSeriesNormaliser(closes), chunk)
        prefix = _run(WholeSeriesNormaliser(closes[:cut]), _truncate(chunk, cut))

        differences = np.abs(full.equity.equity[:cut] - prefix.equity.equity)

        assert differences.max() > TOLERANCE, (
            "the leakage control did not break the truncation invariant, so the "
            "invariant is not known to be capable of failing"
        )

    def test_the_leaky_control_reads_nothing_after_the_current_bar(self):
        # The point of this control: it is *not* caught by the structural
        # defence, because it never asks the view for a future value. Only the
        # truncation invariant sees it.
        chunk = wave(60)
        result = _run(WholeSeriesNormaliser(chunk.close.tolist()), chunk)

        assert result.bars_processed == 60

    def test_a_next_bar_peeker_produces_a_result_no_honest_rule_could(self):
        # Reaching around the API is not something the engine can prevent. What
        # it can do is make the result obviously impossible, which is what a
        # reviewer looks for.
        chunk = wave(200)
        closes = chunk.close.tolist()

        honest = _run(MeanReversionStrategy(window=10), chunk)
        peeking = _run(FutureReadingStrategy(closes), chunk)

        assert peeking.net_pnl > honest.net_pnl
        assert peeking.metrics.win_rate > honest.metrics.win_rate


class TestSameBarLeakage:
    """A signal from a bar's close cannot fill at that bar's close by default."""

    def test_a_market_order_fills_at_the_next_bars_open(self):
        # Bars 100, 101, 102, ... Submitting on bar 0 must fill at 101, never
        # at 100 - which is the price the strategy had just read.
        result = _run(BuyOnceStrategy(at=0), ramp(5))
        fill = result.fills.fills()[0]

        assert fill.index == 1
        assert fill.reference_price == pytest.approx(101.0)

    def test_same_bar_fills_happen_only_when_the_request_asks_for_them(self):
        result = _run(BuyOnceStrategy(at=0), ramp(5), fill_timing=FillTiming.SAME_BAR_CLOSE)
        fill = result.fills.fills()[0]

        assert fill.index == 0
        assert fill.reference_price == pytest.approx(100.0)

    def test_permitting_same_bar_fills_is_recorded_as_a_warning(self):
        result = _run(BuyOnceStrategy(at=0), ramp(5), fill_timing=FillTiming.SAME_BAR_CLOSE)

        assert any("same-bar" in warning for warning in result.warnings)

    def test_an_order_on_the_last_bar_never_executes(self):
        result = _run(BuyOnceStrategy(at=4), ramp(5))

        assert result.trade_count == 0
        assert len(result.fills) == 0
        assert "engine_shutdown" in result.orders.rejection_reasons()

    def test_a_resting_order_becomes_live_only_on_the_next_bar(self):
        # A limit at 100.5 would be reachable inside bar 0 (whose range is a
        # single point at 100.0 here, so use a shaped bar). The point is that
        # the order is not live until bar 1 whatever the range says.
        chunk = bars([100.0, 100.0, 100.0], [110.0, 110.0, 110.0], [90.0, 90.0, 90.0])
        result = _run(
            BuyOnceStrategy(at=0, order_type=OrderType.LIMIT, limit_price=95.0),
            chunk,
        )

        assert result.fills.fills()[0].index == 1


class TestWarmupLeakage:
    """A warm-up value is absent rather than fabricated."""

    def test_an_indicator_is_nan_before_its_warm_up_completes(self):
        chunk = wave(60)
        seen: list[float] = []

        class ReadsRsi:
            strategy_id = "reads_rsi"
            version = "1.0.0"

            def on_bar(self, context):
                seen.append(context.indicators()["indicator_rsi_14"].value)

        _run(ReadsRsi(), chunk, indicators=("rsi",))

        assert np.isnan(seen[0])
        assert not np.isnan(seen[-1])

    def test_is_finite_reports_the_warm_up_without_raising(self):
        chunk = wave(60)
        finite: list[bool] = []

        class ReadsRsi:
            strategy_id = "reads_rsi"
            version = "1.0.0"

            def on_bar(self, context):
                finite.append(context.indicators()["indicator_rsi_14"].is_finite)

        _run(ReadsRsi(), chunk, indicators=("rsi",))

        assert finite[0] is False
        assert finite[-1] is True
        assert finite.count(False) >= 14

    def test_the_streamed_mode_never_fills_a_slot_ahead_of_the_cursor(self):
        # The streamed mode's guarantee needs no argument about the
        # computation: slot i is written at bar i, and every later slot is still
        # nan, so a view that could read one would read nan rather than a value.
        chunk = wave(80)
        ahead: list[bool] = []

        class ChecksAhead:
            strategy_id = "checks_ahead"
            version = "1.0.0"

            def on_bar(self, context):
                view = context.indicators()["indicator_rsi_14"]
                with pytest.raises(LookaheadError):
                    _ = view[1]
                ahead.append(True)

        _run(ChecksAhead(), chunk, indicators=("rsi",), indicator_mode=IndicatorMode.STREAMED)

        assert len(ahead) == 80

    def test_streamed_and_precomputed_agree_for_an_exact_indicator(self):
        # A bounded-window indicator's streamed value *is* its whole-series
        # value, so the two modes must produce the same trades. Where they did
        # not, one of them would be reading a different sample.
        chunk = wave(120)

        precomputed = _run(
            MeanReversionStrategy(window=10), chunk, indicators=(("sma", {"period": 5}),)
        )
        streamed = _run(
            MeanReversionStrategy(window=10),
            chunk,
            indicators=(("sma", {"period": 5}),),
            indicator_mode=IndicatorMode.STREAMED,
        )

        assert precomputed.equity.equity == pytest.approx(streamed.equity.equity, abs=1e-9)
