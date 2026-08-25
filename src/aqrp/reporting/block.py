"""One unit of report content, carrying exactly one thing.

:class:`ReportBlock` is a tagged union written as a frozen record: a
:class:`~aqrp.reporting.enums.BlockKind` and one payload field, with a refusal at
construction if they disagree. A block declaring itself a table and carrying a
chart is refused; a block declaring itself a table and carrying nothing is
refused too.

**Why a tagged union rather than a class hierarchy.** A renderer has to handle
every kind exhaustively, and a closed enumeration makes "did you handle them all?"
a question a reader can answer by counting. A hierarchy would let a caller
subclass in a new block kind that every existing renderer silently skips, and a
silently skipped block is a section of a report that quietly is not there.

**This is the one place reporting touches charting.** A ``CHART`` block carries a
whole :class:`~aqrp.charting.spec.ChartSpec` rather than a reference to one, so a
report is self-contained: archived, shipped, or read three years later, the chart
travels with the numbers it draws. The chart's own ``ch-`` identifier is still
inside the block digest, so citing either works.

**A block never contains a conclusion.** Text is the caller's, panels and tables
are values the caller supplied, and a chart is a specification the caller built.
Nothing here writes a sentence, computes a summary figure, or decides which block
comes first - the order is the section's, and the section's order is the caller's.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.charting.spec import ChartSpec
from aqrp.reporting.enums import BlockKind
from aqrp.reporting.errors import ReportSpecError
from aqrp.reporting.identity import block_identity, canonical_payload, content_digest
from aqrp.reporting.notices import ReportLimitation, ReportWarning
from aqrp.reporting.panel import MetricPanel
from aqrp.reporting.serialization import (
    field_documents,
    field_mapping,
    field_str,
    field_tuple,
    sorted_mapping,
    stamp,
)
from aqrp.reporting.source import ReportSource
from aqrp.reporting.table import TableSpec
from aqrp.reporting.value import ReportValue

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = ["ReportBlock"]


@dataclass(frozen=True, slots=True, kw_only=True)
class ReportBlock:
    """One unit of report content: a kind, and exactly one matching payload.

    Attributes:
        kind: What this block holds.
        title: The block heading, where one is wanted.
        text: The prose, for a ``TEXT`` block. **The caller's words**; nothing
            here writes any.
        panel: The values, for a ``METRIC_PANEL`` block.
        table: The rows and columns, for a ``TABLE`` block.
        chart: The whole chart specification, for a ``CHART`` block.
        entries: The named facts, for a ``KEY_VALUE`` block, **in order**.
        warnings: The caveats, for a ``WARNINGS`` block, in order.
        limitations: The boundaries, for a ``LIMITATIONS`` block, in order.
        sources: The citations, for a ``PROVENANCE`` block, in order.
        source_ids: The ``sr-`` citations behind this block, whatever its kind.
        metadata: Structured metadata. Not in the digest.

    Raises:
        ReportSpecError: If the payload does not match the kind - either the
            wrong field is populated, or the right one is empty.

    Example:
        >>> block = ReportBlock.text_block("Overview", "The study ran on 2015-2020 data.")
        >>> block.kind
        <BlockKind.TEXT: 'text'>
        >>> block.block_id.startswith("bk-")
        True
    """

    kind: BlockKind
    title: str = ""
    text: str = ""
    panel: MetricPanel | None = None
    table: TableSpec | None = None
    chart: ChartSpec | None = None
    entries: tuple[ReportValue, ...] = ()
    warnings: tuple[ReportWarning, ...] = ()
    limitations: tuple[ReportLimitation, ...] = ()
    sources: tuple[ReportSource, ...] = ()
    source_ids: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a block whose payload does not match what it says it is.

        Raises:
            ReportSpecError: If the field the kind requires is empty, or a field
                belonging to a different kind is populated. Both are refused:
                the first would render as a blank section and the second would
                silently drop content the caller supplied.
        """
        canonical_payload(dict(self.metadata), field="block.metadata")
        populated = {name for name in _PAYLOAD_FIELDS.values() if _has(self, name)}
        expected = _PAYLOAD_FIELDS[self.kind.value]
        if expected not in populated:
            message = "a report block does not carry the payload its kind requires"
            raise ReportSpecError(
                message,
                context={"kind": self.kind.value, "required": expected, "title": self.title},
            )
        extra = sorted(populated - {expected})
        if extra:
            message = "a report block carries a payload belonging to a different kind"
            raise ReportSpecError(
                message,
                context={"kind": self.kind.value, "unexpected": extra, "title": self.title},
            )

    @property
    def block_id(self) -> str:
        """Return this block's deterministic identifier.

        Returns:
            The identifier under the ``bk-`` prefix, over the kind, the title and
            a digest of the single payload. The metadata annotates the block and
            is excluded.
        """
        return block_identity(
            kind=self.kind.value, payload_digest=self.payload_digest, title=self.title
        )

    @property
    def payload_digest(self) -> str:
        """Return the fingerprint of whatever this block carries.

        Returns:
            A digest of the one populated payload, computed per kind so that a
            chart's ``ch-``, a table's row order and a panel's value order are
            all inside it.
        """
        payload: Any
        if self.kind is BlockKind.TEXT:
            payload = self.text
        elif self.kind is BlockKind.METRIC_PANEL:
            payload = self.panel.digest if self.panel else ""
        elif self.kind is BlockKind.TABLE:
            payload = self.table.digest if self.table else ""
        elif self.kind is BlockKind.CHART:
            payload = self.chart.chart_id if self.chart else ""
        elif self.kind is BlockKind.KEY_VALUE:
            payload = [entry.digest for entry in self.entries]
        elif self.kind is BlockKind.WARNINGS:
            payload = [entry.digest for entry in self.warnings]
        elif self.kind is BlockKind.LIMITATIONS:
            payload = [entry.digest for entry in self.limitations]
        else:
            payload = [entry.source_id for entry in self.sources]
        return content_digest(
            {"kind": self.kind.value, "payload": payload, "sources": list(self.source_ids)},
            field="block.payload",
        )

    @property
    def chart_id(self) -> str:
        """Return the identifier of the chart this block carries, if any.

        Returns:
            The ``ch-`` identifier, or an empty string for a block of any other
            kind. Used by :class:`~aqrp.reporting.report.Report` to list the
            charts a document references without walking every block twice.
        """
        return self.chart.chart_id if self.chart is not None else ""

    @classmethod
    def text_block(cls, title: str, body: str, *, source_ids: Sequence[str] = ()) -> ReportBlock:
        """Build a prose block.

        Args:
            title: The heading.
            body: The prose. The caller's words.
            source_ids: The ``sr-`` citations behind it.

        Returns:
            The block.
        """
        return cls(kind=BlockKind.TEXT, title=title, text=body, source_ids=tuple(source_ids))

    @classmethod
    def metric_panel(cls, panel: MetricPanel, *, title: str = "") -> ReportBlock:
        """Build a metric-panel block.

        Args:
            panel: The values.
            title: The heading, defaulting to the panel's own.

        Returns:
            The block.
        """
        return cls(
            kind=BlockKind.METRIC_PANEL,
            title=title or panel.title,
            panel=panel,
            source_ids=panel.source_ids,
        )

    @classmethod
    def table_block(cls, table: TableSpec, *, title: str = "") -> ReportBlock:
        """Build a table block.

        Args:
            table: The rows and columns, in the caller's order.
            title: The heading, defaulting to the table's own.

        Returns:
            The block.
        """
        return cls(
            kind=BlockKind.TABLE,
            title=title or table.title,
            table=table,
            source_ids=table.source_ids,
        )

    @classmethod
    def chart_block(cls, chart: ChartSpec, *, title: str = "") -> ReportBlock:
        """Build a chart block.

        Args:
            chart: The whole specification, carried rather than referenced.
            title: The heading, defaulting to the chart's own title.

        Returns:
            The block.
        """
        return cls(
            kind=BlockKind.CHART,
            title=title or chart.title,
            chart=chart,
            source_ids=chart.source_ids,
        )

    @classmethod
    def key_values(cls, entries: Sequence[ReportValue], *, title: str = "") -> ReportBlock:
        """Build a key-value block.

        Args:
            entries: The facts, **in the caller's order**.
            title: The heading.

        Returns:
            The block.
        """
        return cls(kind=BlockKind.KEY_VALUE, title=title, entries=tuple(entries))

    @classmethod
    def warning_list(
        cls, warnings: Sequence[ReportWarning], *, title: str = "Warnings"
    ) -> ReportBlock:
        """Build a warnings block.

        Args:
            warnings: The caveats, in the caller's order.
            title: The heading.

        Returns:
            The block.
        """
        return cls(kind=BlockKind.WARNINGS, title=title, warnings=tuple(warnings))

    @classmethod
    def limitation_list(
        cls, limitations: Sequence[ReportLimitation], *, title: str = "Limitations"
    ) -> ReportBlock:
        """Build a limitations block.

        Args:
            limitations: The boundaries, in the caller's order.
            title: The heading.

        Returns:
            The block.
        """
        return cls(kind=BlockKind.LIMITATIONS, title=title, limitations=tuple(limitations))

    @classmethod
    def provenance(
        cls, sources: Sequence[ReportSource], *, title: str = "Provenance"
    ) -> ReportBlock:
        """Build a provenance block.

        Args:
            sources: The citations, in the caller's order.
            title: The heading.

        Returns:
            The block.
        """
        return cls(
            kind=BlockKind.PROVENANCE,
            title=title,
            sources=tuple(sources),
            source_ids=tuple(source.source_id for source in sources),
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the block as a canonical JSON-ready mapping.

        Returns:
            The kind, the title, the single payload nested in its own serialised
            form, and the citations. Payload fields belonging to other kinds are
            omitted entirely rather than written as nulls, so the document says
            what the block is without a reader having to check eight fields.
        """
        payload: dict[str, Any] = {
            "kind": self.kind.value,
            "title": self.title,
            "source_ids": list(self.source_ids),
            "metadata": sorted_mapping(dict(self.metadata)),
        }
        if self.kind is BlockKind.TEXT:
            payload["text"] = self.text
        elif self.kind is BlockKind.METRIC_PANEL and self.panel is not None:
            payload["panel"] = self.panel.to_dict()
        elif self.kind is BlockKind.TABLE and self.table is not None:
            payload["table"] = self.table.to_dict()
        elif self.kind is BlockKind.CHART and self.chart is not None:
            payload["chart"] = self.chart.to_dict()
        elif self.kind is BlockKind.KEY_VALUE:
            payload["entries"] = [entry.to_dict() for entry in self.entries]
        elif self.kind is BlockKind.WARNINGS:
            payload["warnings"] = [entry.to_dict() for entry in self.warnings]
        elif self.kind is BlockKind.LIMITATIONS:
            payload["limitations"] = [entry.to_dict() for entry in self.limitations]
        else:
            payload["sources"] = [entry.to_dict() for entry in self.sources]
        return stamp(payload)

    def describe(self) -> dict[str, Any]:
        """Return the block as a JSON-ready mapping, identifiers included."""
        described = {**self.to_dict(), "block_id": self.block_id}
        if self.chart is not None:
            described["chart"] = self.chart.describe()
        if self.panel is not None:
            described["panel"] = self.panel.describe()
        if self.table is not None:
            described["table"] = self.table.describe()
        return described

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ReportBlock:
        """Rebuild a block from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The block, with the same ``bk-`` identifier it had when written.

        Raises:
            ReportSpecError: If the kind names no known member, or the rebuilt
                payload does not match it.
        """
        raw = field_str(payload, "kind")
        try:
            kind = BlockKind(raw)
        except ValueError as error:
            message = "a report block names a kind this build does not know"
            raise ReportSpecError(
                message,
                context={"found": raw, "known": [member.value for member in BlockKind]},
            ) from error
        panel_payload = payload.get("panel")
        table_payload = payload.get("table")
        chart_payload = payload.get("chart")
        return cls(
            kind=kind,
            title=field_str(payload, "title"),
            text=field_str(payload, "text"),
            panel=(
                MetricPanel.from_dict(field_mapping(payload, "panel"))
                if isinstance(panel_payload, dict)
                else None
            ),
            table=(
                TableSpec.from_dict(field_mapping(payload, "table"))
                if isinstance(table_payload, dict)
                else None
            ),
            chart=(
                ChartSpec.from_dict(field_mapping(payload, "chart"))
                if isinstance(chart_payload, dict)
                else None
            ),
            entries=tuple(
                ReportValue.from_dict(entry) for entry in field_documents(payload, "entries")
            ),
            warnings=tuple(
                ReportWarning.from_dict(entry) for entry in field_documents(payload, "warnings")
            ),
            limitations=tuple(
                ReportLimitation.from_dict(entry)
                for entry in field_documents(payload, "limitations")
            ),
            sources=tuple(
                ReportSource.from_dict(entry) for entry in field_documents(payload, "sources")
            ),
            source_ids=field_tuple(payload, "source_ids"),
            metadata=field_mapping(payload, "metadata"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.kind.value}: {self.title}" if self.title else self.kind.value


#: Which field each block kind must populate, and must populate alone. The tagged
#: union's tag table, kept as data so that adding a kind means adding a row here
#: and being told about every place that has to change.
_PAYLOAD_FIELDS: dict[str, str] = {
    BlockKind.TEXT.value: "text",
    BlockKind.METRIC_PANEL.value: "panel",
    BlockKind.TABLE.value: "table",
    BlockKind.CHART.value: "chart",
    BlockKind.KEY_VALUE.value: "entries",
    BlockKind.WARNINGS.value: "warnings",
    BlockKind.LIMITATIONS.value: "limitations",
    BlockKind.PROVENANCE.value: "sources",
}


def _has(block: ReportBlock, name: str) -> bool:
    """Return whether one payload field carries anything.

    Args:
        block: The block being checked.
        name: The payload field name.

    Returns:
        Whether the field is populated. A field is "populated" when it is not
        ``None``, not an empty string and not an empty tuple - the three ways a
        payload can be absent.
    """
    value = getattr(block, name, None)
    if value is None:
        return False
    if isinstance(value, (str, tuple)):
        return bool(value)
    return True
