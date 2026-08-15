"""The database engine: connections, pooling, execution and statistics.

One :class:`Database` per process. It owns the connection pool, wraps every
driver exception in the platform's taxonomy, applies the retry policy, and
counts what it does so ``aqrp doctor`` can answer "is the store healthy?"
without guessing.

**Why a pool for SQLite.** Opening a SQLite connection is cheap but not free -
each one re-runs the pragmas, and the WAL handshake costs a syscall or two. More
importantly, a pool bounds concurrency: with an unbounded number of connections,
sixteen worker threads all attempting to write produce sixteen simultaneous lock
contentions, and the retry policy turns that into a stall. A pool of five turns
it into a queue.

**Checkout, not thread-affinity.** A connection belongs to whichever thread
holds it, for as long as it holds it. Threads borrow and return; they do not own.
That is why the SQLite connection is opened with ``check_same_thread=False`` -
the pool, not SQLite, is what guarantees a connection is used by one thread at a
time.

**Transactions are explicit.** The driver's implicit transaction handling is
turned off (``isolation_level=None``). Nothing here begins or commits a
transaction; :mod:`aqrp.database.session` does, so that there is exactly one
place where transaction boundaries are decided.
"""

from __future__ import annotations

import contextlib
import queue
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aqrp.core.errors import DatabaseError, LifecycleError
from aqrp.core.lifecycle import HealthReport as ComponentHealth, HealthStatus
from aqrp.database.dialects import dialect_for
from aqrp.database.retry import DEFAULT_POLICY, RetryPolicy, describe_error, retry_call
from aqrp.observability.logging.adapters import get_database_logger
from aqrp.observability.logging.levels import TRACE
from aqrp.utils.paths import ensure_directory

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from aqrp.config.models import DatabaseConfig
    from aqrp.database.dialects import Dialect

__all__ = ["Database", "DatabaseStatistics", "HealthReport", "PooledConnection"]

_LOGGER = get_database_logger("engine")

#: Seconds a caller waits for a free connection before giving up. Bounded so a
#: leaked connection surfaces as a clear timeout rather than a hung process.
_CHECKOUT_TIMEOUT = 30.0

#: The sentinel target for an in-memory database. ``shared cache`` so that every
#: pooled connection sees the same database - without it, each connection would
#: get its own empty one, and a repository would appear to lose every write.
_MEMORY_TARGET = "file:aqrp_memory?mode=memory&cache=shared"


@dataclass(slots=True)
class DatabaseStatistics:
    """Counters describing what the engine has done.

    Attributes:
        connections_opened: Connections created since start-up.
        connections_closed: Connections closed.
        checkouts: Times a connection was borrowed from the pool.
        checkout_waits: Times a borrow had to wait because the pool was empty.
            A rising figure means ``pool_size`` is below the concurrency the
            workload actually has.
        statements: Statements executed.
        rows_written: Rows affected by writes.
        rows_read: Rows returned by reads.
        transactions_committed: Committed units of work.
        transactions_rolled_back: Rolled-back units of work.
        retries: Individual retried attempts.
        errors: Failures that reached the caller.
        total_statement_seconds: Cumulative time inside the driver.
    """

    connections_opened: int = 0
    connections_closed: int = 0
    checkouts: int = 0
    checkout_waits: int = 0
    statements: int = 0
    rows_written: int = 0
    rows_read: int = 0
    transactions_committed: int = 0
    transactions_rolled_back: int = 0
    retries: int = 0
    errors: int = 0
    total_statement_seconds: float = 0.0

    @property
    def mean_statement_ms(self) -> float:
        """Return the mean statement duration in milliseconds.

        Returns:
            The mean, or ``0.0`` when nothing has run yet - the honest answer
            rather than a division by zero.
        """
        if self.statements == 0:
            return 0.0
        return (self.total_statement_seconds / self.statements) * 1000.0

    def as_dict(self) -> dict[str, Any]:
        """Return the counters as a JSON-ready mapping.

        Returns:
            Every counter plus the derived mean, rounded for readability.
        """
        return {
            "connections_opened": self.connections_opened,
            "connections_closed": self.connections_closed,
            "checkouts": self.checkouts,
            "checkout_waits": self.checkout_waits,
            "statements": self.statements,
            "rows_written": self.rows_written,
            "rows_read": self.rows_read,
            "transactions_committed": self.transactions_committed,
            "transactions_rolled_back": self.transactions_rolled_back,
            "retries": self.retries,
            "errors": self.errors,
            "mean_statement_ms": round(self.mean_statement_ms, 4),
        }


@dataclass(frozen=True, slots=True)
class HealthReport:
    """The outcome of a health check.

    Attributes:
        healthy: Whether the store answered correctly.
        backend: The configured backend.
        target: The file or DSN, with any password redacted.
        schema_version: The version recorded in the database, or ``None``.
        latency_ms: Round-trip time of the probe statement.
        pool_size: Configured maximum connections.
        pool_available: Connections currently idle in the pool.
        detail: Failure description when ``healthy`` is ``False``.
    """

    healthy: bool
    backend: str
    target: str
    schema_version: int | None = None
    latency_ms: float = 0.0
    pool_size: int = 0
    pool_available: int = 0
    detail: str = ""

    def as_dict(self) -> dict[str, Any]:
        """Return the report as a JSON-ready mapping."""
        return {
            "healthy": self.healthy,
            "backend": self.backend,
            "target": self.target,
            "schema_version": self.schema_version,
            "latency_ms": round(self.latency_ms, 3),
            "pool_size": self.pool_size,
            "pool_available": self.pool_available,
            "detail": self.detail,
        }


@dataclass(slots=True)
class PooledConnection:
    """A connection and the bookkeeping the pool keeps about it.

    Attributes:
        raw: The DB-API connection.
        created_at: When it was opened, as a monotonic reading.
        uses: How many times it has been checked out.
        in_transaction: Whether a unit of work currently owns it. Tracked here
            rather than asked of the driver, because the two supported drivers
            report it differently and one of them not at all.
    """

    raw: Any
    created_at: float = field(default_factory=time.monotonic)
    uses: int = 0
    in_transaction: bool = False


class Database:
    """The platform's connection to its store.

    Constructed once by the composition root and injected. Repositories receive
    it rather than a raw connection, because everything that must happen around
    a statement - retry, timing, error translation, statistics - happens here.

    Args:
        config: The validated database section.
        root: Directory the SQLite file is resolved against.
        retry_policy: How transient failures are retried.

    Example:
        >>> from aqrp.config.models import DatabaseConfig
        >>> database = Database(DatabaseConfig(backend="memory"))
        >>> database.start()
        >>> database.execute("CREATE TABLE t (a INTEGER)")
        0
        >>> database.execute("INSERT INTO t (a) VALUES (?)", (1,))
        1
        >>> database.fetch_one("SELECT a FROM t")["a"]
        1
        >>> database.stop()
    """

    def __init__(
        self,
        config: DatabaseConfig,
        *,
        root: Path | None = None,
        retry_policy: RetryPolicy = DEFAULT_POLICY,
    ) -> None:
        """Initialise the engine. No connection is opened until :meth:`start`."""
        self._config = config
        self._root = Path(root) if root is not None else None
        self._retry_policy = retry_policy
        self._dialect: Dialect = dialect_for(config.backend)
        self._statistics = DatabaseStatistics()
        self._lock = threading.Lock()
        self._pool: queue.LifoQueue[PooledConnection] = queue.LifoQueue(maxsize=config.pool_size)
        self._all: list[PooledConnection] = []
        self._started = False
        # An in-memory database vanishes when its last connection closes. One
        # connection is held open for the engine's lifetime so the pool can
        # open and close others without destroying the data.
        self._memory_anchor: Any = None

    # -- lifecycle -------------------------------------------------------------

    @property
    def dialect(self) -> Dialect:
        """Return the SQL dialect for the configured backend."""
        return self._dialect

    @property
    def backend(self) -> str:
        """Return the configured backend name."""
        return self._config.backend

    @property
    def is_memory(self) -> bool:
        """Return whether this database lives only in memory."""
        return self._config.backend == "memory"

    @property
    def name(self) -> str:
        """Return the lifecycle component name.

        Returns:
            ``"database"``. Satisfies
            :class:`~aqrp.core.lifecycle.Component` so the engine can be
            registered with the lifecycle manager and have its pool opened and
            closed with the application.
        """
        return "database"

    @property
    def started(self) -> bool:
        """Return whether the engine has been started."""
        return self._started

    @property
    def statistics(self) -> DatabaseStatistics:
        """Return the live counters. Mutated as work proceeds."""
        return self._statistics

    def target(self) -> str:
        """Return the connection target.

        Returns:
            The resolved SQLite path, the in-memory URI, or the DSN with its
            password redacted - the DSN is a secret, and a health report is
            printed to terminals and pasted into tickets.
        """
        if self._config.backend == "memory":
            return _MEMORY_TARGET
        if self._config.backend == "sqlite":
            return str(self._sqlite_path())
        dsn = self._config.dsn
        return _redact_dsn(dsn.get_secret_value()) if dsn is not None else ""

    def start(self) -> None:
        """Open the pool.

        Idempotent. Opens one connection eagerly so that a misconfigured target
        fails at start-up rather than at the first write, which in a research
        run can be hours later.

        Raises:
            DatabaseError: If the first connection cannot be opened.
        """
        with self._lock:
            if self._started:
                return
            if self._config.backend == "memory":
                self._memory_anchor = self._open_raw()
            first = self._open()
            self._pool.put(first)
            self._started = True

        _LOGGER.info(
            "database started",
            extra={"backend": self.backend, "target": self.target(), "pool": self.pool_size},
        )

    def stop(self) -> None:
        """Close every connection.

        Idempotent. Closing is best-effort per connection: a connection that
        errors on close is already unusable, and refusing to close the rest
        because of it would leak file handles.
        """
        with self._lock:
            if not self._started:
                return
            self._started = False
            connections, self._all = list(self._all), []
            anchor, self._memory_anchor = self._memory_anchor, None

        while not self._pool.empty():
            with contextlib.suppress(queue.Empty):
                self._pool.get_nowait()

        for pooled in connections:
            with contextlib.suppress(Exception):
                pooled.raw.close()
            self._statistics.connections_closed += 1
        if anchor is not None:
            with contextlib.suppress(Exception):
                anchor.close()

        _LOGGER.info("database stopped", extra={"backend": self.backend})

    def __enter__(self) -> Database:
        """Start the engine on entry.

        Returns:
            This engine.
        """
        self.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        """Stop the engine on exit."""
        self.stop()

    # -- pooling ---------------------------------------------------------------

    @property
    def pool_size(self) -> int:
        """Return the configured maximum number of connections."""
        return self._config.pool_size

    @property
    def pool_available(self) -> int:
        """Return how many connections are currently idle."""
        return self._pool.qsize()

    @contextlib.contextmanager
    def connection(self) -> Iterator[PooledConnection]:
        """Borrow a connection for the duration of a scope.

        Yields:
            A pooled connection, returned to the pool on exit even if the body
            raised - a connection lost on an exception path is a leak that only
            shows up under load, hours later.

        Raises:
            LifecycleError: If the engine has not been started.
            DatabaseError: If no connection becomes available within the
                checkout timeout.
        """
        if not self._started:
            message = "database has not been started"
            raise LifecycleError(message, context={"backend": self.backend})

        pooled = self._checkout()
        try:
            yield pooled
        finally:
            self._checkin(pooled)

    def _checkout(self) -> PooledConnection:
        """Take a connection from the pool, growing it if permitted.

        Returns:
            A connection reserved for the caller.

        Raises:
            DatabaseError: If the pool is exhausted and stays that way.
        """
        try:
            pooled = self._pool.get_nowait()
        except queue.Empty:
            pooled = self._grow_or_wait()

        pooled.uses += 1
        self._statistics.checkouts += 1
        return pooled

    def _grow_or_wait(self) -> PooledConnection:
        """Open another connection, or wait for one to be returned.

        Returns:
            A connection.

        Raises:
            DatabaseError: If the wait times out, which means connections are
                being held rather than returned.
        """
        with self._lock:
            if len(self._all) < self._config.pool_size:
                return self._open()

        self._statistics.checkout_waits += 1
        try:
            return self._pool.get(timeout=_CHECKOUT_TIMEOUT)
        except queue.Empty as error:
            message = "timed out waiting for a database connection"
            raise DatabaseError(
                message,
                context={"pool_size": self._config.pool_size, "timeout": _CHECKOUT_TIMEOUT},
            ) from error

    def _checkin(self, pooled: PooledConnection) -> None:
        """Return a connection to the pool.

        Args:
            pooled: The connection to return.

        A connection returned mid-transaction is rolled back first. Leaving it
        open would hand the next borrower someone else's uncommitted writes -
        the worst class of bug this module could have.
        """
        if pooled.in_transaction:
            with contextlib.suppress(Exception):
                pooled.raw.rollback()
            pooled.in_transaction = False
            self._statistics.transactions_rolled_back += 1
            _LOGGER.warning(
                "connection returned to the pool inside a transaction; rolled back",
                extra={"uses": pooled.uses},
            )

        if not self._started:
            with contextlib.suppress(Exception):
                pooled.raw.close()
            return

        try:
            self._pool.put_nowait(pooled)
        except queue.Full:  # pragma: no cover - pool cannot exceed its own size
            with contextlib.suppress(Exception):
                pooled.raw.close()
            self._statistics.connections_closed += 1

    def _open(self) -> PooledConnection:
        """Open a connection and record it. Caller holds the lock.

        Returns:
            The new pooled connection.
        """
        pooled = PooledConnection(raw=self._open_raw())
        self._all.append(pooled)
        self._statistics.connections_opened += 1
        return pooled

    def _open_raw(self) -> Any:
        """Open a driver connection.

        Returns:
            The DB-API connection.

        Raises:
            DatabaseError: If the connection cannot be opened.
        """
        if self._config.backend == "memory":
            import sqlite3  # noqa: PLC0415 - the memory backend is always sqlite

            connection = sqlite3.connect(
                _MEMORY_TARGET, uri=True, check_same_thread=False, isolation_level=None
            )
            self._dialect.configure_connection(connection)
            return connection
        return self._dialect.connect(self.target(), timeout=10.0)

    def _sqlite_path(self) -> Path:
        """Resolve the SQLite file path.

        Returns:
            The absolute path, with its directory created.
        """
        base = self._root if self._root is not None else Path.cwd()
        return ensure_directory(base) / self._config.filename

    # -- execution -------------------------------------------------------------

    def execute(
        self,
        statement: str,
        parameters: Sequence[Any] = (),
        *,
        connection: PooledConnection | None = None,
    ) -> int:
        """Execute a write statement.

        Args:
            statement: Parameterised SQL.
            parameters: Values bound to the placeholders.
            connection: An already-borrowed connection, when the caller is
                inside a unit of work. Passing one is what keeps a repository
                write inside its caller's transaction instead of silently
                committing on its own.

        Returns:
            The number of rows affected.

        Raises:
            DatabaseError: If the statement fails, or keeps failing after
                retrying a transient condition.
        """
        return int(self._run(statement, parameters, connection=connection, fetch="none"))

    def execute_many(
        self,
        statement: str,
        rows: Sequence[Sequence[Any]],
        *,
        connection: PooledConnection | None = None,
    ) -> int:
        """Execute one statement against many parameter sets.

        The high-throughput write path. One driver call for the whole batch,
        one statement parse, one round trip - which is the difference between
        thousands of rows per second and tens of thousands.

        Args:
            statement: Parameterised SQL.
            rows: One parameter sequence per row.
            connection: An already-borrowed connection.

        Returns:
            The number of rows affected.

        Raises:
            DatabaseError: If the batch fails.
        """
        if not rows:
            return 0

        def run(pooled: PooledConnection) -> int:
            cursor = pooled.raw.cursor()
            try:
                started = time.perf_counter()
                cursor.executemany(statement, rows)
                self._record(statement, time.perf_counter() - started, written=len(rows))
                return int(cursor.rowcount if cursor.rowcount >= 0 else len(rows))
            finally:
                cursor.close()

        return int(self._with_connection(run, statement, connection))

    def fetch_all(
        self,
        statement: str,
        parameters: Sequence[Any] = (),
        *,
        connection: PooledConnection | None = None,
    ) -> list[Any]:
        """Execute a read and return every row.

        Args:
            statement: Parameterised SQL.
            parameters: Bound values.
            connection: An already-borrowed connection.

        Returns:
            The rows, as driver row objects supporting mapping access.

        Raises:
            DatabaseError: If the statement fails.
        """
        rows = self._run(statement, parameters, connection=connection, fetch="all")
        return list(rows)

    def fetch_one(
        self,
        statement: str,
        parameters: Sequence[Any] = (),
        *,
        connection: PooledConnection | None = None,
    ) -> Any | None:
        """Execute a read and return the first row.

        Args:
            statement: Parameterised SQL.
            parameters: Bound values.
            connection: An already-borrowed connection.

        Returns:
            The first row, or ``None`` when there were none.

        Raises:
            DatabaseError: If the statement fails.
        """
        return self._run(statement, parameters, connection=connection, fetch="one")

    def fetch_value(
        self,
        statement: str,
        parameters: Sequence[Any] = (),
        *,
        connection: PooledConnection | None = None,
    ) -> Any | None:
        """Execute a read and return the first column of the first row.

        Args:
            statement: Parameterised SQL.
            parameters: Bound values.
            connection: An already-borrowed connection.

        Returns:
            The scalar, or ``None``.

        Raises:
            DatabaseError: If the statement fails.
        """
        row = self.fetch_one(statement, parameters, connection=connection)
        return None if row is None else row[0]

    def stream(
        self,
        statement: str,
        parameters: Sequence[Any] = (),
        *,
        batch_size: int = 1000,
    ) -> Iterator[Any]:
        """Execute a read and yield rows without materialising the result.

        The only correct way to read a large table. ``fetch_all`` over ten
        million trades would hold the entire result in memory twice - once as
        driver rows and once as domain objects - which is how a reporting job
        gets killed by the OOM reaper.

        Args:
            statement: Parameterised SQL.
            parameters: Bound values.
            batch_size: Rows fetched from the driver per round trip.

        Yields:
            Rows, one at a time.

        Raises:
            DatabaseError: If the statement fails.
            LifecycleError: If the engine has not been started.

        The connection is held for the life of the iterator, so a caller that
        abandons the iterator early still returns it - the context manager runs
        on garbage collection or on an explicit ``close``.
        """
        with self.connection() as pooled:
            cursor = pooled.raw.cursor()
            try:
                started = time.perf_counter()
                self._execute_cursor(cursor, statement, parameters)
                self._record(statement, time.perf_counter() - started)
                while True:
                    batch = cursor.fetchmany(batch_size)
                    if not batch:
                        return
                    self._statistics.rows_read += len(batch)
                    yield from batch
            finally:
                cursor.close()

    def _run(
        self,
        statement: str,
        parameters: Sequence[Any],
        *,
        connection: PooledConnection | None,
        fetch: str,
    ) -> Any:
        """Execute one statement and fetch according to ``fetch``.

        Args:
            statement: Parameterised SQL.
            parameters: Bound values.
            connection: An already-borrowed connection, or ``None``.
            fetch: ``none``, ``one`` or ``all``.

        Returns:
            The rowcount, the first row, or every row.
        """

        def run(pooled: PooledConnection) -> Any:
            cursor = pooled.raw.cursor()
            try:
                started = time.perf_counter()
                self._execute_cursor(cursor, statement, parameters)
                elapsed = time.perf_counter() - started

                match fetch:
                    case "all":
                        rows = cursor.fetchall()
                        self._record(statement, elapsed, read=len(rows))
                        return rows
                    case "one":
                        row = cursor.fetchone()
                        self._record(statement, elapsed, read=1 if row is not None else 0)
                        return row
                    case _:
                        affected = int(max(cursor.rowcount, 0))
                        self._record(statement, elapsed, written=affected)
                        return affected
            finally:
                cursor.close()

        return self._with_connection(run, statement, connection)

    def _with_connection(
        self,
        operation: Any,
        statement: str,
        connection: PooledConnection | None,
    ) -> Any:
        """Run an operation on a connection, with retry and error translation.

        Args:
            operation: Callable taking a pooled connection.
            statement: The statement, for the error context.
            connection: An already-borrowed connection, or ``None`` to borrow.

        Returns:
            Whatever the operation returned.

        Raises:
            DatabaseError: On failure, with the driver exception attached.

        A statement running inside a caller's transaction is *not* retried: the
        transaction may already have applied writes, so a second attempt would
        double-apply them. Retry belongs at the transaction boundary, which is
        where :mod:`aqrp.database.session` puts it.
        """
        if connection is not None:
            return self._guard(lambda: operation(connection), statement)

        def borrow_and_run() -> Any:
            with self.connection() as pooled:
                return operation(pooled)

        if not self._retry_policy.enabled:
            return self._guard(borrow_and_run, statement)

        return self._guard(
            lambda: retry_call(
                borrow_and_run,
                policy=self._retry_policy,
                description=_summarise(statement),
                on_retry=self._on_retry,
            ),
            statement,
        )

    def _guard(self, operation: Any, statement: str) -> Any:
        """Translate any driver exception into the platform's taxonomy.

        Args:
            operation: The callable to run.
            statement: The statement, for the error context.

        Returns:
            Whatever the operation returned.

        Raises:
            DatabaseError: Wrapping whatever the driver raised. A driver
                exception crossing a layer boundary would force every caller to
                import the driver in order to handle it.
        """
        try:
            return operation()
        except DatabaseError:
            self._statistics.errors += 1
            raise
        except Exception as error:
            self._statistics.errors += 1
            message = "database statement failed"
            raise DatabaseError(
                message,
                context={"statement": _summarise(statement), **describe_error(error)},
            ) from error

    @staticmethod
    def _execute_cursor(cursor: Any, statement: str, parameters: Sequence[Any]) -> None:
        """Execute a statement on a cursor.

        Args:
            cursor: The driver cursor.
            statement: Parameterised SQL.
            parameters: Bound values.
        """
        if parameters:
            cursor.execute(statement, tuple(parameters))
        else:
            cursor.execute(statement)

    def _record(self, statement: str, elapsed: float, *, written: int = 0, read: int = 0) -> None:
        """Update the counters and, at TRACE, log the statement.

        Args:
            statement: The statement executed.
            elapsed: Duration in seconds.
            written: Rows written.
            read: Rows read.
        """
        self._statistics.statements += 1
        self._statistics.total_statement_seconds += elapsed
        self._statistics.rows_written += written
        self._statistics.rows_read += read

        if self._config.echo_sql or _LOGGER.isEnabledFor(TRACE):
            _LOGGER.log(
                TRACE,
                "%s",
                _summarise(statement),
                extra={
                    "duration_ms": round(elapsed * 1000.0, 4),
                    "rows_written": written,
                    "rows_read": read,
                },
            )

    def _on_retry(self, attempt: int, delay: float, error: BaseException) -> None:
        """Record and log a retry.

        Args:
            attempt: Which retry this is, one-based.
            delay: Seconds about to be slept.
            error: The failure being retried.
        """
        self._statistics.retries += 1
        _LOGGER.warning(
            "retrying a transient database failure",
            extra={"attempt": attempt, "delay_s": round(delay, 4), **describe_error(error)},
        )

    # -- health ----------------------------------------------------------------

    def health_check(self) -> HealthReport:
        """Probe the store and report what it found.

        Returns:
            A report. Never raises: a health check that throws cannot be used
            by the thing whose job is to notice that the database is down.
        """
        started = time.perf_counter()
        try:
            self.fetch_value("SELECT 1")
            version = self.schema_version()
            return HealthReport(
                healthy=True,
                backend=self.backend,
                target=self.target(),
                schema_version=version,
                latency_ms=(time.perf_counter() - started) * 1000.0,
                pool_size=self.pool_size,
                pool_available=self.pool_available,
            )
        except Exception as error:  # noqa: BLE001 - see the docstring
            return HealthReport(
                healthy=False,
                backend=self.backend,
                target=self.target(),
                latency_ms=(time.perf_counter() - started) * 1000.0,
                pool_size=self.pool_size,
                pool_available=self.pool_available,
                detail=str(error),
            )

    def health(self) -> ComponentHealth:
        """Report health in the lifecycle manager's vocabulary.

        Returns:
            A lifecycle health report. Distinct from :meth:`health_check`,
            which returns the database-specific report: this one is what
            ``Application.health`` collects alongside every other component,
            and it must speak the same language as all of them.
        """
        report = self.health_check()
        return ComponentHealth(
            component=self.name,
            status=HealthStatus.HEALTHY if report.healthy else HealthStatus.UNHEALTHY,
            detail=report.detail,
            data=dict(report.as_dict()),
        )

    def schema_version(self) -> int | None:
        """Return the schema version recorded in the database.

        Returns:
            The version, or ``None`` when the schema has not been created.
            ``None`` is not an error: an empty database is the normal state
            before the first migration runs.

        The table's existence is checked first rather than the query being
        allowed to fail. Catching the failure would work, but it would also
        increment the error counter on every start-up against a fresh database -
        and a health report that shows an error for the normal case teaches
        operators to ignore the counter.
        """
        if not self.table_exists("schema_version"):
            return None
        try:
            return self.fetch_value("SELECT version FROM schema_version WHERE id = 1")
        except DatabaseError:
            return None

    def table_exists(self, name: str) -> bool:
        """Return whether a table exists.

        Args:
            name: Table name.

        Returns:
            ``True`` when the table is present.
        """
        if self._dialect.name == "sqlite":
            statement = "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?"
        else:
            statement = "SELECT 1 FROM information_schema.tables WHERE table_name = %s"
        return self.fetch_value(statement, (name,)) is not None


def _summarise(statement: str, limit: int = 200) -> str:
    """Collapse a statement to one line for logs and error contexts.

    Args:
        statement: The SQL.
        limit: Maximum characters retained.

    Returns:
        The statement on one line, truncated. Truncated because a bulk insert's
        SQL can be long, and an error context that dwarfs the error is one
        nobody reads.
    """
    collapsed = " ".join(statement.split())
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[:limit] + " ..."


def _redact_dsn(dsn: str) -> str:
    """Remove the password from a connection string.

    Args:
        dsn: The DSN.

    Returns:
        The DSN with any password replaced. Health reports are printed to
        terminals and pasted into tickets; a DSN that leaks a password once has
        leaked it permanently.

    Example:
        >>> _redact_dsn("postgresql://user:secret@host/db")
        'postgresql://user:***@host/db'
    """
    if "@" not in dsn or "://" not in dsn:
        return dsn
    scheme, _, rest = dsn.partition("://")
    credentials, _, location = rest.rpartition("@")
    if ":" not in credentials:
        return dsn
    user, _, _password = credentials.partition(":")
    return f"{scheme}://{user}:***@{location}"
