"""The generic repository.

One base class implements every operation the platform's seventeen repositories
need: CRUD, bulk insert and update, streaming reads, filtering, sorting,
pagination, search, existence checks and duplicate detection. A concrete
repository declares which table it owns and how to convert between a row and a
record; it inherits everything else.

This is the difference between a persistence layer that is four hundred lines
and one that is seven thousand. It is also what makes a change to how, say,
pagination works a one-line change rather than seventeen.

**Records, not domain models.** A repository stores :class:`Record` values -
flat mappings matching the table's columns. Domain models are converted to and
from records at the boundary by :mod:`aqrp.database.records`. Keeping the two
apart means the schema can gain a column without touching a frozen domain
dataclass, and a domain model can gain a derived property without a migration.

**Writes require a unit of work.** Every repository is constructed with one, and
the connection it writes on is the unit's. There is no path by which a
repository write escapes its caller's transaction.
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from aqrp.core.errors import DataIntegrityError, NotFoundError, ValidationError
from aqrp.database.dialects import quote_identifier
from aqrp.database.query import Direction, Operator, Query
from aqrp.observability.logging.adapters import get_database_logger
from aqrp.observability.logging.levels import TRACE

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence

    from aqrp.database.dialects import Dialect
    from aqrp.database.schema import Table
    from aqrp.database.session import UnitOfWork

__all__ = ["Page", "Record", "Repository"]

_LOGGER = get_database_logger("repository")


#: Rows per batch when writing in bulk. Large enough that per-batch overhead
#: disappears, small enough that a failed batch is cheap to retry and that the
#: parameter list stays under SQLite's variable limit (999 by default) for any
#: table in the schema.
DEFAULT_BATCH_SIZE = 500

#: Rows fetched per driver round trip when streaming.
DEFAULT_STREAM_SIZE = 1000

#: A record: a flat mapping keyed by column name.
Record = dict[str, Any]


class Page[T]:
    """One page of results plus the counts needed to render a pager.

    Attributes:
        items: The rows on this page.
        total: Total matching rows, ignoring pagination.
        number: One-based page number.
        size: Rows per page.

    Example:
        >>> page = Page([1, 2, 3], total=10, number=1, size=3)
        >>> page.pages, page.has_next, page.has_previous
        (4, True, False)
    """

    __slots__ = ("items", "number", "size", "total")

    def __init__(self, items: list[T], *, total: int, number: int, size: int) -> None:
        """Initialise the page."""
        self.items = items
        self.total = total
        self.number = number
        self.size = size

    @property
    def pages(self) -> int:
        """Return the total number of pages."""
        if self.size <= 0:
            return 0
        return (self.total + self.size - 1) // self.size

    @property
    def has_next(self) -> bool:
        """Return whether a further page exists."""
        return self.number < self.pages

    @property
    def has_previous(self) -> bool:
        """Return whether an earlier page exists."""
        return self.number > 1

    def __len__(self) -> int:
        """Return the number of items on this page."""
        return len(self.items)

    def __iter__(self) -> Iterator[T]:
        """Iterate over this page's items."""
        return iter(self.items)

    def __repr__(self) -> str:
        """Return a debug representation."""
        return f"Page(items={len(self.items)}, total={self.total}, page={self.number}/{self.pages})"


class Repository(ABC):
    """Persistence for one table.

    Args:
        unit: The unit of work whose transaction and connection this repository
            participates in.

    Subclasses declare :attr:`table` and :attr:`identifier`. Everything else is
    inherited.
    """

    #: The table this repository owns. Declared by each subclass.
    table: Table

    #: The column holding the domain identifier - ``run_id``, ``trade_id`` and
    #: so on. Repositories address rows by this rather than by the surrogate
    #: integer key, because it is the identifier the rest of the platform knows.
    identifier: str = ""

    def __init__(self, unit: UnitOfWork) -> None:
        """Initialise the repository."""
        self._unit = unit

    # -- context ---------------------------------------------------------------

    @property
    def unit(self) -> UnitOfWork:
        """Return the unit of work this repository participates in."""
        return self._unit

    @property
    def dialect(self) -> Dialect:
        """Return the SQL dialect in use."""
        return self._unit.database.dialect

    @property
    def name(self) -> str:
        """Return the table name."""
        return self.table.name

    # -- conversion ------------------------------------------------------------

    def to_record(self, row: Any) -> Record:
        """Convert a driver row into a record.

        Args:
            row: The driver row.

        Returns:
            A mapping keyed by column name, with every value adapted back to
            its Python type.
        """
        adapt = self.dialect.from_storage
        return {column.name: adapt(row[column.name], column.type) for column in self.table.columns}

    def to_storage(self, record: Mapping[str, Any], columns: Sequence[str]) -> list[Any]:
        """Convert a record into bound parameters.

        Args:
            record: The record.
            columns: Columns to extract, in statement order.

        Returns:
            One adapted value per column, ``None`` where the record is silent.

        Raises:
            ValidationError: If a non-nullable column is missing. Caught here
                rather than at the driver, because the driver's message names a
                constraint rather than the field a caller forgot.
        """
        adapt = self.dialect.to_storage
        values: list[Any] = []
        for name in columns:
            column = self.table.column(name)
            value = record.get(name)
            if value is None and not column.nullable and column.default is None:
                message = "required column is missing"
                raise ValidationError(message, context={"table": self.name, "column": name})
            values.append(adapt(value, column.type))
        return values

    # -- reads -----------------------------------------------------------------

    def get(self, identifier: str) -> Record:
        """Return one record by its domain identifier.

        Args:
            identifier: The identifier value.

        Returns:
            The record.

        Raises:
            NotFoundError: If no such row exists.
        """
        found = self.find(identifier)
        if found is None:
            message = "record not found"
            raise NotFoundError(
                message, context={"table": self.name, self._identifier_column(): identifier}
            )
        return found

    def find(self, identifier: str) -> Record | None:
        """Return one record by its domain identifier, or ``None``.

        Args:
            identifier: The identifier value.

        Returns:
            The record, or ``None`` when absent. The distinction from
            :meth:`get` is deliberate: "absent" is an expected answer to a
            lookup and an exceptional one to a fetch.
        """
        rows = self.select(Query.by(self._identifier_column(), identifier).paginate(1, 1))
        return rows[0] if rows else None

    def find_by(self, column: str, value: Any) -> Record | None:
        """Return the first record matching one column.

        Args:
            column: Column name.
            value: The value to match.

        Returns:
            The record, or ``None``.
        """
        rows = self.select(Query.by(column, value).paginate(1, 1))
        return rows[0] if rows else None

    def select(self, query: Query | None = None) -> list[Record]:
        """Return every record matching a query.

        Args:
            query: The specification, or ``None`` for the whole table.

        Returns:
            The matching records.

        Raises:
            ValidationError: If the query names a column the table does not
                declare.
        """
        specification = query or Query()
        statement, parameters = self._select_statement(specification)
        rows = self._unit.fetch_all(statement, parameters)
        return [self.to_record(row) for row in rows]

    def stream(
        self, query: Query | None = None, *, batch_size: int = DEFAULT_STREAM_SIZE
    ) -> Iterator[Record]:
        """Yield matching records without materialising the result.

        Args:
            query: The specification, or ``None`` for the whole table.
            batch_size: Rows per driver round trip.

        Yields:
            Records, one at a time.

        Raises:
            DatabaseError: If the statement fails.

        The cursor is opened on the *unit's* connection, so a stream sees the
        transaction's own uncommitted writes. Borrowing a second connection
        would be simpler and would silently return stale rows to a caller that
        had just written them - a repository method that cannot see its own
        transaction is a trap, not an optimisation.

        The cursor is closed when the iterator is exhausted or garbage
        collected, and in either case before the unit commits.
        """
        specification = query or Query()
        statement, parameters = self._select_statement(specification)
        cursor = self._unit.connection.raw.cursor()
        try:
            if parameters:
                cursor.execute(statement, tuple(parameters))
            else:
                cursor.execute(statement)
            while True:
                batch = cursor.fetchmany(batch_size)
                if not batch:
                    return
                for row in batch:
                    yield self.to_record(row)
        finally:
            cursor.close()

    def paginate(
        self, query: Query | None = None, *, number: int = 1, size: int = 100
    ) -> Page[Record]:
        """Return one page of results together with the total count.

        Args:
            query: The specification.
            number: One-based page number.
            size: Rows per page.

        Returns:
            The page. The count query runs against the same filters with the
            page removed, so ``total`` is the number of matches rather than the
            number returned.
        """
        specification = (query or Query()).unpaged()
        total = self.count(specification)
        items = self.select(specification.paginate(number, size))
        return Page(items, total=total, number=number, size=size)

    def search(self, term: str, *columns: str, limit: int = 100) -> list[Record]:
        """Return records whose text columns contain a term.

        Args:
            term: The search term, matched as a substring.
            *columns: Columns to search; defaults to every text column.
            limit: Maximum rows returned.

        Returns:
            The matches.

        Substring matching via ``LIKE`` rather than a full-text index. It is
        honest about what it is: adequate for a knowledge base of thousands of
        entries, and not a search engine. A real index belongs with the
        knowledge module, which is where the ranking requirements live.
        """
        return self.select(Query().search(term, *columns).paginate(1, limit))

    def count(self, query: Query | None = None) -> int:
        """Return how many records match.

        Args:
            query: The specification, or ``None`` for every row.

        Returns:
            The count.
        """
        specification = (query or Query()).unpaged()
        where, parameters = specification.compile_where(self.table, self.dialect)
        statement = f"SELECT COUNT(*) FROM {quote_identifier(self.name)}{where}"
        return int(self._unit.fetch_value(statement, parameters) or 0)

    def exists(self, identifier: str) -> bool:
        """Return whether a record with this identifier exists.

        Args:
            identifier: The identifier value.

        Returns:
            ``True`` when present.
        """
        return self.count(Query.by(self._identifier_column(), identifier)) > 0

    def all_identifiers(self) -> list[str]:
        """Return every domain identifier in the table.

        Returns:
            The identifiers, in insertion order.
        """
        # Quoting inline rather than through a local: the architecture test
        # reads these statements and can only see that a fragment is validated
        # when the validating call is at the interpolation point.
        statement = (
            f"SELECT {quote_identifier(self._identifier_column())} "
            f"FROM {quote_identifier(self.name)} "
            f"ORDER BY {quote_identifier('id')}"
        )
        return [row[0] for row in self._unit.fetch_all(statement)]

    def latest(self, limit: int = 10) -> list[Record]:
        """Return the most recently created records.

        Args:
            limit: Maximum rows.

        Returns:
            The records, newest first.
        """
        query = (
            Query()
            # `created_at` alone is not a total order: two rows written in the
            # same batch share a timestamp. The surrogate key is monotonic, so
            # it breaks the tie and makes "newest" deterministic.
            .order_by("created_at", Direction.DESC)
            .order_by("id", Direction.DESC)
            .paginate(1, limit)
        )
        return self.select(query)

    # -- writes ----------------------------------------------------------------

    def add(self, record: Mapping[str, Any]) -> Record:
        """Insert one record.

        Args:
            record: The record. ``created_at`` and ``updated_at`` are filled in
                when absent, so a caller never has to remember them and two
                callers cannot disagree about the format.

        Returns:
            The record as stored, including the timestamps.

        Raises:
            DataIntegrityError: If the insert violates a constraint - almost
                always a duplicate identifier.
            ValidationError: If a required column is missing.
        """
        prepared = self._stamp(record, creating=True)
        self._require_columns(prepared)
        columns = self._writable_columns(prepared)
        statement = self.dialect.insert(self.table, columns)
        self._write(statement, self.to_storage(prepared, columns))
        return prepared

    def add_all(
        self, records: Iterable[Mapping[str, Any]], *, batch_size: int = DEFAULT_BATCH_SIZE
    ) -> int:
        """Insert many records in batches.

        The platform's bulk write path, used by the backtest engine to persist
        a run's trades. Batched rather than one-by-one because the per-statement
        overhead - parse, plan, round trip - dominates at this volume; batching
        is worth roughly an order of magnitude.

        Args:
            records: The records to insert.
            batch_size: Rows per driver call.

        Returns:
            The number of rows inserted.

        Raises:
            DataIntegrityError: If any batch violates a constraint. The whole
                unit of work rolls back, so a partial batch is never left
                behind.
            ValidationError: If a record omits a column that is required and has
                no default.

        Records need not all carry the same keys. The statement is built from
        the *union* of the columns any record supplies, and a record silent
        about one of them writes ``NULL`` there. Requiring a uniform shape would
        be simpler to implement and wrong in the common case: optional columns
        are optional, and a caller that omits ``expires_at`` on some rows has
        not made a mistake. What is still caught is a *required* column missing,
        which :meth:`to_storage` refuses per record.
        """
        prepared = [self._stamp(record, creating=True) for record in records]
        if not prepared:
            return 0

        for candidate in prepared:
            self._require_columns(candidate)
        columns = self._union_columns(prepared)
        statement = self.dialect.insert(self.table, columns)
        return self._write_batches(statement, prepared, columns, batch_size)

    def upsert(self, record: Mapping[str, Any]) -> Record:
        """Insert a record, or update it if the identifier already exists.

        Args:
            record: The record.

        Returns:
            The record as stored.

        Raises:
            DataIntegrityError: If the write violates another constraint.

        ``created_at`` is preserved on update: an upsert that overwrote it would
        make "when was this first seen?" unanswerable, which is exactly the
        question an upserted row is usually asked.
        """
        prepared = self._stamp(record, creating=True)
        self._require_columns(prepared)
        columns = self._writable_columns(prepared)
        statement = self.dialect.upsert(
            self.table,
            columns,
            (self._identifier_column(),),
            preserve=("created_at",),
        )
        self._write(statement, self.to_storage(prepared, columns))
        return prepared

    def upsert_all(
        self, records: Iterable[Mapping[str, Any]], *, batch_size: int = DEFAULT_BATCH_SIZE
    ) -> int:
        """Insert or update many records in batches.

        Args:
            records: The records.
            batch_size: Rows per driver call.

        Returns:
            The number of rows written.
        """
        prepared = [self._stamp(record, creating=True) for record in records]
        if not prepared:
            return 0

        for candidate in prepared:
            self._require_columns(candidate)
        columns = self._union_columns(prepared)
        statement = self.dialect.upsert(
            self.table, columns, (self._identifier_column(),), preserve=("created_at",)
        )
        return self._write_batches(statement, prepared, columns, batch_size)

    def update(self, identifier: str, changes: Mapping[str, Any]) -> Record:
        """Apply partial changes to one record.

        Args:
            identifier: Which record to change.
            changes: Columns to set. ``updated_at`` is refreshed automatically.

        Returns:
            The record as it now stands.

        Raises:
            NotFoundError: If no such record exists.
            ValidationError: If ``changes`` is empty, or names an unknown
                column. An empty update is always a caller bug; performing it
                as a no-op would hide the bug and refresh the timestamp for no
                reason.
        """
        if not changes:
            message = "update requires at least one change"
            raise ValidationError(message, context={"table": self.name})

        existing = self.get(identifier)
        updates = {
            name: value
            for name, value in changes.items()
            if name not in ("id", self._identifier_column(), "created_at")
        }
        updates["updated_at"] = datetime.now(tz=UTC)

        columns = list(updates)
        assignments = ", ".join(
            f"{quote_identifier(name)} = {self.dialect.placeholder}" for name in columns
        )
        statement = (
            f"UPDATE {quote_identifier(self.name)} SET {assignments} "
            f"WHERE {quote_identifier(self._identifier_column())} = {self.dialect.placeholder}"
        )
        parameters = [*self.to_storage(updates, columns), identifier]
        self._write(statement, parameters)
        return {**existing, **updates}

    def update_where(self, query: Query, changes: Mapping[str, Any]) -> int:
        """Apply the same changes to every matching record.

        Args:
            query: Which records to change.
            changes: Columns to set.

        Returns:
            Rows affected.

        Raises:
            ValidationError: If ``changes`` is empty, or the query has no
                filters. An unfiltered bulk update rewrites the whole table;
                refusing it is worth the inconvenience of one explicit
                ``Query().where(...)``.
        """
        if not changes:
            message = "update requires at least one change"
            raise ValidationError(message, context={"table": self.name})
        if not query.filters and not query.search_term:
            message = "refusing an unfiltered bulk update"
            raise ValidationError(message, context={"table": self.name})

        updates = dict(changes)
        updates["updated_at"] = datetime.now(tz=UTC)
        columns = list(updates)

        where, where_parameters = query.unpaged().compile_where(self.table, self.dialect)
        assignments = ", ".join(
            f"{quote_identifier(name)} = {self.dialect.placeholder}" for name in columns
        )
        statement = f"UPDATE {quote_identifier(self.name)} SET {assignments}{where}"
        parameters = [*self.to_storage(updates, columns), *where_parameters]
        return self._write(statement, parameters)

    def update_all(
        self,
        records: Iterable[Mapping[str, Any]],
        *,
        columns: Sequence[str] | None = None,
        batch_size: int = DEFAULT_BATCH_SIZE,
    ) -> int:
        """Apply many per-record updates in batches.

        Args:
            records: Records, each carrying the identifier and the columns to
                set.
            columns: Columns to write; inferred from the first record when
                omitted.
            batch_size: Rows per driver call.

        Returns:
            Rows affected.

        Raises:
            ValidationError: If a record omits the identifier, or if no
                updatable columns remain.
        """
        prepared = list(records)
        if not prepared:
            return 0

        key = self._identifier_column()
        targets = (
            list(columns)
            if columns is not None
            else [
                name
                for name in self._writable_columns(prepared[0])
                if name not in (key, "created_at")
            ]
        )
        if not targets:
            message = "bulk update has no columns to write"
            raise ValidationError(message, context={"table": self.name})
        if "updated_at" not in targets and self.table.has_column("updated_at"):
            targets.append("updated_at")

        assignments = ", ".join(
            f"{quote_identifier(name)} = {self.dialect.placeholder}" for name in targets
        )
        statement = (
            f"UPDATE {quote_identifier(self.name)} SET {assignments} "
            f"WHERE {quote_identifier(key)} = {self.dialect.placeholder}"
        )

        now = datetime.now(tz=UTC)
        rows: list[list[Any]] = []
        for index, record in enumerate(prepared):
            identifier = record.get(key)
            if identifier is None:
                message = "bulk update requires an identifier on every record"
                raise ValidationError(message, context={"table": self.name, "record_index": index})
            values = {**record, "updated_at": record.get("updated_at") or now}
            rows.append([*self.to_storage(values, targets), identifier])

        return self._write_rows(statement, rows, batch_size)

    def remove(self, identifier: str) -> bool:
        """Delete one record.

        Args:
            identifier: Which record to delete.

        Returns:
            ``True`` when a row was deleted, ``False`` when there was none.
            Returning a boolean rather than raising: deleting something already
            absent is the outcome the caller wanted.
        """
        statement = (
            f"DELETE FROM {quote_identifier(self.name)} "
            f"WHERE {quote_identifier(self._identifier_column())} = {self.dialect.placeholder}"
        )
        return self._write(statement, [identifier]) > 0

    def remove_where(self, query: Query) -> int:
        """Delete every matching record.

        Args:
            query: Which records to delete.

        Returns:
            Rows deleted.

        Raises:
            ValidationError: If the query has no filters. Use :meth:`clear` to
                empty a table deliberately.
        """
        if not query.filters and not query.search_term:
            message = "refusing an unfiltered bulk delete"
            raise ValidationError(message, context={"table": self.name})
        where, parameters = query.unpaged().compile_where(self.table, self.dialect)
        statement = f"DELETE FROM {quote_identifier(self.name)}{where}"
        return self._write(statement, parameters)

    def clear(self) -> int:
        """Delete every record in the table.

        Returns:
            Rows deleted.

        Separate from :meth:`remove_where` so that emptying a table is always a
        deliberate act that reads as one at the call site.
        """
        return self._write(f"DELETE FROM {quote_identifier(self.name)}", [])

    # -- integrity -------------------------------------------------------------

    def duplicates(self, *columns: str) -> list[Record]:
        """Return groups of rows sharing the same values.

        Args:
            *columns: Columns forming the duplicate key; defaults to the domain
                identifier.

        Returns:
            One record per duplicated group, carrying the grouped columns and a
            ``duplicate_count``.

        Raises:
            ValidationError: If a named column is not declared.

        The identifier column carries a unique index, so duplicates there
        should be impossible - which is exactly why it is worth checking. A
        duplicate that cannot happen is the kind that goes unnoticed longest.
        """
        keys = list(columns) or [self._identifier_column()]
        for name in keys:
            self.table.column(name)

        grouped = ", ".join(quote_identifier(name) for name in keys)
        statement = (
            f"SELECT {grouped}, COUNT(*) AS duplicate_count "
            f"FROM {quote_identifier(self.name)} GROUP BY {grouped} HAVING COUNT(*) > 1"
        )
        rows = self._unit.fetch_all(statement)
        return [
            {**{name: row[name] for name in keys}, "duplicate_count": row["duplicate_count"]}
            for row in rows
        ]

    def verify(self) -> list[str]:
        """Check the table's own invariants.

        Returns:
            Problems found, as human-readable sentences; empty when the table
            is sound. A list rather than an exception, because a caller running
            an integrity sweep wants every problem, not the first one.
        """
        problems: list[str] = []

        duplicated = self.duplicates()
        if duplicated:
            problems.append(
                f"{self.name}: {len(duplicated)} duplicated {self._identifier_column()} value(s)"
            )

        for column in self.table.columns:
            if column.nullable or column.default is not None:
                continue
            nulls = self.count(Query().where(column.name, Operator.IS_NULL))
            if nulls:
                problems.append(f"{self.name}.{column.name}: {nulls} null value(s)")

        return problems

    # -- internals -------------------------------------------------------------

    def _identifier_column(self) -> str:
        """Return the domain identifier column name.

        Returns:
            The column name.

        Raises:
            ValidationError: If the subclass did not declare one.
        """
        if not self.identifier:
            message = "repository does not declare an identifier column"
            raise ValidationError(message, context={"repository": type(self).__name__})
        return self.identifier

    def _writable_columns(self, record: Mapping[str, Any]) -> list[str]:
        """Return the columns a record supplies, in table order.

        Args:
            record: The record.

        Returns:
            Declared, non-autoincrement columns the record has a value for.
            Table order rather than mapping order, so two records with the same
            keys always produce the same statement and the driver can reuse its
            prepared plan.
        """
        return [name for name in self.table.insertable_columns if name in record]

    def _union_columns(self, records: Sequence[Mapping[str, Any]]) -> list[str]:
        """Return every column any record in a batch supplies, in table order.

        Args:
            records: The records.

        Returns:
            The union of their columns. One statement covers the whole batch,
            and a record silent about a column writes ``NULL`` there - which is
            what :meth:`to_storage` produces for an absent nullable column, and
            what it refuses for an absent required one.
        """
        supplied: set[str] = set()
        for record in records:
            supplied.update(record)
        return [name for name in self.table.insertable_columns if name in supplied]

    def _require_columns(self, record: Mapping[str, Any]) -> None:
        """Refuse a record missing a column the table requires.

        Args:
            record: The record about to be written.

        Raises:
            ValidationError: If a non-nullable column with no default is absent.

        :meth:`to_storage` only inspects the columns it was asked for, so a
        column omitted *entirely* would slip past it and surface as a driver
        constraint error naming the constraint rather than the field the caller
        forgot. This check runs first so the message is the useful one.
        """
        missing = [
            column.name
            for column in self.table.columns
            if not column.nullable
            and column.default is None
            and not (column.primary_key and column.autoincrement)
            and record.get(column.name) is None
        ]
        if missing:
            message = "required column is missing"
            raise ValidationError(
                message, context={"table": self.name, "column": missing[0], "missing": missing}
            )

    def _stamp(self, record: Mapping[str, Any], *, creating: bool) -> Record:
        """Fill in the audit timestamps.

        Args:
            record: The record.
            creating: Whether this is an insert.

        Returns:
            A copy with ``created_at`` and ``updated_at`` set.
        """
        stamped = dict(record)
        now = datetime.now(tz=UTC)
        if creating and self.table.has_column("created_at"):
            stamped.setdefault("created_at", now)
        if self.table.has_column("updated_at"):
            stamped["updated_at"] = now
        return stamped

    def _write(self, statement: str, parameters: Sequence[Any]) -> int:
        """Execute a write inside the unit's transaction.

        Args:
            statement: Parameterised SQL.
            parameters: Bound values.

        Returns:
            Rows affected.

        Raises:
            DataIntegrityError: If a constraint was violated. Translated here
                rather than left as a DatabaseError, because a constraint
                violation is a statement about the *data* and callers handle it
                differently from a connection failure.
        """
        started = time.perf_counter()
        try:
            affected = self._unit.execute(statement, parameters)
        except Exception as error:
            raise self._translate(error, statement) from error

        _LOGGER.log(
            TRACE,
            "write",
            extra={
                "table": self.name,
                "rows": affected,
                "duration_ms": round((time.perf_counter() - started) * 1000.0, 4),
            },
        )
        return affected

    def _write_batches(
        self,
        statement: str,
        records: Sequence[Mapping[str, Any]],
        columns: Sequence[str],
        batch_size: int,
    ) -> int:
        """Adapt records to parameters and write them in batches.

        Args:
            statement: Parameterised SQL.
            records: The records.
            columns: Columns in statement order.
            batch_size: Rows per driver call.

        Returns:
            Rows affected.
        """
        rows = [self.to_storage(record, columns) for record in records]
        return self._write_rows(statement, rows, batch_size)

    def _write_rows(self, statement: str, rows: Sequence[Sequence[Any]], batch_size: int) -> int:
        """Write pre-adapted parameter rows in batches.

        Args:
            statement: Parameterised SQL.
            rows: Bound values, one sequence per row.
            batch_size: Rows per driver call.

        Returns:
            Rows affected.

        Raises:
            ValidationError: If ``batch_size`` is not positive.
            DataIntegrityError: If a constraint was violated.
        """
        if batch_size < 1:
            message = "batch size must be positive"
            raise ValidationError(message, context={"batch_size": batch_size})

        started = time.perf_counter()
        total = 0
        try:
            for index in range(0, len(rows), batch_size):
                total += self._unit.execute_many(statement, rows[index : index + batch_size])
        except Exception as error:
            raise self._translate(error, statement) from error

        elapsed = time.perf_counter() - started
        _LOGGER.debug(
            "bulk write",
            extra={
                "table": self.name,
                "rows": total,
                "batches": (len(rows) + batch_size - 1) // batch_size,
                "duration_ms": round(elapsed * 1000.0, 3),
                "rows_per_second": round(len(rows) / elapsed, 1) if elapsed > 0 else 0.0,
            },
        )
        return total

    def _translate(self, error: BaseException, statement: str) -> BaseException:
        """Convert a constraint violation into a DataIntegrityError.

        Args:
            error: The failure.
            statement: The statement, for the error context.

        Returns:
            The error to raise - a :class:`DataIntegrityError` for a constraint
            violation, otherwise the original unchanged.
        """
        text = str(error).lower()
        cause = str(error.__cause__).lower() if error.__cause__ else ""
        if "constraint" not in text and "constraint" not in cause:
            return error

        message = "write violated a database constraint"
        return DataIntegrityError(
            message,
            context={
                "table": self.name,
                "statement": " ".join(statement.split())[:160],
                "detail": str(error.__cause__ or error),
            },
        )

    def _select_statement(self, query: Query) -> tuple[str, list[Any]]:
        """Build the ``SELECT`` for a query.

        Args:
            query: The specification.

        Returns:
            The statement and its parameters.
        """
        columns = ", ".join(quote_identifier(name) for name in self.table.column_names)
        where, parameters = query.compile_where(self.table, self.dialect)
        order = query.compile_order(self.table)
        limit = query.compile_limit(self.dialect)
        return (
            f"SELECT {columns} FROM {quote_identifier(self.name)}{where}{order}{limit}",
            parameters,
        )

    @abstractmethod
    def describe(self) -> str:
        """Return a one-line description of what this repository stores.

        Returns:
            A sentence for diagnostics output. Abstract so that adding a
            repository forces its author to say what it is for - the cheapest
            documentation there is.
        """
