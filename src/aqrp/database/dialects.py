"""SQL dialects.

Everything the platform knows about *how a particular backend spells SQL* lives
here and nowhere else. A repository composes a query out of dialect calls; it
never writes a literal ``AUTOINCREMENT`` or ``ON CONFLICT``. That constraint is
what makes a second backend a new file rather than a search-and-replace across
seventeen repositories.

The differences that actually matter between SQLite and PostgreSQL:

===================  ==========================  ==========================
Concern              SQLite                      PostgreSQL
===================  ==========================  ==========================
Placeholder          ``?``                       ``%s``
Auto-increment key   ``INTEGER PRIMARY KEY``     ``BIGSERIAL PRIMARY KEY``
Timestamp            ``TEXT`` (ISO 8601)         ``TIMESTAMPTZ``
JSON                 ``TEXT``                    ``JSONB``
Upsert               ``ON CONFLICT ... UPDATE``  same, but ``EXCLUDED`` casing
Returning a key      ``last_insert_rowid()``     ``RETURNING``
Identifier quoting   ``"x"``                     ``"x"``
===================  ==========================  ==========================

**On PostgreSQL support.** The dialect is complete: DDL, placeholders, upserts,
pagination and identifier quoting are all implemented and unit-tested by
comparing generated SQL. What is *not* exercised here is a live connection,
because no PostgreSQL driver is installed in this environment. The connection
path is therefore driver-gated: :meth:`PostgresDialect.connect` raises a clear
:class:`~aqrp.core.errors.DatabaseError` naming the missing package rather than
failing later with an obscure import error. Documented as a known limitation
rather than presented as tested.
"""

from __future__ import annotations

import enum
import json
import sqlite3
from abc import ABC, abstractmethod
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Final

from aqrp.core.errors import DatabaseError, ValidationError

if TYPE_CHECKING:
    from collections.abc import Sequence

    from aqrp.database.schema import Column, Table

__all__ = [
    "ColumnType",
    "Dialect",
    "PostgresDialect",
    "SqliteDialect",
    "decode_json",
    "dialect_for",
    "encode_json",
]

#: Identifier characters the platform will emit. Anything else is refused
#: rather than quoted, because a table name arriving from outside the codebase
#: means something has gone wrong upstream, and quoting it would turn a bug into
#: an injection surface.
_SAFE_IDENTIFIER: Final[frozenset[str]] = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_"
)


class ColumnType(enum.StrEnum):
    """The platform's storage types, before dialect translation.

    A deliberately small set. Every domain value the platform persists reduces
    to one of these, and keeping the set small is what makes the two dialect
    implementations comparable at a glance.
    """

    #: 64-bit signed integer.
    INTEGER = "integer"
    #: Double-precision float. Used for prices and metrics, never for money
    #: that must round-trip exactly - that is DECIMAL.
    REAL = "real"
    #: Exact decimal, stored as text on SQLite because SQLite has no decimal.
    DECIMAL = "decimal"
    #: Variable-length text.
    TEXT = "text"
    #: Boolean.
    BOOLEAN = "boolean"
    #: Timezone-aware instant. Always UTC by the time it reaches storage.
    TIMESTAMP = "timestamp"
    #: Calendar date with no time component.
    DATE = "date"
    #: A JSON document. The platform's escape hatch for a payload whose shape
    #: belongs to the domain rather than to the schema - a metrics bundle, a
    #: parameter set - and which is read back whole rather than queried by
    #: field. Anything filtered on gets a real column.
    JSON = "json"
    #: Opaque bytes.
    BLOB = "blob"


def encode_json(value: Any) -> str:
    """Serialise a value destined for a ``JSON`` column.

    Args:
        value: Any JSON-serialisable value.

    Returns:
        Compact JSON with sorted keys. Sorted so that two equal payloads
        produce byte-identical storage, which is what lets duplicate detection
        compare rows without parsing them.

    Raises:
        SerializationError: If the value cannot be serialised.

    Example:
        >>> encode_json({"b": 2, "a": 1})
        '{"a":1,"b":2}'
    """
    from aqrp.utils.serialization import PlatformJSONEncoder  # noqa: PLC0415 - cycle break

    try:
        return json.dumps(value, cls=PlatformJSONEncoder, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError) as error:
        from aqrp.core.errors import SerializationError  # noqa: PLC0415 - error path

        message = "value is not storable as JSON"
        raise SerializationError(message, context={"type": type(value).__name__}) from error


def decode_json(text: str | bytes | None) -> Any:
    """Deserialise a value read from a ``JSON`` column.

    Args:
        text: The stored payload, or ``None``.

    Returns:
        The decoded value, or ``None`` when the column was null.

    Raises:
        SerializationError: If the stored text is not valid JSON, which means
            the row was written by something other than this platform.

    Example:
        >>> decode_json('{"a":1}')
        {'a': 1}
        >>> decode_json(None) is None
        True
    """
    if text is None:
        return None
    try:
        return json.loads(text)
    except (TypeError, ValueError) as error:
        from aqrp.core.errors import SerializationError  # noqa: PLC0415 - error path

        message = "stored JSON column is not valid JSON"
        raise SerializationError(message) from error


def quote_identifier(name: str) -> str:
    """Quote a table or column name.

    Args:
        name: The identifier.

    Returns:
        The double-quoted identifier - standard SQL, honoured by both backends.

    Raises:
        ValidationError: If the name contains anything outside
            ``[A-Za-z0-9_]``. Refused rather than escaped: an identifier is
            always a compile-time constant in this codebase, so a strange one
            means a bug, and quoting it would hide the bug behind an injection
            surface.

    Example:
        >>> quote_identifier("experiments")
        '"experiments"'
    """
    if not name or not set(name) <= _SAFE_IDENTIFIER:
        message = "unsafe SQL identifier"
        raise ValidationError(message, context={"identifier": name})
    return f'"{name}"'


class Dialect(ABC):
    """How one backend spells SQL.

    Subclasses translate the platform's storage types into backend types,
    produce DDL, and adapt values on the way in and out. They do not manage
    connections beyond opening one - pooling, retry and transactions are the
    engine's job, and are identical across backends.
    """

    #: Backend name as it appears in configuration.
    name: str = ""

    #: The placeholder style, for building parameterised statements. Every
    #: statement the platform issues is parameterised; no repository ever
    #: interpolates a value into SQL text.
    placeholder: str = "?"

    #: Whether the backend supports ``INSERT ... RETURNING``.
    supports_returning: bool = False

    #: Whether the backend supports ``SAVEPOINT``, which is what makes a nested
    #: unit of work possible.
    supports_savepoints: bool = True

    @abstractmethod
    def connect(self, target: str, *, timeout: float) -> Any:
        """Open a connection.

        Args:
            target: A file path for SQLite, a DSN for PostgreSQL.
            timeout: Seconds to wait for a busy database before giving up.

        Returns:
            A DB-API 2.0 connection.

        Raises:
            DatabaseError: If the connection cannot be opened.
        """

    @abstractmethod
    def column_type(self, column: Column) -> str:
        """Return the backend type for a column.

        Args:
            column: The column definition.

        Returns:
            The backend's type name, including any key modifiers.
        """

    @abstractmethod
    def configure_connection(self, connection: Any) -> None:
        """Apply per-connection settings.

        Args:
            connection: A freshly opened connection.

        Called once per connection, not per statement, because these settings
        are what make the backend behave the way the rest of the platform
        assumes - foreign keys enforced, timestamps in UTC.
        """

    def parameters(self, count: int) -> str:
        """Return a comma-separated placeholder list.

        Args:
            count: Number of placeholders.

        Returns:
            For example ``?, ?, ?``.

        Example:
            >>> SqliteDialect().parameters(3)
            '?, ?, ?'
        """
        return ", ".join([self.placeholder] * count)

    def create_table(self, table: Table) -> str:
        """Return the ``CREATE TABLE`` statement for a table.

        Args:
            table: The table definition.

        Returns:
            The DDL, with ``IF NOT EXISTS`` so that applying a migration twice
            is not an error - schema application must be idempotent, because
            the alternative is a deployment that cannot be re-run after a
            partial failure.
        """
        columns = [f"  {quote_identifier(c.name)} {self.column_type(c)}" for c in table.columns]
        constraints = [f"  {constraint}" for constraint in table.constraints]
        body = ",\n".join(columns + constraints)
        return f"CREATE TABLE IF NOT EXISTS {quote_identifier(table.name)} (\n{body}\n)"

    def create_indexes(self, table: Table) -> list[str]:
        """Return the ``CREATE INDEX`` statements for a table.

        Args:
            table: The table definition.

        Returns:
            One statement per index - both those declared explicitly and those
            implied by ``Column.indexed``, via
            :meth:`~aqrp.database.schema.Table.all_indexes`. Taking both from
            one accessor is what stops a column flagged ``indexed=True`` from
            silently getting no index.
        """
        statements: list[str] = []
        for index in table.all_indexes():
            unique = "UNIQUE " if index.unique else ""
            columns = ", ".join(quote_identifier(name) for name in index.columns)
            statements.append(
                f"CREATE {unique}INDEX IF NOT EXISTS {quote_identifier(index.name)} "
                f"ON {quote_identifier(table.name)} ({columns})"
            )
        return statements

    def insert(self, table: Table, columns: Sequence[str]) -> str:
        """Return an ``INSERT`` statement.

        Args:
            table: The target table.
            columns: Columns being written.

        Returns:
            The statement.
        """
        names = ", ".join(quote_identifier(name) for name in columns)
        return (
            f"INSERT INTO {quote_identifier(table.name)} ({names}) "
            f"VALUES ({self.parameters(len(columns))})"
        )

    def upsert(
        self,
        table: Table,
        columns: Sequence[str],
        conflict: Sequence[str],
        *,
        preserve: Sequence[str] = (),
    ) -> str:
        """Return an ``INSERT ... ON CONFLICT DO UPDATE`` statement.

        Args:
            table: The target table.
            columns: Columns being written.
            conflict: Columns forming the uniqueness constraint.
            preserve: Columns written on insert but left alone on update.
                ``created_at`` is the reason this parameter exists: overwriting
                it on an upsert makes "when was this first seen?" unanswerable,
                which is exactly the question an upserted row is usually asked.

        Returns:
            The statement. Every other written column is overwritten from
            ``EXCLUDED``.

        Raises:
            ValidationError: If no column is left to update, which would make
                the ``UPDATE`` clause empty and the statement invalid.
        """
        frozen = set(conflict) | set(preserve)
        updatable = [name for name in columns if name not in frozen]
        if not updatable:
            message = "upsert has no columns left to update"
            raise ValidationError(
                message, context={"table": table.name, "conflict": list(conflict)}
            )
        assignments = ", ".join(
            f"{quote_identifier(name)} = EXCLUDED.{quote_identifier(name)}" for name in updatable
        )
        targets = ", ".join(quote_identifier(name) for name in conflict)
        return f"{self.insert(table, columns)} ON CONFLICT ({targets}) DO UPDATE SET {assignments}"

    def limit_offset(self, limit: int | None, offset: int) -> str:
        """Return a ``LIMIT``/``OFFSET`` clause.

        Args:
            limit: Maximum rows, or ``None`` for no limit.
            offset: Rows to skip.

        Returns:
            The clause, or an empty string when neither applies.

        Example:
            >>> SqliteDialect().limit_offset(50, 100)
            ' LIMIT 50 OFFSET 100'
        """
        if limit is None and offset == 0:
            return ""
        # An OFFSET without a LIMIT is a syntax error on SQLite. -1 is its
        # documented "no limit" sentinel.
        effective = -1 if limit is None else limit
        clause = f" LIMIT {int(effective)}"
        if offset:
            clause += f" OFFSET {int(offset)}"
        return clause

    def to_storage(self, value: Any, column_type: ColumnType) -> Any:  # noqa: PLR0911
        """Adapt a Python value for storage.

        Args:
            value: The value to store.
            column_type: The column's declared type.

        Returns:
            A value the driver can bind.

        Raises:
            ValidationError: If a timestamp is naive. A naive datetime reaching
                storage is how a platform silently acquires two timezones; the
                domain layer guarantees they are aware, so one arriving here
                means a bug rather than a user error.
        """
        if value is None:
            return None
        match column_type:
            case ColumnType.TIMESTAMP:
                return self._timestamp_to_storage(value)
            case ColumnType.DATE:
                return value.isoformat() if isinstance(value, date) else value
            case ColumnType.JSON:
                return encode_json(value)
            case ColumnType.DECIMAL:
                return str(value)
            case ColumnType.BOOLEAN:
                return bool(value)
            case _:
                return value.value if isinstance(value, enum.StrEnum) else value

    def from_storage(self, value: Any, column_type: ColumnType) -> Any:  # noqa: PLR0911
        """Adapt a stored value back to Python.

        Args:
            value: The stored value.
            column_type: The column's declared type.

        Returns:
            The Python value.

        Raises:
            SerializationError: If a JSON column does not contain valid JSON.
        """
        if value is None:
            return None
        match column_type:
            case ColumnType.TIMESTAMP:
                return self._timestamp_from_storage(value)
            case ColumnType.DATE:
                return date.fromisoformat(value) if isinstance(value, str) else value
            case ColumnType.JSON:
                return decode_json(value)
            case ColumnType.DECIMAL:
                return Decimal(value)
            case ColumnType.BOOLEAN:
                return bool(value)
            case _:
                return value

    @staticmethod
    def _timestamp_to_storage(value: Any) -> Any:
        """Convert a datetime for storage, refusing naive values.

        Args:
            value: The value to convert.

        Returns:
            An ISO 8601 string in UTC, or the value unchanged if it is not a
            datetime.

        Raises:
            ValidationError: If the datetime has no timezone.
        """
        if not isinstance(value, datetime):
            return value
        if value.tzinfo is None:
            message = "naive datetime cannot be stored"
            raise ValidationError(message, context={"value": value.isoformat()})
        return value.astimezone(UTC).isoformat()

    @staticmethod
    def _timestamp_from_storage(value: Any) -> Any:
        """Convert a stored timestamp back to an aware datetime.

        Args:
            value: The stored value.

        Returns:
            A timezone-aware datetime in UTC.
        """
        if isinstance(value, datetime):
            return value if value.tzinfo else value.replace(tzinfo=UTC)
        parsed = datetime.fromisoformat(value)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


class SqliteDialect(Dialect):
    """SQLite, the platform's default single-host backend.

    SQLite is not a compromise here. A research platform's database is written
    by one process, read by a few, and holds tens of millions of rows at most -
    the workload SQLite is best at. It also makes a run's entire record a
    single file that can be copied, hashed and archived, which is worth a great
    deal for reproducibility.

    Example:
        >>> dialect = SqliteDialect()
        >>> dialect.placeholder
        '?'
        >>> dialect.supports_returning
        False
    """

    name = "sqlite"
    placeholder = "?"
    supports_returning = False
    supports_savepoints = True

    #: Storage type to SQLite type. SQLite's dynamic typing means these are
    #: affinities rather than constraints, but declaring them correctly still
    #: drives its numeric conversion and index selection.
    _TYPES: Final[dict[ColumnType, str]] = {
        ColumnType.INTEGER: "INTEGER",
        ColumnType.REAL: "REAL",
        ColumnType.DECIMAL: "TEXT",
        ColumnType.TEXT: "TEXT",
        ColumnType.BOOLEAN: "INTEGER",
        ColumnType.TIMESTAMP: "TEXT",
        ColumnType.DATE: "TEXT",
        ColumnType.JSON: "TEXT",
        ColumnType.BLOB: "BLOB",
    }

    def connect(self, target: str, *, timeout: float) -> sqlite3.Connection:
        """Open a SQLite connection.

        Args:
            target: File path, or ``:memory:``.
            timeout: Seconds to wait on a locked database.

        Returns:
            The connection.

        Raises:
            DatabaseError: If the file cannot be opened.
        """
        try:
            connection = sqlite3.connect(
                target,
                timeout=timeout,
                # The engine hands a connection to exactly one thread at a
                # time and serialises access through the pool, so SQLite's own
                # thread check is redundant and would forbid the pool from
                # handing a connection back out on another thread.
                check_same_thread=False,
                isolation_level=None,  # Transactions are explicit; see session.py.
            )
        except sqlite3.Error as error:
            message = "could not open the sqlite database"
            raise DatabaseError(message, context={"target": target}) from error
        self.configure_connection(connection)
        return connection

    def configure_connection(self, connection: Any) -> None:
        """Apply the pragmas the rest of the platform assumes.

        Args:
            connection: The connection to configure.

        Each pragma is a decision:

        ``foreign_keys=ON``
            Off by default in SQLite, for backwards compatibility. A platform
            that declares foreign keys and does not enforce them is worse than
            one that declares none.
        ``journal_mode=WAL``
            Readers no longer block the writer. A long analytical read over
            the trades table would otherwise stall the run producing them.
        ``synchronous=NORMAL``
            With WAL this is durable across process crashes, losing only the
            last commits on an OS crash. FULL costs an fsync per commit, which
            at a hundred thousand inserts is minutes of wall time.
        ``busy_timeout``
            Wait rather than fail immediately when another connection holds
            the write lock.
        """
        connection.row_factory = sqlite3.Row
        cursor = connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys = ON")
            cursor.execute("PRAGMA journal_mode = WAL")
            cursor.execute("PRAGMA synchronous = NORMAL")
            cursor.execute("PRAGMA busy_timeout = 10000")
            cursor.execute("PRAGMA temp_store = MEMORY")
        finally:
            cursor.close()

    def column_type(self, column: Column) -> str:
        """Return the SQLite declaration for a column.

        Args:
            column: The column definition.

        Returns:
            The type and modifiers.
        """
        if column.primary_key and column.autoincrement:
            # SQLite only aliases the rowid - and therefore only
            # auto-increments - for exactly this declaration.
            return "INTEGER PRIMARY KEY AUTOINCREMENT"
        parts = [self._TYPES[column.type]]
        if column.primary_key:
            parts.append("PRIMARY KEY")
        if not column.nullable:
            parts.append("NOT NULL")
        if column.unique and not column.primary_key:
            parts.append("UNIQUE")
        if column.default is not None:
            parts.append(f"DEFAULT {column.default}")
        return " ".join(parts)


class PostgresDialect(Dialect):
    """PostgreSQL, for deployments where several hosts share one store.

    The SQL this class generates is complete and tested. Connecting is not
    exercised, because no driver is installed in the environment this module
    was built in - see the module docstring.

    Example:
        >>> dialect = PostgresDialect()
        >>> dialect.placeholder
        '%s'
        >>> dialect.supports_returning
        True
    """

    name = "postgresql"
    placeholder = "%s"
    supports_returning = True
    supports_savepoints = True

    #: Storage type to PostgreSQL type. Unlike SQLite these are enforced, so
    #: the mapping is load-bearing: ``JSONB`` rather than ``JSON`` because it is
    #: indexable, ``TIMESTAMPTZ`` rather than ``TIMESTAMP`` because the platform
    #: has exactly one timezone and storing an offset-naive instant loses it.
    _TYPES: Final[dict[ColumnType, str]] = {
        ColumnType.INTEGER: "BIGINT",
        ColumnType.REAL: "DOUBLE PRECISION",
        ColumnType.DECIMAL: "NUMERIC",
        ColumnType.TEXT: "TEXT",
        ColumnType.BOOLEAN: "BOOLEAN",
        ColumnType.TIMESTAMP: "TIMESTAMPTZ",
        ColumnType.DATE: "DATE",
        ColumnType.JSON: "JSONB",
        ColumnType.BLOB: "BYTEA",
    }

    def connect(self, target: str, *, timeout: float) -> Any:
        """Open a PostgreSQL connection.

        Args:
            target: The DSN.
            timeout: Connection timeout in seconds.

        Returns:
            The connection.

        Raises:
            DatabaseError: If no driver is installed, or the connection fails.
                The missing-driver case names the package to install rather
                than surfacing an ``ImportError`` from deep in the call stack.
        """
        import importlib  # noqa: PLC0415 - probing an optional dependency

        for module_name in ("psycopg", "psycopg2"):
            try:
                driver = importlib.import_module(module_name)
            except ImportError:
                continue
            try:
                connection = driver.connect(target, connect_timeout=int(timeout))
            except Exception as error:
                message = "could not connect to postgresql"
                raise DatabaseError(message, context={"driver": module_name}) from error
            self.configure_connection(connection)
            return connection

        message = "no postgresql driver is installed"
        raise DatabaseError(
            message,
            context={"tried": ["psycopg", "psycopg2"], "install": "pip install 'psycopg[binary]'"},
        )

    def configure_connection(self, connection: Any) -> None:
        """Set the session timezone to UTC.

        Args:
            connection: The connection to configure.

        The platform has exactly one timezone. A session inheriting the
        server's local zone would return offsets that differ by host, which
        would make two runs of the same experiment disagree about when
        something happened.
        """
        cursor = connection.cursor()
        try:
            cursor.execute("SET TIME ZONE 'UTC'")
        finally:
            cursor.close()

    def column_type(self, column: Column) -> str:
        """Return the PostgreSQL declaration for a column.

        Args:
            column: The column definition.

        Returns:
            The type and modifiers.
        """
        if column.primary_key and column.autoincrement:
            return "BIGSERIAL PRIMARY KEY"
        parts = [self._TYPES[column.type]]
        if column.primary_key:
            parts.append("PRIMARY KEY")
        if not column.nullable:
            parts.append("NOT NULL")
        if column.unique and not column.primary_key:
            parts.append("UNIQUE")
        if column.default is not None:
            parts.append(f"DEFAULT {column.default}")
        return " ".join(parts)

    def to_storage(self, value: Any, column_type: ColumnType) -> Any:
        """Adapt a value for PostgreSQL.

        Args:
            value: The value to store.
            column_type: The column's declared type.

        Returns:
            A bindable value. Timestamps stay as ``datetime`` objects because
            the driver binds them natively into ``TIMESTAMPTZ``; sending ISO
            text would make the server parse what it already had.

        Raises:
            ValidationError: If a timestamp is naive.
        """
        if value is None:
            return None
        if column_type is ColumnType.TIMESTAMP and isinstance(value, datetime):
            if value.tzinfo is None:
                message = "naive datetime cannot be stored"
                raise ValidationError(message, context={"value": value.isoformat()})
            return value.astimezone(UTC)
        if column_type is ColumnType.DECIMAL:
            return Decimal(str(value))
        return super().to_storage(value, column_type)

    def from_storage(self, value: Any, column_type: ColumnType) -> Any:
        """Adapt a value read from PostgreSQL.

        Args:
            value: The stored value.
            column_type: The column's declared type.

        Returns:
            The Python value. ``JSONB`` arrives already decoded, so it is
            passed through rather than parsed a second time.
        """
        if value is None:
            return None
        if column_type is ColumnType.JSON and not isinstance(value, (str, bytes)):
            return value
        return super().from_storage(value, column_type)


def dialect_for(backend: str) -> Dialect:
    """Return the dialect for a configured backend.

    Args:
        backend: ``sqlite``, ``memory`` or ``postgresql``.

    Returns:
        The dialect. ``memory`` maps to SQLite, which is what an in-memory
        database *is* - the distinction is where the file lives, and that is
        the engine's concern rather than the dialect's.

    Raises:
        ValidationError: If the backend is unknown.

    Example:
        >>> dialect_for("memory").name
        'sqlite'
        >>> dialect_for("postgresql").name
        'postgresql'
    """
    match backend:
        case "sqlite" | "memory":
            return SqliteDialect()
        case "postgresql":
            return PostgresDialect()
        case _:
            message = "unknown database backend"
            raise ValidationError(
                message,
                context={"backend": backend, "valid": ["sqlite", "memory", "postgresql"]},
            )
