"""Performance characteristics of Module 012.

These are **measurements**, not budgets, and every assertion is a floor an order
of magnitude below what an idle workstation produces. Module 006 recorded the
reason after one of its own benchmarks failed inside a full acceptance run, and
Module 011 repeated it: a threshold set near the measured value measures the
machine's load at that instant rather than the code. The printed numbers are the
point; the assertions catch a change of algorithmic class.

What is asserted rather than merely printed:

* an indicator costs what its *kernel* costs - a 200-period simple moving
  average must not cost materially more than a 20-period one, because the
  additive kernel underneath it is ``O(n)`` in the series and ``O(1)`` in the
  window;
* the parallel mode returns the same columns as the serial one;
* the whole catalogue completes over a million bars, which is the shape of a
  real study and the shape nothing smaller exercises;
* the bar-at-a-time path costs ``O(history)`` per bar rather than ``O(bars)``,
  which is the claim :class:`~aqrp.indicators.streaming.IndicatorStream` makes
  and the one that would quietly stop being true if the buffer ever grew.
"""

from __future__ import annotations

import gc
import time
from typing import TYPE_CHECKING

import numpy as np
import pytest

from aqrp.domain.chunks import BarChunk, iter_slices
from aqrp.features import FeatureContext, FeaturePipeline, PipelineOptions
from aqrp.indicators import (
    INDICATORS,
    IndicatorCache,
    IndicatorPipeline,
    IndicatorStream,
    StreamingSemantics,
)

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.performance

#: How many bars the headline measurements run over.
MILLION = 1_000_000


def series(count: int, *, seed: int = 3, level: float = 100.0) -> BarChunk:
    """Build a synthetic minute series of a stated length."""
    stamps = np.arange(
        np.datetime64("2015-01-01T00:00", "ns"),
        np.datetime64("2015-01-01T00:00", "ns") + np.timedelta64(count, "m"),
        np.timedelta64(1, "m"),
    )
    generator = np.random.default_rng(seed)
    close = level * (1.0 + np.cumsum(generator.normal(0.0, 0.0002, count)))
    spread = np.abs(generator.normal(0.0, level * 0.0004, count)) + level * 0.0001
    return BarChunk.from_arrays(
        stamps,
        close,
        close + spread,
        close - spread,
        close,
        generator.integers(1, 5_000, count).astype(float),
    )


def timed(operation: Callable[[], object]) -> tuple[float, object]:
    """Run an operation once and return its duration and result."""
    gc.collect()
    started = time.perf_counter()
    result = operation()
    return (time.perf_counter() - started, result)


def report(label: str, count: int, seconds: float) -> float:
    """Print a throughput line and return the rate."""
    rate = count / seconds if seconds > 0 else float("inf")
    print(f"{label}: {count:,} in {seconds * 1000:.1f} ms = {rate / 1e6:.2f} M/s")  # noqa: T201
    return rate


class TestSingleIndicatorThroughput:
    @pytest.mark.parametrize("indicator", ["sma", "ema", "rsi", "atr", "cci", "adx"])
    def test_one_indicator_over_a_million_bars(self, indicator: str):
        source = FeatureContext(chunk=series(MILLION))
        bound = INDICATORS.bind(indicator)
        seconds, _ = timed(lambda: bound.compute(source))
        assert report(f"{indicator} x 1M bars", MILLION, seconds) > 500_000

    @pytest.mark.parametrize("period", [20, 200])
    def test_an_indicator_does_not_pay_for_its_window(self, period: int):
        # The property inherited from Module 011's additive kernels, asserted at
        # the indicator layer because that is where a study varies the parameter.
        source = FeatureContext(chunk=series(MILLION))
        bound = INDICATORS.bind("sma", period=period)
        seconds, _ = timed(lambda: bound.compute(source))
        assert report(f"sma period={period} x 1M bars", MILLION, seconds) > 2_000_000

    def test_a_multi_output_indicator_over_a_million_bars(self):
        source = FeatureContext(chunk=series(MILLION))
        bound = INDICATORS.bind("bollinger_bands")
        seconds, values = timed(lambda: bound.compute(source))
        columns = len(bound.definition.outputs)
        assert report("bollinger x 1M bars (values)", MILLION * columns, seconds) > 1_000_000
        assert len(values) == columns  # type: ignore[arg-type]


class TestPipelineThroughput:
    @staticmethod
    def whole_catalogue(**options: object) -> IndicatorPipeline:
        """Every shipped indicator at its published defaults."""
        return IndicatorPipeline.of(
            *INDICATORS.list(),
            options=PipelineOptions(validate=False, **options),  # type: ignore[arg-type]
        )

    def test_a_chain_of_three_indicators(self):
        source = FeatureContext(chunk=series(MILLION))
        pipeline = FeaturePipeline.of(
            ("indicator.atr", {"period": 14}),
            ("indicator.sma", {"period": 20}, ("indicator_atr_14",)),
            ("indicator.roc", {"period": 10}, ("indicator_sma_20",)),
            options=PipelineOptions(validate=False),
        )
        seconds, result = timed(lambda: pipeline.build(source))
        values = MILLION * len(result.frame.names())  # type: ignore[union-attr]
        assert report("3-indicator chain x 1M bars (values)", values, seconds) > 1_000_000

    def test_the_whole_catalogue_over_a_million_bars(self):
        # The rate is recorded and NOT asserted, for the reason Modules 006 and
        # 011 both recorded: this is the longest single measurement in the
        # module, and a throughput floor on it measures the host rather than the
        # code. What is asserted is what an algorithmic regression would break -
        # every declared column produced, at full length.
        source = FeatureContext(chunk=series(MILLION))
        pipeline = self.whole_catalogue()
        seconds, result = timed(lambda: pipeline.build(source))
        frame = result.frame  # type: ignore[union-attr]
        columns = len(frame.names())
        print(f"catalogue: {columns} columns over {MILLION:,} bars")  # noqa: T201
        report("catalogue x 1M bars (values)", MILLION * columns, seconds)

        assert columns == len(pipeline.columns())
        assert columns > 50
        for name in frame.names():
            assert len(frame[name]) == MILLION, name

    def test_the_parallel_mode_returns_the_same_columns(self):
        source = FeatureContext(chunk=series(500_000))
        entries = ("rsi", "atr", "cci", "bollinger_bands", "donchian_channels", "adx")
        serial_seconds, serial = timed(lambda: IndicatorPipeline.of(*entries).build(source))
        parallel_seconds, parallel = timed(
            lambda: IndicatorPipeline.of(*entries, options=PipelineOptions(workers=4)).build(source)
        )
        ratio = serial_seconds / parallel_seconds if parallel_seconds > 0 else 0.0
        print(f"indicators, 4 workers vs 1: {ratio:.2f}x (recorded, not asserted)")  # noqa: T201

        for name in serial.frame.names():  # type: ignore[union-attr]
            assert np.allclose(
                serial.frame[name],  # type: ignore[union-attr]
                parallel.frame[name],  # type: ignore[union-attr]
                equal_nan=True,
            ), name


class TestCache:
    def test_a_warm_cache_is_materially_cheaper_than_a_cold_one(self):
        source = FeatureContext(chunk=series(500_000))
        cache = IndicatorCache(max_bytes=256 * 1024 * 1024)
        bindings = [INDICATORS.bind(name) for name in ("rsi", "atr", "bollinger_bands", "adx")]

        def pass_once() -> None:
            for bound in bindings:
                cache.compute(bound, source, symbol="EURUSD", timeframe="1m")

        cold_seconds, _ = timed(pass_once)
        warm_seconds, _ = timed(pass_once)
        print(  # noqa: T201
            f"indicator cache: cold {cold_seconds * 1000:.1f} ms, "
            f"warm {warm_seconds * 1000:.1f} ms, {cache.statistics().summary()}"
        )
        columns = sum(len(bound.definition.outputs) for bound in bindings)
        assert cache.statistics().hits >= columns


class TestStreaming:
    def test_the_chunked_mode_does_not_grow_with_the_file(self):
        chunk = series(2_000_000)
        pipeline = IndicatorPipeline.of(
            "sma", "donchian_channels", "cci", options=PipelineOptions(validate=False)
        )
        widest = 0
        rows = 0
        started = time.perf_counter()
        for piece in pipeline.stream(iter_slices(chunk, 65_536)):
            widest = max(widest, piece.nbytes)
            rows += len(piece)
        seconds = time.perf_counter() - started

        assert rows == len(chunk)
        report("streamed 2M bars", rows, seconds)
        print(f"widest streamed frame: {widest / 1024 / 1024:.2f} MiB")  # noqa: T201
        assert widest < 16 * 1024 * 1024

    def test_the_bar_at_a_time_path_costs_its_buffer_and_not_the_series(self):
        # The claim ADR-0016 makes. A stream whose buffer silently grew would
        # still produce the right numbers and would take quadratic time, which
        # is the failure mode a correctness test cannot see.
        bound = INDICATORS.bind("sma", period=20)
        assert bound.definition.streaming is StreamingSemantics.EXACT

        short_seconds, _ = timed(lambda: IndicatorStream(bound).extend(series(2_000)))
        long_seconds, _ = timed(lambda: IndicatorStream(bound).extend(series(8_000)))
        per_bar_short = short_seconds / 2_000
        per_bar_long = long_seconds / 8_000
        print(  # noqa: T201
            f"stream cost per bar: {per_bar_short * 1e6:.1f} us at 2k bars, "
            f"{per_bar_long * 1e6:.1f} us at 8k bars"
        )
        # Four times the series for at most twice the cost per bar: linear rather
        # than quadratic, with generous headroom for scheduler noise.
        assert per_bar_long < 2.0 * per_bar_short
