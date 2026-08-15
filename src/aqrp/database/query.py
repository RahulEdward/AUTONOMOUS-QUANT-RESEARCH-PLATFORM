"""Query specifications.

A repository method that takes ``**kwargs`` and builds SQL from them is a SQL
injection waiting to happen and an untestable mess besides. Instead a caller
describes *what* it wants as data - a :class:`Query` of filters, sort keys and a
page - and the repository turns that into a parameterised statement.

Three properties follow from making the query a value:

* **Safety.** Column names are validated against the table declaration, and
  every value becomes a bound parameter. There is no path by which caller data
  reaches the SQL text.
* **Testability.** A query can be asserted on without a database.
* **Composability.** ``query.where(...).order_by(...).paginate(...)`` returns
  new queries rather than mutating, so a base query can be shared by several
  callers without one of them corrupting another's view.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Final

from aqrp.core.errors import ValidationError
from aqrp.database.dialects import quote_identifier

if TYPE_CHECKING:
    from collections.abc import Sequence

    from aqrp.database.dialects import Dialect
    from aqrp.database.schema import Table

__all__ = [
    "Direction",
    "Filter",
    "Operator",
    "Page",
    "Query",
    "SortKey",
]

#: Rows returned when a caller paginates without saying how many. Large enough
#: to be useful, small enough that a mistake does not pull a million rows into
#: memory.
DEFAULT_PAGE_SIZE: Final[int] = 100

#: Bounds a BETWEEN filter takes. Named so the check below reads as a rule
#: rather than as an arithmetic accident.
_BETWEEN_BOUNDS: Final[int] = 2

#: Hard ceiling on a page. A caller wanting more than this wants
#: `stream`, which does not materialise the result at all.
MAX_PAGE_SIZE: Final[int] = 10_000


class Operator(enum.StrEnum):
    """Comparison operators a filter may use.

    A closed set. Anything not here cannot be expressed, which is the point:
    an open-ended operator string would be interpolated into SQL.
    """

    EQ = "eq"
    NE = "ne"
    LT = "lt"
    LE = "le"
    GT = "gt"
    GE = "ge"
    IN = "in"
    NOT_IN = "not_in"
    LIKE = "like"
    IS_NULL = "is_null"
    IS_NOT_NULL = "is_not_null"
    BETWEEN = "between"


class Direction(enum.StrEnum):
    """Sort direction."""

    ASC = "asc"
    DESC = "desc"


#: Operator to SQL fragment. Separate from the enum so the enum stays a pure
#: vocabulary and this table stays the only place SQL text appears.
_SQL: Final[dict[Operator, str]] = {
    Operator.EQ: "=",
    Operator.NE: "<>",
    Operator.LT: "<",
    Operator.LE: "<=",
    Operator.GT: ">",
    Operator.GE: ">=",
    Operator.LIKE: "LIKE",
}


@dataclass(frozen=True, slots=True)
class Filter:
    """One predicate on one column.

    Attributes:
        column: Column name; validated against the table when compiled.
        operator: The comparison.
        value: The operand. A sequence for ``IN``/``NOT_IN``, a two-element
            sequence for ``BETWEEN``, ignored for the null checks.

    Example:
        >>> Filter("status", Operator.EQ, "completed").operator
        <Operator.EQ: 'eq'>
    """

    column: str
    operator: Operator = Operator.EQ
    value: Any = None

    def __post_init__(self) -> None:
        """Validate the operand against the operator.

        Raises:
            ValidationError: If the operand shape does not match the operator -
                an empty ``IN`` list, or a ``BETWEEN`` without exactly two
                bounds. An empty ``IN`` compiles to SQL that silently matches
                nothing, which reads as "no data" rather than "bad query".
        """
        if self.operator in (Operator.IN, Operator.NOT_IN):
            if not isinstance(self.value, (list, tuple, set, frozenset)) or not self.value:
                message = "IN filters require a non-empty sequence"
                raise ValidationError(
                    message, context={"column": self.column, "operator": str(self.operator)}
                )
        elif self.operator is Operator.BETWEEN and (
            not isinstance(self.value, (list, tuple)) or len(self.value) != _BETWEEN_BOUNDS
        ):
            message = "BETWEEN filters require exactly two bounds"
            raise ValidationError(message, context={"column": self.column})

    def compile(self, table: Table, dialect: Dialect) -> tuple[str, list[Any]]:
        """Render the predicate as SQL and bound parameters.

        Args:
            table: The table being queried, for column validation and type
                adaptation.
            dialect: The dialect, for placeholder style and value adaptation.

        Returns:
            The SQL fragment and its parameters.

        Raises:
            ValidationError: If the column is not declared on the table.
        """
        column = table.column(self.column)
        name = quote_identifier(self.column)
        adapt = dialect.to_storage

        match self.operator:
            case Operator.IS_NULL:
                return f"{name} IS NULL", []
            case Operator.IS_NOT_NULL:
                return f"{name} IS NOT NULL", []
            case Operator.IN | Operator.NOT_IN:
                values = [adapt(item, column.type) for item in self.value]
                keyword = "IN" if self.operator is Operator.IN else "NOT IN"
                return f"{name} {keyword} ({dialect.parameters(len(values))})", values
            case Operator.BETWEEN:
                low, high = self.value
                return (
                    f"{name} BETWEEN {dialect.placeholder} AND {dialect.placeholder}",
                    [adapt(low, column.type), adapt(high, column.type)],
                )
            case _:
                return (
                    f"{name} {_SQL[self.operator]} {dialect.placeholder}",
                    [adapt(self.value, column.type)],
                )


@dataclass(frozen=True, slots=True)
class SortKey:
    """One sort term.

    Attributes:
        column: Column name.
        direction: Ascending or descending.
    """

    column: str
    direction: Direction = Direction.ASC

    def compile(self, table: Table) -> str:
        """Render the term as SQL.

        Args:
            table: The table being queried, for column validation.

        Returns:
            The ``ORDER BY`` fragment.

        Raises:
            ValidationError: If the column is not declared on the table.
        """
        table.column(self.column)
        keyword = "ASC" if self.direction is Direction.ASC else "DESC"
        return f"{quote_identifier(self.column)} {keyword}"


@dataclass(frozen=True, slots=True)
class Page:
    """A page of results.

    Attributes:
        number: One-based page number.
        size: Rows per page.

    Example:
        >>> Page(number=3, size=50).offset
        100
    """

    number: int = 1
    size: int = DEFAULT_PAGE_SIZE

    def __post_init__(self) -> None:
        """Validate the page.

        Raises:
            ValidationError: If the number is below 1 or the size is outside
                ``[1, MAX_PAGE_SIZE]``. The ceiling exists because a page size
                of a million is a request to stream, and answering it as a page
                would materialise the whole result.
        """
        if self.number < 1:
            message = "page numbers are one-based"
            raise ValidationError(message, context={"number": self.number})
        if not 1 <= self.size <= MAX_PAGE_SIZE:
            message = "page size out of range"
            raise ValidationError(message, context={"size": self.size, "maximum": MAX_PAGE_SIZE})

    @property
    def offset(self) -> int:
        """Return the row offset this page starts at."""
        return (self.number - 1) * self.size


@dataclass(frozen=True, slots=True)
class Query:
    """A complete read specification: filters, ordering and a page.

    Immutable. Every builder method returns a new query, so a base query can be
    handed to several callers without one of them narrowing another's view.

    Attributes:
        filters: Predicates, combined with ``AND``. ``OR`` is deliberately not
            expressible: every query the platform actually issues is a
            conjunction, and supporting arbitrary boolean trees would require a
            query language, which is what the JSON payload column exists to
            avoid needing.
        sort: Sort terms in priority order.
        page: The page to return, or ``None`` for all rows.
        search_term: Free-text term matched against the table's text columns.
        search_columns: Columns the search term applies to; defaults to every
            text column on the table.

    Example:
        >>> query = Query().where("status", value="completed").order_by("created_at")
        >>> len(query.filters), len(query.sort)
        (1, 1)
        >>> Query().filters
        ()
    """

    filters: tuple[Filter, ...] = ()
    sort: tuple[SortKey, ...] = ()
    page: Page | None = None
    search_term: str = ""
    search_columns: tuple[str, ...] = field(default=())

    def where(
        self,
        column: str,
        operator: Operator = Operator.EQ,
        *,
        value: Any = None,
    ) -> Query:
        """Return a query with an additional predicate.

        Args:
            column: Column name.
            operator: The comparison.
            value: The operand.

        Returns:
            A new query.
        """
        return replace(self, filters=(*self.filters, Filter(column, operator, value)))

    def order_by(self, column: str, direction: Direction = Direction.ASC) -> Query:
        """Return a query with an additional sort term.

        Args:
            column: Column name.
            direction: Ascending or descending.

        Returns:
            A new query.
        """
        return replace(self, sort=(*self.sort, SortKey(column, direction)))

    def paginate(self, number: int = 1, size: int = DEFAULT_PAGE_SIZE) -> Query:
        """Return a query limited to one page.

        Args:
            number: One-based page number.
            size: Rows per page.

        Returns:
            A new query.
        """
        return replace(self, page=Page(number=number, size=size))

    def search(self, term: str, *columns: str) -> Query:
        """Return a query with a free-text search term.

        Args:
            term: The term. Matched case-insensitively as a substring.
            *columns: Columns to search; defaults to every text column.

        Returns:
            A new query.
        """
        return replace(self, search_term=term, search_columns=tuple(columns))

    def unpaged(self) -> Query:
        """Return this query without its page.

        Returns:
            A new query. Used to count the total before returning one page -
            a paginated view needs to know how many pages there are.
        """
        return replace(self, page=None)

    def compile_where(self, table: Table, dialect: Dialect) -> tuple[str, list[Any]]:
        """Render the ``WHERE`` clause.

        Args:
            table: The table being queried.
            dialect: The dialect.

        Returns:
            The clause including the leading ``WHERE``, or an empty string, and
            the bound parameters in order.

        Raises:
            ValidationError: If a filter names a column the table does not
                declare.
        """
        fragments: list[str] = []
        parameters: list[Any] = []

        for predicate in self.filters:
            sql, values = predicate.compile(table, dialect)
            fragments.append(sql)
            parameters.extend(values)

        search_sql, search_values = self._compile_search(table, dialect)
        if search_sql:
            fragments.append(search_sql)
            parameters.extend(search_values)

        if not fragments:
            return "", []
        return " WHERE " + " AND ".join(fragments), parameters

    def compile_order(self, table: Table) -> str:
        """Render the ``ORDER BY`` clause.

        Args:
            table: The table being queried.

        Returns:
            The clause including the leading ``ORDER BY``, or an empty string.

        Raises:
            ValidationError: If a sort term names an unknown column.
        """
        if not self.sort:
            return ""
        return " ORDER BY " + ", ".join(key.compile(table) for key in self.sort)

    def compile_limit(self, dialect: Dialect) -> str:
        """Render the ``LIMIT``/``OFFSET`` clause.

        Args:
            dialect: The dialect.

        Returns:
            The clause, or an empty string when the query is unpaged.
        """
        if self.page is None:
            return ""
        return dialect.limit_offset(self.page.size, self.page.offset)

    def _compile_search(self, table: Table, dialect: Dialect) -> tuple[str, list[Any]]:
        """Render the free-text search predicate.

        Args:
            table: The table being queried.
            dialect: The dialect.

        Returns:
            A parenthesised ``OR`` of ``LIKE`` comparisons, and its parameters.

        Raises:
            ValidationError: If a named search column is not a text column.
                Searching a REAL column for a substring is always a mistake,
                and would silently match nothing.
        """
        from aqrp.database.dialects import ColumnType  # noqa: PLC0415 - cycle break

        if not self.search_term:
            return "", []

        if self.search_columns:
            columns = []
            for name in self.search_columns:
                column = table.column(name)
                if column.type is not ColumnType.TEXT:
                    message = "free-text search requires a text column"
                    raise ValidationError(message, context={"table": table.name, "column": name})
                columns.append(column)
        else:
            columns = [c for c in table.columns if c.type is ColumnType.TEXT]

        if not columns:
            message = "table has no text columns to search"
            raise ValidationError(message, context={"table": table.name})

        pattern = f"%{self.search_term}%"
        clause = " OR ".join(
            f"{quote_identifier(column.name)} LIKE {dialect.placeholder}" for column in columns
        )
        return f"({clause})", [pattern] * len(columns)

    @staticmethod
    def by(column: str, value: Any) -> Query:
        """Return a query matching one column against one value.

        Args:
            column: Column name.
            value: The value to match.

        Returns:
            A single-filter query - the shape most repository lookups take.

        Example:
            >>> Query.by("run_id", "run-1").filters[0].column
            'run_id'
        """
        return Query().where(column, value=value)


def order_columns(sort: Sequence[SortKey]) -> tuple[str, ...]:
    """Return the columns a sort touches.

    Args:
        sort: Sort terms.

    Returns:
        The column names in order. Used by diagnostics to report a query
        ordering on an unindexed column, which is the usual explanation for a
        report that takes minutes.
    """
    return tuple(key.column for key in sort)
