"""What one piece of evidence says about one claim, and which way it cuts.

§7 of the revised contract asks for evidence that is first-class and carries a
*relation to the claim*, a methodology, an observation range and a source
version. Module 025 already has first-class evidence:
:class:`~aqrp.knowledge.evidence.KnowledgeEvidence` holds the kind, the source,
the artefact, the locator, a fingerprint over the payload that was read, and its
own provenance. What it does not hold is anything about a *claim*, because it was
built to be citable from many of them.

This module supplies the missing half as a separate record rather than by growing
the existing one, and the reason is arithmetic rather than taste. An evidence
identifier is a digest over the evidence's own fields. Adding a stance to that
digest would change the identifier every piece of evidence Module 025 ever minted,
which is the one thing §25 of the contract forbids outright. Adding it *outside*
the digest would be worse: the same table cited for and against one claim would
collide on a single identifier and the archive would keep whichever was written
last. So the binding gets its own register, ``kx-``, with the stance inside it.

**Two records, and the second exists to make a distinction the type system can
check.** :class:`KnowledgeAttestation` is the general binding.
:class:`KnowledgeCounterEvidence` wraps one whose stance opposes the claim, and
refuses one whose stance does not. §7 says *do not silently merge contradictory
evidence*; a claim that holds its supporting and opposing attestations in two
separately-typed tuples cannot merge them by accident, whereas one holding a
single list sorted by a stance field can and eventually will.

**Nothing here weighs anything.** There is no strength, no count that means
anything, no method that reads a set of attestations and reports which way they
point. Four attestations supporting and one contradicting is four and one, and
what that amounts to is a judgement belonging to whoever produced the evidence.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.knowledge.enums import EvidenceStance
from aqrp.knowledge.errors import KnowledgeSpecError
from aqrp.knowledge.evidence import KnowledgeEvidence
from aqrp.knowledge.identity import attestation_identity, canonical_payload
from aqrp.knowledge.serialization import (
    field_mapping,
    field_str,
    require_text,
    stamp,
    timestamp_from_text,
    timestamp_to_text,
    utc_now,
)
from aqrp.knowledge.validity import TemporalValidity

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

__all__ = ["KnowledgeAttestation", "KnowledgeCounterEvidence"]


@dataclass(frozen=True, slots=True, kw_only=True)
class KnowledgeAttestation:
    """One piece of evidence, bound to one claim, bearing one way.

    Attributes:
        claim_id: The ``kq-`` claim this bears on. Required: an attestation with
            no claim is evidence nobody attached to anything, which §9 calls an
            orphan and refuses.
        evidence: The evidence itself, unchanged from Module 025.
        stance: Which way it cuts.
        source_version: The version of the source that was read. Distinct from the
            source identifier: re-running a study on a corrected dataset produces
            the same source and a different version, and a reader three years
            later needs to know which one was cited.
        methodology: How the evidence was obtained or read, in the citing author's
            words. Free text on purpose - a controlled vocabulary here would be a
            classification this layer is not allowed to make.
        window: The observation range, and the source publication date where one
            is known. Reuses :class:`~aqrp.knowledge.validity.TemporalValidity`
            rather than declaring two more datetime fields, so there is one
            interval type in the package and one place the backwards-interval
            refusal lives.
        recorded_at: When the attestation was written down. **Metadata, never
            identity** - §7 says so in as many words, and
            :func:`~aqrp.knowledge.identity.attestation_identity` does not read
            it.
        detail: What the evidence shows, in the citing author's words.
        metadata: Structured metadata. Not in the identity.

    Raises:
        KnowledgeSpecError: If the claim is blank or the metadata is not
            canonically serialisable.

    Example:
        >>> from aqrp.knowledge.enums import EvidenceKind
        >>> from aqrp.knowledge.evidence import KnowledgeEvidence
        >>> cited = KnowledgeEvidence(kind=EvidenceKind.BACKTEST, source_id="ks-1")
        >>> bound = KnowledgeAttestation(
        ...     claim_id="kq-1", evidence=cited, stance=EvidenceStance.SUPPORTS
        ... )
        >>> bound.attestation_id.startswith("kx-")
        True
        >>> bound.is_opposing
        False
    """

    claim_id: str
    evidence: KnowledgeEvidence
    stance: EvidenceStance = EvidenceStance.SUPPORTS
    source_version: str = ""
    methodology: str = ""
    window: TemporalValidity = field(default_factory=TemporalValidity)
    recorded_at: datetime = field(default_factory=utc_now)
    detail: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse an attestation that binds to nothing.

        Raises:
            KnowledgeSpecError: If the claim identifier is blank, or the metadata
                cannot be canonically serialised.
        """
        object.__setattr__(
            self,
            "claim_id",
            require_text(self.claim_id, field="claim_id", subject="knowledge attestation"),
        )
        canonical_payload(dict(self.metadata), field="attestation.metadata")

    @property
    def attestation_id(self) -> str:
        """Return this binding's deterministic identifier.

        Returns:
            The identifier under the ``kx-`` prefix, over the claim, the evidence
            identifier, the stance, the methodology and the observation window.
            The detail, the metadata, the source version and ``recorded_at`` are
            excluded: two authors who cite the same table of the same run in the
            same way, for the same claim, made the same attestation whatever each
            wrote about it and whenever each wrote it.
        """
        window = self.window.to_dict()
        return attestation_identity(
            claim_id=self.claim_id,
            evidence_id=self.evidence.evidence_id,
            stance=self.stance.value,
            methodology=self.methodology,
            observed_from=str(window.get("observed_from", "")),
            observed_until=str(window.get("observed_until", "")),
        )

    @property
    def evidence_id(self) -> str:
        """Return the identifier of the evidence being bound.

        Returns:
            The ``ke-`` identifier, so a caller can reach the evidence register
            without unpacking the record.
        """
        return self.evidence.evidence_id

    @property
    def is_opposing(self) -> bool:
        """Return whether this attestation cuts against the claim.

        Returns:
            Whatever :attr:`~aqrp.knowledge.enums.EvidenceStance.is_opposing` says
            for the stance. Read by :class:`KnowledgeCounterEvidence` and by
            :class:`~aqrp.knowledge.claim.KnowledgeClaim` when it files an
            attestation into one of its two tuples.

        Example:
            >>> from aqrp.knowledge.enums import EvidenceKind
            >>> from aqrp.knowledge.evidence import KnowledgeEvidence
            >>> KnowledgeAttestation(
            ...     claim_id="kq-1",
            ...     evidence=KnowledgeEvidence(kind=EvidenceKind.BACKTEST, source_id="ks-1"),
            ...     stance=EvidenceStance.CONTRADICTS,
            ... ).is_opposing
            True
        """
        return self.stance.is_opposing

    def to_dict(self) -> dict[str, Any]:
        """Return the attestation as a canonical JSON-ready mapping.

        Returns:
            Every field, schema stamped, with the evidence nested in its own
            serialised form and the instant as ISO-8601 UTC text.
        """
        return stamp(
            {
                "claim_id": self.claim_id,
                "evidence": self.evidence.to_dict(),
                "stance": self.stance.value,
                "source_version": self.source_version,
                "methodology": self.methodology,
                "window": self.window.to_dict(),
                "recorded_at": timestamp_to_text(self.recorded_at),
                "detail": self.detail,
                "metadata": dict(self.metadata),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the attestation as a JSON-ready mapping, identifiers included.

        Returns:
            :meth:`to_dict` with the attestation and evidence identifiers added.
        """
        return {
            **self.to_dict(),
            "attestation_id": self.attestation_id,
            "evidence_id": self.evidence_id,
            "opposing": self.is_opposing,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> KnowledgeAttestation:
        """Rebuild an attestation from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The attestation, with the same identifier it had when written.

        Raises:
            KnowledgeSpecError: If the stance is not a known member, the claim is
                blank, or a timestamp is not ISO-8601.

        Example:
            >>> from aqrp.knowledge.enums import EvidenceKind
            >>> from aqrp.knowledge.evidence import KnowledgeEvidence
            >>> original = KnowledgeAttestation(
            ...     claim_id="kq-1",
            ...     evidence=KnowledgeEvidence(kind=EvidenceKind.BACKTEST, source_id="ks-1"),
            ... )
            >>> KnowledgeAttestation.from_dict(original.to_dict()).attestation_id == (
            ...     original.attestation_id
            ... )
            True
        """
        recorded = field_str(payload, "recorded_at")
        return cls(
            claim_id=field_str(payload, "claim_id"),
            evidence=KnowledgeEvidence.from_dict(field_mapping(payload, "evidence")),
            stance=_stance(payload),
            source_version=field_str(payload, "source_version"),
            methodology=field_str(payload, "methodology"),
            window=TemporalValidity.from_dict(field_mapping(payload, "window")),
            recorded_at=(
                timestamp_from_text(recorded, field="recorded_at") if recorded else utc_now()
            ),
            detail=field_str(payload, "detail"),
            metadata=field_mapping(payload, "metadata"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.stance.value} {self.claim_id} <- {self.evidence_id}"


@dataclass(frozen=True, slots=True, kw_only=True)
class KnowledgeCounterEvidence:
    """An attestation that cuts against the claim, typed so it cannot be mislaid.

    A wrapper rather than a copy of :class:`KnowledgeAttestation`. It adds no
    field and stores no second identity; what it adds is a refusal at
    construction, and the fact that a function signature can say
    ``tuple[KnowledgeCounterEvidence, ...]`` and mean it.

    Attributes:
        attestation: The binding, whose stance must oppose the claim.

    Raises:
        KnowledgeSpecError: If the stance does not oppose the claim. Supporting
            evidence filed as counter-evidence is refused rather than
            re-labelled: this layer does not know which of the two the author
            meant, and picking one would be deciding what their evidence shows.

    Example:
        >>> from aqrp.knowledge.enums import EvidenceKind, EvidenceStance
        >>> from aqrp.knowledge.evidence import KnowledgeEvidence
        >>> against = KnowledgeCounterEvidence(
        ...     attestation=KnowledgeAttestation(
        ...         claim_id="kq-1",
        ...         evidence=KnowledgeEvidence(kind=EvidenceKind.BACKTEST, source_id="ks-2"),
        ...         stance=EvidenceStance.CONTRADICTS,
        ...     )
        ... )
        >>> against.stance
        <EvidenceStance.CONTRADICTS: 'contradicts'>
        >>> KnowledgeCounterEvidence(
        ...     attestation=KnowledgeAttestation(
        ...         claim_id="kq-1",
        ...         evidence=KnowledgeEvidence(kind=EvidenceKind.BACKTEST, source_id="ks-2"),
        ...         stance=EvidenceStance.SUPPORTS,
        ...     )
        ... )
        Traceback (most recent call last):
        ...
        aqrp.knowledge.errors.KnowledgeSpecError: counter-evidence requires a stance...
    """

    attestation: KnowledgeAttestation

    def __post_init__(self) -> None:
        """Refuse an attestation that does not oppose its claim.

        Raises:
            KnowledgeSpecError: If the stance is not one
                :attr:`~aqrp.knowledge.enums.EvidenceStance.is_opposing` accepts.
        """
        if not self.attestation.is_opposing:
            message = "counter-evidence requires a stance that opposes the claim"
            raise KnowledgeSpecError(
                message,
                context={
                    "stance": self.attestation.stance.value,
                    "opposing": [member.value for member in EvidenceStance if member.is_opposing],
                    "claim_id": self.attestation.claim_id,
                },
            )

    @property
    def attestation_id(self) -> str:
        """Return the wrapped attestation's identifier.

        Returns:
            The ``kx-`` identifier. Counter-evidence has no identity of its own -
            it is the same binding, named for what it does.
        """
        return self.attestation.attestation_id

    @property
    def claim_id(self) -> str:
        """Return the claim this bears against.

        Returns:
            The ``kq-`` identifier.
        """
        return self.attestation.claim_id

    @property
    def evidence_id(self) -> str:
        """Return the identifier of the underlying evidence.

        Returns:
            The ``ke-`` identifier.
        """
        return self.attestation.evidence_id

    @property
    def stance(self) -> EvidenceStance:
        """Return which way the evidence cuts.

        Returns:
            The stance - ``CONTRADICTS`` or ``QUALIFIES``.
        """
        return self.attestation.stance

    def to_dict(self) -> dict[str, Any]:
        """Return the record as a canonical JSON-ready mapping.

        Returns:
            The wrapped attestation's mapping. Round-tripping through
            :meth:`from_dict` re-applies the opposing-stance refusal, so a
            document edited to say ``supports`` is refused on read rather than
            quietly becoming supporting evidence.
        """
        return self.attestation.to_dict()

    def describe(self) -> dict[str, Any]:
        """Return the record as a JSON-ready mapping, identifiers included.

        Returns:
            The wrapped attestation's description.
        """
        return self.attestation.describe()

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> KnowledgeCounterEvidence:
        """Rebuild counter-evidence from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The record.

        Raises:
            KnowledgeSpecError: If the document does not carry an opposing stance.
        """
        return cls(attestation=KnowledgeAttestation.from_dict(payload))

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return str(self.attestation)


def _stance(payload: Mapping[str, Any]) -> EvidenceStance:
    """Read an evidence stance out of a serialised attestation.

    Args:
        payload: The document.

    Returns:
        The member.

    Raises:
        KnowledgeSpecError: If the value names no member. Refused rather than
            defaulted: guessing ``supports`` for an unreadable stance would file
            counter-evidence as support.
    """
    value = field_str(payload, "stance", default=EvidenceStance.SUPPORTS.value)
    try:
        return EvidenceStance(value)
    except ValueError as error:
        message = "attestation stance is not a known member"
        raise KnowledgeSpecError(
            message,
            context={"found": value, "known": [member.value for member in EvidenceStance]},
        ) from error
