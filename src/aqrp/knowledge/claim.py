"""A claim with a subject, a predicate and an object, rather than a paragraph.

§6 of the revised contract asks for a claim that is *structured rather than
free-floating prose*: a subject, a predicate, an object, a statement, a kind, a
provenance, supporting and contradicting evidence, limitations, a validity
interval, a state and an author. Module 025 stores a
:class:`~aqrp.knowledge.item.KnowledgeVersion` whose ``content`` is any canonical
mapping, which will hold all of that and check none of it.

**A claim is a content shape, not a second versioned entity.** This is the design
decision that keeps the module from growing a parallel archive.
:class:`KnowledgeClaim` renders to a mapping through :meth:`to_content` and reads
back through :meth:`from_content`; the mapping goes in a ``KnowledgeVersion``, and
versioning, immutability, supersession, snapshots, serialisation, the relation
graph and both stores continue to be the ones Module 025 shipped. There is one
version chain in this package and one immutability rule, which is the only
arrangement in which "never edit a historical version" can actually be true.

So a claim has two identifiers and they answer different questions. The ``kq-``
claim identifier says *which assertion this is* - the triple, the statement, the
kind and the scope - and is stable across every restatement of it. The ``kv-``
version identifier says *which statement of it this is*, and changes whenever the
state, the evidence, the validity interval or anything else moves. Asking "has
anybody claimed this before?" is the first; asking "what did we believe in March?"
is the second.

**The state never moves by itself.** :meth:`transition_to` is the only way a claim
changes state, it takes a reason and an author and refuses to run without them,
and nothing in this package calls it. There is no code path from evidence to
state: adding nine supporting attestations to a ``PROPOSED`` claim leaves it
``PROPOSED``, because promoting it would be this layer deciding that nine is
enough, and §16 and §21 forbid exactly that. Whoever produced the evidence decides,
signs the transition and states why.

**Supporting and opposing evidence are held in two separately-typed tuples.** §7
forbids silently merging contradictory evidence, and the cheapest way to keep that
promise is to make the merge impossible to write by accident - a
:class:`~aqrp.knowledge.attestation.KnowledgeCounterEvidence` will not typecheck
into the supporting tuple, and neither tuple is ever counted or compared against
the other.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from aqrp.knowledge.attestation import KnowledgeAttestation, KnowledgeCounterEvidence
from aqrp.knowledge.enums import ClaimState, KnowledgeAssurance, KnowledgeType
from aqrp.knowledge.errors import KnowledgeSpecError
from aqrp.knowledge.identity import canonical_payload, claim_identity, content_digest
from aqrp.knowledge.item import KnowledgeItem, KnowledgeVersion
from aqrp.knowledge.provenance import KnowledgeProvenance
from aqrp.knowledge.serialization import (
    field_mapping,
    field_str,
    field_tuple,
    require_text,
    sorted_mapping,
    stamp,
)
from aqrp.knowledge.validity import TemporalValidity

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = ["CLAIM_CONTENT_KEY", "KnowledgeClaim"]

#: The key a serialised claim occupies inside a version's ``content`` mapping.
#: Namespaced so a claim and a caller's own content can share one version without
#: either being able to overwrite the other by picking the same field name.
CLAIM_CONTENT_KEY: str = "claim"


@dataclass(frozen=True, slots=True, kw_only=True)
class KnowledgeClaim:
    """One structured assertion, with everything bearing on it attached.

    Attributes:
        subject: What the claim is about. Required.
        predicate: What is asserted of the subject. Required.
        object_value: The value or object asserted. May be empty for a
            one-place predicate - "this series is stationary" has no object -
            which is why it is not required.
        statement: The claim in the author's own words. Required, and not
            derivable from the triple: the triple is what the archive can match
            on and the statement is what a person actually reads.
        knowledge_type: Which kind of knowledge this is.
        state: Where it stands. Starts at ``PROPOSED`` and moves only through
            :meth:`transition_to`.
        state_reason: Why it is in that state, in the deciding author's words.
            Required by :meth:`transition_to` for every move away from
            ``PROPOSED``.
        state_author: Who decided. Required by :meth:`transition_to`.
        assurance: The categorical backing label of §16. Caller-supplied,
            unordered, and never set by this package.
        scope: The conditions the claim is stated within - instrument, regime,
            timeframe. Part of the claim's identity, because the same sentence
            asserted under different conditions is a different claim.
        validity: When the claim holds, when it was observed, and when its source
            was published.
        provenance: Where the claim came from. Carries the author and the sources,
            which is why there is no separate author field here: §9 already
            requires a provenance and duplicating the author beside it would give
            the archive two answers and no rule.
        evidence: Attestations that do not oppose the claim.
        counter_evidence: Attestations that do.
        limitations: Stated boundaries on what the claim can support.
        metadata: Structured metadata. Not in the identity.

    Raises:
        KnowledgeSpecError: If the subject, the predicate or the statement is
            blank; if the scope or metadata is not canonically serialisable; or if
            an attestation names a different claim.

    Example:
        >>> claim = KnowledgeClaim(
        ...     subject="ema-cross",
        ...     predicate="outperforms",
        ...     object_value="buy-and-hold",
        ...     statement="EMA crossover beat buy-and-hold on the 2015-2020 sample.",
        ...     knowledge_type=KnowledgeType.RESULT,
        ... )
        >>> claim.claim_id.startswith("kq-")
        True
        >>> claim.state
        <ClaimState.PROPOSED: 'proposed'>
        >>> claim.assurance
        <KnowledgeAssurance.UNSPECIFIED: 'unspecified'>
    """

    subject: str
    predicate: str
    statement: str
    knowledge_type: KnowledgeType
    object_value: str = ""
    state: ClaimState = ClaimState.PROPOSED
    state_reason: str = ""
    state_author: str = ""
    assurance: KnowledgeAssurance = KnowledgeAssurance.UNSPECIFIED
    scope: Mapping[str, Any] = field(default_factory=dict)
    validity: TemporalValidity = field(default_factory=TemporalValidity)
    provenance: KnowledgeProvenance = field(default_factory=KnowledgeProvenance.unknown)
    evidence: tuple[KnowledgeAttestation, ...] = ()
    counter_evidence: tuple[KnowledgeCounterEvidence, ...] = ()
    limitations: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a claim that asserts nothing, or evidence about something else.

        Raises:
            KnowledgeSpecError: If the subject, predicate or statement is blank;
                if the scope or metadata is not canonically serialisable; or if an
                attached attestation names a different claim - which would be
                evidence filed against the wrong assertion, and is the one defect
                in this record a later reader could never detect.
        """
        for name in ("subject", "predicate", "statement"):
            object.__setattr__(
                self,
                name,
                require_text(getattr(self, name), field=name, subject="knowledge claim"),
            )
        canonical_payload(dict(self.scope), field="claim.scope")
        canonical_payload(dict(self.metadata), field="claim.metadata")
        self._check_attestations()

    def _check_attestations(self) -> None:
        """Refuse an attestation bound to a different claim.

        Raises:
            KnowledgeSpecError: If any attached attestation's ``claim_id`` is not
                this claim's.
        """
        expected = self.claim_id
        bound: list[KnowledgeAttestation] = [
            *self.evidence,
            *(item.attestation for item in self.counter_evidence),
        ]
        for attestation in bound:
            if attestation.claim_id != expected:
                message = "an attestation attached to this claim names a different one"
                raise KnowledgeSpecError(
                    message,
                    context={
                        "claim_id": expected,
                        "attestation_claim_id": attestation.claim_id,
                        "attestation_id": attestation.attestation_id,
                    },
                )

    @property
    def claim_id(self) -> str:
        """Return this assertion's deterministic identifier.

        Returns:
            The identifier under the ``kq-`` prefix, over the triple, the
            statement, the kind and the scope. Stable across every restatement:
            the state, the evidence, the assurance and the validity interval are
            excluded, so re-recording a claim after refuting it produces the same
            ``kq-`` and a different ``kv-``.
        """
        return claim_identity(
            subject=self.subject,
            predicate=self.predicate,
            object_value=self.object_value,
            statement=self.statement,
            knowledge_type=self.knowledge_type.value,
            scope=dict(self.scope),
        )

    @property
    def label(self) -> str:
        """Return the triple rendered as a label for the knowledge item.

        Returns:
            ``"subject predicate object"``, with the object omitted when the
            predicate takes none. Used by :meth:`as_version` so that the ``ki-``
            item identifier tracks the assertion rather than the prose.

        Example:
            >>> KnowledgeClaim(
            ...     subject="ema-cross",
            ...     predicate="outperforms",
            ...     object_value="buy-and-hold",
            ...     statement="s",
            ...     knowledge_type=KnowledgeType.RESULT,
            ... ).label
            'ema-cross outperforms buy-and-hold'
        """
        parts = [self.subject, self.predicate, self.object_value]
        return " ".join(part for part in parts if part)

    @property
    def evidence_ids(self) -> tuple[str, ...]:
        """Return the identifiers of every attestation, both ways, sorted.

        Returns:
            The ``kx-`` identifiers of the supporting and the opposing
            attestations together, sorted and de-duplicated. Sorted so the answer
            is deterministic, and combined so a caller can ask "what was cited
            here?" without implying anything about which way any of it cut - that
            question is answered by the two tuples, which stay separate.
        """
        return tuple(
            sorted(
                {attestation.attestation_id for attestation in self.evidence}
                | {item.attestation_id for item in self.counter_evidence}
            )
        )

    @property
    def is_contested_by_evidence(self) -> bool:
        """Return whether any opposing attestation is attached.

        Returns:
            Whether :attr:`counter_evidence` is non-empty. **This is a fact about
            the record, not a verdict**: it says somebody filed evidence against
            the claim, and says nothing about whether they were right or whether
            the claim's :attr:`state` should change. Nothing reads this property
            to move a state.

        Example:
            >>> KnowledgeClaim(
            ...     subject="s",
            ...     predicate="p",
            ...     statement="st",
            ...     knowledge_type=KnowledgeType.RESULT,
            ... ).is_contested_by_evidence
            False
        """
        return bool(self.counter_evidence)

    def with_evidence(self, *attestations: KnowledgeAttestation) -> KnowledgeClaim:
        """Return a claim with further attestations attached, filed by stance.

        Args:
            *attestations: The bindings to add. Each is routed to
                :attr:`evidence` or :attr:`counter_evidence` by its own stance -
                the record's, never this method's reading of it.

        Returns:
            A new claim. The original is unchanged, and the ``kq-`` identifier is
            the same on both: attaching evidence does not alter what was asserted.

            Attestations already present are not added twice, compared on their
            ``kx-`` identifiers. **The state does not move**, however much
            evidence arrives.

        Raises:
            KnowledgeSpecError: If an attestation names a different claim.

        Example:
            >>> from aqrp.knowledge.enums import EvidenceKind, EvidenceStance
            >>> from aqrp.knowledge.evidence import KnowledgeEvidence
            >>> claim = KnowledgeClaim(
            ...     subject="s",
            ...     predicate="p",
            ...     statement="st",
            ...     knowledge_type=KnowledgeType.RESULT,
            ... )
            >>> against = KnowledgeAttestation(
            ...     claim_id=claim.claim_id,
            ...     evidence=KnowledgeEvidence(kind=EvidenceKind.BACKTEST, source_id="ks-1"),
            ...     stance=EvidenceStance.CONTRADICTS,
            ... )
            >>> updated = claim.with_evidence(against)
            >>> len(updated.counter_evidence), len(updated.evidence)
            (1, 0)
            >>> updated.state is claim.state
            True
        """
        supporting = list(self.evidence)
        opposing = list(self.counter_evidence)
        held = {attestation.attestation_id for attestation in supporting}
        held |= {item.attestation_id for item in opposing}
        for attestation in attestations:
            if attestation.attestation_id in held:
                continue
            held.add(attestation.attestation_id)
            if attestation.is_opposing:
                opposing.append(KnowledgeCounterEvidence(attestation=attestation))
            else:
                supporting.append(attestation)
        return replace(
            self,
            evidence=tuple(supporting),
            counter_evidence=tuple(opposing),
        )

    def transition_to(
        self,
        state: ClaimState,
        *,
        reason: str,
        author: str,
    ) -> KnowledgeClaim:
        """Return the claim in a new state, with the decision recorded.

        The only way a claim's state changes. Nothing in this package calls it.

        Args:
            state: The state being asserted.
            reason: Why, in the deciding author's words. Required, and refused
                blank: a state change nobody explained is one a reader three years
                later cannot evaluate, and "refuted" without a reason is the
                archive appearing to have concluded something.
            author: Who decided. Required, for the same reason - an unattributable
                verdict is exactly what this module exists not to produce.

        Returns:
            A new claim carrying the state, the reason and the author. The
            original is unchanged and the ``kq-`` identifier is the same: the
            assertion did not change, what people think of it did.

        Raises:
            KnowledgeSpecError: If the transition is not one
                :meth:`~aqrp.knowledge.enums.ClaimState.may_become` permits, or if
                the reason or the author is blank.

        Example:
            >>> claim = KnowledgeClaim(
            ...     subject="s",
            ...     predicate="p",
            ...     statement="st",
            ...     knowledge_type=KnowledgeType.RESULT,
            ... )
            >>> refuted = claim.transition_to(
            ...     ClaimState.REFUTED, reason="out-of-sample run disagreed", author="r.okafor"
            ... )
            >>> refuted.state, refuted.claim_id == claim.claim_id
            (<ClaimState.REFUTED: 'refuted'>, True)
            >>> refuted.transition_to(ClaimState.PROPOSED, reason="x", author="y")
            Traceback (most recent call last):
            ...
            aqrp.knowledge.errors.KnowledgeSpecError: this claim state transition is not...
        """
        if not self.state.may_become(state):
            message = "this claim state transition is not permitted"
            raise KnowledgeSpecError(
                message,
                context={
                    "claim_id": self.claim_id,
                    "from": self.state.value,
                    "to": state.value,
                    "permitted": [
                        member.value for member in ClaimState if self.state.may_become(member)
                    ],
                },
            )
        return replace(
            self,
            state=state,
            state_reason=require_text(reason, field="reason", subject="a claim transition"),
            state_author=require_text(author, field="author", subject="a claim transition"),
        )

    def to_content(self) -> dict[str, Any]:
        """Return the claim as the canonical mapping a version stores.

        Returns:
            A mapping under :data:`CLAIM_CONTENT_KEY`, canonically ordered, ready
            to be a :class:`~aqrp.knowledge.item.KnowledgeVersion`'s ``content``.
            Because it is the content, it is inside the version's content
            fingerprint and therefore inside the ``kv-`` identifier - so a claim
            restated in a new state is a new version, which is what §11 requires.

        Example:
            >>> claim = KnowledgeClaim(
            ...     subject="s",
            ...     predicate="p",
            ...     statement="st",
            ...     knowledge_type=KnowledgeType.RESULT,
            ... )
            >>> KnowledgeClaim.from_content(claim.to_content()) == claim
            True
        """
        payload = {
            "claim_id": self.claim_id,
            "subject": self.subject,
            "predicate": self.predicate,
            "object": self.object_value,
            "statement": self.statement,
            "knowledge_type": self.knowledge_type.value,
            "state": self.state.value,
            "state_reason": self.state_reason,
            "state_author": self.state_author,
            "assurance": self.assurance.value,
            "scope": sorted_mapping(dict(self.scope)),
            "validity": self.validity.to_dict(),
            "provenance": self.provenance.to_dict(),
            "evidence": [item.to_dict() for item in self.evidence],
            "counter_evidence": [item.to_dict() for item in self.counter_evidence],
            "limitations": list(self.limitations),
            "metadata": sorted_mapping(dict(self.metadata)),
        }
        return {CLAIM_CONTENT_KEY: payload}

    def describe(self) -> dict[str, Any]:
        """Return the claim as a JSON-ready mapping, derived values included.

        Returns:
            The content mapping, schema stamped, with the attestation identifiers
            and the content fingerprint added for a reader.
        """
        content = self.to_content()
        return stamp(
            {
                **content,
                "evidence_ids": list(self.evidence_ids),
                "content_fingerprint": content_digest(content, field="claim.content"),
            }
        )

    def as_version(
        self,
        *,
        author: str = "",
        tags: Sequence[str] = (),
        summary: str = "",
    ) -> KnowledgeVersion:
        """Return the claim wrapped in a storable knowledge version.

        The seam between this record and everything Module 025 already does. The
        returned version goes straight into either store, joins the relation
        graph, appears in queries and snapshots, and versions through the six
        successor methods that were already there.

        Args:
            author: Who recorded this statement of the claim. Distinct from
                :attr:`state_author`, who decided its state, and from
                ``provenance.author``, who produced it - three roles that are
                frequently one person and sometimes are not.
            tags: Filing tags for the version.
            summary: A one-line summary an author writes. Never generated here:
                §21 forbids automatic summarisation.

        Returns:
            A ``DRAFT`` version whose item is typed and labelled from the claim
            and whose content is :meth:`to_content`. Left at ``DRAFT`` on purpose -
            asserting it is :meth:`~aqrp.knowledge.item.KnowledgeVersion.activate`,
            a separate act by a caller.

        Example:
            >>> claim = KnowledgeClaim(
            ...     subject="s",
            ...     predicate="p",
            ...     statement="st",
            ...     knowledge_type=KnowledgeType.RESULT,
            ... )
            >>> version = claim.as_version(author="r.okafor")
            >>> version.version_id.startswith("kv-")
            True
            >>> KnowledgeClaim.from_version(version) == claim
            True
        """
        item = KnowledgeItem(
            knowledge_type=self.knowledge_type,
            label=self.label,
            scope=dict(self.scope),
        )
        return KnowledgeVersion(
            item=item,
            content=self.to_content(),
            provenance=self.provenance,
            evidence=tuple(attestation.evidence for attestation in self.evidence),
            author=author,
            tags=tuple(tags),
            summary=summary,
        )

    @classmethod
    def from_content(cls, content: Mapping[str, Any]) -> KnowledgeClaim:
        """Rebuild a claim from a version's content mapping.

        Args:
            content: A mapping produced by :meth:`to_content`.

        Returns:
            The claim, with the same ``kq-`` identifier it had when written.

        Raises:
            KnowledgeSpecError: If the mapping carries no claim, or names a state,
                kind or assurance this build does not know.
        """
        if CLAIM_CONTENT_KEY not in content:
            message = "this version's content holds no claim"
            raise KnowledgeSpecError(
                message, context={"expected_key": CLAIM_CONTENT_KEY, "found": sorted(content)}
            )
        payload = field_mapping(content, CLAIM_CONTENT_KEY)
        return cls(
            subject=field_str(payload, "subject"),
            predicate=field_str(payload, "predicate"),
            object_value=field_str(payload, "object"),
            statement=field_str(payload, "statement"),
            knowledge_type=_member(payload, "knowledge_type", KnowledgeType),
            state=_member(payload, "state", ClaimState, default=ClaimState.PROPOSED),
            state_reason=field_str(payload, "state_reason"),
            state_author=field_str(payload, "state_author"),
            assurance=_member(
                payload, "assurance", KnowledgeAssurance, default=KnowledgeAssurance.UNSPECIFIED
            ),
            scope=field_mapping(payload, "scope"),
            validity=TemporalValidity.from_dict(field_mapping(payload, "validity")),
            provenance=KnowledgeProvenance.from_dict(field_mapping(payload, "provenance")),
            evidence=tuple(
                KnowledgeAttestation.from_dict(entry) for entry in _entries(payload, "evidence")
            ),
            counter_evidence=tuple(
                KnowledgeCounterEvidence.from_dict(entry)
                for entry in _entries(payload, "counter_evidence")
            ),
            limitations=field_tuple(payload, "limitations"),
            metadata=field_mapping(payload, "metadata"),
        )

    @classmethod
    def from_version(cls, version: KnowledgeVersion) -> KnowledgeClaim:
        """Rebuild a claim from a stored knowledge version.

        Args:
            version: A version produced by :meth:`as_version`, or read back from a
                store.

        Returns:
            The claim.

        Raises:
            KnowledgeSpecError: If the version's content holds no claim.
        """
        return cls.from_content(version.content)

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.state.value}: {self.label}"


def _entries(payload: Mapping[str, Any], key: str) -> list[Mapping[str, Any]]:
    """Read a list of nested documents out of a serialised claim.

    Args:
        payload: The claim mapping.
        key: The field name.

    Returns:
        The entries, or an empty list when the key is absent.

    Raises:
        KnowledgeSpecError: If the value is present and is not a list of mappings.
    """
    raw = payload.get(key, [])
    if not isinstance(raw, list) or not all(isinstance(entry, dict) for entry in raw):
        message = "a claim's nested records must be a list of documents"
        raise KnowledgeSpecError(message, context={"field": key, "found": type(raw).__name__})
    return list(raw)


def _member(
    payload: Mapping[str, Any],
    key: str,
    enum_type: type[Any],
    *,
    default: Any = None,
) -> Any:
    """Read one closed-vocabulary member out of a serialised claim.

    Args:
        payload: The claim mapping.
        key: The field name.
        enum_type: The enumeration the value must name.
        default: Returned when the key is absent. ``None`` makes the field
            required.

    Returns:
        The member.

    Raises:
        KnowledgeSpecError: If the value names no member, or the field is absent
            and required. Refused rather than defaulted: a state this build cannot
            read is not ``PROPOSED``, and treating it as ``PROPOSED`` would quietly
            un-refute a claim.
    """
    value = field_str(payload, key)
    if not value:
        if default is not None:
            return default
        message = "a claim is missing a required field"
        raise KnowledgeSpecError(message, context={"field": key})
    try:
        return enum_type(value)
    except ValueError as error:
        message = "a claim names a vocabulary member this build does not know"
        raise KnowledgeSpecError(
            message,
            context={
                "field": key,
                "found": value,
                "known": [member.value for member in enum_type],
            },
        ) from error
