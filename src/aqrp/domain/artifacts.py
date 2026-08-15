"""Reports and charts, as descriptors.

The rendering machinery is Module 021's. What lives here is the *descriptor*:
what the artefact contains, what produced it, and how to find the bytes.

Two properties are enforced because a research artefact that lacks them is not
evidence:

**Provenance.** Every artefact carries the run that produced it and the
configuration fingerprint that run used. A tear sheet circulated without those
is a picture, and a picture is not a result.

**Determinism.** A chart descriptor carries a content fingerprint of the data it
was drawn from. Two renderings of the same study must be identical, and the
fingerprint is what makes that checkable rather than assumed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, ClassVar

from aqrp.core.clock import ensure_utc
from aqrp.core.errors import ValidationError
from aqrp.core.identifiers import content_id
from aqrp.domain.base import DomainModel
from aqrp.domain.enums import ChartType, ReportFormat

__all__ = ["Chart", "Report", "ReportSection"]


@dataclass(frozen=True, slots=True, kw_only=True)
class ReportSection(DomainModel):
    """One section of a report.

    Attributes:
        title: Section heading.
        body: Rendered prose, in the report's format.
        order: Position within the report; lower comes first.
        chart_ids: Charts embedded in the section.
        table: Tabular data, as a sequence of rows. Excluded from equality;
            identity is carried by ``table_digest``.
        table_digest: Content digest of ``table``.
        level: Heading depth, ``1`` being the top level.

    Example:
        >>> section = ReportSection(title="Performance", body="Sharpe 1.42.", order=1)
        >>> section.has_content
        True
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    title: str
    body: str = ""
    order: int = 0
    chart_ids: tuple[str, ...] = ()
    table: tuple[dict[str, Any], ...] = ()
    table_digest: str = ""
    level: int = 1

    def _normalise(self) -> None:
        """Canonicalise the title and digest any tabular data."""
        object.__setattr__(self, "title", self.title.strip())
        if not self.table_digest and self.table:
            object.__setattr__(self, "table_digest", content_id(list(self.table), prefix="tbl"))

    def _validate(self) -> None:
        """Check the title, the ordering and the heading depth.

        Raises:
            ValidationError: If the title is empty, the order is negative or
                the heading level is not positive.
        """
        if not self.title:
            message = "report section must have a title"
            raise ValidationError(message, context={"order": self.order})
        if self.order < 0:
            message = "report section order cannot be negative"
            raise ValidationError(message, context={"title": self.title, "order": self.order})
        if self.level < 1:
            message = "report section heading level must be at least 1"
            raise ValidationError(message, context={"title": self.title, "level": self.level})

    @property
    def has_content(self) -> bool:
        """Return whether the section carries anything to render."""
        return bool(self.body or self.chart_ids or self.table)


@dataclass(frozen=True, slots=True, kw_only=True)
class Report(DomainModel):
    """A generated document describing a study's outcome.

    Attributes:
        report_id: Stable identifier.
        title: Report title.
        report_format: The rendering this descriptor refers to.
        sections: The report's sections.
        run_id: The run that produced it.
        experiment_id: The experiment it reports on.
        config_fingerprint: Configuration digest of the producing run.
        code_version: Platform version that produced it.
        generated_at: When it was produced, UTC.
        artifact_key: Where the rendered bytes are stored.
        summary: One-paragraph abstract.
        tags: Free-form labels.
        metadata: Free-form annotations; excluded from equality.

    Example:
        >>> from datetime import UTC, datetime
        >>> report = Report(
        ...     report_id="rep-1",
        ...     title="RSI reversion in FX majors",
        ...     run_id="run-1",
        ...     config_fingerprint="a1b2",
        ...     code_version="0.2.0",
        ...     generated_at=datetime(2026, 8, 3, tzinfo=UTC),
        ...     sections=(ReportSection(title="Performance", body="Sharpe 1.42.", order=1),),
        ... )
        >>> report.has_provenance
        True
        >>> [section.title for section in report.ordered_sections]
        ['Performance']
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    report_id: str
    title: str
    report_format: ReportFormat = ReportFormat.MARKDOWN
    sections: tuple[ReportSection, ...] = ()
    run_id: str = ""
    experiment_id: str = ""
    config_fingerprint: str = ""
    code_version: str = ""
    generated_at: datetime | None = None
    artifact_key: str = ""
    summary: str = ""
    tags: tuple[str, ...] = ()
    metadata: dict[str, str] = field(default_factory=dict, compare=False)

    def _normalise(self) -> None:
        """Canonicalise the title, the summary and the timestamp."""
        object.__setattr__(self, "title", self.title.strip())
        object.__setattr__(self, "summary", " ".join(self.summary.split()))
        if self.generated_at is not None:
            object.__setattr__(self, "generated_at", ensure_utc(self.generated_at))

    def _validate(self) -> None:
        """Check identity and reject duplicate section ordering.

        Raises:
            ValidationError: If the identifier or title is empty, or two
                sections claim the same order. Duplicate ordering makes the
                rendered document depend on tuple order, so two renderings of
                one report could differ - which is exactly the determinism this
                model exists to guarantee.
        """
        if not self.report_id:
            message = "report identifier must not be empty"
            raise ValidationError(message, context={"title": self.title})
        if not self.title:
            message = "report title must not be empty"
            raise ValidationError(message, context={"report_id": self.report_id})

        orders = [section.order for section in self.sections]
        if len(set(orders)) != len(orders):
            message = "report sections have duplicate ordering"
            raise ValidationError(
                message, context={"report_id": self.report_id, "orders": sorted(orders)}
            )

    @property
    def ordered_sections(self) -> tuple[ReportSection, ...]:
        """Return the sections in rendering order."""
        return tuple(sorted(self.sections, key=lambda section: section.order))

    @property
    def has_provenance(self) -> bool:
        """Return whether the report can be traced back to its run.

        Returns:
            ``True`` only when the run, the configuration fingerprint and the
            code version are all recorded. A report failing this may be read,
            but it may not be cited: nothing about it can be re-derived.
        """
        return bool(self.run_id and self.config_fingerprint and self.code_version)

    @property
    def chart_ids(self) -> tuple[str, ...]:
        """Return every chart referenced by the report, deduplicated."""
        seen: list[str] = []
        for section in self.ordered_sections:
            for chart_id in section.chart_ids:
                if chart_id not in seen:
                    seen.append(chart_id)
        return tuple(seen)


@dataclass(frozen=True, slots=True, kw_only=True)
class Chart(DomainModel):
    """A generated visualisation and the data it was drawn from.

    Attributes:
        chart_id: Stable identifier.
        chart_type: What the chart shows.
        title: Chart title.
        run_id: The run that produced it.
        data_fingerprint: Digest of the data plotted. Two charts of the same
            study must carry the same fingerprint; a difference means the
            underlying data changed, which is the check that makes chart
            determinism enforceable rather than aspirational.
        artifact_key: Where the rendered image is stored.
        generated_at: When it was produced, UTC.
        width: Rendered width in pixels.
        height: Rendered height in pixels.
        series_names: Names of the plotted series, in legend order.
        caption: Explanatory caption.
        parameters: Rendering parameters. Excluded from equality.

    Example:
        >>> chart = Chart(
        ...     chart_id="cht-1",
        ...     chart_type=ChartType.EQUITY_CURVE,
        ...     title="Equity curve",
        ...     data_fingerprint="3f8a2c",
        ...     series_names=("strategy", "benchmark"),
        ... )
        >>> chart.is_deterministic
        True
        >>> chart.aspect_ratio
        1.6
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    chart_id: str
    chart_type: ChartType
    title: str
    run_id: str = ""
    data_fingerprint: str = ""
    artifact_key: str = ""
    generated_at: datetime | None = None
    width: int = 1280
    height: int = 800
    series_names: tuple[str, ...] = ()
    caption: str = ""
    parameters: dict[str, Any] = field(default_factory=dict, compare=False)

    def _normalise(self) -> None:
        """Canonicalise the title, the caption and the timestamp."""
        object.__setattr__(self, "title", self.title.strip())
        object.__setattr__(self, "caption", " ".join(self.caption.split()))
        if self.generated_at is not None:
            object.__setattr__(self, "generated_at", ensure_utc(self.generated_at))

    def _validate(self) -> None:
        """Check identity, dimensions and series names.

        Raises:
            ValidationError: If the identifier or title is empty, a dimension
                is not positive, or two series share a name. Duplicate series
                names make a legend ambiguous and a tooltip wrong.
        """
        if not self.chart_id:
            message = "chart identifier must not be empty"
            raise ValidationError(message, context={"title": self.title})
        if not self.title:
            message = "chart title must not be empty"
            raise ValidationError(message, context={"chart_id": self.chart_id})
        for name, value in (("width", self.width), ("height", self.height)):
            if value <= 0:
                message = "chart dimension must be positive"
                raise ValidationError(
                    message, context={"chart_id": self.chart_id, "field": name, "value": value}
                )
        if len(set(self.series_names)) != len(self.series_names):
            message = "chart series names must be unique"
            raise ValidationError(
                message,
                context={"chart_id": self.chart_id, "series": list(self.series_names)},
            )

    @property
    def is_deterministic(self) -> bool:
        """Return whether the chart can be shown to be reproducible.

        A chart without a data fingerprint cannot be compared against a
        re-rendering, so it cannot be used as evidence that a result held.
        """
        return bool(self.data_fingerprint)

    @property
    def aspect_ratio(self) -> float:
        """Return the rendered width divided by the height."""
        return self.width / self.height

    @property
    def series_count(self) -> int:
        """Return how many series the chart plots."""
        return len(self.series_names)
