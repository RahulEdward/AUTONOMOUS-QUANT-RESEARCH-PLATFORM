"""The database layer.

Persistence for everything the platform learns: experiments, trades, metrics,
validation outcomes, and the knowledge and memory that make an autonomous run
able to build on its own history.

The design in one paragraph: :class:`Database` owns connections, pooling, retry
and statistics; :class:`UnitOfWork` owns transaction boundaries and is the only
place a transaction begins or ends; :class:`Repository` implements every
persistence operation once, and seventeen subclasses declare a table and the few
queries specific to it; :mod:`aqrp.database.dialects` is the only module that
knows SQL differs between backends; and :mod:`aqrp.database.migrations` brings a
database of any age forward to the schema the code expects.

Getting started::

    from aqrp.database import Database, atomic, migrate
    from aqrp.database.repositories import ExperimentRepository

    database = Database(config.database, root=config.paths.database_dir)
    database.start()
    migrate(database)

    with atomic(database) as unit:
        experiments = unit.repository(ExperimentRepository)
        experiments.add({"run_id": "run-1", "name": "momentum", "status": "running"})

Boundary
    Layer: **infrastructure**. Depends on the kernel, utilities, the domain,
    configuration and observability. Nothing in the application layer is
    imported here; dependencies point inward.

Submodules:
    dialects: SQL generation and value adaptation per backend.
    engine: Connections, pooling, execution, health checks, statistics.
    maintenance: Backup, restore, vacuum, integrity, pruning.
    migrations: Schema versioning and forward migration.
    query: Filter, sort, page and search specifications.
    records: Domain model to stored record mapping.
    repositories: The seventeen concrete repositories.
    repository: The generic repository every one of them inherits.
    retry: Transient-failure classification and jittered backoff.
    schema: The table declarations, as data.
    session: Unit of Work and transaction boundaries.
"""

from __future__ import annotations

from aqrp.database.dialects import (
    ColumnType,
    Dialect,
    PostgresDialect,
    SqliteDialect,
    dialect_for,
)
from aqrp.database.engine import Database, DatabaseStatistics, HealthReport
from aqrp.database.maintenance import (
    BackupReport,
    IntegrityReport,
    backup,
    integrity_check,
    restore,
    table_statistics,
    vacuum,
)
from aqrp.database.migrations import (
    MIGRATIONS,
    Migration,
    MigrationPlan,
    MigrationReport,
    current_version,
    migrate,
    plan_migrations,
    verify_migrations,
)
from aqrp.database.query import Direction, Filter, Operator, Query, SortKey
from aqrp.database.records import model_to_record, record_to_model
from aqrp.database.repositories import ALL_REPOSITORIES, repository_for
from aqrp.database.repository import Page, Record, Repository
from aqrp.database.retry import RetryPolicy, is_transient
from aqrp.database.schema import ALL_TABLES, SCHEMA_VERSION, Column, Index, Table, table_for
from aqrp.database.session import UnitOfWork, atomic, transactional

__all__ = [
    "ALL_REPOSITORIES",
    "ALL_TABLES",
    "MIGRATIONS",
    "SCHEMA_VERSION",
    "BackupReport",
    "Column",
    "ColumnType",
    "Database",
    "DatabaseStatistics",
    "Dialect",
    "Direction",
    "Filter",
    "HealthReport",
    "Index",
    "IntegrityReport",
    "Migration",
    "MigrationPlan",
    "MigrationReport",
    "Operator",
    "Page",
    "PostgresDialect",
    "Query",
    "Record",
    "Repository",
    "RetryPolicy",
    "SortKey",
    "SqliteDialect",
    "Table",
    "UnitOfWork",
    "atomic",
    "backup",
    "current_version",
    "dialect_for",
    "integrity_check",
    "is_transient",
    "migrate",
    "model_to_record",
    "plan_migrations",
    "record_to_model",
    "repository_for",
    "restore",
    "table_for",
    "table_statistics",
    "transactional",
    "vacuum",
    "verify_migrations",
]
