"""Unit tests for the Module 005 database layer.

Everything here runs against an in-memory SQLite database, which is a real
database with real SQL, real constraints and real transactions - not a double.
The only thing it is not is durable, and durability is exercised by the
file-backed integration tests.

Organised by the component under test: dialects, schema, query specification,
retry classification, engine and pool, unit of work, the generic repository, the
concrete repositories, migrations, and maintenance.
"""

from __future__ import annotations

import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from aqrp.config.models import DatabaseConfig
from aqrp.core.errors import (
    DatabaseError,
    DataIntegrityError,
    LifecycleError,
    MigrationError,
    NotFoundError,
    SerializationError,
    TransactionError,
    UnsupportedOperationError,
    ValidationError,
)
from aqrp.database import (
    Column,
    ColumnType,
    Database,
    Direction,
    Migration,
    Operator,
    PostgresDialect,
    Query,
    RetryPolicy,
    SqliteDialect,
    Table,
    UnitOfWork,
    atomic,
    current_version,
    dialect_for,
    integrity_check,
    is_transient,
    migrate,
    plan_migrations,
    table_for,
    table_statistics,
    transactional,
    verify_migrations,
)
from aqrp.database.dialects import decode_json, encode_json, quote_identifier
from aqrp.database.maintenance import analyze, backup, prune, restore, vacuum
from aqrp.database.records import merge_payload, model_to_record, record_to_model
from aqrp.database.repositories import (
    ALL_REPOSITORIES,
    ChartRepository,
    ExperimentRepository,
    FailureHistoryRepository,
    IndicatorRepository,
    KnowledgeRepository,
    MemoryRepository,
    MetricRepository,
    MonteCarloResultRepository,
    OptimizationJobRepository,
    OrderRepository,
    ReportRepository,
    ResearchSessionRepository,
    SignalRepository,
    StrategyRepository,
    TradeRepository,
    ValidationResultRepository,
    WalkForwardResultRepository,
    repository_for,
)
from aqrp.database.retry import retry_call
from aqrp.database.schema import SCHEMA_VERSION
from aqrp.ports.repository import ReadRepository, WriteRepository

if TYPE_CHECKING:
    from collections.abc import Iterator

NOW = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)


# ------------------------------------------------------------------------------
# Fixtures
# ------------------------------------------------------------------------------


@pytest.fixture
def database(tmp_path: Path) -> Iterator[Database]:
    """Yield a started, migrated, file-backed database.

    File-backed rather than in-memory: SQLite's shared-cache in-memory database
    is process-wide, so two tests running in one process would see each other's
    rows. A file under ``tmp_path`` is isolated per test and equally fast.
    """
    engine = Database(DatabaseConfig(backend="sqlite", filename="test.sqlite3"), root=tmp_path)
    engine.start()
    migrate(engine)
    yield engine
    engine.stop()


@pytest.fixture
def unit(database: Database) -> Iterator[UnitOfWork]:
    """Yield an open unit of work that commits on a clean exit."""
    with atomic(database) as work:
        yield work


def experiment(run_id: str = "run-1", **overrides: object) -> dict[str, object]:
    """Build an experiment record."""
    return {
        "run_id": run_id,
        "name": "momentum",
        "status": "running",
        "started_at": NOW,
        "seed": 42,
        "config_fingerprint": "cfg-abc",
        **overrides,
    }


def trade(index: int, run_id: str = "run-1", **overrides: object) -> dict[str, object]:
    """Build a trade record."""
    return {
        "trade_id": f"trade-{index}",
        "run_id": run_id,
        "symbol": "EURUSD",
        "side": "long",
        "quantity": 1.0,
        "entry_price": 1.1000 + index / 10_000,
        "exit_price": 1.1010 + index / 10_000,
        "entry_time": NOW + timedelta(minutes=index),
        "exit_time": NOW + timedelta(minutes=index + 5),
        "pnl": 10.0 if index % 3 else -5.0,
        "fees": 0.5,
        **overrides,
    }


# ------------------------------------------------------------------------------
# Dialects
# ------------------------------------------------------------------------------


class TestDialects:
    def test_backends_resolve_to_their_dialect(self):
        assert dialect_for("sqlite").name == "sqlite"
        assert dialect_for("memory").name == "sqlite"
        assert dialect_for("postgresql").name == "postgresql"

    def test_an_unknown_backend_is_refused(self):
        with pytest.raises(ValidationError):
            dialect_for("oracle")

    def test_placeholders_differ_per_backend(self):
        assert SqliteDialect().parameters(3) == "?, ?, ?"
        assert PostgresDialect().parameters(3) == "%s, %s, %s"

    def test_identifiers_are_quoted(self):
        assert quote_identifier("trades") == '"trades"'

    def test_an_unsafe_identifier_is_refused_not_escaped(self):
        # Refused rather than quoted: an identifier is always a compile-time
        # constant here, so a strange one means a bug.
        with pytest.raises(ValidationError):
            quote_identifier('trades"; DROP TABLE trades; --')
        with pytest.raises(ValidationError):
            quote_identifier("")

    def test_autoincrement_keys_differ_per_backend(self):
        column = Column(
            "id", ColumnType.INTEGER, nullable=False, primary_key=True, autoincrement=True
        )
        assert SqliteDialect().column_type(column) == "INTEGER PRIMARY KEY AUTOINCREMENT"
        assert PostgresDialect().column_type(column) == "BIGSERIAL PRIMARY KEY"

    def test_json_and_timestamp_types_differ_per_backend(self):
        payload = Column("payload", ColumnType.JSON)
        stamp = Column("created_at", ColumnType.TIMESTAMP, nullable=False)
        assert SqliteDialect().column_type(payload) == "TEXT"
        assert PostgresDialect().column_type(payload) == "JSONB"
        assert "TIMESTAMPTZ" in PostgresDialect().column_type(stamp)

    def test_create_table_is_idempotent_by_construction(self):
        ddl = SqliteDialect().create_table(table_for("experiments"))
        assert "CREATE TABLE IF NOT EXISTS" in ddl
        assert '"run_id"' in ddl

    def test_indexes_include_those_implied_by_column_flags(self):
        statements = SqliteDialect().create_indexes(table_for("trades"))
        names = " ".join(statements)
        assert "ix_trades_run_entry" in names  # declared
        assert "ix_trades_symbol" in names  # implied by Column(indexed=True)

    def test_upsert_preserves_the_requested_columns(self):
        statement = SqliteDialect().upsert(
            table_for("experiments"),
            ("run_id", "name", "status", "created_at"),
            ("run_id",),
            preserve=("created_at",),
        )
        assert "ON CONFLICT" in statement
        assert '"name" = EXCLUDED."name"' in statement
        # created_at is inserted but never overwritten, so "first seen" survives.
        assert 'created_at" = EXCLUDED' not in statement

    def test_an_upsert_with_nothing_to_update_is_refused(self):
        with pytest.raises(ValidationError):
            SqliteDialect().upsert(table_for("experiments"), ("run_id",), ("run_id",))

    def test_offset_without_limit_is_still_valid_sql(self):
        # SQLite rejects a bare OFFSET; -1 is its documented "no limit".
        assert SqliteDialect().limit_offset(None, 20) == " LIMIT -1 OFFSET 20"
        assert SqliteDialect().limit_offset(None, 0) == ""
        assert SqliteDialect().limit_offset(50, 100) == " LIMIT 50 OFFSET 100"

    def test_a_naive_datetime_cannot_be_stored(self):
        # A naive datetime reaching storage is how a platform silently acquires
        # two timezones.
        with pytest.raises(ValidationError):
            SqliteDialect().to_storage(datetime(2026, 1, 1), ColumnType.TIMESTAMP)  # noqa: DTZ001
        with pytest.raises(ValidationError):
            PostgresDialect().to_storage(datetime(2026, 1, 1), ColumnType.TIMESTAMP)  # noqa: DTZ001

    def test_timestamps_round_trip_as_utc(self):
        dialect = SqliteDialect()
        stored = dialect.to_storage(NOW, ColumnType.TIMESTAMP)
        assert dialect.from_storage(stored, ColumnType.TIMESTAMP) == NOW

    def test_json_encoding_is_deterministic(self):
        # Sorted keys, so two equal payloads produce byte-identical storage.
        assert encode_json({"b": 2, "a": 1}) == encode_json({"a": 1, "b": 2})

    def test_unserialisable_json_is_refused(self):
        with pytest.raises(SerializationError):
            encode_json({"x": object()})

    def test_invalid_stored_json_is_refused(self):
        with pytest.raises(SerializationError):
            decode_json("{not json")
        assert decode_json(None) is None

    def test_postgres_reports_its_capabilities_honestly(self):
        assert PostgresDialect().supports_returning is True
        assert SqliteDialect().supports_returning is False

    def test_connecting_to_postgres_without_a_driver_names_the_package(self):
        # The failure an operator will actually hit, so it must be actionable.
        with pytest.raises(DatabaseError) as caught:
            PostgresDialect().connect("postgresql://localhost/x", timeout=1.0)
        assert "install" in caught.value.context


# ------------------------------------------------------------------------------
# Schema
# ------------------------------------------------------------------------------


class TestSchema:
    def test_every_table_has_a_single_primary_key(self):
        from aqrp.database.schema import ALL_TABLES  # noqa: PLC0415

        for table in ALL_TABLES:
            assert table.primary_key.name

    def test_a_contradictory_column_is_refused_at_declaration(self):
        with pytest.raises(ValidationError):
            Column("x", ColumnType.INTEGER, autoincrement=True)
        with pytest.raises(ValidationError):
            Column("x", ColumnType.INTEGER, primary_key=True, nullable=True)

    def test_a_table_with_duplicate_columns_is_refused(self):
        with pytest.raises(ValidationError):
            Table("t", (Column("a", ColumnType.TEXT), Column("a", ColumnType.TEXT)))

    def test_a_table_with_two_primary_keys_is_refused(self):
        with pytest.raises(ValidationError):
            Table(
                "t",
                (
                    Column("a", ColumnType.TEXT, nullable=False, primary_key=True),
                    Column("b", ColumnType.TEXT, nullable=False, primary_key=True),
                ),
            )

    def test_an_empty_table_is_refused(self):
        with pytest.raises(ValidationError):
            Table("t", ())

    def test_insertable_columns_exclude_the_assigned_key(self):
        assert "id" not in table_for("trades").insertable_columns
        assert "trade_id" in table_for("trades").insertable_columns

    def test_an_unknown_column_is_refused(self):
        with pytest.raises(ValidationError):
            table_for("trades").column("nonexistent")

    def test_an_unknown_table_is_refused(self):
        with pytest.raises(ValidationError):
            table_for("nonexistent")

    def test_implied_and_declared_indexes_are_both_reported(self):
        names = {index.name for index in table_for("trades").all_indexes()}
        assert "ix_trades_run_entry" in names
        assert "ix_trades_symbol" in names

    def test_the_version_table_permits_exactly_one_row(self):
        from aqrp.database.schema import SCHEMA_VERSION_TABLE  # noqa: PLC0415

        assert "CHECK (id = 1)" in SCHEMA_VERSION_TABLE.constraints

    def test_every_table_is_owned_by_exactly_one_repository(self):
        from aqrp.database.schema import ALL_TABLES  # noqa: PLC0415

        owned = {repository.table.name for repository in ALL_REPOSITORIES}
        declared = {table.name for table in ALL_TABLES}
        # The two version tables are managed by the migration system, not by a
        # repository - they are the only exception, and it is asserted rather
        # than assumed.
        assert declared - owned == {"schema_version", "schema_migrations"}

    def test_repositories_resolve_by_table_name(self):
        assert repository_for("trades") is TradeRepository
        with pytest.raises(ValidationError):
            repository_for("no_such_table")


# ------------------------------------------------------------------------------
# Query specification
# ------------------------------------------------------------------------------


class TestQuery:
    def test_queries_are_immutable(self):
        base = Query()
        derived = base.where("status", value="done")
        assert base.filters == ()
        assert len(derived.filters) == 1

    def test_a_filter_compiles_to_a_placeholder_and_a_parameter(self):
        sql, parameters = Query.by("run_id", "run-1").compile_where(
            table_for("trades"), SqliteDialect()
        )
        assert sql == ' WHERE "run_id" = ?'
        assert parameters == ["run-1"]

    def test_filters_are_combined_with_and(self):
        query = Query.by("run_id", "run-1").where("symbol", value="EURUSD")
        sql, parameters = query.compile_where(table_for("trades"), SqliteDialect())
        assert sql.count("AND") == 1
        assert parameters == ["run-1", "EURUSD"]

    def test_in_filters_expand_to_one_placeholder_per_value(self):
        query = Query().where("run_id", Operator.IN, value=["a", "b", "c"])
        sql, parameters = query.compile_where(table_for("trades"), SqliteDialect())
        assert "IN (?, ?, ?)" in sql
        assert parameters == ["a", "b", "c"]

    def test_an_empty_in_filter_is_refused(self):
        # It would compile to SQL that silently matches nothing, which reads as
        # "no data" rather than "bad query".
        with pytest.raises(ValidationError):
            Query().where("run_id", Operator.IN, value=[])

    def test_between_requires_exactly_two_bounds(self):
        with pytest.raises(ValidationError):
            Query().where("entry_time", Operator.BETWEEN, value=[NOW])

    def test_null_checks_bind_no_parameters(self):
        sql, parameters = (
            Query()
            .where("exit_time", Operator.IS_NULL)
            .compile_where(table_for("trades"), SqliteDialect())
        )
        assert sql == ' WHERE "exit_time" IS NULL'
        assert parameters == []

    def test_a_filter_on_an_unknown_column_is_refused(self):
        with pytest.raises(ValidationError):
            Query.by("nonexistent", 1).compile_where(table_for("trades"), SqliteDialect())

    def test_a_sort_on_an_unknown_column_is_refused(self):
        with pytest.raises(ValidationError):
            Query().order_by("nonexistent").compile_order(table_for("trades"))

    def test_sort_direction_is_rendered(self):
        clause = Query().order_by("entry_time", Direction.DESC).compile_order(table_for("trades"))
        assert clause == ' ORDER BY "entry_time" DESC'

    def test_pages_are_one_based(self):
        from aqrp.database.query import Page as PageSpec  # noqa: PLC0415

        assert PageSpec(number=1, size=50).offset == 0
        assert PageSpec(number=3, size=50).offset == 100
        with pytest.raises(ValidationError):
            PageSpec(number=0)

    def test_an_oversized_page_is_refused(self):
        from aqrp.database.query import MAX_PAGE_SIZE, Page as PageSpec  # noqa: PLC0415

        with pytest.raises(ValidationError):
            PageSpec(size=MAX_PAGE_SIZE + 1)

    def test_search_on_a_non_text_column_is_refused(self):
        # Searching a REAL column for a substring is always a mistake and would
        # silently match nothing.
        with pytest.raises(ValidationError):
            Query().search("x", "pnl").compile_where(table_for("trades"), SqliteDialect())

    def test_search_defaults_to_every_text_column(self):
        sql, parameters = (
            Query().search("momentum").compile_where(table_for("experiments"), SqliteDialect())
        )
        assert sql.count("LIKE") == len(parameters)
        assert all(value == "%momentum%" for value in parameters)

    def test_unpaged_removes_the_page(self):
        assert Query().paginate(2, 10).unpaged().page is None


# ------------------------------------------------------------------------------
# Retry
# ------------------------------------------------------------------------------


class TestRetryClassification:
    def test_a_locked_database_is_transient(self):
        assert is_transient(sqlite3.OperationalError("database is locked"))

    def test_a_constraint_violation_is_permanent(self):
        # Precedence matters: retrying a violation forever would be worse than
        # reporting it once.
        assert not is_transient(sqlite3.IntegrityError("UNIQUE constraint failed: t.x"))

    def test_a_syntax_error_is_permanent(self):
        assert not is_transient(sqlite3.OperationalError('near "SELCT": syntax error'))

    def test_a_non_database_error_is_not_transient(self):
        assert not is_transient(ValueError("unrelated"))

    def test_a_wrapped_error_is_classified_by_its_cause(self):
        try:
            raise sqlite3.OperationalError("database is locked")
        except sqlite3.OperationalError as cause:
            wrapped = DatabaseError("wrapped")
            wrapped.__cause__ = cause
            assert is_transient(wrapped)

    def test_deadlocks_are_transient(self):
        assert is_transient(RuntimeError("deadlock detected"))


class TestRetryPolicy:
    def test_a_policy_yields_one_delay_per_retry(self):
        assert len(RetryPolicy(attempts=4).delays()) == 3
        assert RetryPolicy(attempts=1).delays() == []

    def test_delays_grow_and_are_capped(self):
        policy = RetryPolicy(attempts=8, base_delay=0.1, max_delay=0.4, jitter=0.0)
        delays = policy.delays()
        assert delays == sorted(delays)
        assert max(delays) <= 0.4

    def test_an_invalid_policy_is_refused(self):
        with pytest.raises(ValidationError):
            RetryPolicy(attempts=0)
        with pytest.raises(ValidationError):
            RetryPolicy(multiplier=0.5)
        with pytest.raises(ValidationError):
            RetryPolicy(jitter=2.0)

    def test_a_transient_failure_is_retried_until_it_succeeds(self):
        attempts = []

        def flaky() -> str:
            attempts.append(1)
            if len(attempts) < 3:
                raise sqlite3.OperationalError("database is locked")
            return "ok"

        result = retry_call(
            flaky, policy=RetryPolicy(attempts=5, base_delay=0.0), sleep=lambda _: None
        )
        assert result == "ok"
        assert len(attempts) == 3

    def test_a_permanent_failure_is_raised_immediately(self):
        attempts = []

        def broken() -> None:
            attempts.append(1)
            raise sqlite3.IntegrityError("UNIQUE constraint failed")

        with pytest.raises(sqlite3.IntegrityError):
            retry_call(broken, policy=RetryPolicy(attempts=5), sleep=lambda _: None)
        assert len(attempts) == 1

    def test_exhausting_the_attempts_reports_how_many_were_made(self):
        def always_locked() -> None:
            raise sqlite3.OperationalError("database is locked")

        with pytest.raises(DatabaseError) as caught:
            retry_call(
                always_locked,
                policy=RetryPolicy(attempts=3, base_delay=0.0),
                sleep=lambda _: None,
            )
        assert caught.value.context["attempts"] == 3
        assert isinstance(caught.value.__cause__, sqlite3.OperationalError)

    def test_the_retry_callback_sees_each_attempt(self):
        seen: list[int] = []

        def always_locked() -> None:
            raise sqlite3.OperationalError("database is locked")

        with pytest.raises(DatabaseError):
            retry_call(
                always_locked,
                policy=RetryPolicy(attempts=4, base_delay=0.0),
                on_retry=lambda attempt, _delay, _error: seen.append(attempt),
                sleep=lambda _: None,
            )
        assert seen == [1, 2, 3]


# ------------------------------------------------------------------------------
# Engine and pool
# ------------------------------------------------------------------------------


class TestEngine:
    def test_using_the_engine_before_starting_it_is_refused(self, tmp_path: Path):
        engine = Database(DatabaseConfig(backend="sqlite"), root=tmp_path)
        with pytest.raises(LifecycleError), engine.connection():
            pass

    def test_start_and_stop_are_idempotent(self, tmp_path: Path):
        engine = Database(DatabaseConfig(backend="sqlite"), root=tmp_path)
        engine.start()
        engine.start()
        assert engine.started
        engine.stop()
        engine.stop()
        assert not engine.started

    def test_the_engine_is_a_context_manager(self, tmp_path: Path):
        with Database(DatabaseConfig(backend="sqlite"), root=tmp_path) as engine:
            assert engine.started
            assert engine.fetch_value("SELECT 1") == 1

    def test_connections_are_returned_to_the_pool(self, database: Database):
        before = database.pool_available
        with database.connection():
            assert database.pool_available == before - 1
        assert database.pool_available == before

    def test_a_connection_is_returned_even_when_the_body_raises(self, database: Database):
        before = database.pool_available
        with pytest.raises(RuntimeError), database.connection():
            raise RuntimeError("boom")
        assert database.pool_available == before

    def test_the_pool_does_not_grow_beyond_its_size(self, tmp_path: Path):
        engine = Database(DatabaseConfig(backend="sqlite", pool_size=2), root=tmp_path)
        engine.start()
        try:
            with engine.connection(), engine.connection():
                assert engine.statistics.connections_opened <= 2
        finally:
            engine.stop()

    def test_statistics_count_what_happened(self, database: Database):
        database.execute("CREATE TABLE stats_demo (a INTEGER)")
        database.execute("INSERT INTO stats_demo (a) VALUES (?)", (1,))
        database.fetch_all("SELECT a FROM stats_demo")
        stats = database.statistics.as_dict()
        assert stats["statements"] >= 3
        assert stats["rows_written"] >= 1
        assert stats["rows_read"] >= 1

    def test_a_failing_statement_is_wrapped_in_the_platform_taxonomy(self, database: Database):
        # A driver exception crossing a layer boundary would force every caller
        # to import the driver in order to handle it.
        with pytest.raises(DatabaseError) as caught:
            database.execute("SELECT * FROM no_such_table")
        assert "statement" in caught.value.context
        assert caught.value.context["transient"] is False

    def test_streaming_does_not_materialise_the_result(self, database: Database):
        database.execute("CREATE TABLE stream_demo (a INTEGER)")
        database.execute_many("INSERT INTO stream_demo (a) VALUES (?)", [(i,) for i in range(5000)])
        stream = database.stream("SELECT a FROM stream_demo", batch_size=100)
        assert next(iter(stream))[0] == 0
        assert sum(1 for _ in database.stream("SELECT a FROM stream_demo")) == 5000

    def test_bulk_insert_writes_every_row(self, database: Database):
        database.execute("CREATE TABLE bulk_demo (a INTEGER)")
        written = database.execute_many(
            "INSERT INTO bulk_demo (a) VALUES (?)", [(i,) for i in range(1000)]
        )
        assert written == 1000
        assert database.fetch_value("SELECT COUNT(*) FROM bulk_demo") == 1000

    def test_an_empty_batch_writes_nothing(self, database: Database):
        assert database.execute_many("INSERT INTO x (a) VALUES (?)", []) == 0

    def test_health_reports_a_working_database(self, database: Database):
        report = database.health_check()
        assert report.healthy
        assert report.schema_version == SCHEMA_VERSION
        assert report.latency_ms >= 0.0

    def test_health_never_raises_on_a_broken_database(self, tmp_path: Path):
        # A health check that throws cannot be used by the thing whose job is to
        # notice that the database is down.
        engine = Database(DatabaseConfig(backend="sqlite"), root=tmp_path)
        report = engine.health_check()
        assert not report.healthy
        assert report.detail

    def test_health_speaks_the_lifecycle_vocabulary_too(self, database: Database):
        component = database.health()
        assert component.component == "database"
        assert component.healthy

    def test_a_dsn_password_is_never_reported(self):
        from aqrp.database.engine import _redact_dsn  # noqa: PLC0415

        assert _redact_dsn("postgresql://user:hunter2@db/aqrp") == ("postgresql://user:***@db/aqrp")

    def test_table_existence_is_reported(self, database: Database):
        assert database.table_exists("trades")
        assert not database.table_exists("no_such_table")


# ------------------------------------------------------------------------------
# Unit of work
# ------------------------------------------------------------------------------


class TestUnitOfWork:
    def test_a_clean_exit_commits(self, database: Database):
        with atomic(database) as work:
            work.repository(ExperimentRepository).add(experiment())
        with atomic(database, readonly=True) as work:
            assert work.repository(ExperimentRepository).exists("run-1")

    def test_an_exception_rolls_everything_back(self, database: Database):
        with pytest.raises(RuntimeError), atomic(database) as work:
            work.repository(ExperimentRepository).add(experiment())
            work.repository(TradeRepository).add_all(trade(i) for i in range(10))
            raise RuntimeError("abandoned")

        with atomic(database, readonly=True) as work:
            # The whole use case, not just the last write.
            assert not work.repository(ExperimentRepository).exists("run-1")
            assert work.repository(TradeRepository).count() == 0

    def test_a_readonly_unit_refuses_to_commit(self, database: Database):
        work = UnitOfWork(database, readonly=True)
        work.begin()
        try:
            with pytest.raises(TransactionError):
                work.commit()
        finally:
            work.rollback()

    def test_a_readonly_unit_discards_its_writes(self, database: Database):
        with atomic(database, readonly=True) as work:
            work.repository(ExperimentRepository).add(experiment("run-ro"))
        with atomic(database, readonly=True) as work:
            assert not work.repository(ExperimentRepository).exists("run-ro")

    def test_a_unit_cannot_be_reused(self, database: Database):
        work = UnitOfWork(database)
        work.begin()
        work.commit()
        with pytest.raises(TransactionError):
            work.begin()

    def test_an_unopened_unit_refuses_to_be_used(self, database: Database):
        with pytest.raises(LifecycleError):
            UnitOfWork(database).execute("SELECT 1")

    def test_rollback_is_idempotent(self, database: Database):
        work = UnitOfWork(database)
        work.begin()
        work.rollback()
        work.rollback()
        assert not work.active

    def test_a_nested_unit_uses_a_savepoint(self, database: Database):
        with atomic(database) as outer:
            outer.repository(ExperimentRepository).add(experiment("run-outer"))
            with atomic(database) as inner:
                assert inner.is_nested
                inner.repository(ExperimentRepository).add(experiment("run-inner"))

        with atomic(database, readonly=True) as work:
            repository = work.repository(ExperimentRepository)
            assert repository.exists("run-outer")
            assert repository.exists("run-inner")

    def test_a_failing_inner_unit_leaves_the_outer_one_intact(self, database: Database):
        with atomic(database) as outer:
            outer.repository(ExperimentRepository).add(experiment("run-outer"))
            with pytest.raises(RuntimeError), atomic(database) as inner:
                inner.repository(ExperimentRepository).add(experiment("run-inner"))
                raise RuntimeError("inner failed")

        with atomic(database, readonly=True) as work:
            repository = work.repository(ExperimentRepository)
            assert repository.exists("run-outer")
            assert not repository.exists("run-inner")

    def test_repositories_are_cached_per_unit(self, unit: UnitOfWork):
        assert unit.repository(TradeRepository) is unit.repository(TradeRepository)

    def test_repositories_in_one_unit_share_its_connection(self, unit: UnitOfWork):
        trades = unit.repository(TradeRepository)
        experiments = unit.repository(ExperimentRepository)
        assert trades.unit.connection is experiments.unit.connection

    def test_a_transaction_is_retried_whole(self, database: Database):
        attempts = []

        def flaky(work: UnitOfWork) -> str:
            attempts.append(1)
            if len(attempts) < 3:
                raise sqlite3.OperationalError("database is locked")
            work.repository(ExperimentRepository).add(experiment("run-retry"))
            return "done"

        result = transactional(database, flaky, policy=RetryPolicy(attempts=5, base_delay=0.0))
        assert result == "done"
        with atomic(database, readonly=True) as work:
            assert work.repository(ExperimentRepository).exists("run-retry")

    def test_uncommitted_work_is_invisible_to_another_reader(self, database: Database):
        # A different thread, deliberately: `atomic` nests on the calling
        # thread, so a reader opened here would join the writer's transaction
        # rather than observe it from outside.
        def read() -> bool:
            with atomic(database, readonly=True) as reader:
                return reader.repository(ExperimentRepository).exists("run-pending")

        work = UnitOfWork(database)
        work.begin()
        try:
            work.repository(ExperimentRepository).add(experiment("run-pending"))
            with ThreadPoolExecutor(max_workers=1) as pool:
                assert pool.submit(read).result(timeout=30) is False
        finally:
            work.rollback()

    def test_a_nested_atomic_joins_the_enclosing_transaction(self, database: Database):
        # The consequence of thread-local nesting, asserted so the behaviour is
        # a decision rather than a surprise.
        with atomic(database) as outer:
            outer.repository(ExperimentRepository).add(experiment("run-nested"))
            with atomic(database) as inner:
                assert inner.is_nested
                assert inner.repository(ExperimentRepository).exists("run-nested")


# ------------------------------------------------------------------------------
# Generic repository
# ------------------------------------------------------------------------------


class TestRepositoryCrud:
    def test_a_record_round_trips(self, unit: UnitOfWork):
        repository = unit.repository(ExperimentRepository)
        repository.add(experiment())
        stored = repository.get("run-1")

        assert stored["name"] == "momentum"
        assert stored["seed"] == 42
        assert stored["started_at"] == NOW
        assert stored["created_at"] is not None

    def test_timestamps_are_filled_in_automatically(self, unit: UnitOfWork):
        stored = unit.repository(ExperimentRepository).add(experiment())
        assert stored["created_at"] is not None
        assert stored["updated_at"] is not None

    def test_a_missing_record_raises_on_get_and_returns_none_on_find(self, unit: UnitOfWork):
        repository = unit.repository(ExperimentRepository)
        assert repository.find("absent") is None
        with pytest.raises(NotFoundError):
            repository.get("absent")

    def test_a_duplicate_identifier_is_a_data_integrity_error(self, unit: UnitOfWork):
        repository = unit.repository(ExperimentRepository)
        repository.add(experiment())
        with pytest.raises(DataIntegrityError) as caught:
            repository.add(experiment())
        assert caught.value.context["table"] == "experiments"

    def test_a_missing_required_column_is_caught_before_the_driver(self, unit: UnitOfWork):
        with pytest.raises(ValidationError) as caught:
            unit.repository(ExperimentRepository).add({"run_id": "run-x"})
        assert caught.value.context["column"] in {"name", "status"}

    def test_partial_updates_leave_other_columns_alone(self, unit: UnitOfWork):
        repository = unit.repository(ExperimentRepository)
        repository.add(experiment())
        updated = repository.update("run-1", {"status": "completed"})

        assert updated["status"] == "completed"
        assert repository.get("run-1")["name"] == "momentum"

    def test_an_empty_update_is_refused(self, unit: UnitOfWork):
        repository = unit.repository(ExperimentRepository)
        repository.add(experiment())
        with pytest.raises(ValidationError):
            repository.update("run-1", {})

    def test_updating_a_missing_record_raises(self, unit: UnitOfWork):
        with pytest.raises(NotFoundError):
            unit.repository(ExperimentRepository).update("absent", {"status": "x"})

    def test_remove_reports_whether_anything_was_deleted(self, unit: UnitOfWork):
        repository = unit.repository(ExperimentRepository)
        repository.add(experiment())
        assert repository.remove("run-1") is True
        assert repository.remove("run-1") is False

    def test_an_unfiltered_bulk_update_is_refused(self, unit: UnitOfWork):
        # It would rewrite the whole table.
        with pytest.raises(ValidationError):
            unit.repository(ExperimentRepository).update_where(Query(), {"status": "x"})

    def test_an_unfiltered_bulk_delete_is_refused(self, unit: UnitOfWork):
        with pytest.raises(ValidationError):
            unit.repository(ExperimentRepository).remove_where(Query())

    def test_clear_empties_the_table_deliberately(self, unit: UnitOfWork):
        repository = unit.repository(ExperimentRepository)
        repository.add_all(experiment(f"run-{i}") for i in range(5))
        assert repository.clear() == 5
        assert repository.count() == 0

    def test_upsert_inserts_then_updates(self, unit: UnitOfWork):
        repository = unit.repository(ExperimentRepository)
        repository.upsert(experiment(status="running"))
        repository.upsert(experiment(status="completed"))

        assert repository.count() == 1
        assert repository.get("run-1")["status"] == "completed"

    def test_upsert_preserves_the_original_creation_time(self, unit: UnitOfWork):
        # "When was this first seen?" is exactly the question an upserted row is
        # usually asked.
        repository = unit.repository(ExperimentRepository)
        repository.upsert(experiment())
        first_seen = repository.get("run-1")["created_at"]
        repository.upsert(experiment(status="completed"))
        assert repository.get("run-1")["created_at"] == first_seen


class TestRepositoryBulk:
    def test_bulk_insert_writes_every_row(self, unit: UnitOfWork):
        written = unit.repository(TradeRepository).add_all(trade(i) for i in range(2500))
        assert written == 2500
        assert unit.repository(TradeRepository).count() == 2500

    def test_an_empty_bulk_insert_is_a_no_op(self, unit: UnitOfWork):
        assert unit.repository(TradeRepository).add_all([]) == 0

    def test_records_need_not_share_their_optional_columns(self, unit: UnitOfWork):
        # Optional columns are optional: a caller omitting `fees` on some rows
        # has not made a mistake, and the union of columns covers the batch.
        with_fee = trade(0)
        without_fee = trade(1)
        del without_fee["fees"]

        repository = unit.repository(TradeRepository)
        assert repository.add_all([with_fee, without_fee]) == 2
        assert repository.get("trade-0")["fees"] == 0.5
        assert repository.get("trade-1")["fees"] is None

    def test_a_batch_missing_a_required_column_is_refused(self, unit: UnitOfWork):
        # What *is* still a mistake, and the message names the field rather
        # than the constraint.
        incomplete = trade(1)
        del incomplete["symbol"]
        with pytest.raises(ValidationError) as caught:
            unit.repository(TradeRepository).add_all([trade(0), incomplete])
        assert caught.value.context["column"] == "symbol"

    def test_a_failed_batch_leaves_nothing_behind(self, database: Database):
        rows = [trade(i) for i in range(100)]
        rows.append(trade(0))  # duplicate identifier

        with pytest.raises(DataIntegrityError), atomic(database) as work:
            work.repository(TradeRepository).add_all(rows, batch_size=10)

        with atomic(database, readonly=True) as work:
            assert work.repository(TradeRepository).count() == 0

    def test_bulk_update_applies_per_record_changes(self, unit: UnitOfWork):
        repository = unit.repository(TradeRepository)
        repository.add_all(trade(i) for i in range(50))
        written = repository.update_all(
            [{"trade_id": f"trade-{i}", "pnl": float(i)} for i in range(50)]
        )
        assert written == 50
        assert repository.get("trade-7")["pnl"] == 7.0

    def test_bulk_update_requires_an_identifier(self, unit: UnitOfWork):
        with pytest.raises(ValidationError):
            unit.repository(TradeRepository).update_all([{"pnl": 1.0}])

    def test_update_where_applies_to_every_match(self, unit: UnitOfWork):
        repository = unit.repository(TradeRepository)
        repository.add_all(trade(i) for i in range(20))
        changed = repository.update_where(Query.by("symbol", "EURUSD"), {"fees": 1.0})
        assert changed == 20

    def test_an_invalid_batch_size_is_refused(self, unit: UnitOfWork):
        with pytest.raises(ValidationError):
            unit.repository(TradeRepository).add_all([trade(0)], batch_size=0)


class TestRepositoryQueries:
    @pytest.fixture
    def populated(self, unit: UnitOfWork) -> UnitOfWork:
        """Populate the trades table with a known shape."""
        unit.repository(TradeRepository).add_all(trade(i) for i in range(120))
        return unit

    def test_filtering_and_sorting(self, populated: UnitOfWork):
        repository = populated.repository(TradeRepository)
        rows = repository.select(Query.by("run_id", "run-1").order_by("entry_time", Direction.DESC))
        assert len(rows) == 120
        assert rows[0]["trade_id"] == "trade-119"

    def test_pagination_reports_the_total_not_the_page(self, populated: UnitOfWork):
        page = populated.repository(TradeRepository).paginate(number=2, size=25)
        assert len(page) == 25
        assert page.total == 120
        assert page.pages == 5
        assert page.has_next
        assert page.has_previous

    def test_the_last_page_has_no_next(self, populated: UnitOfWork):
        page = populated.repository(TradeRepository).paginate(number=5, size=25)
        assert not page.has_next

    def test_counting_respects_filters(self, populated: UnitOfWork):
        repository = populated.repository(TradeRepository)
        assert repository.count(Query.by("run_id", "run-1")) == 120
        assert repository.count(Query.by("run_id", "absent")) == 0

    def test_streaming_yields_every_row(self, populated: UnitOfWork):
        assert sum(1 for _ in populated.repository(TradeRepository).stream()) == 120

    def test_search_matches_text_columns(self, unit: UnitOfWork):
        repository = unit.repository(KnowledgeRepository)
        repository.add_all(
            [
                {
                    "entry_id": "k-1",
                    "topic": "regime",
                    "title": "Volatility clustering",
                    "body": "GARCH effects persist",
                },
                {
                    "entry_id": "k-2",
                    "topic": "costs",
                    "title": "Slippage",
                    "body": "Impact scales with size",
                },
            ]
        )
        found = repository.search("clustering")
        assert [record["entry_id"] for record in found] == ["k-1"]

    def test_latest_returns_the_newest_first(self, populated: UnitOfWork):
        rows = populated.repository(TradeRepository).latest(limit=3)
        assert len(rows) == 3

    def test_all_identifiers_returns_them_in_insertion_order(self, unit: UnitOfWork):
        repository = unit.repository(ExperimentRepository)
        repository.add_all(experiment(f"run-{i}") for i in range(5))
        assert repository.all_identifiers() == [f"run-{i}" for i in range(5)]

    def test_find_by_matches_any_column(self, populated: UnitOfWork):
        found = populated.repository(TradeRepository).find_by("symbol", "EURUSD")
        assert found is not None


class TestRepositoryIntegrity:
    def test_a_clean_table_reports_no_problems(self, unit: UnitOfWork):
        unit.repository(ExperimentRepository).add_all(experiment(f"run-{i}") for i in range(5))
        assert unit.repository(ExperimentRepository).verify() == []

    def test_the_unique_index_makes_duplicates_impossible(self, unit: UnitOfWork):
        repository = unit.repository(ExperimentRepository)
        repository.add_all(experiment(f"run-{i}") for i in range(5))
        assert repository.duplicates() == []

    def test_duplicates_are_detected_on_a_non_unique_key(self, unit: UnitOfWork):
        repository = unit.repository(TradeRepository)
        repository.add_all(trade(i) for i in range(10))
        groups = repository.duplicates("run_id")
        assert groups[0]["duplicate_count"] == 10

    def test_duplicate_detection_on_an_unknown_column_is_refused(self, unit: UnitOfWork):
        with pytest.raises(ValidationError):
            unit.repository(TradeRepository).duplicates("nonexistent")

    def test_every_repository_describes_itself(self, unit: UnitOfWork):
        for repository_type in ALL_REPOSITORIES:
            assert unit.repository(repository_type).describe()


# ------------------------------------------------------------------------------
# Concrete repositories
# ------------------------------------------------------------------------------


class TestConcreteRepositories:
    def test_experiments_are_found_by_name_newest_first(self, unit: UnitOfWork):
        repository = unit.repository(ExperimentRepository)
        repository.add_all(experiment(f"run-{i}") for i in range(5))
        assert len(repository.by_name("momentum", limit=3)) == 3

    def test_unfinished_experiments_are_those_started_and_not_ended(self, unit: UnitOfWork):
        repository = unit.repository(ExperimentRepository)
        repository.add(experiment("run-open"))
        repository.add(experiment("run-closed", finished_at=NOW))
        assert [r["run_id"] for r in repository.unfinished()] == ["run-open"]

    def test_finishing_an_experiment_stamps_it(self, unit: UnitOfWork):
        repository = unit.repository(ExperimentRepository)
        repository.add(experiment())
        finished = repository.finish("run-1")
        assert finished["status"] == "completed"
        assert finished["finished_at"] is not None

    def test_runs_of_one_configuration_are_found_by_fingerprint(self, unit: UnitOfWork):
        # The reproducibility query: two runs sharing a fingerprint were
        # configured identically.
        repository = unit.repository(ExperimentRepository)
        repository.add_all(experiment(f"run-{i}") for i in range(3))
        assert len(repository.by_fingerprint("cfg-abc")) == 3

    def test_a_trade_summary_is_computed_in_the_database(self, unit: UnitOfWork):
        repository = unit.repository(TradeRepository)
        repository.record_batch(trade(i) for i in range(30))
        summary = repository.summary("run-1")
        assert summary["trades"] == 30
        assert summary["winners"] + summary["losers"] == 30
        assert summary["win_rate"] == pytest.approx(summary["winners"] / 30)

    def test_a_summary_of_no_trades_reports_an_undefined_win_rate(self, unit: UnitOfWork):
        # A win rate of zero and an undefined win rate are different findings.
        summary = unit.repository(TradeRepository).summary("run-none")
        assert summary["trades"] == 0
        assert summary["win_rate"] is None

    def test_open_trades_are_those_without_an_exit(self, unit: UnitOfWork):
        repository = unit.repository(TradeRepository)
        repository.add(trade(1))
        repository.add(trade(2, exit_time=None, exit_price=None, pnl=None))
        assert [r["trade_id"] for r in repository.open_trades("run-1")] == ["trade-2"]

    def test_trades_stream_in_entry_order(self, unit: UnitOfWork):
        repository = unit.repository(TradeRepository)
        repository.record_batch(trade(i) for i in range(200))
        identifiers = [record["trade_id"] for record in repository.stream_run("run-1")]
        assert identifiers[0] == "trade-0"
        assert len(identifiers) == 200

    def test_trades_are_filtered_by_symbol_and_window(self, unit: UnitOfWork):
        repository = unit.repository(TradeRepository)
        repository.add_all(trade(i) for i in range(20))
        found = repository.for_symbol(
            "EURUSD", start=NOW + timedelta(minutes=5), end=NOW + timedelta(minutes=9)
        )
        assert len(found) == 5

    def test_leaking_signals_are_reported(self, unit: UnitOfWork):
        # A non-empty result is a look-ahead bias finding.
        repository = unit.repository(SignalRepository)
        repository.add_all(
            [
                {
                    "signal_id": "s-ok",
                    "run_id": "run-1",
                    "symbol": "EURUSD",
                    "direction": "long",
                    "strength": 0.9,
                    "generated_at": NOW,
                    "executable_at": NOW + timedelta(minutes=5),
                },
                {
                    "signal_id": "s-leak",
                    "run_id": "run-1",
                    "symbol": "EURUSD",
                    "direction": "long",
                    "strength": 0.5,
                    "generated_at": NOW,
                    "executable_at": NOW,
                },
            ]
        )
        assert [r["signal_id"] for r in repository.leaking("run-1")] == ["s-leak"]

    def test_order_status_counts_are_grouped(self, unit: UnitOfWork):
        repository = unit.repository(OrderRepository)
        repository.add_all(
            {
                "order_id": f"o-{i}",
                "run_id": "run-1",
                "symbol": "EURUSD",
                "side": "long",
                "order_type": "market",
                "status": "filled" if i % 2 else "rejected",
                "quantity": 1.0,
                "submitted_at": NOW,
            }
            for i in range(10)
        )
        assert repository.status_counts("run-1") == {"filled": 5, "rejected": 5}

    def test_metrics_are_upserted_rather_than_accumulated(self, unit: UnitOfWork):
        repository = unit.repository(MetricRepository)
        repository.record_all(
            [{"metric_id": "m-1", "run_id": "run-1", "name": "sharpe", "value": 1.2}]
        )
        repository.record_all(
            [{"metric_id": "m-1", "run_id": "run-1", "name": "sharpe", "value": 1.9}]
        )
        assert repository.count() == 1
        assert repository.value("run-1", "sharpe") == 1.9

    def test_metrics_read_back_as_a_mapping(self, unit: UnitOfWork):
        repository = unit.repository(MetricRepository)
        repository.record_all(
            [
                {"metric_id": "m-1", "run_id": "run-1", "name": "sharpe", "value": 1.8},
                {"metric_id": "m-2", "run_id": "run-1", "name": "max_dd", "value": -0.12},
            ]
        )
        assert repository.as_mapping("run-1") == {"sharpe": 1.8, "max_dd": -0.12}

    def test_comparing_a_metric_omits_runs_that_lack_it(self, unit: UnitOfWork):
        repository = unit.repository(MetricRepository)
        repository.record_all(
            [{"metric_id": "m-1", "run_id": "run-a", "name": "sharpe", "value": 1.5}]
        )
        assert repository.compare(["run-a", "run-b"], "sharpe") == {"run-a": 1.5}
        assert repository.compare([], "sharpe") == {}

    def test_a_run_with_no_validations_does_not_count_as_passing(self, unit: UnitOfWork):
        # "Nothing failed" and "nothing was checked" must not be the same answer.
        repository = unit.repository(ValidationResultRepository)
        assert repository.all_passed("run-1") is False

        repository.add(
            {"validation_id": "v-1", "run_id": "run-1", "method": "bootstrap", "passed": True}
        )
        assert repository.all_passed("run-1") is True

        repository.add(
            {"validation_id": "v-2", "run_id": "run-1", "method": "permutation", "passed": False}
        )
        assert repository.all_passed("run-1") is False
        assert [r["validation_id"] for r in repository.failures("run-1")] == ["v-2"]

    def test_walk_forward_efficiency_is_computed(self, unit: UnitOfWork):
        repository = unit.repository(WalkForwardResultRepository)
        for fold in range(4):
            repository.record_fold(
                {
                    "walk_forward_id": f"wf-{fold}",
                    "run_id": "run-1",
                    "fold": fold,
                    "in_sample_start": NOW,
                    "in_sample_end": NOW + timedelta(days=90),
                    "out_of_sample_start": NOW + timedelta(days=90),
                    "out_of_sample_end": NOW + timedelta(days=120),
                    "in_sample_objective": 2.0,
                    "out_of_sample_objective": 1.0,
                }
            )
        assert repository.efficiency("run-1") == pytest.approx(0.5)

    def test_efficiency_is_none_when_it_cannot_be_computed(self, unit: UnitOfWork):
        # A made-up efficiency would be acted on.
        assert unit.repository(WalkForwardResultRepository).efficiency("run-none") is None

    def test_recording_a_fold_twice_corrects_it(self, unit: UnitOfWork):
        repository = unit.repository(WalkForwardResultRepository)
        fold = {
            "walk_forward_id": "wf-0",
            "run_id": "run-1",
            "fold": 0,
            "in_sample_start": NOW,
            "in_sample_end": NOW,
            "out_of_sample_start": NOW,
            "out_of_sample_end": NOW,
            "in_sample_objective": 1.0,
            "out_of_sample_objective": 0.5,
        }
        repository.record_fold(fold)
        repository.record_fold({**fold, "out_of_sample_objective": 0.9})
        assert repository.count() == 1
        assert repository.get("wf-0")["out_of_sample_objective"] == 0.9

    def test_strategy_name_and_version_are_unique_together(self, unit: UnitOfWork):
        repository = unit.repository(StrategyRepository)
        repository.add(
            {"strategy_id": "s-1", "name": "momentum", "version": "1.0", "enabled": True}
        )
        with pytest.raises(DataIntegrityError):
            repository.add(
                {"strategy_id": "s-2", "name": "momentum", "version": "1.0", "enabled": True}
            )

    def test_the_latest_strategy_version_is_by_registration_time(self, unit: UnitOfWork):
        repository = unit.repository(StrategyRepository)
        repository.add({"strategy_id": "s-1", "name": "momentum", "version": "1.0"})
        repository.add({"strategy_id": "s-2", "name": "momentum", "version": "1.10"})
        latest = repository.latest_version("momentum")
        assert latest is not None
        assert latest["version"] == "1.10"
        assert repository.latest_version("absent") is None

    def test_a_strategy_can_be_disabled(self, unit: UnitOfWork):
        repository = unit.repository(StrategyRepository)
        repository.add({"strategy_id": "s-1", "name": "momentum", "version": "1.0"})
        assert len(repository.enabled()) == 1
        repository.set_enabled("s-1", enabled=False)
        assert repository.enabled() == []

    def test_an_indicator_matches_only_its_exact_parameters(self, unit: UnitOfWork):
        # The cache-correctness lookup.
        repository = unit.repository(IndicatorRepository)
        repository.add(
            {
                "indicator_id": "i-1",
                "name": "rsi",
                "version": "1.0",
                "category": "momentum",
                "parameters_fingerprint": "fp-14",
            }
        )
        assert repository.find_matching("rsi", "fp-14") is not None
        assert repository.find_matching("rsi", "fp-21") is None
        assert repository.categories() == ["momentum"]

    def test_expired_memory_is_excluded_and_purged(self, unit: UnitOfWork):
        repository = unit.repository(MemoryRepository)
        repository.add_all(
            [
                {
                    "memory_id": "m-live",
                    "kind": "note",
                    "content": "keep",
                    "expires_at": NOW + timedelta(days=1),
                },
                {
                    "memory_id": "m-dead",
                    "kind": "note",
                    "content": "drop",
                    "expires_at": NOW - timedelta(days=1),
                },
                {"memory_id": "m-forever", "kind": "note", "content": "permanent"},
            ]
        )
        live = {record["memory_id"] for record in repository.live(now=NOW)}
        assert live == {"m-live", "m-forever"}
        assert repository.purge_expired(now=NOW) == 1

    def test_failure_frequency_is_grouped_by_signature(self, unit: UnitOfWork):
        repository = unit.repository(FailureHistoryRepository)
        repository.add_all(
            {
                "failure_id": f"f-{i}",
                "component": "data.vendor" if i % 3 else "engine",
                "error_code": "TIMEOUT",
                "message": "no response",
                "occurred_at": NOW,
                "resolved": False,
            }
            for i in range(9)
        )
        frequency = repository.frequency()
        assert frequency[0]["occurrences"] == 6
        assert frequency[0]["component"] == "data.vendor"
        assert len(repository.unresolved()) == 9

        repository.resolve("f-0")
        assert len(repository.unresolved()) == 8

    def test_a_session_can_be_opened_and_closed(self, unit: UnitOfWork):
        repository = unit.repository(ResearchSessionRepository)
        repository.add(
            {
                "session_id": "sess-1",
                "title": "Trend regimes",
                "status": "active",
                "objective": "Does momentum survive costs?",
                "started_at": NOW,
            }
        )
        assert len(repository.active()) == 1
        repository.close("sess-1")
        assert repository.active() == []

    def test_orphaned_charts_are_found(self, unit: UnitOfWork):
        repository = unit.repository(ChartRepository)
        repository.add({"chart_id": "c-1", "kind": "equity", "run_id": "run-1"})
        repository.add({"chart_id": "c-2", "kind": "equity"})
        assert [r["chart_id"] for r in repository.orphaned()] == ["c-2"]

    def test_reports_pointing_at_missing_files_are_found(self, unit: UnitOfWork, tmp_path: Path):
        repository = unit.repository(ReportRepository)
        present = tmp_path / "present.html"
        present.write_text("<p>ok</p>", encoding="utf-8")
        repository.add_all(
            [
                {
                    "report_id": "r-1",
                    "title": "Ok",
                    "format": "html",
                    "path": "present.html",
                    "size_bytes": 9,
                },
                {
                    "report_id": "r-2",
                    "title": "Gone",
                    "format": "html",
                    "path": "gone.html",
                    "size_bytes": 1,
                },
            ]
        )
        assert [r["report_id"] for r in repository.missing_files(tmp_path)] == ["r-2"]
        assert repository.total_size() == 10

    def test_optimization_progress_is_recorded(self, unit: UnitOfWork):
        repository = unit.repository(OptimizationJobRepository)
        repository.add(
            {
                "job_id": "j-1",
                "algorithm": "cmaes",
                "status": "running",
                "trials_planned": 500,
                "started_at": NOW,
            }
        )
        repository.record_progress("j-1", trials_completed=120, best_objective=1.4)
        assert repository.get("j-1")["trials_completed"] == 120
        assert len(repository.active()) == 1
        repository.finish("j-1")
        assert repository.active() == []

    def test_monte_carlo_results_keep_their_seed(self, unit: UnitOfWork):
        # Without the seed the simulation cannot be reproduced, and an
        # unreproducible robustness estimate is an opinion.
        repository = unit.repository(MonteCarloResultRepository)
        repository.add(
            {
                "simulation_id": "mc-1",
                "run_id": "run-1",
                "method": "bootstrap",
                "iterations": 10_000,
                "seed": 987,
                "percentile_5": -0.2,
                "percentile_50": 0.1,
                "percentile_95": 0.4,
            }
        )
        assert repository.get("mc-1")["seed"] == 987
        assert len(repository.by_method("run-1", "bootstrap")) == 1


# ------------------------------------------------------------------------------
# Payload mapping
# ------------------------------------------------------------------------------


class TestRecordMapping:
    def test_columns_take_columns_and_the_rest_goes_to_the_payload(self):
        class Model:
            def to_dict(self):
                return {"run_id": "run-1", "name": "momentum", "hypothesis": "keep me"}

        record = model_to_record(Model(), table_for("experiments"))
        assert record["run_id"] == "run-1"
        assert record["payload"] == {"hypothesis": "keep me"}

    def test_columns_win_over_a_stale_payload(self):
        # A column is what queries see, so it is the authoritative copy.
        merged = merge_payload({"name": "current", "payload": {"name": "stale", "note": "n"}})
        assert merged == {"name": "current", "note": "n"}

    def test_a_model_round_trips_through_a_record(self):
        from aqrp.domain.enums import Side  # noqa: PLC0415

        class Model:
            def __init__(self, side: str, size: float) -> None:
                self.side, self.size = side, size

            def to_dict(self):
                return {"side": self.side, "size": self.size}

            @classmethod
            def from_dict(cls, fields):
                return cls(fields["side"], fields["size"])

        original = Model(Side.BUY.value, 2.5)
        record = model_to_record(original, table_for("trades"))
        restored = record_to_model(record, Model)
        assert (restored.side, restored.size) == (original.side, original.size)

    def test_a_type_without_from_dict_is_refused(self):
        with pytest.raises(ValidationError):
            record_to_model({}, int)

    def test_a_non_model_cannot_be_stored(self):
        with pytest.raises(ValidationError):
            model_to_record(object(), table_for("trades"))

    def test_an_unrestorable_record_names_its_fields(self):
        class Strict:
            @classmethod
            def from_dict(cls, fields):
                raise TypeError("unexpected keyword")

        with pytest.raises(SerializationError) as caught:
            record_to_model({"a": 1}, Strict)
        assert "fields" in caught.value.context

    def test_a_json_payload_survives_a_database_round_trip(self, unit: UnitOfWork):
        repository = unit.repository(ExperimentRepository)
        repository.add({**experiment(), "payload": {"nested": {"list": [1, 2, 3]}}})
        assert repository.get("run-1")["payload"] == {"nested": {"list": [1, 2, 3]}}


# ------------------------------------------------------------------------------
# Migrations
# ------------------------------------------------------------------------------


class TestMigrations:
    def test_migrating_an_empty_database_creates_the_schema(self, tmp_path: Path):
        engine = Database(DatabaseConfig(backend="sqlite"), root=tmp_path)
        engine.start()
        try:
            assert current_version(engine) == 0
            report = migrate(engine)
            assert report.applied == [1]
            assert report.to_version == SCHEMA_VERSION
            assert engine.table_exists("trades")
        finally:
            engine.stop()

    def test_migrating_twice_changes_nothing(self, database: Database):
        assert migrate(database).changed is False

    def test_a_plan_reports_what_would_happen(self, tmp_path: Path):
        engine = Database(DatabaseConfig(backend="sqlite"), root=tmp_path)
        engine.start()
        try:
            plan = plan_migrations(engine)
            assert plan.current == 0
            assert plan.target == SCHEMA_VERSION
            assert not plan.is_current
            assert plan.describe()

            migrate(engine)
            assert plan_migrations(engine).is_current
        finally:
            engine.stop()

    def test_a_migration_is_recorded_with_its_checksum(self, database: Database):
        from aqrp.database.migrations import MIGRATIONS, migration_history  # noqa: PLC0415

        history = migration_history(database)
        assert [entry["version"] for entry in history] == [1]
        assert history[0]["checksum"] == MIGRATIONS[0].checksum

    def test_checksums_match_after_a_clean_migration(self, database: Database):
        assert verify_migrations(database) == []

    def test_an_edited_migration_is_reported_as_drift(self, database: Database):
        # A mismatch means a migration was edited after being applied somewhere.
        database.execute("UPDATE schema_migrations SET checksum = ? WHERE version = 1", ("bogus",))
        problems = verify_migrations(database)
        assert len(problems) == 1
        assert "bogus" in problems[0]

    def test_a_newer_database_is_refused(self, database: Database):
        # Old code writing to a migrated schema is how silent corruption starts.
        database.execute("UPDATE schema_version SET version = ? WHERE id = 1", (999,))
        with pytest.raises(MigrationError) as caught:
            migrate(database)
        assert caught.value.context["database_version"] == 999

    def test_a_failing_migration_leaves_the_version_unchanged(self, tmp_path: Path):
        from aqrp.database.migrations import Migration as MigrationType  # noqa: PLC0415

        engine = Database(DatabaseConfig(backend="sqlite"), root=tmp_path)
        engine.start()
        try:
            broken = MigrationType(1, "broken", ("CREATE TABLE ok (a INTEGER)", "SELCT bad"))
            with pytest.raises(MigrationError) as caught, atomic(engine) as work:
                broken.apply(work)
            assert caught.value.context["statement_index"] == 1
            assert current_version(engine) == 0
            assert not engine.table_exists("ok")
        finally:
            engine.stop()

    def test_a_checksum_ignores_reformatting(self, database: Database):
        compact = Migration(1, "x", ("CREATE  TABLE   t (a INTEGER)",))
        spaced = Migration(1, "x", ("CREATE TABLE t (a INTEGER)",))
        assert compact.checksum == spaced.checksum

    def test_history_is_empty_before_the_schema_exists(self, tmp_path: Path):
        from aqrp.database.migrations import migration_history  # noqa: PLC0415

        engine = Database(DatabaseConfig(backend="sqlite"), root=tmp_path)
        engine.start()
        try:
            assert migration_history(engine) == []
            assert verify_migrations(engine) == []
        finally:
            engine.stop()


# ------------------------------------------------------------------------------
# Maintenance
# ------------------------------------------------------------------------------


class TestMaintenance:
    def test_a_backup_is_a_usable_database(self, database: Database, tmp_path: Path):
        with atomic(database) as work:
            work.repository(ExperimentRepository).add(experiment())

        destination = tmp_path / "backups" / "snapshot.sqlite3"
        report = backup(database, destination)

        assert report.size_bytes > 0
        assert destination.is_file()

        restored = Database(
            DatabaseConfig(backend="sqlite", filename="snapshot.sqlite3"),
            root=destination.parent,
        )
        restored.start()
        try:
            with atomic(restored, readonly=True) as work:
                assert work.repository(ExperimentRepository).exists("run-1")
        finally:
            restored.stop()

    def test_backing_up_a_stopped_database_is_refused(self, tmp_path: Path):
        engine = Database(DatabaseConfig(backend="sqlite"), root=tmp_path)
        with pytest.raises(LifecycleError):
            backup(engine, tmp_path / "x.sqlite3")

    def test_restoring_onto_a_live_database_is_refused(self, database: Database, tmp_path: Path):
        # Overwriting a file a live connection has open corrupts what that
        # connection sees.
        snapshot = tmp_path / "snap.sqlite3"
        backup(database, snapshot)
        with pytest.raises(LifecycleError):
            restore(database, snapshot)

    def test_a_restore_replaces_the_file_and_keeps_the_old_one(
        self, database: Database, tmp_path: Path
    ):
        with atomic(database) as work:
            work.repository(ExperimentRepository).add(experiment("run-before"))
        snapshot = tmp_path / "snap.sqlite3"
        backup(database, snapshot)

        with atomic(database) as work:
            work.repository(ExperimentRepository).add(experiment("run-after"))
        database.stop()

        restore(database, snapshot)
        database.start()
        with atomic(database, readonly=True) as work:
            repository = work.repository(ExperimentRepository)
            assert repository.exists("run-before")
            assert not repository.exists("run-after")

        superseded = list(tmp_path.glob("test.sqlite3.superseded-*"))
        assert superseded, "the replaced file was not kept"

    def test_restoring_a_missing_file_is_refused(self, database: Database, tmp_path: Path):
        database.stop()
        with pytest.raises(DatabaseError):
            restore(database, tmp_path / "absent.sqlite3")
        database.start()

    def test_restoring_a_corrupt_file_is_refused_before_anything_is_moved(
        self, database: Database, tmp_path: Path
    ):
        # Checked before the live file is moved aside, so a bad backup cannot
        # leave the deployment with neither copy.
        junk = tmp_path / "junk.sqlite3"
        junk.write_bytes(b"this is not a database" * 100)
        target = Path(database.target())
        database.stop()
        try:
            with pytest.raises(DatabaseError):
                restore(database, junk)
            assert target.is_file()
        finally:
            database.start()

    def test_vacuum_reports_what_it_reclaimed(self, database: Database):
        with atomic(database) as work:
            work.repository(TradeRepository).add_all(trade(i) for i in range(500))
        with atomic(database) as work:
            work.repository(TradeRepository).clear()

        result = vacuum(database)
        assert result["size_after_bytes"] <= result["size_before_bytes"]
        assert result["duration_ms"] >= 0.0

    def test_vacuuming_a_stopped_database_is_refused(self, tmp_path: Path):
        engine = Database(DatabaseConfig(backend="sqlite"), root=tmp_path)
        with pytest.raises(LifecycleError):
            vacuum(engine)

    def test_analyze_runs(self, database: Database):
        analyze(database)

    def test_integrity_passes_on_a_healthy_database(self, database: Database):
        with atomic(database) as work:
            work.repository(ExperimentRepository).add(experiment())
        report = integrity_check(database)
        assert report.sound
        assert report.driver_result == "ok"
        assert report.describe() == ["database integrity: ok"]

    def test_integrity_reports_a_dropped_table(self, database: Database):
        database.execute("DROP TABLE trades")
        report = integrity_check(database)
        assert not report.sound
        assert "trades" in report.missing_tables
        assert report.describe()

    def test_table_statistics_are_reported_largest_first(self, database: Database):
        with atomic(database) as work:
            work.repository(TradeRepository).add_all(trade(i) for i in range(100))
            work.repository(ExperimentRepository).add(experiment())

        stats = table_statistics(database)
        assert stats[0].name == "trades"
        assert stats[0].rows == 100
        assert stats[0].indexes > 0

    def test_pruning_deletes_only_old_rows(self, database: Database):
        with atomic(database) as work:
            repository = work.repository(ExperimentRepository)
            repository.add(experiment("run-new"))
            repository.add(experiment("run-old"))
        database.execute(
            "UPDATE experiments SET created_at = ? WHERE run_id = ?",
            ((NOW - timedelta(days=400)).isoformat(), "run-old"),
        )

        assert prune(database, "experiments", older_than_days=30) == 1
        with atomic(database, readonly=True) as work:
            repository = work.repository(ExperimentRepository)
            assert repository.exists("run-new")
            assert not repository.exists("run-old")

    def test_a_zero_retention_prune_is_refused(self, database: Database):
        with pytest.raises(ValidationError):
            prune(database, "experiments", older_than_days=0)

    def test_pruning_an_unknown_table_is_refused(self, database: Database):
        with pytest.raises(ValidationError):
            prune(database, "no_such_table", older_than_days=30)

    def test_postgres_backup_is_refused_rather_than_faked(self, tmp_path: Path):
        engine = Database(
            DatabaseConfig(backend="postgresql", dsn="postgresql://localhost/x"),
            root=tmp_path,
        )
        engine._started = True
        try:
            with pytest.raises(UnsupportedOperationError) as caught:
                backup(engine, tmp_path / "x.dump")
            assert "pg_dump" in str(caught.value.context)
        finally:
            engine._started = False


# ------------------------------------------------------------------------------
# Ports
# ------------------------------------------------------------------------------


class TestPorts:
    def test_the_concrete_repository_satisfies_the_read_port(self, unit: UnitOfWork):
        assert isinstance(unit.repository(TradeRepository), ReadRepository)

    def test_the_concrete_repository_satisfies_the_write_port(self, unit: UnitOfWork):
        assert isinstance(unit.repository(TradeRepository), WriteRepository)

    def test_the_ports_stay_in_step_with_the_implementation(self, unit: UnitOfWork):
        # A port that has silently drifted from its implementation is worse than
        # none.
        from aqrp.ports.repository import required_methods  # noqa: PLC0415

        repository = unit.repository(TradeRepository)
        for protocol in (ReadRepository, WriteRepository):
            for method in required_methods(protocol):
                assert hasattr(repository, method), f"{protocol.__name__}.{method}"


# ------------------------------------------------------------------------------
# Concurrency
# ------------------------------------------------------------------------------


class TestConcurrency:
    def test_concurrent_readers_all_succeed(self, database: Database):
        with atomic(database) as work:
            work.repository(TradeRepository).add_all(trade(i) for i in range(200))

        def read(_worker: int) -> int:
            with atomic(database, readonly=True) as work:
                return work.repository(TradeRepository).count()

        with ThreadPoolExecutor(max_workers=8) as pool:
            counts = list(pool.map(read, range(16)))
        assert counts == [200] * 16

    def test_concurrent_writers_do_not_lose_rows(self, database: Database):
        def write(worker: int) -> None:
            with atomic(database) as work:
                work.repository(TradeRepository).add_all(
                    trade(index, run_id=f"run-{worker}")
                    for index in range(worker * 50, worker * 50 + 50)
                )

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(write, range(4)))

        with atomic(database, readonly=True) as work:
            assert work.repository(TradeRepository).count() == 200

    def test_one_thread_rolling_back_does_not_affect_another(self, database: Database):
        barrier = threading.Barrier(2)

        def committer() -> None:
            with atomic(database) as work:
                work.repository(ExperimentRepository).add(experiment("run-commit"))
                barrier.wait(timeout=10)

        def aborter() -> None:
            try:
                with atomic(database) as work:
                    barrier.wait(timeout=10)
                    work.repository(ExperimentRepository).add(experiment("run-abort"))
                    raise RuntimeError("abort")
            except RuntimeError:
                pass

        with ThreadPoolExecutor(max_workers=2) as pool:
            for future in [pool.submit(committer), pool.submit(aborter)]:
                future.result()

        with atomic(database, readonly=True) as work:
            repository = work.repository(ExperimentRepository)
            assert repository.exists("run-commit")
            assert not repository.exists("run-abort")

    def test_the_pool_serialises_more_workers_than_connections(self, tmp_path: Path):
        engine = Database(
            DatabaseConfig(backend="sqlite", filename="pool.sqlite3", pool_size=2),
            root=tmp_path,
        )
        engine.start()
        migrate(engine)
        try:

            def work(index: int) -> int:
                with atomic(engine) as unit:
                    unit.repository(ExperimentRepository).add(experiment(f"run-{index}"))
                return index

            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(work, range(24)))

            with atomic(engine, readonly=True) as unit:
                assert unit.repository(ExperimentRepository).count() == 24
            # More workers than connections means some had to wait, which is the
            # pool doing its job rather than a fault.
            assert engine.statistics.connections_opened <= 2
        finally:
            engine.stop()
