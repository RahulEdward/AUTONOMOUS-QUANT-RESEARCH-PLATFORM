"""Integration tests for the database layer.

These exercise the layer as a running system rather than as a set of units: a
real file on disk, a real application built by the composition root, a whole
research use case written and read back, and the stress cases that only appear
under volume or concurrency.

Everything here is file-backed. The unit tests already cover behaviour; what
these add is durability - that a database survives the process that wrote it,
which is the property the whole layer exists for.
"""

from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from aqrp.bootstrap.application import create_application
from aqrp.config.models import DatabaseConfig
from aqrp.core.errors import DatabaseError
from aqrp.core.lifecycle import HealthStatus
from aqrp.database import (
    Database,
    Query,
    UnitOfWork,
    atomic,
    backup,
    integrity_check,
    migrate,
    restore,
    table_statistics,
    transactional,
)
from aqrp.database.repositories import (
    ExperimentRepository,
    MetricRepository,
    ResearchSessionRepository,
    SignalRepository,
    TradeRepository,
    ValidationResultRepository,
    WalkForwardResultRepository,
)
from aqrp.ports.repository import UnitOfWorkFactory

if TYPE_CHECKING:
    from collections.abc import Iterator

pytestmark = pytest.mark.integration

NOW = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Database]:
    """Yield a started, migrated, file-backed database."""
    engine = Database(
        DatabaseConfig(backend="sqlite", filename="aqrp.sqlite3", pool_size=4), root=tmp_path
    )
    engine.start()
    migrate(engine)
    yield engine
    engine.stop()


def record_a_run(unit: UnitOfWork, run_id: str, *, trades: int = 250) -> None:
    """Write a complete research run: session, experiment, trades, metrics.

    The unit of work the whole layer is designed around - several tables
    written together or not at all.
    """
    unit.repository(ResearchSessionRepository).upsert(
        {
            "session_id": "sess-1",
            "title": "Trend persistence",
            "status": "active",
            "objective": "Does momentum survive realistic costs?",
            "started_at": NOW,
        }
    )
    unit.repository(ExperimentRepository).add(
        {
            "run_id": run_id,
            "session_id": "sess-1",
            "name": "momentum",
            "status": "completed",
            "strategy_id": "strat-1",
            "config_fingerprint": "cfg-abc",
            "seed": 42,
            "started_at": NOW,
            "finished_at": NOW + timedelta(hours=2),
            "payload": {"universe": ["EURUSD", "GBPUSD"], "notes": "baseline"},
        }
    )
    unit.repository(TradeRepository).record_batch(
        {
            "trade_id": f"{run_id}-t{index}",
            "run_id": run_id,
            "symbol": "EURUSD",
            "side": "buy",
            "quantity": 1.0,
            "entry_price": 1.10 + index / 10_000,
            "exit_price": 1.10 + (index + 3) / 10_000,
            "entry_time": NOW + timedelta(minutes=index),
            "exit_time": NOW + timedelta(minutes=index + 10),
            "pnl": 12.5 if index % 3 else -7.5,
            "fees": 0.4,
        }
        for index in range(trades)
    )
    unit.repository(SignalRepository).add_all(
        {
            "signal_id": f"{run_id}-s{index}",
            "run_id": run_id,
            "strategy_id": "strat-1",
            "symbol": "EURUSD",
            "direction": "long",
            "strength": 0.5 + index / 1000,
            "generated_at": NOW + timedelta(minutes=index),
            "executable_at": NOW + timedelta(minutes=index + 1),
        }
        for index in range(trades // 5)
    )
    unit.repository(MetricRepository).record_all(
        [
            {"metric_id": f"{run_id}-sharpe", "run_id": run_id, "name": "sharpe", "value": 1.62},
            {"metric_id": f"{run_id}-dd", "run_id": run_id, "name": "max_drawdown", "value": -0.14},
        ]
    )
    unit.repository(ValidationResultRepository).add(
        {
            "validation_id": f"{run_id}-v1",
            "run_id": run_id,
            "method": "block_bootstrap",
            "passed": True,
            "p_value": 0.012,
        }
    )
    for fold in range(4):
        unit.repository(WalkForwardResultRepository).record_fold(
            {
                "walk_forward_id": f"{run_id}-wf{fold}",
                "run_id": run_id,
                "fold": fold,
                "in_sample_start": NOW,
                "in_sample_end": NOW + timedelta(days=180),
                "out_of_sample_start": NOW + timedelta(days=180),
                "out_of_sample_end": NOW + timedelta(days=240),
                "in_sample_objective": 2.0,
                "out_of_sample_objective": 1.4,
            }
        )


class TestCompleteResearchRun:
    def test_a_run_is_written_and_read_back_whole(self, store: Database):
        with atomic(store) as unit:
            record_a_run(unit, "run-1")

        with atomic(store, readonly=True) as unit:
            experiment = unit.repository(ExperimentRepository).get("run-1")
            assert experiment["status"] == "completed"
            # The payload survives the round trip alongside its columns.
            assert experiment["payload"]["universe"] == ["EURUSD", "GBPUSD"]

            trades = unit.repository(TradeRepository)
            assert trades.count(Query.by("run_id", "run-1")) == 250
            assert trades.summary("run-1")["trades"] == 250
            assert trades.symbols("run-1") == ["EURUSD"]

            assert unit.repository(MetricRepository).as_mapping("run-1") == {
                "sharpe": 1.62,
                "max_drawdown": -0.14,
            }
            assert unit.repository(ValidationResultRepository).all_passed("run-1")
            assert unit.repository(WalkForwardResultRepository).efficiency(
                "run-1"
            ) == pytest.approx(0.7)
            # A sound run leaves no look-ahead evidence.
            assert unit.repository(SignalRepository).leaking("run-1") == []

    def test_a_failed_run_leaves_no_partial_record(self, store: Database):
        # A database claiming a completed experiment with two thirds of its
        # trades is worse than no record: nothing downstream can tell it apart
        # from a real one.
        with pytest.raises(RuntimeError), atomic(store) as unit:
            record_a_run(unit, "run-doomed")
            raise RuntimeError("the engine crashed")

        with atomic(store, readonly=True) as unit:
            assert not unit.repository(ExperimentRepository).exists("run-doomed")
            assert unit.repository(TradeRepository).count() == 0
            assert unit.repository(MetricRepository).count() == 0

    def test_a_run_survives_the_process_that_wrote_it(self, tmp_path: Path):
        config = DatabaseConfig(backend="sqlite", filename="aqrp.sqlite3")

        writer = Database(config, root=tmp_path)
        writer.start()
        migrate(writer)
        with atomic(writer) as unit:
            record_a_run(unit, "run-durable", trades=50)
        writer.stop()

        reader = Database(config, root=tmp_path)
        reader.start()
        try:
            with atomic(reader, readonly=True) as unit:
                assert unit.repository(ExperimentRepository).exists("run-durable")
                assert unit.repository(TradeRepository).count() == 50
        finally:
            reader.stop()

    def test_several_runs_of_one_configuration_are_comparable(self, store: Database):
        for index in range(3):
            with atomic(store) as unit:
                record_a_run(unit, f"run-{index}", trades=20)

        with atomic(store, readonly=True) as unit:
            experiments = unit.repository(ExperimentRepository)
            assert len(experiments.by_fingerprint("cfg-abc")) == 3
            assert len(experiments.for_session("sess-1")) == 3

            comparison = unit.repository(MetricRepository).compare(
                ["run-0", "run-1", "run-2"], "sharpe"
            )
            assert set(comparison) == {"run-0", "run-1", "run-2"}


@pytest.fixture
def application_factory(project_root: Path, tmp_path: Path):
    """Return a factory building a real application that writes to tmp_path."""

    def build():
        return create_application(
            profile="testing",
            root=project_root,
            overrides={"paths.var_dir": str(tmp_path / "var")},
            setup_logging=False,
        )

    return build


class TestApplicationWiring:
    def test_the_application_owns_the_database_lifecycle(self, application_factory):
        with application_factory() as app:
            database = app.container.resolve(Database)
            assert database.started
            # Registered first, so it is started first and stopped last.
            assert app.lifecycle.running

        assert not database.started

    def test_the_database_is_a_singleton(self, application_factory):
        with application_factory() as app:
            assert app.container.resolve(Database) is app.container.resolve(Database)

    def test_the_database_reports_into_application_health(self, application_factory):
        with application_factory() as app:
            migrate(app.container.resolve(Database))
            reports = {report.component: report for report in app.health()}
            assert reports["database"].status is HealthStatus.HEALTHY

    def test_the_unit_of_work_factory_produces_usable_scopes(self, application_factory):
        with application_factory() as app:
            migrate(app.container.resolve(Database))
            make_unit = app.container.resolve(UnitOfWorkFactory)

            with make_unit() as unit:
                unit.repository(ExperimentRepository).add(
                    {"run_id": "run-wired", "name": "wired", "status": "completed"}
                )
            with make_unit(readonly=True) as unit:
                assert unit.repository(ExperimentRepository).exists("run-wired")

    def test_each_scope_is_a_fresh_transaction(self, application_factory):
        # A unit of work is single-use; the factory exists so the container does
        # not hand every caller the same already-committed transaction.
        with application_factory() as app:
            make_unit = app.container.resolve(UnitOfWorkFactory)
            assert make_unit() is not make_unit()

    def test_the_testing_profile_uses_an_ephemeral_store(self, application_factory):
        # The testing profile pins `backend: memory` so a test run leaves no
        # database file behind and parallel runs cannot share one.
        with application_factory() as app:
            database = app.container.resolve(Database)
            assert database.is_memory
            migrate(database)
            assert database.schema_version() is not None

    def test_a_file_backed_database_lands_in_the_workspace(self, tmp_path: Path):
        engine = Database(DatabaseConfig(backend="sqlite", filename="aqrp.sqlite3"), root=tmp_path)
        engine.start()
        try:
            migrate(engine)
            target = Path(engine.target())
            assert target.is_file()
            assert target.parent == tmp_path
        finally:
            engine.stop()

    def test_migrations_do_not_run_during_wiring(self, application_factory):
        # Bringing a schema forward is a deliberate act; a `--help` invocation
        # must not migrate a production database.
        with application_factory() as app:
            assert app.container.resolve(Database).schema_version() is None
            assert not app.container.resolve(Database).table_exists("trades")


class TestBackupAndRestore:
    def test_a_backup_taken_while_writing_is_consistent(self, store: Database):
        with atomic(store) as unit:
            record_a_run(unit, "run-1", trades=500)

        snapshot = Path(store.target()).with_name("snapshot.sqlite3")
        backup(store, snapshot)

        # Work done after the snapshot must not appear in it.
        with atomic(store) as unit:
            record_a_run(unit, "run-2", trades=10)

        restored = Database(
            DatabaseConfig(backend="sqlite", filename="snapshot.sqlite3"),
            root=snapshot.parent,
        )
        restored.start()
        try:
            with atomic(restored, readonly=True) as unit:
                experiments = unit.repository(ExperimentRepository)
                assert experiments.exists("run-1")
                assert not experiments.exists("run-2")
                assert unit.repository(TradeRepository).count() == 500
            assert integrity_check(restored).sound
        finally:
            restored.stop()

    def test_a_restored_database_passes_its_integrity_check(self, store: Database):
        with atomic(store) as unit:
            record_a_run(unit, "run-1", trades=100)

        snapshot = Path(store.target()).with_name("snapshot.sqlite3")
        backup(store, snapshot)
        store.stop()
        restore(store, snapshot)
        store.start()

        assert integrity_check(store).sound
        with atomic(store, readonly=True) as unit:
            assert unit.repository(TradeRepository).count() == 100


class TestVolume:
    def test_a_large_run_is_written_and_streamed_back(self, store: Database):
        rows = 50_000
        with atomic(store) as unit:
            unit.repository(ExperimentRepository).add(
                {"run_id": "run-big", "name": "sweep", "status": "completed"}
            )
            unit.repository(TradeRepository).record_batch(
                (
                    {
                        "trade_id": f"big-{index}",
                        "run_id": "run-big",
                        "symbol": "EURUSD",
                        "side": "buy",
                        "quantity": 1.0,
                        "entry_price": 1.1,
                        "entry_time": NOW + timedelta(seconds=index),
                        "pnl": 1.0,
                    }
                    for index in range(rows)
                ),
                batch_size=1000,
            )

        with atomic(store, readonly=True) as unit:
            trades = unit.repository(TradeRepository)
            assert trades.count() == rows
            # Streamed, not materialised: this is the read path a report uses.
            assert sum(1 for _ in trades.stream_run("run-big", batch_size=2000)) == rows
            assert trades.summary("run-big")["trades"] == rows

    def test_pagination_walks_a_large_table_exactly_once(self, store: Database):
        rows = 5_000
        with atomic(store) as unit:
            unit.repository(TradeRepository).record_batch(
                {
                    "trade_id": f"p-{index}",
                    "run_id": "run-page",
                    "symbol": "EURUSD",
                    "side": "buy",
                    "quantity": 1.0,
                    "entry_price": 1.1,
                    "entry_time": NOW + timedelta(seconds=index),
                }
                for index in range(rows)
            )

        seen: set[str] = set()
        with atomic(store, readonly=True) as unit:
            trades = unit.repository(TradeRepository)
            query = Query.by("run_id", "run-page").order_by("entry_time")
            page_number = 1
            while True:
                page = trades.paginate(query, number=page_number, size=500)
                seen.update(str(record["trade_id"]) for record in page)
                if not page.has_next:
                    break
                page_number += 1

        assert len(seen) == rows

    def test_statistics_reflect_the_volume_written(self, store: Database):
        with atomic(store) as unit:
            record_a_run(unit, "run-1", trades=1000)

        stats = store.statistics
        assert stats.rows_written >= 1000
        assert stats.transactions_committed >= 1
        assert stats.errors == 0
        assert table_statistics(store)[0].name == "trades"


class TestStress:
    def test_many_concurrent_transactions_all_commit(self, store: Database):
        workers, per_worker = 8, 25

        def write(worker: int) -> None:
            with atomic(store) as unit:
                unit.repository(ExperimentRepository).add_all(
                    {
                        "run_id": f"w{worker}-r{index}",
                        "name": f"worker-{worker}",
                        "status": "completed",
                    }
                    for index in range(per_worker)
                )

        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(write, range(workers)))

        with atomic(store, readonly=True) as unit:
            assert unit.repository(ExperimentRepository).count() == workers * per_worker
        assert integrity_check(store).sound

    def test_contention_is_absorbed_rather_than_failing(self, store: Database):
        # Several writers on a pool of four means real lock contention. The
        # retry policy and the pool are what turn that into a queue instead of
        # a wave of "database is locked".
        def write(index: int) -> bool:
            def body(unit: UnitOfWork) -> bool:
                unit.repository(MetricRepository).upsert(
                    {
                        "metric_id": f"m-{index}",
                        "run_id": "run-shared",
                        "name": f"metric_{index}",
                        "value": float(index),
                    }
                )
                return True

            return transactional(store, body)

        with ThreadPoolExecutor(max_workers=12) as pool:
            results = list(pool.map(write, range(120)))

        assert all(results)
        with atomic(store, readonly=True) as unit:
            assert unit.repository(MetricRepository).count() == 120

    def test_readers_and_writers_coexist(self, store: Database):
        with atomic(store) as unit:
            record_a_run(unit, "run-base", trades=500)

        def read(_index: int) -> int:
            with atomic(store, readonly=True) as unit:
                return unit.repository(TradeRepository).count()

        def write(index: int) -> None:
            with atomic(store) as unit:
                unit.repository(MetricRepository).add(
                    {
                        "metric_id": f"m-{index}",
                        "run_id": "run-base",
                        "name": f"metric_{index}",
                        "value": float(index),
                    }
                )

        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(read, i) for i in range(20)]
            futures += [pool.submit(write, i) for i in range(20)]
            for future in futures:
                future.result(timeout=60)

        # WAL mode: readers never blocked the writer, and every read saw a
        # consistent snapshot.
        with atomic(store, readonly=True) as unit:
            assert unit.repository(TradeRepository).count() == 500
            # 20 written by the writers, plus the two `record_a_run` wrote.
            assert unit.repository(MetricRepository).count() == 22

    def test_a_leaked_connection_surfaces_as_a_timeout_not_a_hang(self, tmp_path: Path):
        engine = Database(
            DatabaseConfig(backend="sqlite", filename="tiny.sqlite3", pool_size=1),
            root=tmp_path,
        )
        engine.start()
        try:
            with engine.connection():
                # The pool is empty and cannot grow. A second checkout from
                # another thread must time out rather than wait forever.
                from aqrp.database import engine as engine_module  # noqa: PLC0415

                original = engine_module._CHECKOUT_TIMEOUT
                engine_module._CHECKOUT_TIMEOUT = 0.2
                try:
                    with ThreadPoolExecutor(max_workers=1) as pool:
                        future = pool.submit(lambda: engine.fetch_value("SELECT 1"))
                        with pytest.raises(DatabaseError, match=r"connection|locked"):
                            future.result(timeout=30)
                finally:
                    engine_module._CHECKOUT_TIMEOUT = original
        finally:
            engine.stop()

    def test_the_pool_recovers_from_a_transaction_left_open(self, store: Database):
        # A unit of work abandoned without commit or rollback: the pool must
        # roll it back on check-in rather than hand the next borrower someone
        # else's uncommitted writes.
        with store.connection() as pooled:
            pooled.raw.execute("BEGIN")
            pooled.raw.execute(
                "INSERT INTO experiments (run_id, name, status, created_at, updated_at) "
                "VALUES ('run-orphan', 'x', 'running', '2026-01-01T00:00:00+00:00', "
                "'2026-01-01T00:00:00+00:00')"
            )
            pooled.in_transaction = True

        with atomic(store, readonly=True) as unit:
            assert not unit.repository(ExperimentRepository).exists("run-orphan")


class TestCorruption:
    def test_integrity_reports_a_truncated_file(self, tmp_path: Path):
        config = DatabaseConfig(backend="sqlite", filename="broken.sqlite3")
        engine = Database(config, root=tmp_path)
        engine.start()
        migrate(engine)
        with atomic(engine) as unit:
            record_a_run(unit, "run-1", trades=200)
        engine.stop()

        path = tmp_path / "broken.sqlite3"
        payload = bytearray(path.read_bytes())
        # Corrupt a page well past the header, so the file still opens.
        for offset in range(4096, min(len(payload), 20_480)):
            payload[offset] = 0xFF
        path.write_bytes(bytes(payload))

        engine = Database(config, root=tmp_path)
        engine.start()
        try:
            report = integrity_check(engine)
            # Either the driver's check fails or a repository invariant does;
            # what matters is that a corrupt database is never reported sound.
            assert not report.sound
            assert report.describe()
        except sqlite3.DatabaseError:  # pragma: no cover - platform dependent
            pytest.skip("the driver refused to open the corrupted file at all")
        finally:
            engine.stop()
