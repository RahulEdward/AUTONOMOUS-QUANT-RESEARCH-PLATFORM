"""Performance characteristics of Modules 010 and 011.

These are **measurements**, not budgets. Every assertion is a floor an order of
magnitude below the figure the workstation actually produces, for the reason
Module 006 recorded after one of its own benchmarks failed inside the full
acceptance run: a threshold set near the measured value measures the machine's
load at that instant rather than the code. The printed numbers are the point;
the assertions only catch a change of algorithmic class.

What is asserted rather than merely printed:

* the rolling kernels are ``O(n)`` in the window for the additive reductions -
  a 500-period mean must not cost materially more than a 5-period one;
* the streaming mode's memory does not grow with the file;
* the parallel mode returns the same columns as the serial one;
* a hundred features over a million bars completes at all, which is the shape
  of a real study and the shape nothing smaller exercises.
"""

from __future__ import annotations

import functools
import gc
import time
from typing import TYPE_CHECKING

import numpy as np
import pytest

from aqrp.domain.chunks import BarChunk, iter_slices
from aqrp.features import (
    REGISTRY,
    FeatureCache,
    FeatureContext,
    FeaturePipeline,
    FeatureSpec,
    PipelineOptions,
    ewm_mean,
    percentile_rank,
    rolling_mean,
    rolling_median,
    rolling_slope,
    rolling_std,
)
from aqrp.instruments import (
    AdjustedSeries,
    AdjustmentFactor,
    AdjustmentMethod,
    AdjustmentSeries,
    ContractMonth,
    ContractQuotes,
    RollRule,
    RollTrigger,
    build_continuous,
    get_specification,
    validate_continuous,
)

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.performance

#: How many bars the headline measurements run over. A million is the scale at
#: which a per-bar Python loop stops being an option and the vectorised shapes
#: start to matter.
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
    """Run an operation once and return its duration and result.

    Args:
        operation: What to measure.

    Returns:
        Seconds elapsed, and whatever the operation returned. Garbage collection
        is forced first so that an allocation-heavy predecessor does not have its
        collection charged to this measurement.
    """
    gc.collect()
    started = time.perf_counter()
    result = operation()
    return (time.perf_counter() - started, result)


def report(label: str, count: int, seconds: float) -> float:
    """Print a throughput line and return the rate.

    Args:
        label: What was measured.
        count: How many items.
        seconds: How long it took.

    Returns:
        Items per second.
    """
    rate = count / seconds if seconds > 0 else float("inf")
    print(f"{label}: {count:,} in {seconds * 1000:.1f} ms = {rate / 1e6:.2f} M/s")  # noqa: T201
    return rate


class TestKernelThroughput:
    @pytest.mark.parametrize("window", [5, 50, 500])
    def test_the_additive_kernels_do_not_pay_for_their_window(self, window: int):
        values = series(MILLION).close
        seconds, _ = timed(lambda: rolling_mean(values, window))
        rate = report(f"rolling_mean w={window}", MILLION, seconds)
        assert rate > 5_000_000

    def test_the_variance_kernel_is_linear(self):
        values = series(MILLION).close
        seconds, _ = timed(lambda: rolling_std(values, 100))
        assert report("rolling_std w=100", MILLION, seconds) > 3_000_000

    def test_the_order_statistics_are_affordable(self):
        values = series(MILLION).close
        seconds, _ = timed(lambda: rolling_median(values, 20))
        assert report("rolling_median w=20", MILLION, seconds) > 200_000

        seconds, _ = timed(lambda: percentile_rank(values, 20))
        assert report("percentile_rank w=20", MILLION, seconds) > 200_000

    def test_the_regression_slope_is_a_convolution_not_a_solve(self):
        values = series(MILLION).close
        seconds, _ = timed(lambda: rolling_slope(values, 20))
        assert report("rolling_slope w=20", MILLION, seconds) > 500_000

    def test_the_exponential_mean_is_not_a_python_loop(self):
        values = series(MILLION).close
        seconds, _ = timed(lambda: ewm_mean(values, 20.0))
        # A per-bar Python loop over a million bars is about a second; the
        # blocked cumulative form is two orders of magnitude faster.
        assert report("ewm_mean span=20", MILLION, seconds) > 2_000_000


class TestPipelineThroughput:
    @staticmethod
    def wide_pipeline(**options: object) -> FeaturePipeline:
        """A hundred features spanning every family that needs only bars."""
        specs: list[FeatureSpec] = []
        for factory in REGISTRY.names():
            definition = REGISTRY.get(factory)
            if definition.consumes_inputs or definition.requires:
                continue
            if "symbol" in definition.defaults or "timeframe" in definition.defaults:
                continue
            specs.append(FeatureSpec.of(factory))
        return FeaturePipeline(
            specs=tuple(specs),
            options=PipelineOptions(validate=False, **options),  # type: ignore[arg-type]
        )

    def test_a_narrow_set_over_a_million_bars(self):
        source = FeatureContext(chunk=series(MILLION))
        pipeline = FeaturePipeline.of(
            "returns.log",
            ("volatility.realised", {"window": 20}),
            ("trend.slope", {"window": 30}),
            ("volume.relative", {"window": 20}),
            options=PipelineOptions(validate=False),
        )
        seconds, result = timed(lambda: pipeline.build(source))
        values = MILLION * len(result.frame.names())  # type: ignore[union-attr]
        assert report("4 features x 1M bars (values)", values, seconds) > 2_000_000

    def test_the_whole_catalogue_over_a_million_bars(self):
        # The rate is recorded and NOT asserted. This is the longest single
        # measurement in the suite - about sixteen seconds on an idle machine -
        # so it is also the one most exposed to whatever else the host is doing,
        # and a throughput floor on it measures the machine rather than the code.
        # It failed exactly that way inside a full-tier run competing with two
        # other pytest processes, at a floor already ten times below the measured
        # figure. Module 006 reached the same conclusion about its parallel-load
        # benchmark and removed the threshold rather than loosening it.
        #
        # What is asserted is what an algorithmic regression would actually
        # break: every declared column is produced, and every one of them is a
        # full-length series rather than an empty or truncated one.
        source = FeatureContext(chunk=series(MILLION))
        pipeline = self.wide_pipeline()
        seconds, result = timed(lambda: pipeline.build(source))
        frame = result.frame  # type: ignore[union-attr]
        columns = len(frame.names())
        print(f"catalogue: {columns} columns over {MILLION:,} bars")  # noqa: T201
        report("catalogue x 1M bars (values)", MILLION * columns, seconds)

        expected = sum(len(REGISTRY.get(spec.factory).outputs) for spec in pipeline.plan.order)
        assert columns == expected
        assert columns > 40
        for name in frame.names():
            assert len(frame[name]) == MILLION, name

    def test_the_parallel_mode_returns_the_same_columns(self):
        source = FeatureContext(chunk=series(500_000))
        specs = (
            "returns.log",
            ("volatility.realised", {"window": 20}),
            ("volatility.parkinson", {"window": 20}),
            ("trend.slope", {"window": 30}),
            ("statistical.skewness", {"window": 60}),
            ("statistical.entropy", {"window": 60}),
        )
        serial_seconds, serial = timed(
            lambda: FeaturePipeline.of(*specs, options=PipelineOptions(validate=False)).build(
                source
            )
        )
        parallel_seconds, parallel = timed(
            lambda: FeaturePipeline.of(
                *specs, options=PipelineOptions(validate=False, workers=4)
            ).build(source)
        )
        ratio = serial_seconds / parallel_seconds if parallel_seconds > 0 else 0.0
        print(f"parallel 4 workers vs 1: {ratio:.2f}x (recorded, not asserted)")  # noqa: T201

        # A wall-clock ratio measures the machine's load at that instant, not
        # this code - Module 006 learned that from a benchmark that passed alone
        # and failed inside the full run. What is asserted is what a lock in the
        # wrong place would actually break.
        for name in serial.frame.names():  # type: ignore[union-attr]
            assert np.allclose(
                serial.frame[name],  # type: ignore[union-attr]
                parallel.frame[name],  # type: ignore[union-attr]
                equal_nan=True,
            ), name

    def test_the_cache_makes_a_repeated_build_cheaper(self):
        source = FeatureContext(chunk=series(500_000))
        cache = FeatureCache(max_bytes=256 * 1024 * 1024)
        pipeline = FeaturePipeline.of(
            "returns.log",
            ("volatility.realised", {"window": 20}),
            ("trend.slope", {"window": 30}),
            options=PipelineOptions(validate=False, cache=cache),
        )
        cold_seconds, _ = timed(lambda: pipeline.build(source))
        warm_seconds, _ = timed(lambda: pipeline.build(source))
        print(  # noqa: T201
            f"cache: cold {cold_seconds * 1000:.1f} ms, warm {warm_seconds * 1000:.1f} ms, "
            f"{cache.statistics().summary()}"
        )
        assert cache.statistics().hits >= 3


class TestStreamingMemory:
    def test_streaming_a_large_file_does_not_grow_with_it(self):
        chunk = series(2_000_000)
        pipeline = FeaturePipeline.of(
            "returns.log",
            ("volatility.realised", {"window": 20}),
            ("trend.slope", {"window": 30}),
            options=PipelineOptions(validate=False),
        )
        widest = 0
        rows = 0
        seconds, _ = timed(lambda: None)  # prime the timer's garbage collection before measuring
        started = time.perf_counter()
        for piece in pipeline.stream(iter_slices(chunk, 65_536)):
            widest = max(widest, piece.nbytes)
            rows += len(piece)
        seconds = time.perf_counter() - started

        assert rows == len(chunk)
        report("streamed 2M bars", rows, seconds)
        print(f"widest streamed frame: {widest / 1024 / 1024:.2f} MiB")  # noqa: T201
        # One chunk of three float64 columns is about 1.6 MiB; the whole file's
        # would be fifty. The point of the streaming mode is that this figure is
        # a property of the chunk size and not of the file.
        assert widest < 8 * 1024 * 1024


class TestInstrumentThroughput:
    @staticmethod
    def contracts(count: int = 8, bars: int = 250_000) -> list[ContractQuotes]:
        """Two years of quarterly contracts at minute resolution."""
        spec = get_specification("ES")
        months = [(2024 + index // 4, (index % 4 + 1) * 3) for index in range(count)]
        return [
            ContractQuotes(
                spec.contract_for(ContractMonth(year, month)),
                series(bars, seed=index + 1, level=4000.0 + 20.0 * index),
            )
            for index, (year, month) in enumerate(months)
        ]

    def test_adjusting_a_million_bars(self):
        chunk = series(MILLION)
        factors = [
            AdjustmentFactor(
                effective=chunk.start.replace(microsecond=0)
                + np.timedelta64(step * 60_000, "m").astype("timedelta64[s]").item(),
                price_ratio=0.5 if step % 2 else 2.0,
                volume_ratio=2.0 if step % 2 else 0.5,
            )
            for step in range(1, 12)
        ]
        adjustment = AdjustmentSeries.of(factors, method=AdjustmentMethod.BACKWARD_RATIO)

        seconds, adjusted = timed(lambda: AdjustedSeries.raw(chunk).apply(adjustment))
        assert report("adjust 1M bars", MILLION, seconds) > 1_000_000

        seconds, recovered = timed(adjusted.unadjusted)  # type: ignore[union-attr]
        assert report("invert 1M bars", MILLION, seconds) > 1_000_000
        assert np.allclose(recovered.close, chunk.close, rtol=1e-10)  # type: ignore[union-attr]

    def test_stitching_two_million_bars_across_eight_contracts(self):
        quotes = self.contracts()
        total = sum(len(entry.chunk) for entry in quotes)
        seconds, series_result = timed(
            lambda: build_continuous(quotes, RollRule(trigger=RollTrigger.TRADING_DAYS))
        )
        assert report("stitch 8 contracts", total, seconds) > 500_000
        assert len(series_result) > 0  # type: ignore[arg-type]

    def test_validating_a_stitched_series(self):
        stitched = build_continuous(self.contracts(), RollRule(trigger=RollTrigger.TRADING_DAYS))
        seconds, validation = timed(functools.partial(validate_continuous, stitched))
        assert report("validate stitched", len(stitched), seconds) > 200_000
        assert validation.is_valid  # type: ignore[union-attr]
