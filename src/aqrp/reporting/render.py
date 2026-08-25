"""Turning a composed report into a file, without changing what it says.

:class:`ReportRenderer` is a Protocol, and the two implementations here are the
two a deterministic layer can promise byte-for-byte.

:class:`JsonReportRenderer` emits the document as canonical JSON. It is the
reference output: lossless, so a caller can rebuild a
:class:`~aqrp.reporting.report.Report` from it and get the same ``rd-``, and every
other renderer can be checked against it.

:class:`MarkdownReportRenderer` emits text a person reads. Every number goes
through :meth:`~aqrp.reporting.context.ReportContext.format_number`, so precision
is a recorded choice rather than a platform default, and there is no locale
anywhere.

**What a renderer may not do**, stated because it cannot be checked from
outside: it may not omit a block, reorder anything, compute a value, fill an
absence, add a heading the document does not have, or write a sentence. It walks
the tree in declared order and emits what is there.

**Absences render as words.** An undefined value appears as ``undefined (return
variance was zero)``, not as a blank cell and never as ``0``. A blank cell in a
table of numbers reads as an oversight; the word reads as a statement, which is
what it is. This is the last place the distinction could be lost, so it is the
place it matters most.

**Turning warnings off does not remove them.**
:attr:`~aqrp.reporting.context.ReportContext.include_warnings` controls whether the
Markdown renderer prints the warnings section - and the warnings remain in the
document, in its JSON, and inside its ``rd-``. A reader comparing two renderings
can see that one omitted them; a caller cannot make a caveat disappear by
rendering it away.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

from aqrp.reporting.enums import BlockKind, ReportFormat
from aqrp.reporting.errors import ReportRenderError
from aqrp.reporting.report import ReportArtifact
from aqrp.utils.hashing import canonical_json

if TYPE_CHECKING:
    from collections.abc import Callable

    from aqrp.reporting.block import ReportBlock
    from aqrp.reporting.context import ReportContext
    from aqrp.reporting.report import Report
    from aqrp.reporting.section import ReportSection

__all__ = ["JsonReportRenderer", "MarkdownReportRenderer", "ReportRenderer"]


@runtime_checkable
class ReportRenderer(Protocol):
    """What every report renderer provides.

    A Protocol rather than a base class, so a caller can supply an HTML, LaTeX or
    house-style back end without inheriting from anything here.

    Two rules bind any implementation and neither can be checked mechanically
    from outside, so they are the contract:

    1. **Render is a pure function of the report.** The same report renders to the
       same bytes, on any machine, in any year. No clock, no locale, no
       environment, no randomness, no filesystem.
    2. **Render changes nothing and omits nothing.** A renderer may choose
       typography; it may not drop a block, reorder a section, compute a number
       or fill an absence.
    """

    @property
    def report_format(self) -> ReportFormat:
        """Return the form this renderer emits."""
        ...

    def render(self, report: Report) -> ReportArtifact:
        """Return the rendered form of a report.

        Args:
            report: The composed document.

        Returns:
            The artefact.

        Raises:
            ReportRenderError: If this renderer cannot express the document.
        """
        ...


class JsonReportRenderer:
    """Emits the document as canonical JSON, losslessly.

    Example:
        >>> import json
        >>> from aqrp.reporting.report import Report, ReportSpec
        >>> report = Report(spec=ReportSpec(title="Study 118"))
        >>> artifact = JsonReportRenderer().render(report)
        >>> Report.from_dict(json.loads(artifact.content)).report_id == report.report_id
        True
    """

    @property
    def report_format(self) -> ReportFormat:
        """Return :attr:`~aqrp.reporting.enums.ReportFormat.JSON`."""
        return ReportFormat.JSON

    def render(self, report: Report) -> ReportArtifact:
        """Return the report as canonical JSON.

        Args:
            report: The composed document.

        Returns:
            The artefact. Byte-identical for the same report, because
            ``canonical_json`` sorts keys and fixes number formatting.
        """
        return ReportArtifact(
            report_id=report.report_id,
            report_format=ReportFormat.JSON,
            content=canonical_json(report.to_dict()),
            chart_ids=tuple(chart.chart_id for chart in report.spec.chart_specs()),
        )


class MarkdownReportRenderer:
    """Emits human-readable Markdown, deterministically.

    Charts are emitted as a labelled reference rather than an image, because a
    chart's rendering is :mod:`aqrp.charting`'s job and inlining base64 SVG would
    make a text document unreadable in exactly the editor people read it in. The
    ``ch-`` identifier is printed, so a reader holding the chart artefacts can
    match them up.

    Example:
        >>> from aqrp.reporting.report import Report, ReportSpec
        >>> from aqrp.reporting.section import ReportSection
        >>> from aqrp.reporting.block import ReportBlock
        >>> spec = ReportSpec(
        ...     title="Study 118",
        ...     sections=(
        ...         ReportSection(
        ...             title="Overview",
        ...             blocks=(ReportBlock.text_block("Scope", "Ran on 2015-2020."),),
        ...         ),
        ...     ),
        ... )
        >>> artifact = MarkdownReportRenderer().render(Report(spec=spec))
        >>> artifact.content.startswith("# Study 118")
        True
    """

    @property
    def report_format(self) -> ReportFormat:
        """Return :attr:`~aqrp.reporting.enums.ReportFormat.MARKDOWN`."""
        return ReportFormat.MARKDOWN

    def render(self, report: Report) -> ReportArtifact:
        """Return the report as Markdown text.

        Args:
            report: The composed document.

        Returns:
            The artefact.

        Raises:
            ReportRenderError: If a block carries a kind this renderer does not
                know - which can only happen if a block kind was added without
                this renderer being updated, and is refused rather than skipped
                because a silently skipped block is a missing section nobody
                notices.
        """
        context = report.context
        lines: list[str] = [f"# {report.spec.title}"]
        if report.spec.subtitle:
            lines.extend(["", f"*{report.spec.subtitle}*"])
        lines.extend(["", f"`{report.report_id}`"])
        if report.producer:
            lines.append(f"Produced by: {report.producer}")
        if report.generated_at is not None:
            lines.append(f"Generated at: {report.generated_at.isoformat()}")

        if context.include_warnings and report.spec.warnings:
            lines.extend(["", "## Warnings", ""])
            lines.extend(
                f"- **{warning.severity.value}** {warning.message}"
                for warning in report.spec.warnings
            )

        if report.spec.limitations:
            lines.extend(["", "## Limitations", ""])
            lines.extend(f"- {limit.statement}" for limit in report.spec.limitations)

        for section in report.spec.sections:
            lines.extend(_section_lines(section, context=context, level=2))

        if context.include_provenance and report.spec.sources:
            lines.extend(["", "## Provenance", ""])
            lines.extend(f"- `{source.source_id}` {source}" for source in report.spec.sources)

        return ReportArtifact(
            report_id=report.report_id,
            report_format=ReportFormat.MARKDOWN,
            content="\n".join(lines) + "\n",
            chart_ids=tuple(chart.chart_id for chart in report.spec.chart_specs()),
        )


def _section_lines(section: ReportSection, *, context: ReportContext, level: int) -> list[str]:
    """Return the Markdown lines for one section and everything under it.

    Args:
        section: The section.
        context: The rendering choices.
        level: The heading depth, capped at six because Markdown has no ``h7``.

    Returns:
        The lines, blocks in declared order and subsections after them.
    """
    depth = min(level, 6)
    lines = ["", f"{'#' * depth} {section.title}"]
    if section.summary:
        lines.extend(["", section.summary])
    for block in section.blocks:
        lines.extend(_block_lines(block, context=context, level=depth + 1))
    for child in section.subsections:
        lines.extend(_section_lines(child, context=context, level=depth + 1))
    return lines


def _block_lines(block: ReportBlock, *, context: ReportContext, level: int) -> list[str]:
    """Return the Markdown lines for one block.

    Args:
        block: The block.
        context: The rendering choices.
        level: The heading depth for the block title.

    Returns:
        The lines.

    Raises:
        ReportRenderError: If the block's kind is unknown to this renderer.
            Refused rather than skipped, because a silently skipped block is a
            missing section nobody notices.
    """
    depth = min(level, 6)
    lines: list[str] = [""]
    if block.title:
        lines.extend([f"{'#' * depth} {block.title}", ""])

    emit = _PAYLOAD_RENDERERS.get(block.kind)
    if emit is None:  # pragma: no cover - unreachable while BlockKind stays closed
        message = "this renderer does not know how to express a block of this kind"
        raise ReportRenderError(message, context={"kind": block.kind.value, "title": block.title})
    lines.extend(emit(block, context))
    return lines


def _text_lines(block: ReportBlock, context: ReportContext) -> list[str]:
    """Return the lines for a prose block."""
    del context
    return [block.text]


def _panel_lines(block: ReportBlock, context: ReportContext) -> list[str]:
    """Return the lines for a metric panel, absences included."""
    if block.panel is None:  # pragma: no cover - guarded by the block's own refusal
        return []
    return [f"- **{value.label}**: {context.format_value(value)}" for value in block.panel.values]


def _chart_lines(block: ReportBlock, context: ReportContext) -> list[str]:
    """Return the lines for a chart block, referenced by identity."""
    del context
    chart = block.chart
    if chart is None:  # pragma: no cover - guarded by the block's own refusal
        return []
    lines = [f"*Chart:* {chart.title} — `{chart.chart_id}`"]
    if chart.caption:
        lines.extend(["", chart.caption])
    if chart.has_gaps:
        lines.append(f"*{chart.defined_count} of {chart.point_count} points carry a value.*")
    return lines


def _entry_lines(block: ReportBlock, context: ReportContext) -> list[str]:
    """Return the lines for a key-value block."""
    return [f"- **{entry.label}**: {context.format_value(entry)}" for entry in block.entries]


def _warning_lines(block: ReportBlock, context: ReportContext) -> list[str]:
    """Return the lines for a warnings block."""
    del context
    return [f"- **{warning.severity.value}** {warning.message}" for warning in block.warnings]


def _limitation_lines(block: ReportBlock, context: ReportContext) -> list[str]:
    """Return the lines for a limitations block."""
    del context
    return [f"- {limit.statement}" for limit in block.limitations]


def _provenance_lines(block: ReportBlock, context: ReportContext) -> list[str]:
    """Return the lines for a provenance block."""
    del context
    return [f"- `{source.source_id}` {source}" for source in block.sources]


#: One renderer per block kind. A mapping rather than a chain of branches so that
#: "does this renderer handle every kind?" is a question a reader answers by
#: comparing two lengths, and so that adding a kind without a renderer fails
#: loudly instead of falling through to a silent skip.
_PAYLOAD_RENDERERS: dict[BlockKind, Callable[[ReportBlock, ReportContext], list[str]]] = {
    BlockKind.TEXT: _text_lines,
    BlockKind.METRIC_PANEL: _panel_lines,
    BlockKind.TABLE: lambda block, context: _table_lines(block, context=context),
    BlockKind.CHART: _chart_lines,
    BlockKind.KEY_VALUE: _entry_lines,
    BlockKind.WARNINGS: _warning_lines,
    BlockKind.LIMITATIONS: _limitation_lines,
    BlockKind.PROVENANCE: _provenance_lines,
}


def _table_lines(block: ReportBlock, *, context: ReportContext) -> list[str]:
    """Return the Markdown lines for a table block.

    Args:
        block: The block, whose table is known to be present.
        context: The rendering choices.

    Returns:
        The header row, the separator, and one line per row **in the order
        supplied**. A declared column with no cell in a given row renders as the
        configured absence placeholder rather than as an empty cell, so a reader
        can tell "no value" from "nobody filled this in".
    """
    table = block.table
    if table is None:  # pragma: no cover - guarded by the caller
        return []
    lines = [
        "| " + " | ".join(column.label for column in table.columns) + " |",
        "| " + " | ".join(_rule(column.align.value) for column in table.columns) + " |",
    ]
    for row in table.rows:
        cells: list[str] = []
        for column in table.columns:
            cell = row.cell(column.key)
            cells.append(context.undefined_text if cell is None else context.format_value(cell))
        lines.append("| " + " | ".join(cells) + " |")
    if table.row_order:
        lines.extend(["", f"*Row order: {table.row_order}.*"])
    if table.caption:
        lines.extend(["", table.caption])
    return lines


def _rule(align: str) -> str:
    """Return the Markdown alignment rule for one column.

    Args:
        align: The value of a :class:`~aqrp.reporting.enums.ColumnAlign` member.

    Returns:
        The separator cell.
    """
    if align == "right":
        return "---:"
    if align == "centre":
        return ":---:"
    return ":---"
