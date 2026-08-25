"""The composed document, its identity, and the files it renders to.

Four records, and the distinction between the first two is the one worth reading
carefully.

:class:`ReportSpec` is **what to present**: a title, sections, sources, warnings
and limitations. It is a declaration and it fingerprints to a ``sp-``.

:class:`Report` is **that declaration under a particular set of rendering
choices**: a spec plus a :class:`~aqrp.reporting.context.ReportContext`,
fingerprinting to an ``rd-``. Two reports over one spec, rendered to different
precisions, are two reports - because somebody will quote a number out of one of
them.

:class:`ReportIdentity` carries the identifiers together with the versions that
produced them, so an artefact found in five years says which build wrote it.

:class:`ReportArtifact` is **what came out**: a format, the bytes, and an ``at-``
over them. Its identity is deliberately separate from the report's, so "the
renderer changed" and "the report changed" never look alike.

**A report never concludes.** It has no ``verdict``, no ``passed``, no
``recommendation``, no overall score and no headline judgement. It carries what
its sections carry. The two things it does compute are sums over what is already
there - which sources everything cites, and how many values came out absent - and
both exist so a document can show its own coverage rather than presenting itself
as complete when it is not.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from aqrp.reporting.context import ReportContext
from aqrp.reporting.enums import BlockKind, ReportFormat
from aqrp.reporting.errors import ReportProvenanceError, ReportSpecError
from aqrp.reporting.identity import (
    REPORTING_ENGINE_VERSION,
    artifact_identity,
    canonical_payload,
    content_digest,
    report_identity,
    spec_identity,
)
from aqrp.reporting.notices import ReportLimitation, ReportWarning
from aqrp.reporting.section import ReportSection
from aqrp.reporting.serialization import (
    REPORT_SCHEMA_VERSION,
    field_documents,
    field_mapping,
    field_str,
    require_text,
    sorted_mapping,
    stamp,
    timestamp_from_text,
    timestamp_to_text,
)
from aqrp.reporting.source import ReportSource

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

    from aqrp.charting.spec import ChartSpec
    from aqrp.reporting.block import ReportBlock

__all__ = ["Report", "ReportArtifact", "ReportIdentity", "ReportSpec"]


@dataclass(frozen=True, slots=True, kw_only=True)
class ReportSpec:
    """What a report presents, declared and fingerprintable.

    Attributes:
        title: The report title. Required.
        sections: The sections, **in render order**.
        subtitle: A second line.
        sources: Every citation the report rests on, in declared order.
        warnings: Caveats attached to the whole report.
        limitations: Boundaries on what the whole report can support.
        metadata: Structured metadata. Not in the identity.

    Raises:
        ReportSpecError: If the title is blank, if two sections share an
            identity, or if the metadata is not canonically serialisable.

    Example:
        >>> spec = ReportSpec(
        ...     title="Study 118",
        ...     sections=(ReportSection(title="Overview"),),
        ... )
        >>> spec.spec_id.startswith("sp-")
        True
    """

    title: str
    sections: tuple[ReportSection, ...] = ()
    subtitle: str = ""
    sources: tuple[ReportSource, ...] = ()
    warnings: tuple[ReportWarning, ...] = ()
    limitations: tuple[ReportLimitation, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a report that cannot be navigated.

        Raises:
            ReportSpecError: If the title is blank; if two sections carry the
                same identity, which would make a cross-reference ambiguous; or
                if the metadata cannot be canonically serialised.
        """
        object.__setattr__(
            self, "title", require_text(self.title, field="title", subject="a report")
        )
        identities = [section.section_id for section in self.sections]
        duplicates = sorted({key for key in identities if identities.count(key) > 1})
        if duplicates:
            message = "a report holds two sections with the same identity"
            raise ReportSpecError(
                message,
                context={"section_ids": duplicates, "titles": [s.title for s in self.sections]},
            )
        canonical_payload(dict(self.metadata), field="report.metadata")

    @property
    def spec_id(self) -> str:
        """Return this declaration's deterministic identifier.

        Returns:
            The identifier under the ``sp-`` prefix, over the title, the
            subtitle, every section identifier **in order**, the sources and the
            digests of every warning and limitation. The caveats are inside it
            deliberately - a report with one removed is a different report.
        """
        return spec_identity(
            title=self.title,
            subtitle=self.subtitle,
            section_ids=[section.section_id for section in self.sections],
            source_ids=[source.source_id for source in self.sources],
            warning_digests=[warning.digest for warning in self.warnings],
            limitation_digests=[limit.digest for limit in self.limitations],
        )

    @property
    def blocking_warnings(self) -> tuple[ReportWarning, ...]:
        """Return the warnings that say the report is incomplete.

        Returns:
            The blocking ones, in declared order. Surfaced so a caller can
            decide; **nothing here refuses to compose or render a report that
            carries one**, because a suppressed incomplete report is an
            incompleteness nobody sees.
        """
        return tuple(warning for warning in self.warnings if warning.is_blocking)

    def all_blocks(self) -> tuple[ReportBlock, ...]:
        """Return every block in the report, in render order."""
        found: list[ReportBlock] = []
        for section in self.sections:
            found.extend(section.all_blocks())
        return tuple(found)

    def chart_specs(self) -> tuple[ChartSpec, ...]:
        """Return every chart the report carries, in render order.

        Returns:
            The specifications. A caller rendering charts to files walks this
            rather than the block tree.
        """
        return tuple(
            block.chart
            for block in self.all_blocks()
            if block.kind is BlockKind.CHART and block.chart is not None
        )

    def cited_source_ids(self) -> tuple[str, ...]:
        """Return every source cited anywhere in the report, sorted.

        Returns:
            The ``sr-`` identifiers, de-duplicated. Sorted because this answers
            "what does this rest on?", which is a set question.
        """
        found = {source.source_id for source in self.sources}
        for section in self.sections:
            found.update(section.cited_source_ids())
        return tuple(sorted(found))

    def to_dict(self) -> dict[str, Any]:
        """Return the declaration as a canonical JSON-ready mapping."""
        return stamp(
            {
                "title": self.title,
                "subtitle": self.subtitle,
                "sections": [section.to_dict() for section in self.sections],
                "sources": [source.to_dict() for source in self.sources],
                "warnings": [warning.to_dict() for warning in self.warnings],
                "limitations": [limit.to_dict() for limit in self.limitations],
                "metadata": sorted_mapping(dict(self.metadata)),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the declaration as a JSON-ready mapping, derived values included."""
        return {
            **self.to_dict(),
            "spec_id": self.spec_id,
            "sections": [section.describe() for section in self.sections],
            "cited_source_ids": list(self.cited_source_ids()),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ReportSpec:
        """Rebuild a declaration from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The declaration, with the same ``sp-`` identifier it had when
            written.

        Raises:
            ReportSpecError: If a rebuilt part is invalid.
        """
        return cls(
            title=field_str(payload, "title"),
            subtitle=field_str(payload, "subtitle"),
            sections=tuple(
                ReportSection.from_dict(entry) for entry in field_documents(payload, "sections")
            ),
            sources=tuple(
                ReportSource.from_dict(entry) for entry in field_documents(payload, "sources")
            ),
            warnings=tuple(
                ReportWarning.from_dict(entry) for entry in field_documents(payload, "warnings")
            ),
            limitations=tuple(
                ReportLimitation.from_dict(entry)
                for entry in field_documents(payload, "limitations")
            ),
            metadata=field_mapping(payload, "metadata"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.title} ({len(self.sections)} sections)"


@dataclass(frozen=True, slots=True, kw_only=True)
class ReportIdentity:
    """The identifiers of one report, with the build that produced them.

    Attributes:
        report_id: The ``rd-`` identifier.
        spec_id: The ``sp-`` identifier of the declaration.
        context_digest: The fingerprint of the rendering choices.
        engine_version: The reporting layer version that composed it.
        schema_version: The document schema stamped on it.

    Example:
        >>> identity = ReportIdentity(report_id="rd-1", spec_id="sp-1", context_digest="d")
        >>> identity.engine_version
        '1.0.0'
    """

    report_id: str
    spec_id: str
    context_digest: str
    engine_version: str = REPORTING_ENGINE_VERSION
    schema_version: str = REPORT_SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        """Return the identity as a canonical JSON-ready mapping."""
        return {
            "report_id": self.report_id,
            "spec_id": self.spec_id,
            "context_digest": self.context_digest,
            "engine_version": self.engine_version,
            "schema_version": self.schema_version,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ReportIdentity:
        """Rebuild an identity from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The identity.
        """
        return cls(
            report_id=field_str(payload, "report_id"),
            spec_id=field_str(payload, "spec_id"),
            context_digest=field_str(payload, "context_digest"),
            engine_version=field_str(payload, "engine_version", default=REPORTING_ENGINE_VERSION),
            schema_version=field_str(payload, "schema_version", default=REPORT_SCHEMA_VERSION),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return self.report_id


@dataclass(frozen=True, slots=True, kw_only=True)
class Report:
    """A declaration composed under a particular set of rendering choices.

    Attributes:
        spec: What the report presents.
        context: How it is rendered. Inside the identity, because it changes what
            a reader sees.
        generated_at: When it was composed. **Metadata, never identity** - a
            report regenerated tomorrow from unchanged inputs keeps yesterday's
            ``rd-``, which is what makes reproduction checkable.
        producer: What composed it - a pipeline name, a person, a job. Recorded
            and excluded from the identity for the same reason.

    Example:
        >>> report = Report(spec=ReportSpec(title="Study 118"))
        >>> report.report_id.startswith("rd-")
        True
        >>> report.identity.spec_id == report.spec.spec_id
        True
    """

    spec: ReportSpec
    context: ReportContext = field(default_factory=ReportContext)
    generated_at: datetime | None = None
    producer: str = ""

    @property
    def report_id(self) -> str:
        """Return this report's deterministic identifier.

        Returns:
            The identifier under the ``rd-`` prefix, over the declaration and the
            rendering context. No clock reaches it.
        """
        return report_identity(spec_id=self.spec.spec_id, context_digest=self.context.digest)

    @property
    def identity(self) -> ReportIdentity:
        """Return the identifiers together with the build that produced them."""
        return ReportIdentity(
            report_id=self.report_id,
            spec_id=self.spec.spec_id,
            context_digest=self.context.digest,
        )

    @property
    def absent_value_count(self) -> int:
        """Return how many reported values came out with no number.

        Returns:
            The count across every panel, table and key-value block. **A coverage
            figure, not a quality score**: it says how much of the report is
            missing, which is a fact, and says nothing about whether the result
            is good.
        """
        total = 0
        for block in self.spec.all_blocks():
            if block.panel is not None:
                total += block.panel.absent_count
            if block.table is not None:
                total += sum(
                    1
                    for row in block.table.rows
                    for cell in row.cells.values()
                    if not cell.is_present
                )
            total += sum(1 for entry in block.entries if not entry.is_present)
        return total

    def with_context(self, context: ReportContext) -> Report:
        """Return the same declaration under different rendering choices.

        Args:
            context: The new choices.

        Returns:
            A new report. The ``sp-`` is unchanged and the ``rd-`` moves, which
            is the whole point: the content is the same and the document is not.
        """
        return replace(self, context=context)

    def require_provenance(self) -> Report:
        """Return this report, having checked every block cites something.

        Returns:
            The report, unchanged.

        Raises:
            ReportProvenanceError: If any content block carries no citation.
                Deliberately **opt-in** rather than enforced at construction: a
                draft under composition legitimately has uncited blocks, and a
                layer that refused them would make the natural way of building a
                report impossible. A caller publishing a report calls this and
                finds out before a reader does.

        Example:
            >>> from aqrp.reporting.block import ReportBlock
            >>> spec = ReportSpec(
            ...     title="Study",
            ...     sections=(
            ...         ReportSection(
            ...             title="Overview",
            ...             blocks=(ReportBlock.text_block("Scope", "ran"),),
            ...         ),
            ...     ),
            ... )
            >>> Report(spec=spec).require_provenance()
            Traceback (most recent call last):
            ...
            aqrp.reporting.errors.ReportProvenanceError: a report block cites no source...
        """
        uncited = [
            block
            for block in self.spec.all_blocks()
            if not block.source_ids
            and block.kind not in {BlockKind.WARNINGS, BlockKind.LIMITATIONS, BlockKind.PROVENANCE}
        ]
        if uncited:
            message = "a report block cites no source"
            raise ReportProvenanceError(
                message,
                context={
                    "report_id": self.report_id,
                    "blocks": [
                        {"kind": block.kind.value, "title": block.title} for block in uncited
                    ],
                },
            )
        return self

    def to_dict(self) -> dict[str, Any]:
        """Return the whole report as a canonical JSON-ready mapping."""
        return stamp(
            {
                "identity": self.identity.to_dict(),
                "spec": self.spec.to_dict(),
                "context": self.context.to_dict(),
                "generated_at": (timestamp_to_text(self.generated_at) if self.generated_at else ""),
                "producer": self.producer,
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the report as a JSON-ready mapping, derived values included."""
        return {
            **self.to_dict(),
            "spec": self.spec.describe(),
            "context": self.context.describe(),
            "absent_value_count": self.absent_value_count,
            "chart_ids": [chart.chart_id for chart in self.spec.chart_specs()],
            "cited_source_ids": list(self.spec.cited_source_ids()),
            "blocking_warnings": len(self.spec.blocking_warnings),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> Report:
        """Rebuild a report from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The report, with the same ``rd-`` identifier it had when written.

        Raises:
            ReportSpecError: If a rebuilt part is invalid.
        """
        moment = field_str(payload, "generated_at")
        return cls(
            spec=ReportSpec.from_dict(field_mapping(payload, "spec")),
            context=ReportContext.from_dict(field_mapping(payload, "context")),
            generated_at=(timestamp_from_text(moment, field="generated_at") if moment else None),
            producer=field_str(payload, "producer"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.spec.title} [{self.report_id}]"


@dataclass(frozen=True, slots=True, kw_only=True)
class ReportArtifact:
    """One rendered file, and the report it came from.

    Attributes:
        report_id: The ``rd-`` identifier of the report rendered.
        report_format: Which form this is.
        content: The rendered text.
        chart_ids: The ``ch-`` identifiers of every chart the document carries,
            in render order, so an archive can check the set is complete.

    Raises:
        ReportSpecError: If the report identifier is blank.

    Example:
        >>> artifact = ReportArtifact(
        ...     report_id="rd-1", report_format=ReportFormat.JSON, content="{}"
        ... )
        >>> artifact.artifact_id.startswith("at-")
        True
    """

    report_id: str
    report_format: ReportFormat
    content: str
    chart_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Refuse an artefact that names no report.

        Raises:
            ReportSpecError: If the report identifier is blank. An unattributed
                rendered file is one nobody can trace back to what it claims.
        """
        object.__setattr__(
            self,
            "report_id",
            require_text(self.report_id, field="report_id", subject="a report artefact"),
        )

    @property
    def content_digest(self) -> str:
        """Return the digest of the rendered bytes."""
        return content_digest(
            {"format": self.report_format.value, "content": self.content},
            field="artifact.content",
        )

    @property
    def artifact_id(self) -> str:
        """Return this artefact's deterministic identifier.

        Returns:
            The identifier under the ``at-`` prefix, over the report, the format
            and the content digest. Separate from the report identity so that
            "the renderer changed" and "the report changed" stay
            distinguishable.
        """
        return artifact_identity(
            report_id=self.report_id,
            report_format=self.report_format.value,
            content_digest_=self.content_digest,
        )

    def describe(self) -> dict[str, Any]:
        """Return the artefact as a JSON-ready mapping, content excluded.

        Returns:
            The identifiers, the format, the length and the chart identifiers.
            The content is excluded because this is the manifest entry that sits
            beside the file, not the file.
        """
        return stamp(
            {
                "artifact_id": self.artifact_id,
                "report_id": self.report_id,
                "format": self.report_format.value,
                "content_digest": self.content_digest,
                "content_length": len(self.content),
                "chart_ids": list(self.chart_ids),
            }
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.report_format.value} {self.report_id} ({len(self.content)} chars)"
