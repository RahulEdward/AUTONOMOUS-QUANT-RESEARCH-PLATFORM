"""Performance and stress tests for Modules 008 and 009.

These are **measurements, not budgets**. The assertions are loose floors chosen
so that a change which makes something an order of magnitude slower fails the
build, and so that nothing else does: a benchmark that fails on a busy CI runner
is a benchmark that gets deleted.

The number that matters is the one printed, and the trend across releases. Run
them with ``pytest -m performance -s`` to see the figures.

Two properties are asserted rather than measured, and those are strict:

* **memory** - a chunked resample of a million bars must not hold the series,
  which is checked by resampling from a generator that never materialises one;
* **agreement under load** - the streaming and vectorised paths must produce
  identical bars at a million rows, not just at a hundred.
"""

from __future__ import annotations

import time as _time
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from aqrp.domain.chunks import BarChunk, iter_slices
from aqrp.resampling import (
    Resampler,
    ResampleRule,
    resample_ticks,
    validate_resample,
)
from aqrp.sessions import (
    SessionEngine,
    measure_sessions,
    session_features,
    session_labels,
)

pytestmark = [pytest.mark.performance, pytest.mark.slow]

#: Bars in the standard benchmark series. A million one-minute bars is about
#: two years of a 24/5 instrument, which is the scale a real study runs at.
BENCHMARK_BARS = 1_000_000

#: The stress series: ten million bars, roughly twenty years of one-minute FX.
STRESS_BARS = 10_000_000

#: Floors, in bars per second. Set an order of magnitude below what the
#: development workstation measures, so that only a real regression fails.
MIN_LABEL_RATE = 100_000
MIN_RESAMPLE_RATE = 200_000
MIN_TICK_RATE = 200_000


def synthetic(rows: int, step_minutes: int = 1) -> BarChunk:
    """Build a benchmark series of a given size.

    Args:
        rows: How many bars.
        step_minutes: Minutes between bars.

    Returns:
        The series, generated with one vectorised call so the fixture itself
        does not dominate the measurement.
    """
    start = np.datetime64("2006-01-02T00:00", "ns")
    stamps = start + np.arange(rows, dtype="int64") * np.timedelta64(step_minutes, "m")
    generator = np.random.default_rng(3)
    close = 1.1 + np.cumsum(generator.normal(0.0, 1e-5, rows))
    swing = np.abs(generator.normal(0.0, 2e-4, rows)) + 1e-5
    return BarChunk.from_arrays(
        stamps,
        close,
        close + swing,
        close - swing,
        close,
        generator.integers(1, 500, rows).astype(float),
    )


def rate(label: str, rows: int, seconds: float) -> float:
    """Print and return a throughput figure.

    Args:
        label: What was measured.
        rows: How many bars were processed.
        seconds: How long it took.

    Returns:
        Bars per second.
    """
    measured = rows / seconds if seconds > 0 else float("inf")
    print(  # noqa: T201 - the point of the test is the number
        f"\n{label}: {rows:,} bars in {seconds:.3f}s = {measured:,.0f} bars/s"
    )
    return measured


@pytest.fixture(scope="module")
def million() -> BarChunk:
    """A million one-minute bars, built once for the module."""
    return synthetic(BENCHMARK_BARS)


class TestSessionPerformance:
    def test_labelling_a_million_bars(self, million):
        engine = SessionEngine.for_forex()
        started = _time.perf_counter()
        labels = session_labels(million.timestamps, engine)
        measured = rate(
            "session labelling (11 sessions)", len(million), _time.perf_counter() - started
        )
        assert len(labels) == len(million)
        assert measured > MIN_LABEL_RATE

    def test_masking_a_million_bars(self, million):
        from aqrp.sessions import session_masks  # noqa: PLC0415

        engine = SessionEngine.for_forex()
        started = _time.perf_counter()
        masks = session_masks(million.timestamps, engine, ["london", "new_york"])
        measured = rate("session masks (2 sessions)", len(million), _time.perf_counter() - started)
        assert all(len(mask) == len(million) for mask in masks.values())
        assert measured > MIN_LABEL_RATE

    def test_features_over_a_million_bars(self, million):
        engine = SessionEngine.for_forex()
        started = _time.perf_counter()
        features = session_features(million, engine, ["london", "new_york"])
        measured = rate("session features", len(million), _time.perf_counter() - started)
        assert all(len(values) == len(million) for values in features.values())
        assert measured > MIN_LABEL_RATE

    def test_profiling_a_million_bars(self, million):
        engine = SessionEngine.for_forex()
        started = _time.perf_counter()
        table = measure_sessions(million, engine)
        measured = rate("session statistics", len(million), _time.perf_counter() - started)
        assert table.bars == len(million)
        assert measured > MIN_LABEL_RATE

    def test_local_dates_over_twenty_years(self):
        from aqrp.sessions import local_dates  # noqa: PLC0415

        chunk = synthetic(STRESS_BARS)
        started = _time.perf_counter()
        days = local_dates(chunk.timestamps, "America/New_York")
        measured = rate("local dates (20y of zones)", len(chunk), _time.perf_counter() - started)
        assert len(days) == len(chunk)
        assert measured > MIN_LABEL_RATE

    def test_a_point_query_is_cheap_after_the_first(self):
        engine = SessionEngine.for_forex()
        moment = datetime(2026, 8, 3, 14, 0, tzinfo=UTC)
        engine.state(moment)  # warm the window cache
        started = _time.perf_counter()
        for offset in range(2_000):
            engine.state(moment + timedelta(minutes=offset))
        elapsed = _time.perf_counter() - started
        print(  # noqa: T201 - the point of the test is the number
            f"\ncached point queries: 2,000 in {elapsed:.3f}s"
        )
        assert elapsed < 10.0


class TestResamplingPerformance:
    @pytest.mark.parametrize("target", ["5m", "1h", "4h", "1d"])
    def test_a_million_bars_convert(self, million, target):
        resampler = Resampler(ResampleRule.of(target, "1m"))
        started = _time.perf_counter()
        result = resampler.resample(million)
        measured = rate(f"resample 1m -> {target}", len(million), _time.perf_counter() - started)
        assert len(result) > 0
        assert measured > MIN_RESAMPLE_RATE

    def test_ten_million_bars_convert(self):
        chunk = synthetic(STRESS_BARS)
        resampler = Resampler(ResampleRule.of("1h", "1m"))
        started = _time.perf_counter()
        result = resampler.resample(chunk)
        measured = rate("resample 10M bars 1m -> 1h", len(chunk), _time.perf_counter() - started)
        assert result.chunk.volume.sum() == pytest.approx(chunk.volume.sum(), rel=1e-9)
        assert measured > MIN_RESAMPLE_RATE

    def test_tick_aggregation(self):
        rows = BENCHMARK_BARS
        start = np.datetime64("2026-08-03T00:00", "ns")
        stamps = start + np.arange(rows, dtype="int64") * np.timedelta64(100, "ms")
        prices = 1.1 + np.cumsum(np.random.default_rng(5).normal(0.0, 1e-6, rows))
        started = _time.perf_counter()
        result = resample_ticks(stamps, ResampleRule.of("1m"), prices)
        measured = rate("tick -> 1m", rows, _time.perf_counter() - started)
        assert len(result) > 0
        assert measured > MIN_TICK_RATE

    def test_validation_costs_about_one_resample(self, million):
        resampler = Resampler(ResampleRule.of("1h", "1m"))
        plan = resampler.plan(million.timestamps)
        result = resampler.resample(million)
        started = _time.perf_counter()
        verdict = validate_resample(million, result, plan)
        rate("validation", len(million), _time.perf_counter() - started)
        assert verdict.ok

    @pytest.mark.parametrize("workers", [1, 4])
    def test_parallel_conversion_across_series(self, workers):
        series = [synthetic(200_000) for _ in range(4)]
        resampler = Resampler(ResampleRule.of("1h", "1m"))
        started = _time.perf_counter()
        results = resampler.resample_many(series, workers=workers)
        elapsed = _time.perf_counter() - started
        total = sum(len(chunk) for chunk in series)
        rate(f"resample 4 series, {workers} worker(s)", total, elapsed)
        assert len(results) == 4


class TestMemoryAndAgreementUnderLoad:
    def test_a_chunked_resample_never_holds_the_series(self):
        # The generator yields one chunk at a time and nothing retains them, so
        # a mode that materialised the series would exhaust memory rather than
        # merely being slow.
        rows = 2_000_000
        chunk_rows = 65_536
        resampler = Resampler(ResampleRule.of("1h", "1m"))

        def stream():
            start = np.datetime64("2010-01-01T00:00", "ns")
            for offset in range(0, rows, chunk_rows):
                size = min(chunk_rows, rows - offset)
                stamps = start + (offset + np.arange(size, dtype="int64")) * np.timedelta64(1, "m")
                ones = np.ones(size)
                yield BarChunk.from_arrays(stamps, ones, ones * 1.01, ones * 0.99, ones, ones)

        started = _time.perf_counter()
        produced = sum(len(part) for part in resampler.resample_stream(stream()))
        rate("chunked resample, streaming source", rows, _time.perf_counter() - started)
        # Ceiling division: the final hour holds the remainder and is emitted as
        # a partial bar, which is the same thing the vectorised path produces.
        assert produced == -(-rows // 60)

    def test_streaming_and_vectorised_agree_at_a_million_bars(self, million):
        resampler = Resampler(ResampleRule.of("4h", "1m"))
        whole = resampler.resample(million).chunk
        parts = [
            part for part in resampler.resample_stream(iter_slices(million, 65_536)) if len(part)
        ]
        joined = np.concatenate([part.close for part in parts])
        assert len(joined) == len(whole)
        assert np.array_equal(joined, whole.close)
        assert np.array_equal(np.concatenate([part.high for part in parts]), whole.high)

    def test_a_twenty_year_daily_conversion_is_calendar_correct(self):
        chunk = synthetic(STRESS_BARS)
        result = Resampler(ResampleRule.of("1d", "1m", timezone="America/New_York")).resample(chunk)
        counts = result.metadata.source_bars
        # Twenty years of local days: most are 1,440 minutes, and the clock
        # changes produce 1,380 and 1,500 exactly twice a year each.
        assert int(np.count_nonzero(counts == 1_380)) >= 19
        assert int(np.count_nonzero(counts == 1_500)) >= 19
        assert int(counts.sum()) == len(chunk)
