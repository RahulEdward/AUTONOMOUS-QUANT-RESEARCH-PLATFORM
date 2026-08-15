"""Unit of Work: transaction boundaries and repository access.

The Unit of Work pattern, and the one place in the platform that begins,
commits or rolls back a transaction. Everything else - repositories, services,
the CLI - describes work; this decides where the atomic boundary falls.

The rule the pattern enforces is that a *use case* is atomic, not a *write*. An
experiment finishing writes an experiment row, several hundred trade rows, a
metrics row and a validation row. Committing each of those separately means a
crash halfway through leaves a database claiming a completed experiment with
two thirds of its trades - which is worse than no record at all, because
nothing downstream can tell it apart from a real one.

Three properties are load-bearing:

* **One connection per unit of work.** Every repository inside a unit shares
  its connection. A repository that borrowed its own would write outside the
  transaction, and the atomicity above would be a comfortable fiction.
* **Rollback on any exception.** Including ones the platform did not raise, so
  ``BaseException`` and not ``Exception`` - a ``KeyboardInterrupt`` mid-write
  must not leave a half-applied unit committed.
* **Nesting via savepoints.** An inner unit that fails rolls back to its
  savepoint, leaving the outer one intact and able to decide what to do. Only
  the outermost unit actually commits.
"""

from __future__ import annotations

import contextlib
import threading
from typing import TYPE_CHECKING, Any, cast

from aqrp.core.errors import LifecycleError, TransactionError
from aqrp.database.retry import DEFAULT_POLICY, describe_error, is_transient, retry_call
from aqrp.observability.logging.adapters import get_database_logger
from aqrp.observability.logging.levels import TRACE

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from aqrp.database.engine import Database, PooledConnection
    from aqrp.database.retry import RetryPolicy

__all__ = ["UnitOfWork", "atomic", "transactional"]

_LOGGER = get_database_logger("session")


#: Nesting depth per thread. A nested `atomic` must open a savepoint rather
#: than a transaction, and only the outermost may commit. Thread-local because
#: two threads have two independent connections and therefore two independent
#: depths.
_DEPTH = threading.local()


class UnitOfWork:
    """One atomic transaction, and the repositories participating in it.

    Repositories are created lazily and cached for the unit's lifetime, so two
    lookups of the same repository inside one unit return the same object
    sharing the same connection.

    Args:
        database: The engine to borrow a connection from.
        readonly: When ``True``, the unit refuses to commit and always rolls
            back. Used for reporting and analysis, where an accidental write
            would silently alter the thing being measured.

    Example:
        >>> from aqrp.config.models import DatabaseConfig
        >>> from aqrp.database.engine import Database
        >>> database = Database(DatabaseConfig(backend="memory"))
        >>> database.start()
        >>> with UnitOfWork(database) as unit:
        ...     _ = unit.execute("CREATE TABLE demo (a INTEGER)")
        ...     _ = unit.execute("INSERT INTO demo (a) VALUES (?)", (1,))
        >>> database.fetch_value("SELECT count(*) FROM demo")
        1
        >>> database.stop()
    """

    def __init__(self, database: Database, *, readonly: bool = False) -> None:
        """Initialise the unit. No connection is taken until it is entered."""
        self._database = database
        self._readonly = readonly
        self._connection: PooledConnection | None = None
        self._release: Any = None
        self._savepoint: str = ""
        self._committed = False
        self._rolled_back = False
        self._repositories: dict[type, Any] = {}

    # -- state -----------------------------------------------------------------

    @property
    def database(self) -> Database:
        """Return the engine this unit borrows from."""
        return self._database

    @property
    def readonly(self) -> bool:
        """Return whether this unit refuses to commit."""
        return self._readonly

    @property
    def active(self) -> bool:
        """Return whether the unit currently holds an open transaction."""
        return self._connection is not None and not (self._committed or self._rolled_back)

    @property
    def connection(self) -> PooledConnection:
        """Return the connection this unit owns.

        Returns:
            The borrowed connection.

        Raises:
            LifecycleError: If the unit has not been entered. Every repository
                write goes through this property, so an un-entered unit fails
                immediately rather than writing outside a transaction.
        """
        if self._connection is None:
            message = "unit of work is not active"
            raise LifecycleError(message, context={"readonly": self._readonly})
        return self._connection

    @property
    def is_nested(self) -> bool:
        """Return whether this unit is nested inside another."""
        return bool(self._savepoint)

    # -- lifecycle -------------------------------------------------------------

    def begin(self) -> None:
        """Borrow a connection and open the transaction or savepoint.

        Raises:
            TransactionError: If the unit has already been used. A unit of work
                is single-use; reusing one would silently reopen a transaction
                whose outcome a caller has already acted on.
            DatabaseError: If a connection cannot be obtained.
        """
        if self._committed or self._rolled_back:
            message = "a unit of work cannot be reused"
            raise TransactionError(message, context={"committed": self._committed})
        if self._connection is not None:
            return

        depth = _current_depth()
        if depth == 0:
            manager = self._database.connection()
            self._connection = manager.__enter__()
            self._release = manager
            self._execute("BEGIN")
        else:
            outer = _current_connection()
            if outer is None:  # pragma: no cover - depth and connection move together
                message = "nested unit of work has no outer transaction"
                raise TransactionError(message, context={"depth": depth})
            self._connection = outer
            if not self._database.dialect.supports_savepoints:
                message = "backend does not support nested transactions"
                raise TransactionError(message, context={"backend": self._database.backend})
            self._savepoint = f"aqrp_sp_{depth}_{id(self):x}"
            self._execute(f"SAVEPOINT {self._savepoint}")

        self._connection.in_transaction = True
        _push_depth(self._connection)
        _LOGGER.log(
            TRACE,
            "transaction opened",
            extra={"depth": depth, "nested": bool(self._savepoint), "readonly": self._readonly},
        )

    def commit(self) -> None:
        """Commit the unit.

        A nested unit releases its savepoint rather than committing: the outer
        unit still owns the decision, and committing here would make the outer
        transaction's rollback unable to undo this work.

        Raises:
            TransactionError: If the unit is read-only, or already finished.
            DatabaseError: If the commit fails.
        """
        if self._readonly:
            message = "a read-only unit of work cannot commit"
            raise TransactionError(message)
        self._require_active("commit")

        if self._savepoint:
            self._execute(f"RELEASE SAVEPOINT {self._savepoint}")
        else:
            self._execute("COMMIT")
            self._database.statistics.transactions_committed += 1

        self._committed = True
        self._finish()
        _LOGGER.log(TRACE, "transaction committed", extra={"nested": bool(self._savepoint)})

    def rollback(self) -> None:
        """Roll the unit back.

        Idempotent, and best-effort: a rollback that itself fails is logged
        rather than raised, because it is almost always running on an exception
        path where raising would replace the original error with a less useful
        one.
        """
        if self._connection is None or self._committed or self._rolled_back:
            return

        try:
            if self._savepoint:
                self._execute(f"ROLLBACK TO SAVEPOINT {self._savepoint}")
                self._execute(f"RELEASE SAVEPOINT {self._savepoint}")
            else:
                self._execute("ROLLBACK")
                self._database.statistics.transactions_rolled_back += 1
        except Exception as error:
            _LOGGER.exception("rollback failed", extra=describe_error(error))
        finally:
            self._rolled_back = True
            self._finish()

    def _finish(self) -> None:
        """Release the connection and pop the nesting depth."""
        _pop_depth()
        connection, self._connection = self._connection, None
        release, self._release = self._release, None

        if connection is not None and not self._savepoint:
            connection.in_transaction = False
        if release is not None:
            release.__exit__(None, None, None)

    def _require_active(self, action: str) -> None:
        """Raise unless the unit is currently open.

        Args:
            action: What was attempted, for the error context.

        Raises:
            TransactionError: If the unit is not active.
        """
        if not self.active:
            message = "unit of work is not active"
            raise TransactionError(
                message,
                context={
                    "action": action,
                    "committed": self._committed,
                    "rolled_back": self._rolled_back,
                },
            )

    def __enter__(self) -> UnitOfWork:
        """Begin the transaction.

        Returns:
            This unit.
        """
        self.begin()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        _exc: BaseException | None,
        _tb: object,
    ) -> None:
        """Commit on a clean exit, roll back otherwise.

        Args:
            exc_type: The exception type, if the body raised.
            _exc: The exception.
            _tb: The traceback.

        `BaseException` and not `Exception`: a KeyboardInterrupt in the middle
        of a write must not leave a half-applied unit committed.
        """
        if exc_type is not None or self._readonly:
            self.rollback()
        elif self.active:
            self.commit()

    # -- work ------------------------------------------------------------------

    def execute(self, statement: str, parameters: Any = ()) -> int:
        """Execute a write inside this transaction.

        Args:
            statement: Parameterised SQL.
            parameters: Bound values.

        Returns:
            Rows affected.

        Raises:
            LifecycleError: If the unit is not active.
            DatabaseError: If the statement fails.
        """
        return self._database.execute(statement, parameters, connection=self.connection)

    def execute_many(self, statement: str, rows: Any) -> int:
        """Execute a batch write inside this transaction.

        Args:
            statement: Parameterised SQL.
            rows: One parameter sequence per row.

        Returns:
            Rows affected.
        """
        return self._database.execute_many(statement, rows, connection=self.connection)

    def fetch_all(self, statement: str, parameters: Any = ()) -> list[Any]:
        """Execute a read inside this transaction.

        Args:
            statement: Parameterised SQL.
            parameters: Bound values.

        Returns:
            Every row.
        """
        return self._database.fetch_all(statement, parameters, connection=self.connection)

    def fetch_one(self, statement: str, parameters: Any = ()) -> Any | None:
        """Execute a read inside this transaction and return the first row.

        Args:
            statement: Parameterised SQL.
            parameters: Bound values.

        Returns:
            The first row, or ``None``.
        """
        return self._database.fetch_one(statement, parameters, connection=self.connection)

    def fetch_value(self, statement: str, parameters: Any = ()) -> Any | None:
        """Execute a read inside this transaction and return a scalar.

        Args:
            statement: Parameterised SQL.
            parameters: Bound values.

        Returns:
            The first column of the first row, or ``None``.
        """
        return self._database.fetch_value(statement, parameters, connection=self.connection)

    def repository[T](self, repository_type: type[T]) -> T:
        """Return a repository bound to this unit.

        Args:
            repository_type: The repository class.

        Returns:
            The instance, created on first request and cached for the unit's
            lifetime. Caching matters: two repositories of the same type inside
            one unit would be two objects with the same connection, which works
            but makes any per-repository state - a cache, a counter - silently
            wrong.

        Example:
            >>> from aqrp.config.models import DatabaseConfig
            >>> from aqrp.database.engine import Database
            >>> from aqrp.database.repositories import ExperimentRepository
            >>> from aqrp.database.migrations import migrate
            >>> database = Database(DatabaseConfig(backend="memory"))
            >>> database.start()
            >>> _ = migrate(database)
            >>> with UnitOfWork(database) as unit:
            ...     repo = unit.repository(ExperimentRepository)
            ...     repo is unit.repository(ExperimentRepository)
            True
            >>> database.stop()
        """
        cached: object | None = self._repositories.get(repository_type)
        if cached is None:
            cached = repository_type(self)  # type: ignore[call-arg]
            self._repositories[repository_type] = cached
        return cast("T", cached)

    def _execute(self, statement: str) -> None:
        """Run a transaction-control statement on this unit's connection.

        Args:
            statement: ``BEGIN``, ``COMMIT``, ``ROLLBACK`` or a savepoint verb.

        Raises:
            DatabaseError: If the statement fails.
        """
        connection = self._connection
        if connection is None:  # pragma: no cover - guarded by every caller
            message = "no connection for transaction control"
            raise LifecycleError(message)
        cursor = connection.raw.cursor()
        try:
            cursor.execute(statement)
        finally:
            cursor.close()


@contextlib.contextmanager
def atomic(database: Database, *, readonly: bool = False) -> Iterator[UnitOfWork]:
    """Run a block inside a unit of work.

    The idiomatic entry point. Nesting is handled automatically: an ``atomic``
    inside another ``atomic`` becomes a savepoint.

    Args:
        database: The engine.
        readonly: Whether the unit refuses to commit.

    Yields:
        The unit of work.

    Raises:
        BaseException: Whatever the block raised, after rolling back.

    Example:
        >>> from aqrp.config.models import DatabaseConfig
        >>> from aqrp.database.engine import Database
        >>> database = Database(DatabaseConfig(backend="memory"))
        >>> database.start()
        >>> with atomic(database) as unit:
        ...     _ = unit.execute("CREATE TABLE t (a INTEGER)")
        >>> try:
        ...     with atomic(database) as unit:
        ...         _ = unit.execute("INSERT INTO t (a) VALUES (1)")
        ...         raise RuntimeError("abandoned")
        ... except RuntimeError:
        ...     pass
        >>> database.fetch_value("SELECT count(*) FROM t")
        0
        >>> database.stop()
    """
    unit = UnitOfWork(database, readonly=readonly)
    unit.begin()
    try:
        yield unit
    except BaseException:
        unit.rollback()
        raise
    else:
        if unit.readonly:
            unit.rollback()
        elif unit.active:
            unit.commit()


def transactional[T](
    database: Database,
    operation: Callable[[UnitOfWork], T],
    *,
    policy: RetryPolicy = DEFAULT_POLICY,
    description: str = "transaction",
) -> T:
    """Run a unit of work, retrying the *whole* transaction on deadlock.

    Retrying at this level rather than per statement is the only correct place
    for it: a deadlock aborts the entire transaction, so replaying one statement
    would apply it against a transaction that no longer exists. The operation is
    handed a fresh unit on each attempt and must therefore be free of side
    effects outside the database.

    Args:
        database: The engine.
        operation: Called with a unit of work; its return value is returned.
        policy: How many attempts and how long to wait.
        description: Included in the error context.

    Returns:
        Whatever ``operation`` returned.

    Raises:
        DatabaseError: If every attempt hit a transient failure.
        BaseException: Immediately, if the failure was not transient.

    Example:
        >>> from aqrp.config.models import DatabaseConfig
        >>> from aqrp.database.engine import Database
        >>> database = Database(DatabaseConfig(backend="memory"))
        >>> database.start()
        >>> transactional(database, lambda unit: unit.execute("CREATE TABLE q (a INTEGER)"))
        0
        >>> database.stop()
    """

    def attempt() -> T:
        with atomic(database) as unit:
            return operation(unit)

    if not policy.enabled:
        return attempt()

    def on_retry(number: int, delay: float, error: BaseException) -> None:
        database.statistics.retries += 1
        _LOGGER.warning(
            "retrying a transaction",
            extra={"attempt": number, "delay_s": round(delay, 4), **describe_error(error)},
        )

    return retry_call(attempt, policy=policy, description=description, on_retry=on_retry)


def _current_depth() -> int:
    """Return the current thread's transaction nesting depth."""
    return len(getattr(_DEPTH, "stack", ()))


def _current_connection() -> PooledConnection | None:
    """Return the connection the enclosing unit of work holds, if any."""
    stack = getattr(_DEPTH, "stack", None)
    return stack[-1] if stack else None


def _push_depth(connection: PooledConnection) -> None:
    """Record that a unit of work opened on this thread.

    Args:
        connection: The connection the unit holds.
    """
    if not hasattr(_DEPTH, "stack"):
        _DEPTH.stack = []
    _DEPTH.stack.append(connection)


def _pop_depth() -> None:
    """Record that a unit of work finished on this thread."""
    stack = getattr(_DEPTH, "stack", None)
    if stack:
        stack.pop()


def in_transaction() -> bool:
    """Return whether the calling thread is inside a unit of work.

    Returns:
        ``True`` when at least one unit is open. Used by repositories to refuse
        a write that would otherwise auto-commit outside any transaction.
    """
    return _current_depth() > 0


def transient(error: BaseException) -> bool:
    """Return whether a failure is worth retrying.

    Args:
        error: The failure.

    Returns:
        ``True`` when a retry could succeed. Re-exported from
        :mod:`aqrp.database.retry` so a caller reasoning about transactions does
        not have to reach into the retry module for the one predicate it needs.
    """
    return is_transient(error)
