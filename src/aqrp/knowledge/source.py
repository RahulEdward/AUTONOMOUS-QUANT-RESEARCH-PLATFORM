"""Where a piece of knowledge came from, named by identifier and never imported.

Two records live here, and the distinction between them is the one §4 of the
contract draws between the platform's own outputs and the world outside it.

:class:`KnowledgeSource` names something *inside* the platform: a dataset at a
version, an experiment version, a research run, a backtest result, a fit, a
recorded artefact. It carries the identifier the producing module minted, that
thing's version where it has one, and a locator saying where inside it.

:class:`KnowledgeReference` names something *outside*: a paper, a book, a vendor
specification, a ticket. It carries the citation as written, a locator, and an
external identifier where one exists.

**Identifiers are opaque strings and are never parsed.** This package does not
import :mod:`aqrp.datasets`, :mod:`aqrp.experiments`, :mod:`aqrp.research`,
:mod:`aqrp.ml` or any other application package - §12 of the contract asks for
references rather than imports, and the architecture contract forbids the imports
outright. The consequence is deliberate: nothing here can validate that a dataset
identity refers to a dataset that exists, and nothing here pretends to. What it
*can* do is refuse an empty one, record which register it belongs to, and keep the
string byte-for-byte as it was handed over. A source that quietly rewrote an
identifier to fit its own idea of the format would break every lookup a reader
later tried against the module that minted it.

**A source with no identifier is refused.** ``SourceKind.UNKNOWN`` exists for the
case where the *kind* is not known; there is no way to record a source that names
nothing at all, because that is not a source - it is the absence of one, and
:meth:`~aqrp.knowledge.provenance.KnowledgeProvenance.unknown` is how absence is
said.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.knowledge.enums import SourceKind
from aqrp.knowledge.errors import KnowledgeSpecError
from aqrp.knowledge.identity import canonical_payload, reference_identity, source_identity
from aqrp.knowledge.serialization import (
    field_mapping,
    field_str,
    read_schema_version,
    require_text,
    sorted_mapping,
    stamp,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["KnowledgeReference", "KnowledgeSource"]


def _read_kind(payload: Mapping[str, Any], key: str) -> SourceKind:
    """Return a stored source kind, refusing one outside the vocabulary.

    Args:
        payload: The stored document.
        key: The field holding the kind.

    Returns:
        The member.

    Raises:
        KnowledgeSpecError: If the value is not a member.
    """
    raw = field_str(payload, key)
    try:
        return SourceKind(raw)
    except ValueError as exc:
        message = "stored source kind is not a member of the vocabulary"
        raise KnowledgeSpecError(
            message,
            context={"value": raw, "known": [item.value for item in SourceKind]},
            cause=exc,
        ) from exc


@dataclass(frozen=True, slots=True, kw_only=True)
class KnowledgeSource:
    """One place inside the platform that knowledge came from.

    Attributes:
        kind: Which register the identifier belongs to.
        reference_id: The identifier the producing module minted. Opaque here and
            never parsed.
        reference_version: That thing's version, where it has one. §4 asks
            specifically which dataset *version* was involved; a record that could
            not distinguish two versions of one dataset would not answer it.
        locator: Where inside it - a section, a table, a fold, a column, a metric.
        detail: Free text about how this source was used.
        metadata: Structured metadata. Not in the identity: it annotates the
            source, and adding a note to a source must not create a second source.

    Raises:
        KnowledgeSpecError: If the identifier is blank or the metadata is not
            canonically serialisable.

    Example:
        >>> source = KnowledgeSource(
        ...     kind=SourceKind.DATASET, reference_id="ds-7", reference_version="3"
        ... )
        >>> source.source_id.startswith("ks-")
        True
        >>> str(source)
        'dataset:ds-7@3'
    """

    kind: SourceKind
    reference_id: str
    reference_version: str = ""
    locator: str = ""
    detail: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a source that names nothing.

        Raises:
            KnowledgeSpecError: If the identifier is blank or the metadata cannot
                be canonically serialised.
        """
        object.__setattr__(
            self,
            "reference_id",
            require_text(self.reference_id, field="reference_id", subject="a knowledge source"),
        )
        canonical_payload(dict(self.metadata), field="source.metadata")

    @property
    def source_id(self) -> str:
        """Return this source's deterministic identifier.

        Returns:
            The identifier under the ``ks-`` prefix, derived from the kind, the
            identifier, the version and the locator. The detail and the metadata
            are excluded: two archives that recorded the same dataset version at
            the same locator recorded the same source, whatever they wrote about
            it.
        """
        return source_identity(
            kind=self.kind.value,
            reference_id=self.reference_id,
            reference_version=self.reference_version,
            locator=self.locator,
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form.

        Returns:
            The mapping, with the schema version stamped on it.
        """
        return stamp(
            {
                "kind": self.kind.value,
                "reference_id": self.reference_id,
                "reference_version": self.reference_version,
                "locator": self.locator,
                "detail": self.detail,
                "metadata": sorted_mapping(self.metadata),
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> KnowledgeSource:
        """Rebuild a source from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed source.

        Raises:
            KnowledgeSpecError: If the schema version is unsupported or the kind
                is not a member of the vocabulary.
        """
        read_schema_version(payload, record="source")
        return cls(
            kind=_read_kind(payload, "kind"),
            reference_id=field_str(payload, "reference_id"),
            reference_version=field_str(payload, "reference_version"),
            locator=field_str(payload, "locator"),
            detail=field_str(payload, "detail"),
            metadata=field_mapping(payload, "metadata"),
        )

    def describe(self) -> dict[str, Any]:
        """Return the source as a JSON-ready mapping, identifier included."""
        return {**self.to_dict(), "source_id": self.source_id}

    def __str__(self) -> str:
        """Return a compact human rendering."""
        version = f"@{self.reference_version}" if self.reference_version else ""
        locator = f"#{self.locator}" if self.locator else ""
        return f"{self.kind.value}:{self.reference_id}{version}{locator}"


@dataclass(frozen=True, slots=True, kw_only=True)
class KnowledgeReference:
    """One citation of something outside the platform.

    Kept apart from :class:`KnowledgeSource` because the two answer different
    questions and fail in different ways. A source can in principle be resolved -
    the identifier names a thing another module holds. A reference cannot: nothing
    in this platform can fetch a paper or confirm a page number, so the citation
    text is the record, and it is stored exactly as written.

    Attributes:
        kind: The sort of external thing, from the same vocabulary sources use.
        citation: The citation as written. Required.
        locator: The page, section, figure or paragraph.
        external_id: A DOI, ISBN, URL, ticket or other external handle.
        detail: Free text about what was taken from it.
        metadata: Structured metadata. Not in the identity.

    Raises:
        KnowledgeSpecError: If the citation is blank or the metadata is not
            canonically serialisable.

    Example:
        >>> ref = KnowledgeReference(kind=SourceKind.DOCUMENT, citation="Lo (2004)", locator="p.17")
        >>> ref.reference_id.startswith("kf-")
        True
    """

    kind: SourceKind
    citation: str
    locator: str = ""
    external_id: str = ""
    detail: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a citation with no text.

        Raises:
            KnowledgeSpecError: If the citation is blank or the metadata cannot be
                canonically serialised.
        """
        object.__setattr__(
            self,
            "citation",
            require_text(self.citation, field="citation", subject="a knowledge reference"),
        )
        canonical_payload(dict(self.metadata), field="reference.metadata")

    @property
    def reference_id(self) -> str:
        """Return this reference's deterministic identifier.

        Returns:
            The identifier under the ``kf-`` prefix, derived from the kind, the
            citation, the locator and the external identifier.
        """
        return reference_identity(
            kind=self.kind.value,
            citation=self.citation,
            locator=self.locator,
            external_id=self.external_id,
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
        return stamp(
            {
                "kind": self.kind.value,
                "citation": self.citation,
                "locator": self.locator,
                "external_id": self.external_id,
                "detail": self.detail,
                "metadata": sorted_mapping(self.metadata),
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> KnowledgeReference:
        """Rebuild a reference from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed reference.

        Raises:
            KnowledgeSpecError: If the schema version is unsupported or the kind
                is not a member of the vocabulary.
        """
        read_schema_version(payload, record="reference")
        return cls(
            kind=_read_kind(payload, "kind"),
            citation=field_str(payload, "citation"),
            locator=field_str(payload, "locator"),
            external_id=field_str(payload, "external_id"),
            detail=field_str(payload, "detail"),
            metadata=field_mapping(payload, "metadata"),
        )

    def describe(self) -> dict[str, Any]:
        """Return the reference as a JSON-ready mapping, identifier included."""
        return {**self.to_dict(), "reference_id": self.reference_id}

    def __str__(self) -> str:
        """Return a compact human rendering."""
        locator = f", {self.locator}" if self.locator else ""
        return f"{self.citation}{locator}"
