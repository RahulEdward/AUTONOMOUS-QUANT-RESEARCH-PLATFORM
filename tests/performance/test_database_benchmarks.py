"""Performance benchmarks for the database layer.

These do not assert a wall-clock threshold. A threshold that passes on a
developer's workstation and fails on a loaded CI runner teaches everyone to
ignore the benchmark, and the number that matters is the *trend* across
commits, which ``pytest-benchmark`` records.

What they do assert is the shape of the cost, where getting it wrong would be a
design error rather than a slow machine: bulk insert must be substantially
cheaper per row than single insert, and a streamed read must not scale its
memory with the result.

Run with ``pytest -m performance``.
"""

from __future__ import annotations

import tracemalloc
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from aqrp.config.models import DatabaseConfig
from aqrp.database import Database, Query, atomic, migrate
from aqrp.database.repositories import ExperimentRepository, TradeRepository

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

pytestmark = pytest.mark.performance

NOW = datetime(2026, 3, 1, tzinfo=UTC)

#: Rows written by the bulk-write benchmarks. Large enough that per-statement
#: overhead is visible against per-row cost, small enough that the suite stays
#: quick.
ROWS = 20_000


def trade_rows(count: int, *, offset: int = 0, run_id: str = "run-bench") -> list[dict]:
    """Build ``count`` trade records."""
    return [
        {
            "trade_id": f"{run_id}-{index}",
            "run_id": run_id,
            "symbol": "EURUSD",
            "side": "buy",
            "quantity": 1.0,
            "entry_price": 1.10 + index / 100_000,
            "exit_price": 1.10 + (index + 2) / 100_000,
            "entry_time": NOW + timedelta(seconds=index),
            "exit_time": NOW + timedelta(seconds=index + 30),
            "pnl": 5.0,
            "fees": 0.2,
        }
        for index in range(offset, offset + count)
    ]


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Database]:
    """Yield a started, migrated, file-backed database."""
    engine = Database(DatabaseConfig(backend="sqlite", filename="bench.sqlite3"), root=tmp_path)
    engine.start()
    migrate(engine)
    yield engine
    engine.stop()


@pytest.fixture
def populated(store: Database) -> Database:
    """Yield a database holding a run's worth of trades."""
    with atomic(store) as unit:
        unit.repository(TradeRepository).record_batch(trade_rows(ROWS), batch_size=1000)
    return store


class TestWriteThroughput:
    def test_bulk_insert(self, store: Database, benchmark):
        counter = {"batch": 0}

        def write() -> int:
            counter["batch"] += 1
            with atomic(store) as unit:
                return unit.repository(TradeRepository).add_all(
                    trade_rows(1000, offset=counter["batch"] * 1000),
                    batch_size=500,
                )

        assert benchmark(write) == 1000

    def test_single_insert(self, store: Database, benchmark):
        counter = {"row": 0}

        def write() -> None:
            counter["row"] += 1
            with atomic(store) as unit:
                unit.repository(ExperimentRepository).add(
                    {
                        "run_id": f"run-{counter['row']}",
                        "name": "bench",
                        "status": "completed",
                    }
                )

        benchmark(write)

    def test_bulk_insert_is_cheaper_per_row_than_single_insert(self, store: Database):
        # The shape assertion, not a wall-clock one: if batching ever stops
        # paying, the write path has regressed in a way no threshold would
        # catch on its own.
        import time  # noqa: PLC0415 - only this test measures directly

        started = time.perf_counter()
        with atomic(store) as unit:
            unit.repository(TradeRepository).add_all(
                trade_rows(2000, run_id="run-bulk"), batch_size=500
            )
        bulk_per_row = (time.perf_counter() - started) / 2000

        rows = trade_rows(200, run_id="run-single")
        started = time.perf_counter()
        with atomic(store) as unit:
            repository = unit.repository(TradeRepository)
            for row in rows:
                repository.add(row)
        single_per_row = (time.perf_counter() - started) / 200

        assert bulk_per_row < single_per_row


class TestReadThroughput:
    def test_indexed_lookup_by_identifier(self, populated: Database, benchmark):
        with atomic(populated, readonly=True) as unit:
            repository = unit.repository(TradeRepository)
            assert benchmark(lambda: repository.find("run-bench-9999")) is not None

    def test_filtered_count(self, populated: Database, benchmark):
        with atomic(populated, readonly=True) as unit:
            repository = unit.repository(TradeRepository)
            assert benchmark(lambda: repository.count(Query.by("run_id", "run-bench"))) == ROWS

    def test_aggregate_summary(self, populated: Database, benchmark):
        # Computed in the database rather than by reading every trade into
        # Python. Every report asks for this first.
        with atomic(populated, readonly=True) as unit:
            repository = unit.repository(TradeRepository)
            assert benchmark(lambda: repository.summary("run-bench"))["trades"] == ROWS

    def test_paginated_read(self, populated: Database, benchmark):
        with atomic(populated, readonly=True) as unit:
            repository = unit.repository(TradeRepository)
            query = Query.by("run_id", "run-bench").order_by("entry_time")
            page = benchmark(lambda: repository.paginate(query, number=5, size=100))
            assert len(page) == 100

    def test_streamed_read(self, populated: Database, benchmark):
        with atomic(populated, readonly=True) as unit:
            repository = unit.repository(TradeRepository)
            counted = benchmark(
                lambda: sum(1 for _ in repository.stream_run("run-bench", batch_size=1000))
            )
            assert counted == ROWS


class TestMemoryShape:
    def test_streaming_does_not_scale_memory_with_the_result(self, populated: Database):
        # The property the streaming read exists for. A `select` of ten million
        # trades holds the whole result twice; a stream holds one batch.
        tracemalloc.start()
        try:
            with atomic(populated, readonly=True) as unit:
                repository = unit.repository(TradeRepository)

                tracemalloc.reset_peak()
                for _ in repository.stream_run("run-bench", batch_size=500):
                    pass
                _, streamed_peak = tracemalloc.get_traced_memory()

                tracemalloc.reset_peak()
                rows = repository.for_run("run-bench")
                _, materialised_peak = tracemalloc.get_traced_memory()

            assert len(rows) == ROWS
            assert streamed_peak < materialised_peak
        finally:
            tracemalloc.stop()


class TestTransactionCost:
    def test_empty_transaction(self, store: Database, benchmark):
        # The floor: what a unit of work costs before it does any work. Every
        # repository call in the platform pays it.
        def open_and_close() -> None:
            with atomic(store):
                pass

        benchmark(open_and_close)

    def test_nested_savepoint(self, store: Database, benchmark):
        def nested() -> None:
            with atomic(store), atomic(store):
                pass

        benchmark(nested)

    def test_readonly_transaction(self, store: Database, benchmark):
        def read() -> int:
            with atomic(store, readonly=True) as unit:
                return unit.repository(TradeRepository).count()

        benchmark(read)


class TestMaintenanceCost:
    def test_backup(self, populated: Database, benchmark, tmp_path: Path):
        from aqrp.database import backup  # noqa: PLC0415

        counter = {"n": 0}

        def snapshot() -> int:
            counter["n"] += 1
            return backup(populated, tmp_path / f"snap-{counter['n']}.sqlite3").size_bytes

        assert benchmark(snapshot) > 0

    def test_integrity_check(self, populated: Database, benchmark):
        from aqrp.database import integrity_check  # noqa: PLC0415

        assert benchmark(lambda: integrity_check(populated)).sound
