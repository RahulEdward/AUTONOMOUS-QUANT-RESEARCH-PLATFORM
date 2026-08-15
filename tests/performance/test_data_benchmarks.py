"""Performance and stress tests for the data loader and quality engine.

These do not assert a wall-clock threshold. A threshold that passes on a
developer's workstation and fails on a loaded CI runner teaches everyone to
ignore the benchmark, and the number that matters is the *trend* across
commits, which ``pytest-benchmark`` records.

What they do assert is the **shape** of the cost, where getting it wrong would
be a design error rather than a slow machine:

* streaming a file must not scale peak memory with the file's size - that is
  the whole reason the readers have no "load it all" mode;
* the columnar chunk must cost what six ``float64`` arrays cost, because the
  hundred-million-bar figure the platform advertises follows from that number
  and from nothing else;
* repeated load-clean-discard cycles must not grow the heap, because a
  research process runs thousands of them;
* the quality engine must be linear in the number of bars, because a rule that
  is quadratic is unusable on the datasets it exists to check.

They also record throughput, so ``PERFORMANCE.md`` quotes a measured figure
rather than an estimate.

Run with ``pytest -m performance``.
"""

from __future__ import annotations

import gc
import time
import tracemalloc
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import numpy as np
import pytest

from aqrp.data import (
    ChunkCache,
    DataLoader,
    DatasetProfiler,
    LoadOptions,
    write_chunks,
)
from aqrp.domain.chunks import BarChunk, concatenate
from aqrp.quality import CleaningOptions, analyse, clean, measure_series, score_report

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.performance

START = datetime(2010, 1, 19, tzinfo=UTC)

#: Rows in the standard benchmark file. Large enough that per-row cost
#: dominates per-call overhead, small enough that the suite stays usable.
ROWS = 200_000

#: Rows in the stress file. Not a hundred million - that is a twenty-minute
#: test - but large enough that a memory bug scales visibly, and the per-row
#: figures it produces extrapolate.
STRESS_ROWS = 1_000_000

#: Bytes one bar occupies in a chunk: six float64-shaped columns. Asserted
#: rather than assumed, because every capacity claim the platform makes is
#: derived from it.
BYTES_PER_BAR = 48


def write_csv(path: Path, count: int, *, step: timedelta = timedelta(minutes=1)) -> Path:
    """Write an OHLCV CSV of ``count`` rows and return its path.

    Args:
        path: Where to write.
        count: How many rows.
        step: The bar interval.

    Returns:
        The path written.
    """
    moment = START
    price = 1.1000
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write("Date,Open,High,Low,Close,Volume\n")
        for index in range(count):
            price += (index % 7 - 3) * 0.00001
            handle.write(
                f"{moment:%Y-%m-%d %H:%M:%S},{price:.5f},{price + 0.0002:.5f},"
                f"{price - 0.0002:.5f},{price + 0.0001:.5f},{1000 + index % 500}\n"
            )
            moment += step
    return path


def synthetic_chunk(count: int, *, step_seconds: int = 60, offset: int = 0) -> BarChunk:
    """Build a chunk directly, without going through a file.

    Args:
        count: How many bars.
        step_seconds: The bar interval.
        offset: Bars to skip from the start of the series, so several chunks
            built this way follow one another rather than overlapping.

    Returns:
        A clean, gently oscillating series. Built with NumPy rather than by
        appending, so building the fixture is not what the benchmark measures.
    """
    index = np.arange(offset, offset + count, dtype="float64")
    close = 1.1000 + np.sin(index / 500.0) * 0.01
    stamps = np.datetime64(START.replace(tzinfo=None), "ns") + (
        index.astype("int64") * step_seconds * 1_000_000_000
    ).astype("timedelta64[ns]")
    return BarChunk(
        timestamps=stamps,
        open=close.copy(),
        high=close + 0.0002,
        low=close - 0.0002,
        close=close.copy(),
        volume=1000.0 + index % 500,
    )


@pytest.fixture(scope="module")
def csv_source(tmp_path_factory) -> Path:
    """Write the standard benchmark file once for the whole module."""
    directory = tmp_path_factory.mktemp("data_benchmarks")
    return write_csv(directory / "EURUSD_M1.csv", ROWS)


@pytest.fixture(scope="module")
def parquet_source(csv_source: Path) -> Path:
    """Write the same series as Parquet, for a like-for-like comparison."""
    destination = csv_source.with_suffix(".parquet")
    chunk, _ = DataLoader(LoadOptions(use_cache=False)).load(csv_source)
    write_chunks(destination, [chunk], source_format="parquet")
    return destination


def loader(**options) -> DataLoader:
    """Return a loader with caching off unless a test asks otherwise."""
    return DataLoader(LoadOptions(use_cache=False, **options))


# ------------------------------------------------------------------------------
# Throughput
# ------------------------------------------------------------------------------


class TestLoadThroughput:
    def test_delimited_load(self, csv_source: Path, benchmark):
        chunk = benchmark(lambda: loader().load(csv_source)[0])
        assert len(chunk) == ROWS

    def test_delimited_stream(self, csv_source: Path, benchmark):
        def consume() -> int:
            return sum(len(chunk) for chunk in loader(rows_per_chunk=65_536).stream(csv_source))

        assert benchmark(consume) == ROWS

    def test_columnar_load(self, parquet_source: Path, benchmark):
        chunk = benchmark(lambda: loader().load(parquet_source)[0])
        assert len(chunk) == ROWS

    def test_a_cached_load_is_cheaper_than_a_cold_one(self, csv_source: Path):
        # The shape assertion: if the cache ever stops paying, it is pure cost
        # and should be removed rather than kept as decoration.
        cache = ChunkCache(512 * 1024 * 1024)
        warm_loader = DataLoader(LoadOptions(use_cache=True), cache=cache)

        started = time.perf_counter()
        warm_loader.load(csv_source)
        cold_seconds = time.perf_counter() - started

        started = time.perf_counter()
        _chunk, report = warm_loader.load(csv_source)
        warm_seconds = time.perf_counter() - started

        assert report.cache_hits == 1
        assert warm_seconds < cold_seconds / 10

    def test_the_measured_rate_is_recorded(self, csv_source: Path, capsys):
        # Printed rather than asserted. A figure quoted in the documentation
        # should come from a run, and this is the run it comes from.
        started = time.perf_counter()
        chunk, report = loader().load(csv_source)
        elapsed = time.perf_counter() - started

        rate = len(chunk) / elapsed
        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"\n  delimited load: {len(chunk):,} bars in {elapsed:.3f}s "
                f"= {rate:,.0f} bars/s, {report.rejections.total} rejected"
            )
        assert rate > 0


class TestCleanThroughput:
    def test_analysis(self, benchmark):
        chunk = synthetic_chunk(ROWS)
        report = benchmark(lambda: analyse([chunk]))
        assert report.bars == ROWS

    def test_measurement(self, benchmark):
        chunk = synthetic_chunk(ROWS)
        statistics = benchmark(lambda: measure_series([chunk]))
        assert statistics.interval_seconds == 60

    def test_cleaning(self, benchmark):
        chunk = synthetic_chunk(ROWS)

        def run() -> int:
            cleaned, _report = clean([chunk], options=CleaningOptions.conservative())
            return sum(len(part) for part in cleaned)

        assert benchmark(run) == ROWS

    def test_scoring(self, benchmark):
        report = analyse([synthetic_chunk(50_000)])
        assert benchmark(lambda: score_report(report)).value >= 0.0

    def test_the_measured_rate_is_recorded(self, capsys):
        chunk = synthetic_chunk(ROWS)
        started = time.perf_counter()
        report = analyse([chunk])
        analysis_seconds = time.perf_counter() - started

        started = time.perf_counter()
        clean([chunk])
        clean_seconds = time.perf_counter() - started

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"\n  quality analysis: {ROWS:,} bars in {analysis_seconds:.3f}s "
                f"= {ROWS / analysis_seconds:,.0f} bars/s"
                f"\n  cleaning:         {ROWS:,} bars in {clean_seconds:.3f}s "
                f"= {ROWS / clean_seconds:,.0f} bars/s"
                f"\n  findings:         {len(report)}"
            )
        assert analysis_seconds > 0


# ------------------------------------------------------------------------------
# Scaling
# ------------------------------------------------------------------------------


class TestScaling:
    def test_analysis_is_linear_in_the_number_of_bars(self):
        # A quadratic rule is unusable on the datasets the engine exists to
        # check, and it is invisible at the sizes a unit test uses.
        small, large = 100_000, 400_000

        started = time.perf_counter()
        analyse([synthetic_chunk(small)])
        small_seconds = time.perf_counter() - started

        started = time.perf_counter()
        analyse([synthetic_chunk(large)])
        large_seconds = time.perf_counter() - started

        ratio = large_seconds / max(small_seconds, 1e-6)
        assert ratio < 12.0, f"4x the bars cost {ratio:.1f}x the time"

    def test_loading_is_linear_in_the_number_of_rows(self, tmp_path: Path):
        small_path = write_csv(tmp_path / "small.csv", 100_000)
        large_path = write_csv(tmp_path / "large.csv", 400_000)

        started = time.perf_counter()
        loader().load(small_path)
        small_seconds = time.perf_counter() - started

        started = time.perf_counter()
        loader().load(large_path)
        large_seconds = time.perf_counter() - started

        ratio = large_seconds / max(small_seconds, 1e-6)
        assert ratio < 12.0, f"4x the rows cost {ratio:.1f}x the time"

    def test_chunk_size_does_not_change_the_total_cost_much(self, csv_source: Path):
        # If it did, the default would be a performance cliff rather than a
        # memory setting, and callers would have to tune it per file.
        timings = {}
        for size in (4_096, 65_536, 262_144):
            started = time.perf_counter()
            total = sum(len(chunk) for chunk in loader(rows_per_chunk=size).stream(csv_source))
            timings[size] = time.perf_counter() - started
            assert total == ROWS

        spread = max(timings.values()) / max(min(timings.values()), 1e-6)
        assert spread < 3.0, f"chunk size changed the cost by {spread:.1f}x: {timings}"

    def test_parallel_loading_costs_no_more_than_serial_on_text(self, tmp_path: Path, capsys):
        # **Measured and recorded, not asserted.** An earlier version of this
        # test compared the two wall-clock times and failed inside the full
        # acceptance run, where the suite competes with itself for cores - the
        # exact failure this module's docstring warns about, written into this
        # module anyway. A ratio between two threading modes is a property of
        # the machine's load at that instant, not of this code.
        #
        # What is asserted is what a lock in the wrong place would actually
        # break: that the parallel path returns the same series as the serial
        # one. The ratio is printed for the trend.
        #
        # It is expected to sit near 1.0: decoding a delimited row is pure
        # Python, so it holds the GIL and threads cannot overlap it. Parallel
        # loading pays on the columnar and database readers, where the work is
        # in NumPy, Arrow and I/O - see the test below.
        paths = [write_csv(tmp_path / f"SYM{index}_M1.csv", 30_000) for index in range(8)]

        started = time.perf_counter()
        serial, _ = DataLoader(LoadOptions(use_cache=False, parallel_workers=1)).load_many(paths)
        serial_seconds = time.perf_counter() - started

        started = time.perf_counter()
        parallel, _ = DataLoader(LoadOptions(use_cache=False, parallel_workers=4)).load_many(paths)
        parallel_seconds = time.perf_counter() - started

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"\n  8 text files: serial {serial_seconds:.2f}s, "
                f"4 threads {parallel_seconds:.2f}s "
                f"({serial_seconds / parallel_seconds:.2f}x)"
            )
        assert parallel == serial

    def test_parallel_loading_pays_off_on_columnar_sources(self, tmp_path: Path, capsys):
        # Where the decode is NumPy and Arrow rather than Python, the GIL is
        # released and the threads do overlap. This is the case the parallel
        # path exists for, and the ratio here is normally around 1.5x.
        #
        # Recorded rather than asserted, for the same reason as above: the
        # figure is real and worth tracking, and a threshold on it would be a
        # threshold on how busy the machine was.
        sources = []
        for index in range(8):
            destination = tmp_path / f"SYM{index}.parquet"
            write_chunks(destination, [synthetic_chunk(60_000)], source_format="parquet")
            sources.append(destination)

        started = time.perf_counter()
        serial, _ = DataLoader(LoadOptions(use_cache=False, parallel_workers=1)).load_many(sources)
        serial_seconds = time.perf_counter() - started

        started = time.perf_counter()
        parallel, _ = DataLoader(LoadOptions(use_cache=False, parallel_workers=4)).load_many(
            sources
        )
        parallel_seconds = time.perf_counter() - started

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"\n  8 parquet files: serial {serial_seconds:.2f}s, "
                f"4 threads {parallel_seconds:.2f}s "
                f"({serial_seconds / parallel_seconds:.2f}x)"
            )
        assert parallel == serial


# ------------------------------------------------------------------------------
# Memory
# ------------------------------------------------------------------------------


class TestMemoryShape:
    def test_a_bar_costs_six_float64_columns(self):
        chunk = synthetic_chunk(100_000)
        assert chunk.nbytes == len(chunk) * BYTES_PER_BAR

    def test_the_hundred_million_bar_claim_follows_from_that(self):
        # 100M bars x 48 bytes = 4.8 GB, which is the figure the documentation
        # quotes. Asserted so the claim cannot drift away from the type.
        gibibyte = 1024**3
        projected = 100_000_000 * BYTES_PER_BAR
        assert projected / gibibyte == pytest.approx(4.47, abs=0.05)

    def test_streaming_does_not_hold_the_file(self, csv_source: Path):
        # The property the whole reader design exists for. Peak memory while
        # streaming must reflect one chunk, not the file.
        gc.collect()
        tracemalloc.start()
        try:
            rows = 0
            for chunk in loader(rows_per_chunk=8192).stream(csv_source):
                rows += len(chunk)
            _current, streamed_peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()

        assert rows == ROWS
        materialised = ROWS * BYTES_PER_BAR
        assert streamed_peak < materialised / 2, (
            f"streaming peaked at {streamed_peak:,} bytes, "
            f"more than half the {materialised:,} the whole series would cost"
        )

    def test_materialising_costs_what_the_series_costs(self, csv_source: Path):
        gc.collect()
        tracemalloc.start()
        try:
            chunk, _report = loader().load(csv_source)
            _current, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()

        # Within a factor of four of the theoretical minimum: concatenation
        # holds the parts and the result at once. More than that would mean a
        # copy nobody asked for.
        assert peak < chunk.nbytes * 4

    def test_profiling_does_not_retain_the_series(self, tmp_path: Path):
        # A profiler that kept the bars would defeat streaming for every caller
        # that asked for statistics, which is most of them. Stated as a scaling
        # claim: four times the rows must not cost four times the memory. An
        # absolute ratio would only say the constants happen to be small today.
        peaks: dict[int, int] = {}
        for rows in (100_000, 400_000):
            path = write_csv(tmp_path / f"profile_{rows}.csv", rows)
            gc.collect()
            tracemalloc.start()
            try:
                profiler = DatasetProfiler()
                for chunk in loader(rows_per_chunk=8192).stream(path):
                    profiler.observe(chunk)
                profile = profiler.finish()
                _current, peaks[rows] = tracemalloc.get_traced_memory()
            finally:
                tracemalloc.stop()
            assert profile.rows == rows

        growth = peaks[400_000] / peaks[100_000]
        assert growth < 1.5, f"4x the rows cost {growth:.1f}x the memory: {peaks}"

    def test_analysis_works_a_chunk_at_a_time(self):
        # The engine holds one chunk plus the statistics sample, so a series
        # four times as long costs the same peak. The claim is about *growth*
        # rather than about a ratio to the series size, because there is a
        # genuine constant factor: `measure_series` concatenates its sample.
        peaks: dict[int, int] = {}
        for count in (4, 16):
            chunks = [synthetic_chunk(50_000, offset=index * 50_000) for index in range(count)]
            gc.collect()
            tracemalloc.start()
            try:
                report = analyse(chunks)
                _current, peaks[count] = tracemalloc.get_traced_memory()
            finally:
                tracemalloc.stop()
            assert report.bars == count * 50_000

        growth = peaks[16] / peaks[4]
        assert growth < 1.5, f"4x the bars cost {growth:.1f}x the memory: {peaks}"

    def test_a_cache_holds_no_more_than_its_capacity(self, tmp_path: Path):
        capacity = 4 * 1024 * 1024
        cache = ChunkCache(capacity)
        cached_loader = DataLoader(LoadOptions(use_cache=True), cache=cache)
        for index in range(12):
            cached_loader.load(write_csv(tmp_path / f"SYM{index}_M1.csv", 20_000))

        assert cache.statistics.bytes_held <= capacity
        assert cache.statistics.evictions > 0


class TestMemoryLeaks:
    def test_repeated_loads_do_not_grow_the_heap(self, tmp_path: Path):
        # A research process runs thousands of these. A leak of a few hundred
        # kilobytes per load is invisible in one and fatal in a day.
        path = write_csv(tmp_path / "EURUSD_M1.csv", 20_000)

        for _ in range(3):  # warm up: first loads populate caches legitimately
            loader().load(path)

        gc.collect()
        tracemalloc.start()
        try:
            baseline = tracemalloc.take_snapshot()
            for _ in range(10):
                chunk, _report = loader().load(path)
                del chunk
            gc.collect()
            after = tracemalloc.take_snapshot()
        finally:
            tracemalloc.stop()

        grown = sum(entry.size_diff for entry in after.compare_to(baseline, "filename"))
        assert grown < 4 * 1024 * 1024, f"ten loads retained {grown:,} bytes"

    def test_repeated_analyses_do_not_grow_the_heap(self):
        chunk = synthetic_chunk(20_000)
        for _ in range(3):
            analyse([chunk])

        gc.collect()
        tracemalloc.start()
        try:
            baseline = tracemalloc.take_snapshot()
            for _ in range(20):
                report = analyse([chunk])
                del report
            gc.collect()
            after = tracemalloc.take_snapshot()
        finally:
            tracemalloc.stop()

        grown = sum(entry.size_diff for entry in after.compare_to(baseline, "filename"))
        assert grown < 2 * 1024 * 1024, f"twenty analyses retained {grown:,} bytes"

    def test_repeated_cleans_do_not_grow_the_heap(self):
        chunk = synthetic_chunk(20_000)
        for _ in range(3):
            clean([chunk])

        gc.collect()
        tracemalloc.start()
        try:
            baseline = tracemalloc.take_snapshot()
            for _ in range(20):
                cleaned, _report = clean([chunk])
                del cleaned
            gc.collect()
            after = tracemalloc.take_snapshot()
        finally:
            tracemalloc.stop()

        grown = sum(entry.size_diff for entry in after.compare_to(baseline, "filename"))
        assert grown < 2 * 1024 * 1024, f"twenty cleans retained {grown:,} bytes"

    def test_a_cancelled_load_releases_what_it_read(self, csv_source: Path):
        from aqrp.data import CancellationToken, LoadCancelled  # noqa: PLC0415

        gc.collect()
        tracemalloc.start()
        try:
            baseline = tracemalloc.take_snapshot()
            for _ in range(5):
                token = CancellationToken()
                seen = 0
                with pytest.raises(LoadCancelled):
                    for chunk in loader(rows_per_chunk=4096).stream(csv_source, token=token):
                        seen += len(chunk)
                        if seen >= 8192:
                            token.cancel("enough")
            gc.collect()
            after = tracemalloc.take_snapshot()
        finally:
            tracemalloc.stop()

        grown = sum(entry.size_diff for entry in after.compare_to(baseline, "filename"))
        assert grown < 2 * 1024 * 1024, f"five cancelled loads retained {grown:,} bytes"


# ------------------------------------------------------------------------------
# Stress
# ------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def stress_source(tmp_path_factory) -> Path:
    """Write the million-row stress file once for the whole module."""
    directory = tmp_path_factory.mktemp("data_stress")
    return write_csv(directory / "EURUSD_M1_stress.csv", STRESS_ROWS)


@pytest.mark.slow
class TestStress:
    def test_a_million_rows_stream_within_bounded_memory(self, stress_source: Path, capsys):
        gc.collect()
        tracemalloc.start()
        try:
            started = time.perf_counter()
            rows = sum(len(chunk) for chunk in loader(rows_per_chunk=65_536).stream(stress_source))
            elapsed = time.perf_counter() - started
            _current, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()

        assert rows == STRESS_ROWS
        assert peak < 128 * 1024 * 1024

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"\n  stress stream: {rows:,} bars in {elapsed:.2f}s "
                f"= {rows / elapsed:,.0f} bars/s, peak {peak / 1024 / 1024:,.1f} MiB"
                "\n    (rate measured under tracemalloc, which costs roughly an"
                " order of magnitude; the peak is the figure to read here)"
            )

    def test_a_million_rows_survive_the_whole_pipeline(self, stress_source: Path, capsys):
        started = time.perf_counter()
        chunks = list(loader(rows_per_chunk=65_536).stream(stress_source))
        statistics = measure_series(chunks)
        report = analyse(chunks)
        cleaned, cleaning = clean(chunks, statistics=statistics)
        score = score_report(analyse(cleaned))
        elapsed = time.perf_counter() - started

        assert sum(len(chunk) for chunk in cleaned) == STRESS_ROWS
        assert not cleaning.audit.invents_data
        assert score.usable

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"\n  stress pipeline: {STRESS_ROWS:,} bars end to end in {elapsed:.2f}s"
                f"\n    findings {len(report)}, score {score.value:.1f}, "
                f"interval {statistics.interval_seconds}s"
            )

    def test_a_million_rows_round_trip_through_parquet(self, stress_source: Path, tmp_path: Path):
        destination = tmp_path / "stress.parquet"
        write_chunks(destination, loader(rows_per_chunk=65_536).stream(stress_source))

        reloaded = concatenate(list(loader(rows_per_chunk=65_536).stream(destination)))
        assert len(reloaded) == STRESS_ROWS

    def test_a_wide_series_of_chunks_analyses_as_one(self):
        # Two hundred chunks, which is what a streamed multi-gigabyte load
        # produces. Any rule that only looked within a chunk would report a
        # different answer here than on the concatenated series.
        whole = synthetic_chunk(200_000)
        parts = [whole.slice(start, start + 1000) for start in range(0, 200_000, 1000)]

        one = analyse([whole])
        many = analyse(parts)
        assert {f.kind for f in one.findings} == {f.kind for f in many.findings}
        assert score_report(one).value == pytest.approx(score_report(many).value, abs=0.5)
