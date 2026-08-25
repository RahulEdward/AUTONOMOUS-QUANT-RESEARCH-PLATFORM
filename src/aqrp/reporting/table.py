"""Rows and columns, in the order somebody chose.

Three records. A :class:`TableColumn` declares a field and how to align it, a
:class:`TableRow` carries one cell per column, and a :class:`TableSpec` holds them
together.

**Nothing here sorts.** Not by value, not by name, not by anything. A table of
optimisation candidates arrives in the order the ledger recorded them and leaves
in that order; a table of strategies arrives as supplied and leaves as supplied.
Sorting a results table by a performance column is selecting a winner - it puts
one row at the top, where readers look first, on the basis of a number the table
chose to sort by - and Module 028's contract forbids it in as many words.

So :class:`TableSpec` carries :attr:`~TableSpec.row_order`, a sentence saying
*why* the rows are in this order: "as recorded by the optimiser ledger",
"chronological by fill", "as supplied by the caller". It is free text and nothing
validates it, because no vocabulary could cover every honest ordering. What it
does is make the ordering a claim somebody made rather than an accident of
whichever dictionary happened to be iterated - and if a reader disagrees with the
order, they know who to ask.

**Every cell is a :class:`~aqrp.reporting.value.ReportValue`.** So the
never-invent-a-number rule holds in a table exactly as it holds in a metric
panel: a cell with no value renders as its stated absence, not as a blank that
could be a zero somebody forgot to fill in.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.reporting.enums import ColumnAlign
from aqrp.reporting.errors import ReportSpecError
from aqrp.reporting.identity import canonical_payload, content_digest
from aqrp.reporting.serialization import (
    field_documents,
    field_mapping,
    field_str,
    field_tuple,
    require_text,
    sorted_mapping,
    stamp,
)
from aqrp.reporting.value import ReportValue

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["TableColumn", "TableRow", "TableSpec"]


@dataclass(frozen=True, slots=True, kw_only=True)
class TableColumn:
    """One declared field of a table.

    Attributes:
        key: A stable machine name for the column. Required, and unique within
            the table.
        label: The heading a reader sees. Defaults to the key.
        align: How cells are positioned. Presentation only.
        unit: What the column's numbers are measured in, where they share one.
        description: What the column means, in the caller's words.

    Raises:
        ReportSpecError: If the key is blank.

    Example:
        >>> column = TableColumn(key="sharpe", label="Sharpe", align=ColumnAlign.RIGHT)
        >>> column.label
        'Sharpe'
        >>> TableColumn(key="name").label
        'name'
    """

    key: str
    label: str = ""
    align: ColumnAlign = ColumnAlign.LEFT
    unit: str = ""
    description: str = ""

    def __post_init__(self) -> None:
        """Refuse a column with no name, and default the heading to the key.

        Raises:
            ReportSpecError: If the key is blank.
        """
        object.__setattr__(
            self, "key", require_text(self.key, field="key", subject="a table column")
        )
        if not self.label:
            object.__setattr__(self, "label", self.key)

    def to_dict(self) -> dict[str, Any]:
        """Return the column as a canonical JSON-ready mapping."""
        return stamp(
            {
                "key": self.key,
                "label": self.label,
                "align": self.align.value,
                "unit": self.unit,
                "description": self.description,
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> TableColumn:
        """Rebuild a column from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The column.

        Raises:
            ReportSpecError: If the alignment names no known member.
        """
        raw = field_str(payload, "align", default=ColumnAlign.LEFT.value)
        try:
            align = ColumnAlign(raw)
        except ValueError as error:
            message = "a table column names an alignment this build does not know"
            raise ReportSpecError(
                message,
                context={"found": raw, "known": [member.value for member in ColumnAlign]},
            ) from error
        return cls(
            key=field_str(payload, "key"),
            label=field_str(payload, "label"),
            align=align,
            unit=field_str(payload, "unit"),
            description=field_str(payload, "description"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return self.label


@dataclass(frozen=True, slots=True, kw_only=True)
class TableRow:
    """One row: a cell per column, keyed by column name.

    Attributes:
        cells: The values, keyed by :attr:`TableColumn.key`. A key the table does
            not declare is refused by :class:`TableSpec`; a declared key with no
            cell renders as an explicit absence rather than as a blank.
        row_id: A caller-supplied stable identifier for the row - a candidate
            identifier, a trade ticket. Recorded so a reader can trace a row back.
        metadata: Structured metadata. Not in the digest.

    Raises:
        ReportSpecError: If the metadata is not canonically serialisable.

    Example:
        >>> row = TableRow(cells={"name": ReportValue(label="name", text="baseline")})
        >>> row.keys
        ('name',)
    """

    cells: Mapping[str, ReportValue] = field(default_factory=dict)
    row_id: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse metadata that cannot be serialised.

        Raises:
            ReportSpecError: If the metadata cannot be canonically serialised.
        """
        canonical_payload(dict(self.metadata), field="row.metadata")

    @property
    def keys(self) -> tuple[str, ...]:
        """Return the column keys this row supplies, sorted.

        Returns:
            The keys. Sorted because this is a membership question rather than a
            rendering one - a renderer walks the *table's* declared column order,
            never this.
        """
        return tuple(sorted(self.cells))

    @property
    def digest(self) -> str:
        """Return this row's content fingerprint.

        Returns:
            A digest over the row identifier and every cell, keyed and sorted, so
            two structurally equal rows fingerprint identically whatever order
            their cells were built in.
        """
        return content_digest(
            {
                "row_id": self.row_id,
                "cells": {key: self.cells[key].digest for key in sorted(self.cells)},
            },
            field="row",
        )

    def cell(self, key: str) -> ReportValue | None:
        """Return one cell, or ``None`` when the row does not supply it.

        Args:
            key: The column key.

        Returns:
            The value, or ``None``. ``None`` here means *this row said nothing
            about that column*, which a renderer shows as an explicit gap - it is
            not a value and must not become one.
        """
        return self.cells.get(key)

    def to_dict(self) -> dict[str, Any]:
        """Return the row as a canonical JSON-ready mapping."""
        return stamp(
            {
                "row_id": self.row_id,
                "cells": {key: self.cells[key].to_dict() for key in sorted(self.cells)},
                "metadata": sorted_mapping(dict(self.metadata)),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the row as a JSON-ready mapping, digest included."""
        return {**self.to_dict(), "digest": self.digest}

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> TableRow:
        """Rebuild a row from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The row.

        Raises:
            ReportSpecError: If the cells are not a mapping of documents.
        """
        raw = field_mapping(payload, "cells")
        cells: dict[str, ReportValue] = {}
        for key, entry in raw.items():
            if not isinstance(entry, dict):
                message = "a table cell must be a value document"
                raise ReportSpecError(message, context={"key": key, "found": type(entry).__name__})
            cells[str(key)] = ReportValue.from_dict(entry)
        return cls(
            cells=cells,
            row_id=field_str(payload, "row_id"),
            metadata=field_mapping(payload, "metadata"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return self.row_id or f"row({len(self.cells)} cells)"


@dataclass(frozen=True, slots=True, kw_only=True)
class TableSpec:
    """A table: declared columns, supplied rows, and a stated reason for the order.

    Attributes:
        columns: The columns, **in render order**. At least one is required.
        rows: The rows, **in the order supplied**. Never sorted here.
        row_order: Why the rows are in this order, in the caller's words -
            "as recorded by the optimiser ledger", "chronological by fill". Free
            text. It exists so that an ordering is a claim somebody made rather
            than an accident, because this layer will not re-order results and a
            reader deserves to know what the order means.
        title: The table heading.
        caption: Explanatory text. The caller's words; nothing here writes one.
        source_ids: The ``sr-`` citations behind the table.
        metadata: Structured metadata. Not in the digest.

    Raises:
        ReportSpecError: If there are no columns, if two columns share a key, or
            if a row supplies a key the table does not declare.

    Example:
        >>> table = TableSpec(
        ...     columns=(TableColumn(key="name"), TableColumn(key="sharpe")),
        ...     rows=(TableRow(cells={"name": ReportValue(label="name", text="baseline")}),),
        ...     row_order="as supplied by the caller",
        ... )
        >>> table.shape
        (1, 2)
        >>> table.column_keys
        ('name', 'sharpe')
    """

    columns: tuple[TableColumn, ...]
    rows: tuple[TableRow, ...] = ()
    row_order: str = ""
    title: str = ""
    caption: str = ""
    source_ids: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a table whose rows and columns do not agree.

        Raises:
            ReportSpecError: If there are no columns; if two columns share a key,
                which would make a cell ambiguous; or if a row supplies a key no
                column declares, which would silently drop data at render time.
                A declared key with **no** cell is permitted and renders as an
                explicit absence - that is a real state and hiding it would be
                the module's central failure in miniature.
        """
        if not self.columns:
            message = "a table declares no columns"
            raise ReportSpecError(message, context={"title": self.title})
        keys = [column.key for column in self.columns]
        duplicates = sorted({key for key in keys if keys.count(key) > 1})
        if duplicates:
            message = "a table declares two columns with the same key"
            raise ReportSpecError(message, context={"keys": duplicates})
        declared = set(keys)
        for index, row in enumerate(self.rows):
            unknown = sorted(set(row.cells) - declared)
            if unknown:
                message = "a table row supplies a cell for a column the table does not declare"
                raise ReportSpecError(
                    message,
                    context={"row": index, "unknown": unknown, "declared": sorted(declared)},
                )
        canonical_payload(dict(self.metadata), field="table.metadata")

    @property
    def column_keys(self) -> tuple[str, ...]:
        """Return the column keys, **in render order**."""
        return tuple(column.key for column in self.columns)

    @property
    def shape(self) -> tuple[int, int]:
        """Return the table's dimensions.

        Returns:
            The ``(rows, columns)`` pair.
        """
        return (len(self.rows), len(self.columns))

    @property
    def digest(self) -> str:
        """Return the table's content fingerprint.

        Returns:
            A digest over the columns and rows **in order**, plus the stated row
            order. Order is inside it because a re-ordered table is a different
            table, which is what makes "this layer never re-orders" checkable.
        """
        return content_digest(
            {
                "title": self.title,
                "row_order": self.row_order,
                "columns": [column.to_dict() for column in self.columns],
                "rows": [row.digest for row in self.rows],
                "source_ids": list(self.source_ids),
            },
            field="table",
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the table as a canonical JSON-ready mapping."""
        return stamp(
            {
                "title": self.title,
                "caption": self.caption,
                "row_order": self.row_order,
                "columns": [column.to_dict() for column in self.columns],
                "rows": [row.to_dict() for row in self.rows],
                "source_ids": list(self.source_ids),
                "metadata": sorted_mapping(dict(self.metadata)),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the table as a JSON-ready mapping, derived values included."""
        return {
            **self.to_dict(),
            "digest": self.digest,
            "shape": list(self.shape),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> TableSpec:
        """Rebuild a table from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The table, columns and rows in their recorded order.

        Raises:
            ReportSpecError: If the rebuilt table is invalid.
        """
        return cls(
            columns=tuple(
                TableColumn.from_dict(entry) for entry in field_documents(payload, "columns")
            ),
            rows=tuple(TableRow.from_dict(entry) for entry in field_documents(payload, "rows")),
            row_order=field_str(payload, "row_order"),
            title=field_str(payload, "title"),
            caption=field_str(payload, "caption"),
            source_ids=field_tuple(payload, "source_ids"),
            metadata=field_mapping(payload, "metadata"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        rows, columns = self.shape
        return f"{self.title or 'table'} ({rows}x{columns})"
