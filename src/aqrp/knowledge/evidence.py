"""What supports a claim, stored and not judged.

:class:`KnowledgeEvidence` is one pointer from a claim to something that bears on
it: a dataset at a version, an experiment run, a backtest result, a statistical
measurement, a robustness report, an optimisation record, a fit or evaluation, a
validation report, an external document, or a person's assertion.

Each piece carries what §11 of the contract asks for - the source identity, the
artefact identity where there is one, the location or section where supplied, an
evidence fingerprint, and its own provenance.

**The evidence fingerprint is the point of the record.** It is the digest of the
payload the caller actually read when they cited it. Three years later a reader
can recompute it against whatever the artefact holds now and learn whether the
evidence being pointed at is still the evidence that was cited. Without it a
citation survives the thing it cites being regenerated, and nothing anywhere says
so.

**The knowledge base stores evidence; it does not weigh it.** §11 is explicit:
this module does not independently validate whether the evidence is statistically
significant. There is no strength field, no weight, no confidence, no p-value and
no threshold anywhere in this file, and there is nothing that counts supporting
evidence against contradicting evidence to reach a total. A claim with nine
supporting citations and one contradicting citation is stored as exactly that -
nine and one - and what it means is the reading researcher's judgement, made with
the whole record in front of them rather than delegated to an arithmetic nobody
would have chosen.

**Evidence with no source is refused.** An observation floating free of what was
observed is not evidence, and storing it as though it were would put an
unfalsifiable entry into a base whose whole value is that its entries can be
checked.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.knowledge.enums import EvidenceKind
from aqrp.knowledge.errors import KnowledgeSpecError
from aqrp.knowledge.identity import canonical_payload, content_digest, evidence_identity
from aqrp.knowledge.provenance import KnowledgeProvenance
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

__all__ = ["KnowledgeEvidence"]


@dataclass(frozen=True, slots=True, kw_only=True)
class KnowledgeEvidence:
    """One stored pointer from a claim to something that bears on it.

    Attributes:
        kind: What sort of evidence this is.
        source_id: What produced it - a ``ks-`` source identifier, or any opaque
            identifier the caller can resolve. Required.
        artifact_id: The recorded output it lives in, where there is one.
        locator: The section, table, metric, fold or page within it.
        digest: The evidence fingerprint. Supply it directly, or let
            :meth:`from_payload` compute it from the payload that was read.
        provenance: How this pointer itself came to exist. Defaults to
            ``UNKNOWN``, which is the honest default: a caller who did not say
            where the citation came from has not said, and inventing a provenance
            for it would be exactly the fabrication §4 forbids.
        detail: Free text about what the evidence shows, in the citing
            researcher's words.
        metadata: Structured metadata. Not in the identity.

    Raises:
        KnowledgeSpecError: If the source is blank or the metadata is not
            canonically serialisable.

    Example:
        >>> evidence = KnowledgeEvidence(
        ...     kind=EvidenceKind.BACKTEST, source_id="ks-1", artifact_id="af-9", locator="summary"
        ... )
        >>> evidence.evidence_id.startswith("ke-")
        True
        >>> evidence.is_external
        False
    """

    kind: EvidenceKind
    source_id: str
    artifact_id: str = ""
    locator: str = ""
    digest: str = ""
    provenance: KnowledgeProvenance = field(default_factory=KnowledgeProvenance.unknown)
    detail: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse evidence that points at nothing.

        Raises:
            KnowledgeSpecError: If the source is blank or the metadata cannot be
                canonically serialised.
        """
        object.__setattr__(
            self,
            "source_id",
            require_text(self.source_id, field="source_id", subject="knowledge evidence"),
        )
        canonical_payload(dict(self.metadata), field="evidence.metadata")

    @classmethod
    def from_payload(
        cls,
        payload: Any,
        *,
        kind: EvidenceKind,
        source_id: str,
        artifact_id: str = "",
        locator: str = "",
        detail: str = "",
    ) -> KnowledgeEvidence:
        """Build evidence whose fingerprint is computed from what was read.

        The ordinary way to cite something the platform produced. The caller passes
        the payload they actually looked at - a metrics mapping, a report section,
        a row of a table - and the digest of its canonical form becomes the
        evidence fingerprint.

        Args:
            payload: The canonically serialisable value that was read.
            kind: What sort of evidence it is.
            source_id: What produced it.
            artifact_id: The recorded output it lives in.
            locator: The section within it.
            detail: What it shows, in the citing researcher's words.

        Returns:
            The evidence, with ``digest`` set.

        Raises:
            KnowledgeSpecError: If the payload is not canonically serialisable.

        Example:
            >>> cited = KnowledgeEvidence.from_payload(
            ...     {"sharpe": 0.31, "trades": 412},
            ...     kind=EvidenceKind.STATISTICS,
            ...     source_id="ks-1",
            ... )
            >>> cited.digest == KnowledgeEvidence.from_payload(
            ...     {"trades": 412, "sharpe": 0.31},
            ...     kind=EvidenceKind.STATISTICS,
            ...     source_id="ks-1",
            ... ).digest
            True
        """
        return cls(
            kind=kind,
            source_id=source_id,
            artifact_id=artifact_id,
            locator=locator,
            digest=content_digest(payload, field="evidence.payload"),
            detail=detail,
        )

    @property
    def evidence_id(self) -> str:
        """Return this evidence's deterministic identifier.

        Returns:
            The identifier under the ``ke-`` prefix, over the kind, the source, the
            artefact, the locator and the digest. The detail and the metadata are
            excluded: two researchers citing the same table of the same report
            cited the same evidence, whatever each wrote about it.
        """
        return evidence_identity(
            kind=self.kind.value,
            source_id=self.source_id,
            artifact_id=self.artifact_id,
            locator=self.locator,
            digest=self.digest,
        )

    @property
    def is_external(self) -> bool:
        """Return whether this evidence lies outside the platform.

        Returns:
            ``True`` for a document or a person's assertion, ``False`` for
            anything the platform produced and holds. The distinction matters to a
            reader deciding what can be re-checked mechanically: internal evidence
            has a fingerprint that can be recomputed, and external evidence has a
            citation somebody has to go and read.

        Example:
            >>> KnowledgeEvidence(kind=EvidenceKind.DOCUMENT, source_id="ks-2").is_external
            True
        """
        return self.kind in {EvidenceKind.DOCUMENT, EvidenceKind.MANUAL}

    def matches_payload(self, payload: Any) -> bool:
        """Return whether a payload is the one this evidence fingerprinted.

        The check a reader performs when they want to know that the artefact still
        says what it said when it was cited.

        Args:
            payload: The canonically serialisable value read now.

        Returns:
            Whether its digest equals the recorded one. ``False`` when no digest
            was recorded - an unfingerprinted citation cannot be confirmed, and
            reporting it as a match would be the most misleading possible answer.

        Raises:
            KnowledgeSpecError: If the payload is not canonically serialisable.

        Example:
            >>> cited = KnowledgeEvidence.from_payload(
            ...     {"sharpe": 0.31}, kind=EvidenceKind.STATISTICS, source_id="ks-1"
            ... )
            >>> cited.matches_payload({"sharpe": 0.31})
            True
            >>> cited.matches_payload({"sharpe": 0.44})
            False
        """
        if not self.digest:
            return False
        return content_digest(payload, field="evidence.payload") == self.digest

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
        return stamp(
            {
                "kind": self.kind.value,
                "source_id": self.source_id,
                "artifact_id": self.artifact_id,
                "locator": self.locator,
                "digest": self.digest,
                "provenance": self.provenance.to_dict(),
                "detail": self.detail,
                "metadata": sorted_mapping(self.metadata),
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> KnowledgeEvidence:
        """Rebuild evidence from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed evidence.

        Raises:
            KnowledgeSpecError: If the schema version is unsupported or the kind
                is not a member of the vocabulary.
        """
        read_schema_version(payload, record="evidence")
        raw = field_str(payload, "kind")
        try:
            kind = EvidenceKind(raw)
        except ValueError as exc:
            message = "stored evidence kind is not a member of the vocabulary"
            raise KnowledgeSpecError(
                message,
                context={"value": raw, "known": [item.value for item in EvidenceKind]},
                cause=exc,
            ) from exc
        return cls(
            kind=kind,
            source_id=field_str(payload, "source_id"),
            artifact_id=field_str(payload, "artifact_id"),
            locator=field_str(payload, "locator"),
            digest=field_str(payload, "digest"),
            provenance=KnowledgeProvenance.from_dict(field_mapping(payload, "provenance")),
            detail=field_str(payload, "detail"),
            metadata=field_mapping(payload, "metadata"),
        )

    def describe(self) -> dict[str, Any]:
        """Return the evidence as a JSON-ready mapping, identifiers included."""
        return {
            **self.to_dict(),
            "evidence_id": self.evidence_id,
            "is_external": self.is_external,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        where = f"#{self.locator}" if self.locator else ""
        target = self.artifact_id or self.source_id
        return f"{self.kind.value}:{target}{where}"
