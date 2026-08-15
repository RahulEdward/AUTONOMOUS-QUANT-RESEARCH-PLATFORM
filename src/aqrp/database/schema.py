"""The relational schema.

Tables are declared as data, not as DDL text. A :class:`Table` is a frozen
description that the dialect turns into ``CREATE TABLE``; the same description
is what a repository reads to know which columns exist, what type each one is,
and therefore how to adapt values in both directions. One declaration, three
uses - so a column cannot be added to the schema and forgotten in the mapper.

**Why hand-rolled rather than SQLAlchemy.** SQLAlchemy would give more than
this and cost a heavyweight dependency, an ORM identity map the platform does
not want, and a second modelling language competing with the domain layer. The
platform already has immutable domain models with explicit serialisation; a
thin, honest table description that those models map onto is a better fit than
a second object model that shadows them.

**The JSON escape hatch.** Several tables carry a ``payload`` JSON column
alongside their indexed columns. The rule is: anything filtered, sorted or
joined on gets a real column; everything else - a metrics bundle, a parameter
set, a diagnostic blob - lives in the payload. This keeps the schema stable
while research output evolves, which it does constantly. It is a deliberate
trade and is recorded in ADR-0008.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from aqrp.core.errors import ValidationError
from aqrp.database.dialects import ColumnType

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

__all__ = [
    "ALL_TABLES",
    "SCHEMA_VERSION",
    "Column",
    "Index",
    "Table",
    "table_for",
]

#: The schema version this code writes and understands. Incremented by any
#: migration that changes an existing table. Read back from ``schema_version``
#: on connect, and a *newer* stored version is refused rather than tolerated.
SCHEMA_VERSION: Final[int] = 1


@dataclass(frozen=True, slots=True)
class Column:
    """One column.

    Attributes:
        name: Column name.
        type: The platform storage type; translated per dialect.
        nullable: Whether ``NULL`` is permitted.
        primary_key: Whether this column is the primary key.
        autoincrement: Whether the backend assigns the key. Only meaningful
            together with ``primary_key``.
        unique: Whether a uniqueness constraint applies.
        default: A SQL literal used as the column default, or ``None``.
        indexed: Whether a single-column index is created for this column.
    """

    name: str
    type: ColumnType
    nullable: bool = True
    primary_key: bool = False
    autoincrement: bool = False
    unique: bool = False
    default: str | None = None
    indexed: bool = False

    def __post_init__(self) -> None:
        """Validate the column declaration.

        Raises:
            ValidationError: If the declaration is self-contradictory - an
                autoincrementing non-key, or a nullable primary key. Caught at
                import time, which is the only moment a schema bug is cheap.
        """
        if self.autoincrement and not self.primary_key:
            message = "autoincrement requires primary_key"
            raise ValidationError(message, context={"column": self.name})
        if self.primary_key and self.nullable:
            message = "a primary key cannot be nullable"
            raise ValidationError(message, context={"column": self.name})


@dataclass(frozen=True, slots=True)
class Index:
    """A named index.

    Attributes:
        name: Index name; unique across the database, so it is prefixed with
            the table name by convention.
        columns: Columns covered, in order. Order matters: a composite index on
            ``(experiment_id, created_at)`` serves a query filtering on the
            first and sorting on the second, and the reverse order does not.
        unique: Whether the index enforces uniqueness.
    """

    name: str
    columns: tuple[str, ...]
    unique: bool = False


@dataclass(frozen=True, slots=True)
class Table:
    """A table declaration.

    Attributes:
        name: Table name.
        columns: Columns in declaration order.
        indexes: Indexes beyond those implied by ``Column.indexed``.
        constraints: Raw table-level constraint clauses, for the cases a
            column flag cannot express - composite keys and foreign keys.

    Example:
        >>> table = table_for("experiments")
        >>> table.primary_key.name
        'id'
        >>> "run_id" in table.column_names
        True
    """

    name: str
    columns: tuple[Column, ...]
    indexes: tuple[Index, ...] = ()
    constraints: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Validate the table declaration.

        Raises:
            ValidationError: If the table has no columns, has more than one
                primary key, or names a column twice.
        """
        if not self.columns:
            message = "a table must declare at least one column"
            raise ValidationError(message, context={"table": self.name})

        names = [column.name for column in self.columns]
        if len(set(names)) != len(names):
            message = "duplicate column name"
            raise ValidationError(message, context={"table": self.name})

        keys = [column.name for column in self.columns if column.primary_key]
        if len(keys) > 1:
            message = "a table may declare at most one primary-key column"
            raise ValidationError(message, context={"table": self.name, "keys": keys})

    @property
    def column_names(self) -> tuple[str, ...]:
        """Return every column name in declaration order."""
        return tuple(column.name for column in self.columns)

    @property
    def primary_key(self) -> Column:
        """Return the primary-key column.

        Returns:
            The key column.

        Raises:
            ValidationError: If the table has no single-column primary key.
                Repositories address rows by key, so a table without one cannot
                be served by the generic repository and must say so loudly.
        """
        for column in self.columns:
            if column.primary_key:
                return column
        message = "table has no single-column primary key"
        raise ValidationError(message, context={"table": self.name})

    @property
    def insertable_columns(self) -> tuple[str, ...]:
        """Return the columns a caller supplies on insert.

        Returns:
            Every column except an autoincrementing key, which the backend
            assigns.
        """
        return tuple(
            column.name
            for column in self.columns
            if not (column.primary_key and column.autoincrement)
        )

    def column(self, name: str) -> Column:
        """Return a column by name.

        Args:
            name: The column name.

        Returns:
            The column.

        Raises:
            ValidationError: If the table has no such column.
        """
        for column in self.columns:
            if column.name == name:
                return column
        message = "unknown column"
        raise ValidationError(
            message, context={"table": self.name, "column": name, "known": list(self.column_names)}
        )

    def has_column(self, name: str) -> bool:
        """Return whether the table declares a column.

        Args:
            name: The column name.

        Returns:
            ``True`` when the column exists.
        """
        return any(column.name == name for column in self.columns)

    def all_indexes(self) -> tuple[Index, ...]:
        """Return the declared indexes plus those implied by column flags.

        Returns:
            Every index to create, with the implied ones named
            ``ix_<table>_<column>``.
        """
        implied = tuple(
            Index(name=f"ix_{self.name}_{column.name}", columns=(column.name,))
            for column in self.columns
            if column.indexed
        )
        return self.indexes + implied


# ------------------------------------------------------------------------------
# Shared column shapes
#
# Almost every table carries the same four columns. Building them from helpers
# rather than repeating the literals is what keeps `created_at` from being
# nullable in one table and not in another - a difference nobody notices until a
# query returns fewer rows than it should.
# ------------------------------------------------------------------------------


def _surrogate_key() -> Column:
    """Return the standard auto-assigned primary key.

    Returns:
        A ``BIGSERIAL``/``INTEGER PRIMARY KEY AUTOINCREMENT`` column.

    A surrogate key rather than the domain identifier as primary key: domain
    identifiers are text and appear in several tables, and a narrow integer key
    keeps every index and foreign key small. The domain identifier still gets a
    unique index, so it is equally addressable.
    """
    return Column("id", ColumnType.INTEGER, nullable=False, primary_key=True, autoincrement=True)


def _timestamps() -> tuple[Column, ...]:
    """Return the standard audit timestamps.

    Returns:
        ``created_at`` and ``updated_at``, both non-null and indexed on
        creation, because "what happened in this window" is the single most
        common query against every table in this schema.
    """
    return (
        Column("created_at", ColumnType.TIMESTAMP, nullable=False, indexed=True),
        Column("updated_at", ColumnType.TIMESTAMP, nullable=False),
    )


def _payload() -> Column:
    """Return the standard JSON payload column.

    Returns:
        A nullable ``JSON`` column holding whatever is not filtered on. See the
        module docstring for the rule that governs what belongs in it.
    """
    return Column("payload", ColumnType.JSON, nullable=True)


def _entity(
    name: str,
    identifier: str,
    *extra: Column,
    indexes: Sequence[Index] = (),
    constraints: Sequence[str] = (),
) -> Table:
    """Build a table following the platform's standard shape.

    Args:
        name: Table name.
        identifier: Name of the domain identifier column, uniquely indexed.
        *extra: Columns specific to this entity.
        indexes: Composite indexes.
        constraints: Table-level constraint clauses.

    Returns:
        The table: surrogate key, domain identifier, the entity's own columns,
        a JSON payload and audit timestamps.
    """
    return Table(
        name=name,
        columns=(
            _surrogate_key(),
            Column(identifier, ColumnType.TEXT, nullable=False, unique=True),
            *extra,
            _payload(),
            *_timestamps(),
        ),
        indexes=tuple(indexes),
        constraints=tuple(constraints),
    )


# ------------------------------------------------------------------------------
# Tables
# ------------------------------------------------------------------------------

SCHEMA_VERSION_TABLE: Final[Table] = Table(
    name="schema_version",
    columns=(
        # A single-row table, pinned by the CHECK constraint. A version table
        # that can hold two rows will eventually hold two rows, and then no
        # code can say which one is true.
        Column("id", ColumnType.INTEGER, nullable=False, primary_key=True),
        Column("version", ColumnType.INTEGER, nullable=False),
        Column("applied_at", ColumnType.TIMESTAMP, nullable=False),
        Column("description", ColumnType.TEXT, nullable=True),
    ),
    constraints=("CHECK (id = 1)",),
)

MIGRATIONS_TABLE: Final[Table] = Table(
    name="schema_migrations",
    columns=(
        Column("version", ColumnType.INTEGER, nullable=False, primary_key=True),
        Column("name", ColumnType.TEXT, nullable=False),
        Column("applied_at", ColumnType.TIMESTAMP, nullable=False),
        Column("checksum", ColumnType.TEXT, nullable=False),
        Column("duration_ms", ColumnType.REAL, nullable=True),
    ),
)

RESEARCH_SESSIONS_TABLE: Final[Table] = _entity(
    "research_sessions",
    "session_id",
    Column("title", ColumnType.TEXT, nullable=False),
    Column("status", ColumnType.TEXT, nullable=False, indexed=True),
    Column("objective", ColumnType.TEXT, nullable=True),
    Column("started_at", ColumnType.TIMESTAMP, nullable=False),
    Column("ended_at", ColumnType.TIMESTAMP, nullable=True),
    indexes=(Index("ix_research_sessions_status_started", ("status", "started_at")),),
)

EXPERIMENTS_TABLE: Final[Table] = _entity(
    "experiments",
    "run_id",
    Column("session_id", ColumnType.TEXT, nullable=True, indexed=True),
    Column("name", ColumnType.TEXT, nullable=False, indexed=True),
    Column("status", ColumnType.TEXT, nullable=False, indexed=True),
    Column("strategy_id", ColumnType.TEXT, nullable=True, indexed=True),
    Column("config_fingerprint", ColumnType.TEXT, nullable=True, indexed=True),
    Column("seed", ColumnType.INTEGER, nullable=True),
    Column("started_at", ColumnType.TIMESTAMP, nullable=True),
    Column("finished_at", ColumnType.TIMESTAMP, nullable=True),
    indexes=(
        # Serves the commonest query in the platform: "the most recent runs of
        # this experiment", filtered then sorted, from one index.
        Index("ix_experiments_name_created", ("name", "created_at")),
        Index("ix_experiments_status_created", ("status", "created_at")),
    ),
)

STRATEGIES_TABLE: Final[Table] = _entity(
    "strategies",
    "strategy_id",
    Column("name", ColumnType.TEXT, nullable=False, indexed=True),
    Column("version", ColumnType.TEXT, nullable=False),
    Column("family", ColumnType.TEXT, nullable=True, indexed=True),
    Column("enabled", ColumnType.BOOLEAN, nullable=False, default="1"),
    Column("parameters_fingerprint", ColumnType.TEXT, nullable=True, indexed=True),
    indexes=(Index("ix_strategies_name_version", ("name", "version"), unique=True),),
)

INDICATORS_TABLE: Final[Table] = _entity(
    "indicators",
    "indicator_id",
    Column("name", ColumnType.TEXT, nullable=False, indexed=True),
    Column("category", ColumnType.TEXT, nullable=True, indexed=True),
    Column("version", ColumnType.TEXT, nullable=False),
    Column("parameters_fingerprint", ColumnType.TEXT, nullable=True),
)

TRADES_TABLE: Final[Table] = _entity(
    "trades",
    "trade_id",
    Column("run_id", ColumnType.TEXT, nullable=False, indexed=True),
    Column("symbol", ColumnType.TEXT, nullable=False, indexed=True),
    Column("side", ColumnType.TEXT, nullable=False),
    Column("quantity", ColumnType.REAL, nullable=False),
    Column("entry_price", ColumnType.REAL, nullable=False),
    Column("exit_price", ColumnType.REAL, nullable=True),
    Column("entry_time", ColumnType.TIMESTAMP, nullable=False),
    Column("exit_time", ColumnType.TIMESTAMP, nullable=True),
    Column("pnl", ColumnType.REAL, nullable=True),
    Column("fees", ColumnType.REAL, nullable=True),
    indexes=(
        # The trades table is the largest in the schema by an order of
        # magnitude. Both of these serve "this run's trades, in time order",
        # which is how every report and every chart reads them.
        Index("ix_trades_run_entry", ("run_id", "entry_time")),
        Index("ix_trades_symbol_entry", ("symbol", "entry_time")),
    ),
)

ORDERS_TABLE: Final[Table] = _entity(
    "orders",
    "order_id",
    Column("run_id", ColumnType.TEXT, nullable=False, indexed=True),
    Column("symbol", ColumnType.TEXT, nullable=False, indexed=True),
    Column("side", ColumnType.TEXT, nullable=False),
    Column("order_type", ColumnType.TEXT, nullable=False),
    Column("status", ColumnType.TEXT, nullable=False, indexed=True),
    Column("quantity", ColumnType.REAL, nullable=False),
    Column("limit_price", ColumnType.REAL, nullable=True),
    Column("stop_price", ColumnType.REAL, nullable=True),
    Column("filled_quantity", ColumnType.REAL, nullable=True),
    Column("submitted_at", ColumnType.TIMESTAMP, nullable=False),
    indexes=(Index("ix_orders_run_submitted", ("run_id", "submitted_at")),),
)

SIGNALS_TABLE: Final[Table] = _entity(
    "signals",
    "signal_id",
    Column("run_id", ColumnType.TEXT, nullable=False, indexed=True),
    Column("strategy_id", ColumnType.TEXT, nullable=True, indexed=True),
    Column("symbol", ColumnType.TEXT, nullable=False, indexed=True),
    Column("direction", ColumnType.TEXT, nullable=False),
    Column("strength", ColumnType.REAL, nullable=True),
    Column("generated_at", ColumnType.TIMESTAMP, nullable=False),
    Column("executable_at", ColumnType.TIMESTAMP, nullable=True),
    indexes=(Index("ix_signals_run_generated", ("run_id", "generated_at")),),
)

OPTIMIZATION_JOBS_TABLE: Final[Table] = _entity(
    "optimization_jobs",
    "job_id",
    Column("run_id", ColumnType.TEXT, nullable=True, indexed=True),
    Column("strategy_id", ColumnType.TEXT, nullable=True, indexed=True),
    Column("algorithm", ColumnType.TEXT, nullable=False),
    Column("status", ColumnType.TEXT, nullable=False, indexed=True),
    Column("trials_planned", ColumnType.INTEGER, nullable=True),
    Column("trials_completed", ColumnType.INTEGER, nullable=False, default="0"),
    Column("best_objective", ColumnType.REAL, nullable=True),
    Column("started_at", ColumnType.TIMESTAMP, nullable=True),
    Column("finished_at", ColumnType.TIMESTAMP, nullable=True),
)

VALIDATION_RESULTS_TABLE: Final[Table] = _entity(
    "validation_results",
    "validation_id",
    Column("run_id", ColumnType.TEXT, nullable=False, indexed=True),
    Column("method", ColumnType.TEXT, nullable=False, indexed=True),
    Column("passed", ColumnType.BOOLEAN, nullable=False, indexed=True),
    Column("statistic", ColumnType.REAL, nullable=True),
    Column("p_value", ColumnType.REAL, nullable=True),
    indexes=(Index("ix_validation_results_run_method", ("run_id", "method")),),
)

MONTE_CARLO_RESULTS_TABLE: Final[Table] = _entity(
    "monte_carlo_results",
    "simulation_id",
    Column("run_id", ColumnType.TEXT, nullable=False, indexed=True),
    Column("method", ColumnType.TEXT, nullable=False),
    Column("iterations", ColumnType.INTEGER, nullable=False),
    Column("seed", ColumnType.INTEGER, nullable=True),
    Column("percentile_5", ColumnType.REAL, nullable=True),
    Column("percentile_50", ColumnType.REAL, nullable=True),
    Column("percentile_95", ColumnType.REAL, nullable=True),
)

WALK_FORWARD_RESULTS_TABLE: Final[Table] = _entity(
    "walk_forward_results",
    "walk_forward_id",
    Column("run_id", ColumnType.TEXT, nullable=False, indexed=True),
    Column("fold", ColumnType.INTEGER, nullable=False),
    Column("in_sample_start", ColumnType.TIMESTAMP, nullable=False),
    Column("in_sample_end", ColumnType.TIMESTAMP, nullable=False),
    Column("out_of_sample_start", ColumnType.TIMESTAMP, nullable=False),
    Column("out_of_sample_end", ColumnType.TIMESTAMP, nullable=False),
    Column("in_sample_objective", ColumnType.REAL, nullable=True),
    Column("out_of_sample_objective", ColumnType.REAL, nullable=True),
    indexes=(Index("ix_walk_forward_run_fold", ("run_id", "fold"), unique=True),),
)

REPORTS_TABLE: Final[Table] = _entity(
    "reports",
    "report_id",
    Column("run_id", ColumnType.TEXT, nullable=True, indexed=True),
    Column("title", ColumnType.TEXT, nullable=False),
    Column("format", ColumnType.TEXT, nullable=False),
    Column("path", ColumnType.TEXT, nullable=True),
    Column("size_bytes", ColumnType.INTEGER, nullable=True),
)

CHARTS_TABLE: Final[Table] = _entity(
    "charts",
    "chart_id",
    Column("run_id", ColumnType.TEXT, nullable=True, indexed=True),
    Column("report_id", ColumnType.TEXT, nullable=True, indexed=True),
    Column("kind", ColumnType.TEXT, nullable=False, indexed=True),
    Column("title", ColumnType.TEXT, nullable=True),
    Column("path", ColumnType.TEXT, nullable=True),
)

METRICS_TABLE: Final[Table] = _entity(
    "metrics",
    "metric_id",
    Column("run_id", ColumnType.TEXT, nullable=False, indexed=True),
    Column("name", ColumnType.TEXT, nullable=False, indexed=True),
    Column("value", ColumnType.REAL, nullable=True),
    Column("unit", ColumnType.TEXT, nullable=True),
    Column("scope", ColumnType.TEXT, nullable=True, indexed=True),
    indexes=(
        # A metric is identified by run, name and scope. Unique so that
        # recomputing a metric updates the row rather than accumulating
        # revisions that later disagree.
        Index("ix_metrics_run_name_scope", ("run_id", "name", "scope"), unique=True),
    ),
)

KNOWLEDGE_TABLE: Final[Table] = _entity(
    "knowledge_entries",
    "entry_id",
    Column("topic", ColumnType.TEXT, nullable=False, indexed=True),
    Column("title", ColumnType.TEXT, nullable=False),
    Column("body", ColumnType.TEXT, nullable=False),
    Column("source", ColumnType.TEXT, nullable=True),
    Column("confidence", ColumnType.REAL, nullable=True),
    indexes=(Index("ix_knowledge_topic_created", ("topic", "created_at")),),
)

MEMORY_TABLE: Final[Table] = _entity(
    "memory_entries",
    "memory_id",
    Column("session_id", ColumnType.TEXT, nullable=True, indexed=True),
    Column("kind", ColumnType.TEXT, nullable=False, indexed=True),
    Column("content", ColumnType.TEXT, nullable=False),
    Column("importance", ColumnType.REAL, nullable=True),
    Column("expires_at", ColumnType.TIMESTAMP, nullable=True, indexed=True),
)

FAILURE_HISTORY_TABLE: Final[Table] = _entity(
    "failure_history",
    "failure_id",
    Column("run_id", ColumnType.TEXT, nullable=True, indexed=True),
    Column("component", ColumnType.TEXT, nullable=False, indexed=True),
    Column("error_code", ColumnType.TEXT, nullable=False, indexed=True),
    Column("message", ColumnType.TEXT, nullable=False),
    Column("occurred_at", ColumnType.TIMESTAMP, nullable=False, indexed=True),
    Column("resolved", ColumnType.BOOLEAN, nullable=False, default="0"),
    indexes=(Index("ix_failure_component_occurred", ("component", "occurred_at")),),
)

#: Every table, in dependency order. Order matters for creation only in that a
#: reader should meet the version tables first; the platform declares no
#: cross-table foreign keys, deliberately - see ADR-0008.
ALL_TABLES: Final[tuple[Table, ...]] = (
    SCHEMA_VERSION_TABLE,
    MIGRATIONS_TABLE,
    RESEARCH_SESSIONS_TABLE,
    EXPERIMENTS_TABLE,
    STRATEGIES_TABLE,
    INDICATORS_TABLE,
    TRADES_TABLE,
    ORDERS_TABLE,
    SIGNALS_TABLE,
    OPTIMIZATION_JOBS_TABLE,
    VALIDATION_RESULTS_TABLE,
    MONTE_CARLO_RESULTS_TABLE,
    WALK_FORWARD_RESULTS_TABLE,
    REPORTS_TABLE,
    CHARTS_TABLE,
    METRICS_TABLE,
    KNOWLEDGE_TABLE,
    MEMORY_TABLE,
    FAILURE_HISTORY_TABLE,
)

_BY_NAME: Final[dict[str, Table]] = {table.name: table for table in ALL_TABLES}


def table_for(name: str) -> Table:
    """Return a table by name.

    Args:
        name: The table name.

    Returns:
        The table declaration.

    Raises:
        ValidationError: If no such table is declared.

    Example:
        >>> table_for("trades").name
        'trades'
    """
    table = _BY_NAME.get(name)
    if table is None:
        message = "unknown table"
        raise ValidationError(message, context={"table": name, "known": sorted(_BY_NAME)})
    return table


def iter_tables() -> Iterator[Table]:
    """Iterate over every declared table.

    Yields:
        Each table in creation order.
    """
    yield from ALL_TABLES
