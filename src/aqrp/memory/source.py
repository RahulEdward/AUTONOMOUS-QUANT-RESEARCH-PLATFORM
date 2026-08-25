"""Where a memory came from, and what it points at.

Two records, answering two questions that look similar and are not.

:class:`MemorySource` answers *where did this memory come from?* It names a run, a
dataset, an experiment, a document, a person - whatever produced the memory or was
read to write it. Sources live on the provenance record, and a memory grounded
``OBSERVED`` is refused unless it has at least one.

:class:`MemoryReference` answers *what does this memory point at, and what does it
say about it?* It names a target and carries a **role**: derived from, corrects,
contradicts, supports, answers, about. References live on the version, and they
are how §10's requirement that every derived memory reference its sources, §13's
"related memories", §18's correction link and §19's conflict relationship are all
recorded with one mechanism rather than four.

**Every identifier here is opaque.** This package imports no module that mints a
dataset, experiment, run, model or knowledge identifier, so it never parses,
resolves or validates one. A reference naming ``xp-nonexistent`` is stored, and the
cost of that is written down in ``docs/MEMORY.md`` rather than papered over: a
dangling reference is visible to anyone who looks, whereas a memory layer wired
into ten application packages is a research layer wearing a state layer's name.

**A reference is a statement, not a pointer.** ``ReferenceRole`` is what makes it
one, and nothing infers a role: §19 forbids automatic conflict resolution, and a
module that decided two memories contradicted each other would be deciding what
they mean.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.memory.enums import ReferenceKind, ReferenceRole, SourceKind
from aqrp.memory.errors import MemorySpecError
from aqrp.memory.identity import (
    canonical_payload,
    content_digest,
    reference_identity,
    source_identity,
)
from aqrp.memory.serialization import (
    check_known_keys,
    field_mapping,
    field_str,
    read_schema_version,
    require_text,
    sorted_mapping,
    stamp,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["MemoryReference", "MemorySource"]


def _read_source_kind(payload: Mapping[str, Any], key: str) -> SourceKind:
    """Return a stored source kind, refusing one outside the vocabulary.

    Args:
        payload: The stored document.
        key: The field holding the value.

    Returns:
        The member.

    Raises:
        MemorySpecError: If the value is not a member.
    """
    raw = field_str(payload, key)
    try:
        return SourceKind(raw)
    except ValueError as exc:
        message = "stored source kind is not a member of the vocabulary"
        raise MemorySpecError(
            message,
            context={"field": key, "value": raw, "known": [k.value for k in SourceKind]},
            cause=exc,
        ) from exc


def _read_reference_kind(payload: Mapping[str, Any], key: str) -> ReferenceKind:
    """Return a stored reference kind, refusing one outside the vocabulary.

    Args:
        payload: The stored document.
        key: The field holding the value.

    Returns:
        The member.

    Raises:
        MemorySpecError: If the value is not a member.
    """
    raw = field_str(payload, key)
    try:
        return ReferenceKind(raw)
    except ValueError as exc:
        message = "stored reference kind is not a member of the vocabulary"
        raise MemorySpecError(
            message,
            context={"field": key, "value": raw, "known": [k.value for k in ReferenceKind]},
            cause=exc,
        ) from exc


def _read_role(payload: Mapping[str, Any], key: str) -> ReferenceRole:
    """Return a stored reference role, refusing one outside the vocabulary.

    Args:
        payload: The stored document.
        key: The field holding the value.

    Returns:
        The member.

    Raises:
        MemorySpecError: If the value is not a member.
    """
    raw = field_str(payload, key)
    try:
        return ReferenceRole(raw)
    except ValueError as exc:
        message = "stored reference role is not a member of the vocabulary"
        raise MemorySpecError(
            message,
            context={"field": key, "value": raw, "known": [r.value for r in ReferenceRole]},
            cause=exc,
        ) from exc


@dataclass(frozen=True, slots=True, kw_only=True)
class MemorySource:
    """One place a memory came from.

    Attributes:
        kind: What sort of thing it is.
        reference_id: The identifier the producing module minted, as an opaque
            string. Never parsed.
        reference_version: That thing's version, where it has one. Separate from
            the identifier because "which dataset" and "which version of it" are
            two questions, and an answer that could not distinguish two versions
            would not be an answer.
        locator: Where inside it - a section, a fold, a metric, a column.
        detail: What the caller wrote about the source, in one line.
        metadata: Structured metadata. Not in the identity.

    Raises:
        MemorySpecError: If the reference identifier is blank, or the metadata is
            not canonically serialisable.

    Example:
        >>> source = MemorySource(kind=SourceKind.RESEARCH_RUN, reference_id="rr-118")
        >>> source.source_id.startswith("ms-")
        True
        >>> str(source)
        'research_run:rr-118'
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
            MemorySpecError: If the reference identifier is blank or the metadata
                is not canonically serialisable.
        """
        object.__setattr__(
            self,
            "reference_id",
            require_text(self.reference_id, field="reference_id", subject="a memory source"),
        )
        canonical_payload(dict(self.metadata), field="source.metadata")

    @property
    def source_id(self) -> str:
        """Return the identifier of this source.

        Returns:
            The identifier under the ``ms-`` prefix.
        """
        return source_identity(
            kind=self.kind.value,
            reference_id=self.reference_id,
            reference_version=self.reference_version,
            locator=self.locator,
        )

    @property
    def is_external(self) -> bool:
        """Return whether the source lies outside the platform.

        Returns:
            ``True`` for ``DOCUMENT``, ``USER``, ``EXTERNAL`` and ``UNKNOWN``.
            Nothing here can resolve an external source, and nothing here pretends
            it can resolve an internal one either - the difference matters to a
            reader deciding whether the trail can be followed at all.

        Example:
            >>> MemorySource(kind=SourceKind.EXTERNAL, reference_id="x").is_external
            True
            >>> MemorySource(kind=SourceKind.BACKTEST, reference_id="bt-1").is_external
            False
        """
        return self.kind in {
            SourceKind.DOCUMENT,
            SourceKind.USER,
            SourceKind.EXTERNAL,
            SourceKind.UNKNOWN,
        }

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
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
    def from_dict(cls, payload: Mapping[str, Any]) -> MemorySource:
        """Rebuild a source from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed source.

        Raises:
            MemorySpecError: If the schema version is unsupported, a key is
                unknown, or the kind is not a member of the vocabulary.

        Example:
            >>> source = MemorySource(kind=SourceKind.DATASET, reference_id="ds-1")
            >>> MemorySource.from_dict(source.to_dict()) == source
            True
        """
        read_schema_version(payload, record="source")
        check_known_keys(
            payload,
            known=["kind", "reference_id", "reference_version", "locator", "detail", "metadata"],
            record="source",
        )
        return cls(
            kind=_read_source_kind(payload, "kind"),
            reference_id=field_str(payload, "reference_id"),
            reference_version=field_str(payload, "reference_version"),
            locator=field_str(payload, "locator"),
            detail=field_str(payload, "detail"),
            metadata=field_mapping(payload, "metadata"),
        )

    def describe(self) -> dict[str, Any]:
        """Return the source as a JSON-ready mapping, identifier included."""
        return {**self.to_dict(), "source_id": self.source_id, "is_external": self.is_external}

    def __str__(self) -> str:
        """Return a compact human rendering."""
        version = f"@{self.reference_version}" if self.reference_version else ""
        return f"{self.kind.value}:{self.reference_id}{version}"


@dataclass(frozen=True, slots=True, kw_only=True)
class MemoryReference:
    """One link from a memory to something else, and what it asserts about it.

    Attributes:
        kind: What sort of thing the target is.
        role: What this memory says about it. The field that makes a reference a
            statement rather than a pointer.
        target_id: The target's identifier, as an opaque string.
        locator: Where inside the target.
        detail: What the caller wrote about the link, in one line. On a
            ``CONTRADICTS`` reference this is where the person recording the
            disagreement says what they think it consists of - which is a
            recorded human note and not a judgement this module reached.
        metadata: Structured metadata. Not in the identity.

    Raises:
        MemorySpecError: If the target identifier is blank, or the metadata is not
            canonically serialisable.

    Example:
        >>> link = MemoryReference(
        ...     kind=ReferenceKind.MEMORY,
        ...     role=ReferenceRole.DERIVED_FROM,
        ...     target_id="mv-1",
        ... )
        >>> link.reference_id.startswith("mf-")
        True
        >>> link.is_symmetric
        False
    """

    kind: ReferenceKind
    role: ReferenceRole
    target_id: str
    locator: str = ""
    detail: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a reference that points at nothing.

        Raises:
            MemorySpecError: If the target identifier is blank or the metadata is
                not canonically serialisable. A blank target stored now is a
                dangling link discovered by whoever audits the store later.
        """
        object.__setattr__(
            self,
            "target_id",
            require_text(self.target_id, field="target_id", subject="a memory reference"),
        )
        canonical_payload(dict(self.metadata), field="reference.metadata")

    @classmethod
    def to_memory(
        cls,
        version_id: str,
        *,
        role: ReferenceRole = ReferenceRole.RELATES_TO,
        detail: str = "",
    ) -> MemoryReference:
        """Build a reference to another memory version.

        Args:
            version_id: The ``mv-`` identifier.
            role: What this memory says about it.
            detail: What the caller wrote about the link.

        Returns:
            The reference.

        Example:
            >>> MemoryReference.to_memory("mv-9", role=ReferenceRole.CORRECTS).kind
            <ReferenceKind.MEMORY: 'memory'>
        """
        return cls(kind=ReferenceKind.MEMORY, role=role, target_id=version_id, detail=detail)

    @classmethod
    def to_episode(
        cls,
        episode_id: str,
        *,
        role: ReferenceRole = ReferenceRole.RECORDED_IN,
        detail: str = "",
    ) -> MemoryReference:
        """Build a reference to an episode.

        Args:
            episode_id: The ``me-`` identifier.
            role: What this memory says about it.
            detail: What the caller wrote about the link.

        Returns:
            The reference.

        Example:
            >>> MemoryReference.to_episode("me-3").role
            <ReferenceRole.RECORDED_IN: 'recorded_in'>
        """
        return cls(kind=ReferenceKind.EPISODE, role=role, target_id=episode_id, detail=detail)

    @property
    def reference_id(self) -> str:
        """Return the identifier of this reference.

        Returns:
            The identifier under the ``mf-`` prefix.
        """
        return reference_identity(
            kind=self.kind.value,
            role=self.role.value,
            target_id=self.target_id,
            locator=self.locator,
            detail=self.detail,
            symmetric=self.role.is_symmetric,
        )

    @property
    def is_symmetric(self) -> bool:
        """Return whether the role reads the same in both directions."""
        return self.role.is_symmetric

    @property
    def implies_derivation(self) -> bool:
        """Return whether the target contributed to the memory holding this link.

        Returns:
            ``True`` for ``DERIVED_FROM`` and ``CORRECTS``. Read by the provenance
            check that refuses a derived memory naming nothing it came from.
        """
        return self.role.implies_derivation

    @property
    def detail_fingerprint(self) -> str:
        """Return the digest of the note attached to this link.

        Returns:
            The digest over the detail and metadata, used where a record needs to
            fingerprint a link without embedding it.
        """
        return content_digest(
            {"detail": self.detail, "metadata": sorted_mapping(self.metadata)},
            field="reference.detail",
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
        return stamp(
            {
                "kind": self.kind.value,
                "role": self.role.value,
                "target_id": self.target_id,
                "locator": self.locator,
                "detail": self.detail,
                "metadata": sorted_mapping(self.metadata),
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MemoryReference:
        """Rebuild a reference from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed reference.

        Raises:
            MemorySpecError: If the schema version is unsupported, a key is
                unknown, or the kind or role is not a member of its vocabulary.

        Example:
            >>> link = MemoryReference.to_memory("mv-1")
            >>> MemoryReference.from_dict(link.to_dict()) == link
            True
        """
        read_schema_version(payload, record="reference")
        check_known_keys(
            payload,
            known=["kind", "role", "target_id", "locator", "detail", "metadata"],
            record="reference",
        )
        return cls(
            kind=_read_reference_kind(payload, "kind"),
            role=_read_role(payload, "role"),
            target_id=field_str(payload, "target_id"),
            locator=field_str(payload, "locator"),
            detail=field_str(payload, "detail"),
            metadata=field_mapping(payload, "metadata"),
        )

    def describe(self) -> dict[str, Any]:
        """Return the reference as a JSON-ready mapping, identifier included."""
        return {
            **self.to_dict(),
            "reference_id": self.reference_id,
            "is_symmetric": self.is_symmetric,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.role.value} {self.kind.value}:{self.target_id}"
