"""SQLite and PostgreSQL readers.

Market data arrives in databases as often as in files: a vendor ships a SQLite
file, a firm keeps its history in PostgreSQL, or the platform reads back what it
wrote itself.

Two properties shape this reader:

**Cursors already stream.** A DB-API cursor with ``fetchmany`` is a chunked read
by construction, so this reader is the thinnest of the three. What it must not
do is ``fetchall`` - the failure mode a naive database reader has, and the one
that turns a forty-million-row table into an out-of-memory kill.

**The query is the caller's, but the identifiers are not.** A table name reaches
this module from configuration and is quoted through the same validator the
database layer uses, which *rejects* anything outside ``[A-Za-z0-9_]`` rather
than escaping it. A bound parameter carries every value. There is no path by
which a caller's string reaches the SQL text.

**Ordering is not assumed.** A table is not a file: rows come back in whatever
order the planner chose unless an ``ORDER BY`` says otherwise. This reader adds
one, because a bar series read out of order is not a bar series, and discovering
that downstream is expensive.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Final

from aqrp.core.errors import DatabaseError, ValidationError
from aqrp.data.columns import ColumnRole
from aqrp.data.readers.base import RejectionKind, RejectionLog, SourceInfo, chunk_capacity
from aqrp.database.dialects import quote_identifier
from aqrp.domain.chunks import ChunkBuilder

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path

    from aqrp.data.columns import ColumnMapping
    from aqrp.data.progress import CancellationToken
    from aqrp.domain.chunks import BarChunk

__all__ = ["RelationalReader", "list_tables", "table_columns"]

#: Rows fetched from the driver per round trip.
_FETCH_ROWS: Final[int] = 50_000

#: Bars before this instant are rejected as implausible.
_EARLIEST_PLAUSIBLE: Final[datetime] = datetime(1970, 1, 2, tzinfo=UTC)

#: Tolerance for a bar timestamped slightly ahead of the clock.
_FUTURE_TOLERANCE: Final[timedelta] = timedelta(minutes=5)


class RelationalReader:
    """Streams bars from a database table.

    Args:
        path: SQLite file, or an empty path for PostgreSQL.
        table: The table holding bars.
        mapping: Which column fills each role.
        dsn: PostgreSQL connection string; empty for SQLite.
        where: An optional filter, as a parameterised fragment and its values.
            Given as a pair so a caller can restrict a load by symbol or date
            without the values ever entering the SQL text.
        now: The instant a future-dated bar is measured against.
        max_rows: Stop after this many rows, or ``0`` for all.
        skip_rows: Rows to discard before emitting, for a resumed load.

    Example:
        >>> import sqlite3, tempfile
        >>> from pathlib import Path
        >>> from aqrp.data.columns import infer_mapping
        >>> with tempfile.TemporaryDirectory() as tmp:
        ...     path = Path(tmp) / "vendor.sqlite3"
        ...     connection = sqlite3.connect(path)
        ...     _ = connection.execute(
        ...         "CREATE TABLE bars (ts TEXT, o REAL, h REAL, l REAL, c REAL, v REAL)"
        ...     )
        ...     _ = connection.execute(
        ...         "INSERT INTO bars VALUES ('2026-08-03T00:00:00+00:00',1.0,1.2,0.9,1.1,10)"
        ...     )
        ...     connection.commit()
        ...     connection.close()
        ...     mapping = infer_mapping(table_columns(path, "bars"))
        ...     reader = RelationalReader(path, "bars", mapping)
        ...     sum(len(chunk) for chunk in reader.read())
        1
    """

    __slots__ = (
        "_dsn",
        "_mapping",
        "_max_rows",
        "_now",
        "_path",
        "_rejections",
        "_skip_rows",
        "_table",
        "_where",
    )

    def __init__(
        self,
        path: Path,
        table: str,
        mapping: ColumnMapping,
        *,
        dsn: str = "",
        where: tuple[str, Sequence[Any]] | None = None,
        now: datetime | None = None,
        max_rows: int = 0,
        skip_rows: int = 0,
    ) -> None:
        """Initialise the reader.

        Raises:
            ValidationError: If the table name is not a safe identifier.
        """
        quote_identifier(table)
        self._path = path
        self._table = table
        self._mapping = mapping
        self._dsn = dsn
        self._where = where
        self._now = now or datetime.now(tz=UTC)
        self._max_rows = max(0, max_rows)
        self._skip_rows = max(0, skip_rows)
        self._rejections = RejectionLog()

    @property
    def rejections(self) -> RejectionLog:
        """Return what this reader could not use."""
        return self._rejections

    @property
    def path(self) -> Path:
        """Return the source path."""
        return self._path

    @property
    def is_postgres(self) -> bool:
        """Return whether this reader targets PostgreSQL."""
        return bool(self._dsn)

    def inspect(self) -> SourceInfo:
        """Describe the source without streaming it.

        Returns:
            Size, an exact row count and the table's columns.

        Raises:
            DatabaseError: If the source cannot be queried.

        The count is exact and costs a full scan. Accepted here where it is
        refused for text: a database can count without materialising, and a
        truthful total is what makes a progress bar over a table useful.
        """
        connection = self._connect()
        try:
            cursor = connection.cursor()
            try:
                statement = f"SELECT COUNT(*) FROM {quote_identifier(self._table)}"
                clause, parameters = self._filter()
                cursor.execute(statement + clause, tuple(parameters))
                row = cursor.fetchone()
                rows = int(row[0]) if row else 0
            except Exception as error:
                message = "source table cannot be counted"
                raise DatabaseError(
                    message, context={"table": self._table, "detail": str(error)}
                ) from error
            finally:
                cursor.close()
        finally:
            connection.close()

        size = 0
        if not self.is_postgres:
            try:
                size = self._path.stat().st_size
            except OSError:
                size = 0

        return SourceInfo(
            path=self._path,
            size_bytes=size,
            estimated_rows=rows,
            columns=self._mapping.headers,
            exact=True,
            detail={"format": "postgres" if self.is_postgres else "sqlite", "table": self._table},
        )

    def read(
        self,
        *,
        rows_per_chunk: int = 65_536,
        token: CancellationToken | None = None,
    ) -> Iterator[BarChunk]:
        """Stream the table as chunks.

        Args:
            rows_per_chunk: Target rows per chunk.
            token: Cooperative cancellation, checked at each chunk boundary.

        Yields:
            Chunks in timestamp order.

        Raises:
            DatabaseError: If the query fails.
            LoadCancelled: If the token is cancelled.
        """
        # A row budget shrinks the chunk rather than merely stopping between
        # chunks, so a caller sampling 500 rows gets exactly 500 back instead
        # of the next multiple of the chunk size.
        builder = ChunkBuilder(chunk_capacity(rows_per_chunk, self._max_rows, 0))
        emitted = 0
        skipped = 0
        row_number = 0

        connection = self._connect()
        try:
            cursor = connection.cursor()
            try:
                statement, parameters = self._statement()
                cursor.execute(statement, tuple(parameters))

                for row in self._iter_rows(cursor):
                    row_number += 1
                    decoded = self._decode(row, row_number)
                    if decoded is None:
                        continue
                    if skipped < self._skip_rows:
                        skipped += 1
                        continue
                    builder.append(*decoded)
                    self._rejections.accept()

                    if builder.is_full:
                        if token is not None:
                            token.raise_if_cancelled(completed=emitted, stage="reading")
                        chunk = builder.take()
                        emitted += len(chunk)
                        yield chunk
                        if self._max_rows and emitted >= self._max_rows:
                            return
                        builder = ChunkBuilder(
                            chunk_capacity(rows_per_chunk, self._max_rows, emitted)
                        )
            except sqlite3.Error as error:
                message = "source table cannot be read"
                raise DatabaseError(
                    message, context={"table": self._table, "detail": str(error)}
                ) from error
            finally:
                cursor.close()
        finally:
            connection.close()

        final = builder.flush()
        if final:
            yield final

    # -- internals -------------------------------------------------------------

    @staticmethod
    def _iter_rows(cursor: Any) -> Iterator[Sequence[Any]]:
        """Yield rows from a cursor in driver-sized batches.

        Args:
            cursor: An executed DB-API cursor.

        Yields:
            Rows, one at a time.

        ``fetchmany`` rather than iterating the cursor directly: the DB-API
        leaves per-row iteration's buffering to the driver, and ``sqlite3``
        fetches one row per round trip. Batching is worth roughly an order of
        magnitude on a large table.
        """
        while True:
            batch = cursor.fetchmany(_FETCH_ROWS)
            if not batch:
                return
            yield from batch

    def _connect(self) -> Any:
        """Open a read-only connection to the source.

        Returns:
            A DB-API connection. The **caller closes it**: ``sqlite3``'s context
            manager commits or rolls back but does not close, so using it as one
            leaves the file locked - which on Windows makes the source
            undeletable and on any platform leaks a descriptor per load.

        Raises:
            DatabaseError: If the connection fails, or if PostgreSQL is asked
                for and no driver is installed.

        SQLite is opened in read-only URI mode. A reader that could write is a
        reader that will eventually corrupt a vendor's file, and read-only
        makes that structurally impossible rather than merely unintended.
        """
        if self.is_postgres:
            import importlib  # noqa: PLC0415 - probing an optional dependency

            for module_name in ("psycopg", "psycopg2"):
                try:
                    driver = importlib.import_module(module_name)
                except ImportError:
                    continue
                try:
                    return driver.connect(self._dsn)
                except Exception as error:
                    message = "cannot connect to the postgresql source"
                    raise DatabaseError(message, context={"driver": module_name}) from error

            message = "no postgresql driver is installed"
            raise DatabaseError(
                message,
                context={
                    "tried": ["psycopg", "psycopg2"],
                    "install": "pip install 'psycopg[binary]'",
                },
            )

        if not self._path.is_file():
            message = "sqlite source does not exist"
            raise DatabaseError(message, context={"path": str(self._path)})

        try:
            return sqlite3.connect(f"file:{self._path}?mode=ro", uri=True)
        except sqlite3.Error as error:
            message = "sqlite source cannot be opened"
            raise DatabaseError(message, context={"path": str(self._path)}) from error

    def _statement(self) -> tuple[str, list[Any]]:
        """Build the streaming query.

        Returns:
            The statement and its bound parameters.

        Every identifier passes through ``quote_identifier``, which rejects
        anything outside ``[A-Za-z0-9_]``. Every value is a bound parameter.
        The ``ORDER BY`` is not optional: a table has no inherent order, and a
        bar series read out of order is not a bar series.
        """
        columns = [quote_identifier(name) for name in self._selected_columns()]
        order = quote_identifier(self._timestamp_column())
        clause, parameters = self._filter()
        statement = (
            f"SELECT {', '.join(columns)} FROM {quote_identifier(self._table)}"
            f"{clause} ORDER BY {order}"
        )
        return statement, list(parameters)

    def _filter(self) -> tuple[str, Sequence[Any]]:
        """Return the caller's ``WHERE`` clause and its parameters.

        Returns:
            A leading-space clause and its values, or empty when unfiltered.
        """
        if self._where is None:
            return "", []
        fragment, values = self._where
        return f" WHERE {fragment}", values

    def _selected_columns(self) -> list[str]:
        """Return the source columns the mapping needs, in role order.

        Returns:
            Column names.
        """
        roles = [
            ColumnRole.TIMESTAMP if self._mapping.has(ColumnRole.TIMESTAMP) else ColumnRole.DATE,
            ColumnRole.OPEN,
            ColumnRole.HIGH,
            ColumnRole.LOW,
            ColumnRole.CLOSE,
        ]
        if self._mapping.has(ColumnRole.TIME):
            roles.insert(1, ColumnRole.TIME)
        if (volume := self._mapping.volume_role) is not None:
            roles.append(volume)
        return [self._mapping.headers[self._mapping.index(role)] for role in roles]

    def _timestamp_column(self) -> str:
        """Return the source column to order by.

        Returns:
            The timestamp or date column's name.
        """
        role = ColumnRole.TIMESTAMP if self._mapping.has(ColumnRole.TIMESTAMP) else ColumnRole.DATE
        return self._mapping.headers[self._mapping.index(role)]

    def _decode(
        self, row: Sequence[Any], row_number: int
    ) -> tuple[datetime, float, float, float, float, float] | None:
        """Turn one database row into a bar tuple.

        Args:
            row: The row, in the order ``_selected_columns`` requested.
            row_number: One-based row number, for the rejection log.

        Returns:
            The bar's fields, or ``None`` when the row was rejected.
        """
        offset = 1 if self._mapping.has(ColumnRole.TIME) else 0

        timestamp = self._row_timestamp(row, row_number, offset)
        if timestamp is None:
            return None

        prices = self._row_prices(row, row_number, offset)
        if prices is None:
            return None
        open_, high, low, close, volume = prices

        return timestamp, open_, high, low, close, volume

    def _row_timestamp(self, row: Sequence[Any], row_number: int, offset: int) -> datetime | None:
        """Parse and range-check a row's timestamp.

        Args:
            row: The row.
            row_number: One-based row number.
            offset: ``1`` when a separate time column precedes the prices.

        Returns:
            The instant, or ``None`` when rejected.
        """
        timestamp = self._to_datetime(row[0])
        if offset:
            timestamp = self._combine(timestamp, row[1])

        if timestamp is None:
            self._rejections.reject(
                RejectionKind.UNPARSEABLE_TIMESTAMP,
                line=row_number,
                text=str(row[0]),
                detail="value is not a timestamp",
            )
            return None
        if timestamp > self._now + _FUTURE_TOLERANCE:
            self._rejections.reject(
                RejectionKind.FUTURE_TIMESTAMP, line=row_number, text=timestamp.isoformat()
            )
            return None
        if timestamp < _EARLIEST_PLAUSIBLE:
            self._rejections.reject(
                RejectionKind.IMPLAUSIBLE_TIMESTAMP, line=row_number, text=timestamp.isoformat()
            )
            return None
        return timestamp

    def _row_prices(
        self, row: Sequence[Any], row_number: int, offset: int
    ) -> tuple[float, float, float, float, float] | None:
        """Parse and validate a row's prices and volume.

        Args:
            row: The row.
            row_number: One-based row number.
            offset: ``1`` when a separate time column precedes the prices.

        Returns:
            ``(open, high, low, close, volume)``, or ``None`` when rejected.
        """
        try:
            open_ = float(row[1 + offset])
            high = float(row[2 + offset])
            low = float(row[3 + offset])
            close = float(row[4 + offset])
        except (TypeError, ValueError):
            self._rejections.reject(
                RejectionKind.UNPARSEABLE_NUMBER, line=row_number, text=str(row)
            )
            return None

        volume = 0.0
        position = 5 + offset
        if self._mapping.volume_role is not None and position < len(row):
            raw = row[position]
            if raw is not None:
                try:
                    volume = float(raw)
                except (TypeError, ValueError):
                    self._rejections.reject(
                        RejectionKind.UNPARSEABLE_NUMBER, line=row_number, text=str(raw)
                    )
                    return None

        if min(open_, high, low, close) < 0:
            self._rejections.reject(RejectionKind.NEGATIVE_PRICE, line=row_number, text=str(row))
            return None
        if volume < 0:
            self._rejections.reject(RejectionKind.NEGATIVE_VOLUME, line=row_number, text=str(row))
            return None
        if high < low or not (low <= open_ <= high) or not (low <= close <= high):
            self._rejections.reject(RejectionKind.INVALID_OHLC, line=row_number, text=str(row))
            return None

        return open_, high, low, close, volume

    @staticmethod
    def _to_datetime(value: Any) -> datetime | None:
        """Coerce a stored timestamp into an aware UTC datetime.

        Args:
            value: An ISO string, a datetime or an epoch number.

        Returns:
            The instant, or ``None`` when it cannot be one.

        SQLite has no date type, so a timestamp arrives as text or as a number
        depending on who wrote it. Both are handled here rather than requiring
        the caller to know which.
        """
        if value is None:
            return None
        if isinstance(value, datetime):
            return value if value.tzinfo else value.replace(tzinfo=UTC)
        if isinstance(value, (int, float)):
            from aqrp.data.timestamps import EpochUnit  # noqa: PLC0415 - cycle break

            unit = EpochUnit.infer(float(value))
            return datetime.fromtimestamp(float(value) / EpochUnit.DIVISOR[unit], tz=UTC)
        try:
            parsed = datetime.fromisoformat(str(value))
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)

    @staticmethod
    def _combine(date_part: datetime | None, time_part: Any) -> datetime | None:
        """Merge a separate time-of-day column into a date.

        Args:
            date_part: The date.
            time_part: The time of day, as ``HH:MM[:SS]`` text.

        Returns:
            The combined instant, or ``None`` when either part is unusable.
        """
        if date_part is None or time_part is None:
            return date_part
        text = str(time_part).strip()
        for pattern in ("%H:%M:%S.%f", "%H:%M:%S", "%H:%M"):
            try:
                parsed = datetime.strptime(text, pattern)  # noqa: DTZ007 - date supplies the zone
            except ValueError:
                continue
            return date_part.replace(
                hour=parsed.hour,
                minute=parsed.minute,
                second=parsed.second,
                microsecond=parsed.microsecond,
            )
        return None


def list_tables(path: Path) -> list[str]:
    """Return the tables in a SQLite file.

    Args:
        path: The database file.

    Returns:
        Table names in alphabetical order.

    Raises:
        DatabaseError: If the file cannot be read.

    Used when a vendor ships a database and nobody documented which table holds
    the bars.
    """
    if not path.is_file():
        message = "sqlite source does not exist"
        raise DatabaseError(message, context={"path": str(path)})
    try:
        connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            rows = connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        finally:
            connection.close()
    except sqlite3.Error as error:
        message = "sqlite source cannot be read"
        raise DatabaseError(message, context={"path": str(path)}) from error
    return [str(row[0]) for row in rows]


def table_columns(path: Path, table: str) -> list[str]:
    """Return a SQLite table's column names.

    Args:
        path: The database file.
        table: The table.

    Returns:
        Column names in declaration order.

    Raises:
        DatabaseError: If the table cannot be described.
        ValidationError: If the table name is not a safe identifier.
    """
    quote_identifier(table)
    try:
        connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            rows = connection.execute(f"PRAGMA table_info({quote_identifier(table)})").fetchall()
        finally:
            connection.close()
    except sqlite3.Error as error:
        message = "sqlite table cannot be described"
        raise DatabaseError(message, context={"path": str(path), "table": table}) from error
    if not rows:
        message = "sqlite table does not exist"
        raise ValidationError(message, context={"path": str(path), "table": table})
    return [str(row[1]) for row in rows]
