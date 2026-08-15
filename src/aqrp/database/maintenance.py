"""Database maintenance: backup, restore, vacuum and integrity.

Operations that keep a long-lived store healthy, and that nobody performs until
something has already gone wrong unless the platform makes them routine.

**Backups use the driver's online backup API**, not a file copy. Copying a
SQLite file while a connection is open produces a file that looks fine and is
corrupt: the WAL holds committed pages the main file has not received yet.
``sqlite3.Connection.backup`` takes a consistent snapshot of a live database,
which is the difference between a backup and a hope.

**Restore is refused onto a live database.** Overwriting the file a running
process has open leaves that process reading pages that no longer mean what it
thinks. The engine must be stopped first, and this module checks rather than
trusts.

**Vacuum is not free.** It rewrites the whole file and needs room for a second
copy. It is offered, reported on, and never run automatically on a large
database without the caller asking.
"""

from __future__ import annotations

import shutil
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aqrp.core.errors import (
    DatabaseError,
    LifecycleError,
    PlatformError,
    UnsupportedOperationError,
)
from aqrp.database.migrations import required_tables
from aqrp.database.repositories.registry import ALL_REPOSITORIES
from aqrp.database.session import atomic
from aqrp.observability.logging.adapters import get_database_logger
from aqrp.utils.paths import ensure_directory

if TYPE_CHECKING:
    from aqrp.database.engine import Database
    from aqrp.database.repository import Repository

__all__ = [
    "BackupReport",
    "IntegrityReport",
    "TableStatistics",
    "backup",
    "integrity_check",
    "restore",
    "table_statistics",
    "vacuum",
]

_LOGGER = get_database_logger("maintenance")


@dataclass(frozen=True, slots=True)
class BackupReport:
    """The outcome of a backup.

    Attributes:
        path: Where the backup was written.
        size_bytes: Its size.
        duration_ms: How long it took.
        pages_copied: Pages copied, where the driver reports it.
    """

    path: Path
    size_bytes: int
    duration_ms: float
    pages_copied: int = 0

    def as_dict(self) -> dict[str, Any]:
        """Return the report as a JSON-ready mapping."""
        return {
            "path": str(self.path),
            "size_bytes": self.size_bytes,
            "size_mib": round(self.size_bytes / (1024 * 1024), 3),
            "duration_ms": round(self.duration_ms, 3),
            "pages_copied": self.pages_copied,
        }


@dataclass(frozen=True, slots=True)
class TableStatistics:
    """Row counts and storage for one table.

    Attributes:
        name: Table name.
        rows: Row count.
        indexes: Number of indexes on the table.
    """

    name: str
    rows: int
    indexes: int = 0


@dataclass(slots=True)
class IntegrityReport:
    """The outcome of an integrity check.

    Attributes:
        sound: Whether nothing was wrong.
        driver_result: What the backend's own integrity check said.
        missing_tables: Declared tables absent from the database.
        problems: Problems found by the repositories' own checks.
        duplicates: Duplicated identifiers, keyed by table.
        duration_ms: How long the check took.
    """

    sound: bool = True
    driver_result: str = ""
    missing_tables: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    duplicates: dict[str, int] = field(default_factory=dict)
    duration_ms: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        """Return the report as a JSON-ready mapping."""
        return {
            "sound": self.sound,
            "driver_result": self.driver_result,
            "missing_tables": list(self.missing_tables),
            "problems": list(self.problems),
            "duplicates": dict(self.duplicates),
            "duration_ms": round(self.duration_ms, 3),
        }

    def describe(self) -> list[str]:
        """Describe the findings for ``aqrp doctor``.

        Returns:
            One line per finding, or a single line saying all is well.
        """
        if self.sound:
            return ["database integrity: ok"]
        lines = [f"database integrity: {self.driver_result or 'problems found'}"]
        lines.extend(f"missing table: {name}" for name in self.missing_tables)
        lines.extend(self.problems)
        lines.extend(
            f"{table}: {count} duplicate group(s)" for table, count in self.duplicates.items()
        )
        return lines


def backup(database: Database, destination: Path | str) -> BackupReport:
    """Take a consistent snapshot of the database.

    Args:
        database: The engine, which must be started.
        destination: Where to write the backup. Parent directories are created.

    Returns:
        A report of what was written.

    Raises:
        LifecycleError: If the engine is not started.
        UnsupportedOperationError: If the backend has no online backup - which
            today means PostgreSQL, whose backups are ``pg_dump``'s job and not
            something this platform should pretend to own.
        DatabaseError: If the backup fails.

    Example:
        >>> import tempfile
        >>> from pathlib import Path
        >>> from aqrp.config.models import DatabaseConfig
        >>> from aqrp.database.engine import Database
        >>> from aqrp.database.migrations import migrate
        >>> database = Database(DatabaseConfig(backend="memory"))
        >>> database.start()
        >>> _ = migrate(database)
        >>> with tempfile.TemporaryDirectory() as tmp:
        ...     report = backup(database, Path(tmp) / "snapshot.sqlite3")
        ...     report.size_bytes > 0
        True
        >>> database.stop()
    """
    if not database.started:
        message = "cannot back up a database that has not been started"
        raise LifecycleError(message, context={"backend": database.backend})

    if database.dialect.name != "sqlite":
        message = "online backup is only supported for sqlite"
        raise UnsupportedOperationError(
            message,
            context={"backend": database.backend, "use": "pg_dump for postgresql"},
        )

    target = Path(destination)
    ensure_directory(target.parent)
    started = time.perf_counter()
    copied = 0

    def progress(_status: int, remaining: int, total: int) -> None:
        nonlocal copied
        copied = total - remaining

    try:
        with database.connection() as pooled:
            snapshot = sqlite3.connect(str(target))
            try:
                pooled.raw.backup(snapshot, pages=1000, progress=progress)
            finally:
                snapshot.close()
    except sqlite3.Error as error:
        message = "database backup failed"
        raise DatabaseError(message, context={"destination": str(target)}) from error

    report = BackupReport(
        path=target,
        size_bytes=target.stat().st_size,
        duration_ms=(time.perf_counter() - started) * 1000.0,
        pages_copied=copied,
    )
    _LOGGER.info("database backed up", extra=report.as_dict())
    return report


def restore(database: Database, source: Path | str) -> Path:
    """Replace the database file with a backup.

    Args:
        database: The engine, which must be *stopped*.
        source: The backup to restore.

    Returns:
        The path now holding the restored data.

    Raises:
        LifecycleError: If the engine is still started. Overwriting a file a
            live connection has open corrupts what that connection sees, so
            this is checked rather than documented and hoped for.
        UnsupportedOperationError: If the backend is not file-based.
        DatabaseError: If the backup is missing or unreadable.

    The existing file is moved aside rather than deleted, to a sibling with a
    ``.superseded-<timestamp>`` suffix. A restore is performed under pressure
    and occasionally from the wrong snapshot; keeping the old file makes that
    survivable.
    """
    if database.started:
        message = "stop the database before restoring"
        raise LifecycleError(message, context={"backend": database.backend})
    if database.backend != "sqlite":
        message = "restore is only supported for the sqlite backend"
        raise UnsupportedOperationError(message, context={"backend": database.backend})

    origin = Path(source)
    if not origin.is_file():
        message = "backup file not found"
        raise DatabaseError(message, context={"source": str(origin)})

    _verify_snapshot(origin)

    target = Path(database.target())
    if target.exists():
        stamp = datetime.now(tz=UTC).strftime("%Y%m%dt%H%M%S")
        target.replace(target.with_suffix(f"{target.suffix}.superseded-{stamp}"))

    ensure_directory(target.parent)
    shutil.copy2(origin, target)
    _LOGGER.info("database restored", extra={"source": str(origin), "target": str(target)})
    return target


def _verify_snapshot(path: Path) -> None:
    """Check that a file is a usable SQLite database before restoring it.

    Args:
        path: The candidate backup.

    Raises:
        DatabaseError: If the file is not a readable database. Checked before
            the live file is moved aside, so a bad backup cannot leave the
            deployment with neither copy.
    """
    # `connect` on a non-database file succeeds: SQLite reads no header until a
    # statement runs, so the open and the first statement have to be guarded
    # together. Guarding only the open is how a junk file passes verification
    # and the live database gets moved aside anyway.
    connection: sqlite3.Connection | None = None
    try:
        connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        result = connection.execute("PRAGMA quick_check").fetchone()
    except sqlite3.Error as error:
        message = "backup file is not a readable database"
        raise DatabaseError(message, context={"source": str(path)}) from error
    finally:
        if connection is not None:
            connection.close()

    if result is None or result[0] != "ok":
        message = "backup file failed its integrity check"
        raise DatabaseError(
            message, context={"source": str(path), "result": result[0] if result else None}
        )


def vacuum(database: Database) -> dict[str, Any]:
    """Rebuild the database, reclaiming space and defragmenting.

    Args:
        database: The engine, which must be started.

    Returns:
        Sizes before and after, and how long it took.

    Raises:
        LifecycleError: If the engine is not started.
        DatabaseError: If the vacuum fails.

    Not cheap: the whole file is rewritten and, on SQLite, a second copy exists
    on disk while it runs. Called from the maintenance command, deliberately,
    rather than on a timer.

    ``VACUUM`` cannot run inside a transaction, so this deliberately does not
    use a unit of work.
    """
    if not database.started:
        message = "cannot vacuum a database that has not been started"
        raise LifecycleError(message, context={"backend": database.backend})

    before = _file_size(database)
    started = time.perf_counter()
    database.execute("VACUUM")
    elapsed = (time.perf_counter() - started) * 1000.0
    after = _file_size(database)

    result = {
        "size_before_bytes": before,
        "size_after_bytes": after,
        "reclaimed_bytes": max(0, before - after),
        "duration_ms": round(elapsed, 3),
    }
    _LOGGER.info("database vacuumed", extra=result)
    return result


def analyze(database: Database) -> None:
    """Refresh the query planner's statistics.

    Args:
        database: The engine.

    Raises:
        DatabaseError: If the statement fails.

    Cheap, unlike :func:`vacuum`, and worth running after a bulk load: a
    planner working from statistics gathered when the trades table was empty
    will choose a table scan over an index on a table with ten million rows.
    """
    database.execute("ANALYZE")
    _LOGGER.debug("query planner statistics refreshed")


def integrity_check(database: Database) -> IntegrityReport:
    """Check the database against the backend's rules and the platform's.

    Args:
        database: The engine.

    Returns:
        A report. Never raises for a *finding* - a corrupt database is exactly
        when a diagnostic must still produce output - though it will propagate
        a failure to connect at all.

    Three layers are checked: the backend's own page-level integrity, the
    presence of every declared table, and each repository's invariants
    (duplicated identifiers, nulls in non-nullable columns).
    """
    started = time.perf_counter()
    report = IntegrityReport()

    if database.dialect.name == "sqlite":
        result = database.fetch_value("PRAGMA integrity_check")
        report.driver_result = str(result) if result is not None else "unknown"
        if report.driver_result != "ok":
            report.sound = False
    else:  # pragma: no cover - requires a live postgresql connection
        report.driver_result = "not applicable"

    for name in required_tables():
        if not database.table_exists(name):
            report.missing_tables.append(name)
            report.sound = False

    if not report.missing_tables:
        # Each repository is swept independently and its failures are recorded
        # rather than raised. On a corrupt database a read *is* the thing that
        # fails, and a diagnostic that dies on the first unreadable table
        # reports nothing about the twelve that follow - which is precisely when
        # an operator needs the full picture.
        try:
            with atomic(database, readonly=True) as unit:
                for repository_type in ALL_REPOSITORIES:
                    _sweep(unit.repository(repository_type), report)
        except Exception as error:  # noqa: BLE001 - see above
            report.sound = False
            report.problems.append(f"integrity sweep could not complete: {error}")

    report.duration_ms = (time.perf_counter() - started) * 1000.0
    if not report.sound:
        _LOGGER.error("database integrity check failed", extra=report.as_dict())
    return report


def _sweep(repository: Repository, report: IntegrityReport) -> None:
    """Check one repository's invariants, recording rather than raising.

    Args:
        repository: The repository to check.
        report: The report to accumulate findings into.

    A read that fails is itself a finding - "this table could not be read" is
    exactly what an operator with a corrupt file needs to be told, and it must
    not prevent the remaining tables from being checked.
    """
    try:
        problems = repository.verify()
        duplicated = repository.duplicates()
    except PlatformError as error:
        report.sound = False
        report.problems.append(f"{repository.name}: unreadable ({error})")
        return

    if problems:
        report.problems.extend(problems)
        report.sound = False
    if duplicated:
        report.duplicates[repository.name] = len(duplicated)


def table_statistics(database: Database) -> list[TableStatistics]:
    """Return row counts for every declared table.

    Args:
        database: The engine.

    Returns:
        One entry per table, largest first. What ``aqrp doctor`` prints, and
        what tells an operator that the trades table is nine tenths of the
        file.
    """
    from aqrp.database.dialects import quote_identifier  # noqa: PLC0415 - cycle break
    from aqrp.database.schema import ALL_TABLES  # noqa: PLC0415 - cycle break

    entries: list[TableStatistics] = []
    for table in ALL_TABLES:
        if not database.table_exists(table.name):
            continue
        rows = database.fetch_value(f"SELECT COUNT(*) FROM {quote_identifier(table.name)}")
        entries.append(
            TableStatistics(
                name=table.name,
                rows=int(rows or 0),
                indexes=len(table.all_indexes()),
            )
        )
    return sorted(entries, key=lambda entry: entry.rows, reverse=True)


def prune(database: Database, table: str, *, older_than_days: int) -> int:
    """Delete rows older than a retention window.

    Args:
        database: The engine.
        table: Which table to prune.
        older_than_days: Rows created before this many days ago are deleted.

    Returns:
        Rows deleted.

    Raises:
        ValidationError: If the table is unknown or has no ``created_at``, or
            if the window is not positive. A window of zero would delete
            everything, which is :meth:`Repository.clear`'s job and should read
            as such at the call site.
    """
    from datetime import timedelta  # noqa: PLC0415 - only this function needs it

    from aqrp.core.errors import ValidationError  # noqa: PLC0415 - error path
    from aqrp.database.query import Operator, Query  # noqa: PLC0415 - cycle break
    from aqrp.database.repositories.registry import repository_for  # noqa: PLC0415 - cycle break
    from aqrp.database.schema import table_for  # noqa: PLC0415 - cycle break

    if older_than_days < 1:
        message = "prune requires a positive retention window"
        raise ValidationError(message, context={"older_than_days": older_than_days})

    declaration = table_for(table)
    if not declaration.has_column("created_at"):
        message = "table cannot be pruned by age"
        raise ValidationError(message, context={"table": table})

    cutoff = datetime.now(tz=UTC) - timedelta(days=older_than_days)
    with atomic(database) as unit:
        repository = unit.repository(repository_for(table))
        deleted = repository.remove_where(Query().where("created_at", Operator.LT, value=cutoff))

    _LOGGER.info(
        "pruned old rows",
        extra={"table": table, "deleted": deleted, "older_than_days": older_than_days},
    )
    return deleted


def _file_size(database: Database) -> int:
    """Return the size of the database file, where there is one.

    Args:
        database: The engine.

    Returns:
        Size in bytes, or ``0`` for an in-memory or server backend.
    """
    if database.backend != "sqlite":
        return 0
    path = Path(database.target())
    return path.stat().st_size if path.is_file() else 0
