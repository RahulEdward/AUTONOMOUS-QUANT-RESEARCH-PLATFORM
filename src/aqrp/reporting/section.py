"""A titled part of a report, holding blocks and, optionally, more sections.

:class:`ReportSection` is recursive: it carries blocks and it carries
subsections, so an appendix can hold three sub-appendices without a second
record type. The nesting is a tree, and a section that contained itself would
make rendering non-terminating, so :meth:`ReportSection.depth` and the identity
computation both walk it once and the construction path builds bottom-up from
immutable parts - a cycle cannot be constructed because a child must exist before
its parent.

**Order is the caller's, everywhere.** Blocks render in the order given,
subsections after them in the order given, and nothing here sorts either. A
section that put its metric panel before its caveats because panels are "more
important" would be deciding what a reader sees first.

**A section computes two things and neither is a judgement**: how many blocks it
contains transitively, and which sources everything under it cites. Both are
sums over what is already there, and both exist so that a report can present its
own provenance without a caller walking the tree by hand.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.reporting.block import ReportBlock
from aqrp.reporting.enums import SectionKind
from aqrp.reporting.errors import ReportSpecError
from aqrp.reporting.identity import canonical_payload, section_identity
from aqrp.reporting.serialization import (
    field_documents,
    field_mapping,
    field_str,
    field_tuple,
    require_text,
    sorted_mapping,
    stamp,
)

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

__all__ = ["ReportSection"]


@dataclass(frozen=True, slots=True, kw_only=True)
class ReportSection:
    """One titled part of a report.

    Attributes:
        title: The heading. Required - an untitled section is one a reader cannot
            navigate to or cite.
        kind: What the section is for. A hint, carrying no structural rule and in
            particular no ordering.
        blocks: The content, **in render order**.
        subsections: Nested sections, rendered after the blocks, in order.
        summary: A one-line description an author writes. **Never generated
            here**: a sentence summarising a section is the sentence a reader
            quotes, and it must have somebody's name on it.
        source_ids: Citations attached to the section as a whole, beyond whatever
            its blocks carry.
        metadata: Structured metadata. Not in the identity.

    Raises:
        ReportSpecError: If the title is blank, or the metadata is not
            canonically serialisable.

    Example:
        >>> section = ReportSection(
        ...     title="Overview",
        ...     kind=SectionKind.OVERVIEW,
        ...     blocks=(ReportBlock.text_block("Scope", "Ran on 2015-2020 data."),),
        ... )
        >>> section.section_id.startswith("sn-")
        True
        >>> section.block_count, section.depth
        (1, 1)
    """

    title: str
    kind: SectionKind = SectionKind.OVERVIEW
    blocks: tuple[ReportBlock, ...] = ()
    subsections: tuple[ReportSection, ...] = ()
    summary: str = ""
    source_ids: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a section nobody could navigate to.

        Raises:
            ReportSpecError: If the title is blank, or the metadata cannot be
                canonically serialised.
        """
        object.__setattr__(
            self, "title", require_text(self.title, field="title", subject="a report section")
        )
        canonical_payload(dict(self.metadata), field="section.metadata")

    @property
    def section_id(self) -> str:
        """Return this section's deterministic identifier.

        Returns:
            The identifier under the ``sn-`` prefix, over the title, the kind,
            every block identifier **in order** and every subsection identifier
            in order. The summary and the metadata annotate the section and are
            excluded.
        """
        return section_identity(
            title=self.title,
            kind=self.kind.value,
            block_ids=[block.block_id for block in self.blocks],
            subsection_ids=[child.section_id for child in self.subsections],
        )

    @property
    def block_count(self) -> int:
        """Return how many blocks this section holds, subsections included."""
        return len(self.blocks) + sum(child.block_count for child in self.subsections)

    @property
    def depth(self) -> int:
        """Return how deep the nesting goes below and including this section.

        Returns:
            ``1`` for a section with no subsections, and one more than the
            deepest child otherwise.

        Example:
            >>> inner = ReportSection(title="Inner")
            >>> ReportSection(title="Outer", subsections=(inner,)).depth
            2
        """
        if not self.subsections:
            return 1
        return 1 + max(child.depth for child in self.subsections)

    def walk(self) -> Iterator[ReportSection]:
        """Yield this section and every section beneath it, in render order.

        Returns:
            An iterator, depth-first, parents before children, in the declared
            order at every level - which is exactly the order a renderer emits,
            so a table of contents built from this matches the document.

        Example:
            >>> outer = ReportSection(title="Outer", subsections=(ReportSection(title="Inner"),))
            >>> [section.title for section in outer.walk()]
            ['Outer', 'Inner']
        """
        yield self
        for child in self.subsections:
            yield from child.walk()

    def all_blocks(self) -> tuple[ReportBlock, ...]:
        """Return every block in this subtree, in render order.

        Returns:
            The blocks, parents' before children's.
        """
        found: list[ReportBlock] = []
        for section in self.walk():
            found.extend(section.blocks)
        return tuple(found)

    def cited_source_ids(self) -> tuple[str, ...]:
        """Return every source cited in this subtree, de-duplicated and sorted.

        Returns:
            The ``sr-`` identifiers. Sorted, unlike everything else in this
            package - because this answers "what does this rest on?", which is a
            set question, not "in what order shall we show things", which is not.
            A caller wanting them in citation order walks the blocks.
        """
        found: set[str] = set()
        for section in self.walk():
            found.update(section.source_ids)
            for block in section.blocks:
                found.update(block.source_ids)
        return tuple(sorted(found))

    def to_dict(self) -> dict[str, Any]:
        """Return the section as a canonical JSON-ready mapping."""
        return stamp(
            {
                "title": self.title,
                "kind": self.kind.value,
                "summary": self.summary,
                "blocks": [block.to_dict() for block in self.blocks],
                "subsections": [child.to_dict() for child in self.subsections],
                "source_ids": list(self.source_ids),
                "metadata": sorted_mapping(dict(self.metadata)),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the section as a JSON-ready mapping, derived values included."""
        return {
            **self.to_dict(),
            "section_id": self.section_id,
            "blocks": [block.describe() for block in self.blocks],
            "subsections": [child.describe() for child in self.subsections],
            "block_count": self.block_count,
            "depth": self.depth,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ReportSection:
        """Rebuild a section from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The section and its whole subtree, with the same ``sn-`` identifier
            it had when written.

        Raises:
            ReportSpecError: If the kind names no known member, or a rebuilt part
                is invalid.
        """
        raw = field_str(payload, "kind", default=SectionKind.OVERVIEW.value)
        try:
            kind = SectionKind(raw)
        except ValueError as error:
            message = "a report section names a kind this build does not know"
            raise ReportSpecError(
                message,
                context={"found": raw, "known": [member.value for member in SectionKind]},
            ) from error
        return cls(
            title=field_str(payload, "title"),
            kind=kind,
            blocks=tuple(
                ReportBlock.from_dict(entry) for entry in field_documents(payload, "blocks")
            ),
            subsections=tuple(
                cls.from_dict(entry) for entry in field_documents(payload, "subsections")
            ),
            summary=field_str(payload, "summary"),
            source_ids=field_tuple(payload, "source_ids"),
            metadata=field_mapping(payload, "metadata"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.title} ({self.block_count} blocks)"
