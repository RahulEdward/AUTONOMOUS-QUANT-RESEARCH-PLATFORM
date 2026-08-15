"""Schema migrations and versioning.

A research platform's database outlives its code. Runs recorded a year ago must
still be readable by today's build, and today's build must be able to bring an
old database forward without a human editing SQL by hand. That is what this
module does.

The model is deliberately plain:

* migrations are numbered from 1 and applied in order;
* each is recorded in ``schema_migrations`` with a checksum of its statements;
* the current version is kept in a single-row ``schema_version`` table;
* the whole run is one transaction, so a failure halfway leaves the database at
  the version it started from rather than somewhere in between.

**Checksums.** A migration's statements are hashed when it is applied. On every
later start-up the recorded checksum is compared against the code. A mismatch
means a migration was edited after being applied somewhere - the single most
common way a team's databases silently diverge - and it is reported rather than
ignored.

**Refusing to run backwards.** If the database's version is *higher* than the
code understands, the platform refuses to open it. Old code writing to a
migrated schema is how silent corruption starts: the writes succeed, the new
columns stay null, and nothing notices for weeks.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final

from aqrp.core.errors import MigrationError
from aqrp.database.schema import (
    ALL_TABLES,
    MIGRATIONS_TABLE,
    SCHEMA_VERSION,
    SCHEMA_VERSION_TABLE,
)
from aqrp.database.session import atomic
from aqrp.observability.logging.adapters import get_database_logger
from aqrp.utils.hashing import hash_text

if TYPE_CHECKING:
    from collections.abc import Sequence

    from aqrp.database.engine import Database
    from aqrp.database.session import UnitOfWork

__all__ = [
    "MIGRATIONS",
    "Migration",
    "MigrationPlan",
    "MigrationReport",
    "current_version",
    "migrate",
    "plan_migrations",
    "verify_migrations",
]

_LOGGER = get_database_logger("migrations")


@dataclass(frozen=True, slots=True)
class Migration:
    """One numbered schema change.

    Attributes:
        version: The version this migration produces. Sequential from 1.
        name: A short description, recorded in ``schema_migrations``.
        statements: DDL and DML, applied in order inside one transaction.

    Example:
        >>> migration = Migration(1, "initial", ("CREATE TABLE x (a INTEGER)",))
        >>> len(migration.checksum)
        16
    """

    version: int
    name: str
    statements: tuple[str, ...]

    @property
    def checksum(self) -> str:
        """Return a stable hash of this migration's statements.

        Returns:
            A short hex digest. Whitespace is normalised first, so reformatting
            a statement does not read as a content change - the checksum is
            meant to catch edits to what a migration *does*, not to how it is
            laid out.
        """
        normalised = "\n".join(" ".join(statement.split()) for statement in self.statements)
        return hash_text(normalised)[:16]

    def apply(self, unit: UnitOfWork) -> None:
        """Run every statement in this migration.

        Args:
            unit: The unit of work; the caller owns the transaction, so a
                failure part-way rolls the whole migration back.

        Raises:
            MigrationError: If a statement fails. The statement that failed is
                named, because a migration error that says only "syntax error"
                is unactionable when the migration has thirty statements.
        """
        for index, statement in enumerate(self.statements):
            try:
                unit.execute(statement)
            except Exception as error:
                message = "migration statement failed"
                raise MigrationError(
                    message,
                    context={
                        "version": self.version,
                        "name": self.name,
                        "statement_index": index,
                        "statement": " ".join(statement.split())[:200],
                    },
                ) from error


@dataclass(frozen=True, slots=True)
class MigrationPlan:
    """What :func:`migrate` would do.

    Attributes:
        current: The version the database is at now, or ``0`` when empty.
        target: The version the code understands.
        pending: Migrations that would be applied, in order.
        drift: Migrations whose recorded checksum disagrees with the code.

    Example:
        >>> plan = MigrationPlan(current=0, target=1, pending=(), drift=())
        >>> plan.is_current
        False
    """

    current: int
    target: int
    pending: tuple[Migration, ...]
    drift: tuple[str, ...] = ()

    @property
    def is_current(self) -> bool:
        """Return whether the database is already at the target version."""
        return self.current == self.target and not self.pending

    @property
    def is_ahead(self) -> bool:
        """Return whether the database is newer than this code understands."""
        return self.current > self.target

    def describe(self) -> list[str]:
        """Describe the plan for ``aqrp doctor``.

        Returns:
            One line per fact worth reporting.
        """
        lines = [f"schema version {self.current} -> {self.target}"]
        lines.extend(f"pending: {m.version} {m.name}" for m in self.pending)
        lines.extend(f"drift: {detail}" for detail in self.drift)
        return lines


@dataclass(slots=True)
class MigrationReport:
    """The outcome of a migration run.

    Attributes:
        applied: Versions applied, in order.
        from_version: The version before the run.
        to_version: The version after it.
        duration_ms: Total wall time.
        created_tables: Tables created during the run.
    """

    applied: list[int] = field(default_factory=list)
    from_version: int = 0
    to_version: int = 0
    duration_ms: float = 0.0
    created_tables: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        """Return whether the run changed anything."""
        return bool(self.applied)

    def as_dict(self) -> dict[str, object]:
        """Return the report as a JSON-ready mapping."""
        return {
            "applied": list(self.applied),
            "from_version": self.from_version,
            "to_version": self.to_version,
            "duration_ms": round(self.duration_ms, 3),
            "created_tables": list(self.created_tables),
        }


def _initial_statements() -> tuple[str, ...]:
    """Build the statements that create the schema from nothing.

    Returns:
        Every ``CREATE TABLE`` and ``CREATE INDEX``, in table order.

    Generated from the table declarations rather than written out as SQL text,
    so a column added to :mod:`aqrp.database.schema` cannot be forgotten here -
    the two would drift the first time someone edited one and not the other.
    """
    from aqrp.database.dialects import SqliteDialect  # noqa: PLC0415 - see below

    # The initial migration is generated per-dialect at apply time; SQLite is
    # used here only so that `Migration.checksum` is stable and comparable
    # across processes. `migrate` regenerates the statements for the dialect in
    # use before applying them.
    dialect = SqliteDialect()
    statements: list[str] = []
    for table in ALL_TABLES:
        statements.append(dialect.create_table(table))
        statements.extend(dialect.create_indexes(table))
    return tuple(statements)


#: Every migration, in order. Version 1 creates the schema; later versions will
#: append. Migrations are never edited after release - see the module docstring
#: on checksums - so a change to an existing table means a new entry here.
MIGRATIONS: Final[tuple[Migration, ...]] = (
    Migration(
        version=1,
        name="initial schema",
        statements=_initial_statements(),
    ),
)


def current_version(database: Database) -> int:
    """Return the version recorded in the database.

    Args:
        database: The engine.

    Returns:
        The version, or ``0`` when the schema has not been created. ``0`` is
        the honest answer for an empty database rather than an error, because
        an empty database is the normal state before the first run.
    """
    version = database.schema_version()
    return int(version) if version is not None else 0


def plan_migrations(database: Database) -> MigrationPlan:
    """Work out what needs applying, without applying it.

    Args:
        database: The engine.

    Returns:
        The plan, including any checksum drift found.
    """
    current = current_version(database)
    pending = tuple(m for m in MIGRATIONS if m.version > current)
    return MigrationPlan(
        current=current,
        target=SCHEMA_VERSION,
        pending=pending,
        drift=tuple(verify_migrations(database)),
    )


def verify_migrations(database: Database) -> list[str]:
    """Compare recorded checksums against the code.

    Args:
        database: The engine.

    Returns:
        One sentence per disagreement; empty when everything matches. A
        mismatch means a migration was edited after being applied, which is how
        two deployments end up with schemas that claim the same version and are
        not the same.
    """
    if not database.table_exists(MIGRATIONS_TABLE.name):
        return []

    rows = database.fetch_all("SELECT version, name, checksum FROM schema_migrations")
    recorded = {int(row["version"]): (row["name"], row["checksum"]) for row in rows}

    problems: list[str] = []
    for migration in MIGRATIONS:
        entry = recorded.get(migration.version)
        if entry is None:
            continue
        _name, checksum = entry
        if checksum != migration.checksum:
            problems.append(
                f"migration {migration.version} ({migration.name}) was applied with "
                f"checksum {checksum} but the code now has {migration.checksum}"
            )
    return problems


def migrate(database: Database, *, target: int | None = None) -> MigrationReport:
    """Bring the database up to the required schema version.

    Idempotent: running it against an already-current database does nothing and
    reports that it did nothing. Safe to call on every start-up, which is how
    it is meant to be used.

    Args:
        database: The engine.
        target: Stop at this version instead of the latest. For tests that
            need to observe an intermediate schema.

    Returns:
        A report of what was applied.

    Raises:
        MigrationError: If the database is newer than this code understands, or
            if a migration fails. The whole run is one transaction, so a
            failure leaves the database at the version it started from.

    Example:
        >>> from aqrp.config.models import DatabaseConfig
        >>> from aqrp.database.engine import Database
        >>> database = Database(DatabaseConfig(backend="memory"))
        >>> database.start()
        >>> report = migrate(database)
        >>> report.to_version
        1
        >>> migrate(database).changed
        False
        >>> database.stop()
    """
    ceiling = SCHEMA_VERSION if target is None else target
    started = time.perf_counter()
    current = current_version(database)

    if current > SCHEMA_VERSION:
        message = "database schema is newer than this build understands"
        raise MigrationError(
            message,
            context={
                "database_version": current,
                "code_version": SCHEMA_VERSION,
                "action": "upgrade the platform, or restore an older snapshot",
            },
        )

    pending = [m for m in MIGRATIONS if current < m.version <= ceiling]
    report = MigrationReport(from_version=current, to_version=current)

    if not pending:
        report.duration_ms = (time.perf_counter() - started) * 1000.0
        return report

    _LOGGER.info(
        "applying migrations",
        extra={"from_version": current, "to_version": ceiling, "count": len(pending)},
    )

    with atomic(database) as unit:
        for migration in pending:
            migration_started = time.perf_counter()
            statements = (
                _dialect_statements(database) if migration.version == 1 else migration.statements
            )
            Migration(migration.version, migration.name, statements).apply(unit)
            _record(unit, migration, (time.perf_counter() - migration_started) * 1000.0)
            report.applied.append(migration.version)
            report.to_version = migration.version

        _set_version(unit, report.to_version, pending[-1].name)

    report.created_tables = [table.name for table in ALL_TABLES] if current == 0 else []
    report.duration_ms = (time.perf_counter() - started) * 1000.0

    _LOGGER.info(
        "migrations applied",
        extra={
            "applied": report.applied,
            "to_version": report.to_version,
            "duration_ms": round(report.duration_ms, 3),
        },
    )
    return report


def _dialect_statements(database: Database) -> tuple[str, ...]:
    """Generate the initial schema for the dialect actually in use.

    Args:
        database: The engine.

    Returns:
        The ``CREATE TABLE`` and ``CREATE INDEX`` statements.

    The checksum recorded for migration 1 is computed from the SQLite rendering
    so that it is comparable across backends; what is *applied* is the correct
    SQL for whichever backend is connected.
    """
    dialect = database.dialect
    statements: list[str] = []
    for table in ALL_TABLES:
        statements.append(dialect.create_table(table))
        statements.extend(dialect.create_indexes(table))
    return tuple(statements)


def _record(unit: UnitOfWork, migration: Migration, duration_ms: float) -> None:
    """Record an applied migration.

    Args:
        unit: The unit of work.
        migration: The migration applied.
        duration_ms: How long it took.
    """
    placeholder = unit.database.dialect.parameters(5)
    unit.execute(
        f"INSERT INTO schema_migrations (version, name, applied_at, checksum, duration_ms) "
        f"VALUES ({placeholder})",
        (
            migration.version,
            migration.name,
            datetime.now(tz=UTC).isoformat(),
            migration.checksum,
            round(duration_ms, 3),
        ),
    )


def _set_version(unit: UnitOfWork, version: int, description: str) -> None:
    """Write the single-row schema version.

    Args:
        unit: The unit of work.
        version: The version now in effect.
        description: What produced it.
    """
    dialect = unit.database.dialect
    statement = dialect.upsert(
        SCHEMA_VERSION_TABLE,
        ("id", "version", "applied_at", "description"),
        ("id",),
    )
    unit.execute(statement, (1, version, datetime.now(tz=UTC).isoformat(), description))


def migration_history(database: Database) -> list[dict[str, object]]:
    """Return every migration recorded in the database.

    Args:
        database: The engine.

    Returns:
        One mapping per applied migration, oldest first; empty when the schema
        has not been created.
    """
    if not database.table_exists(MIGRATIONS_TABLE.name):
        return []
    rows = database.fetch_all(
        "SELECT version, name, applied_at, checksum, duration_ms "
        "FROM schema_migrations ORDER BY version"
    )
    return [
        {
            "version": int(row["version"]),
            "name": row["name"],
            "applied_at": row["applied_at"],
            "checksum": row["checksum"],
            "duration_ms": row["duration_ms"],
        }
        for row in rows
    ]


def required_tables() -> Sequence[str]:
    """Return the tables the schema must contain.

    Returns:
        Every declared table name, used by the integrity check to notice a
        table that was dropped outside the platform.
    """
    return tuple(table.name for table in ALL_TABLES)
