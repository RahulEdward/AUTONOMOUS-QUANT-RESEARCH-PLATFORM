"""Which piece of knowledge this is, derived from its content alone.

Every identifier in this module is a digest of the thing it names. Nothing else
goes in - not the clock, not a random token, not the process that wrote it, not
the machine it was written on. §3 of this module's contract states the rule
directly: **identifiers must not depend on wall-clock time**. Two researchers
recording the same finding on two continents in two years derive the same
identifier, and that is the property the whole base rests on: without it, "do we
already know this?" is unanswerable and every re-statement looks like a new fact.

**Eleven registers, each answering a question somebody actually asks.** Nine
shipped with Module 025; ``kq-`` and ``kx-`` were added under
``docs/adr/0039-the-knowledge-base-gains-a-claim-model.md``. No existing
register changed what it covers, so every identifier Module 025 minted is still
the identifier this build mints for the same input.

``KnowledgeItemId`` - "which piece of knowledge?" The type, the normalised label
and the scope it is stated within, and nothing else. Deliberately coarse: every
version of one item shares it, which is what makes "show me the history of this"
a lookup rather than a search. Prefix ``ki-``.

``KnowledgeVersionId`` - "which statement of it?" The item, the content
fingerprint, the provenance fingerprint, the parent version, the revision ordinal,
the status, the quality label and the author. Change any of them and there is a
new version, never an edited one. §6 requires exactly this: a changed source
produces a different version, and identical content produces the same content
identity. Prefix ``kv-``.

``KnowledgeSourceId`` - "where did this come from?" The kind, the identifier the
producing module minted, its version and the locator. Prefix ``ks-``.

``KnowledgeReferenceId`` - "what does it cite?" The kind, the citation text, the
locator and the external identifier. Prefix ``kf-``.

``KnowledgeEvidenceId`` - "what supports it?" The kind, the source, the artefact,
the locator and the evidence digest. Prefix ``ke-``.

``KnowledgeProvenanceId`` - "how did it get here?" The origin, every source,
artefact, dataset, experiment, run and model named, the declared transformations
and the chain. Prefix ``kp-``.

``KnowledgeRelationId`` - "which edge?" The kind and the two endpoints - sorted
for the three symmetric kinds, so that one disagreement recorded from both sides
is one edge. Prefix ``kr-``.

``KnowledgeCollectionId`` - "which grouping?" The name, the purpose and the sorted
membership. Prefix ``kc-``.

``KnowledgeSnapshotId`` - "which state?" The schema, the engine version and the
digest of every document in the snapshot. §14 requires the same logical state to
produce the same fingerprint, and it does because nothing time-varying reaches it.
Prefix ``kn-``.

``KnowledgeClaimId`` - "which assertion?" The subject, predicate and object, the
statement, the kind and the scope. Not the state, the assurance, the validity
interval or the author: those are what a claim acquires, not what it is. Prefix
``kq-``.

``KnowledgeAttestationId`` - "which evidence, bearing which way?" The claim, the
evidence, the stance, the methodology and the observation window. The stance is
inside it, so the same evidence filed for and against one claim is two
attestations rather than one overwritten one. Prefix ``kx-``.

**Time is metadata everywhere and identity nowhere.** Versions carry timestamps
because a reader wants to know a claim is four years old, and a query can filter
on a date range. No timestamp reaches a digest, so an identifier can be computed
before the thing it names is stored - which is exactly when a caller needs it, to
ask whether the knowledge is already held.

**A digest never covers free-form metadata.** Metadata annotates a record; it is
not what the record *is*. Tags and categories are the one deliberate exception,
for a reason set out on :func:`version_identity`: unlike an experiment, a version
here is immutable by contract, so the only alternative to putting them in the
identity would be a store that edits a stored version in place when somebody
re-files it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from aqrp.core.errors import SerializationError
from aqrp.knowledge.errors import KnowledgeSpecError
from aqrp.utils.hashing import canonical_json, hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = [
    "ATTESTATION_ID_PREFIX",
    "CLAIM_ID_PREFIX",
    "COLLECTION_ID_PREFIX",
    "EVIDENCE_ID_PREFIX",
    "ITEM_ID_PREFIX",
    "KNOWLEDGE_ENGINE_VERSION",
    "KNOWLEDGE_SCHEMA_VERSION",
    "PROVENANCE_ID_PREFIX",
    "REFERENCE_ID_PREFIX",
    "RELATION_ID_PREFIX",
    "SNAPSHOT_ID_PREFIX",
    "SOURCE_ID_PREFIX",
    "SUPPORTED_SCHEMA_VERSIONS",
    "VERSION_ID_PREFIX",
    "attestation_identity",
    "canonical_payload",
    "claim_identity",
    "collection_identity",
    "content_digest",
    "duplicate_key",
    "evidence_identity",
    "item_identity",
    "normalise_label",
    "provenance_identity",
    "reference_identity",
    "relation_identity",
    "snapshot_identity",
    "source_identity",
    "version_identity",
]

#: The knowledge layer's own version. Bumped when a change to this package could
#: alter the identifier an unchanged input derives - a change to what a digest
#: covers, or to how a payload is canonicalised. It is inside every identifier, so
#: knowledge written by a different build of this layer is never silently mistaken
#: for knowledge written by this one. A change that alters only rendering does not
#: bump it.
KNOWLEDGE_ENGINE_VERSION: Final[str] = "1.0.0"

#: The schema version stamped on every serialised knowledge document. Readers
#: five years from now know which shape they are holding, and a document written
#: under a version this build does not know is refused rather than guessed at.
KNOWLEDGE_SCHEMA_VERSION: Final[str] = "1.0.0"

#: Every schema version this build can read. A single entry today; the tuple
#: exists so adding a version is an edit to data rather than to logic.
SUPPORTED_SCHEMA_VERSIONS: Final[tuple[str, ...]] = (KNOWLEDGE_SCHEMA_VERSION,)

#: Prefix on every knowledge-item identifier.
ITEM_ID_PREFIX: Final[str] = "ki-"

#: Prefix on every knowledge-version identifier.
VERSION_ID_PREFIX: Final[str] = "kv-"

#: Prefix on every source identifier.
SOURCE_ID_PREFIX: Final[str] = "ks-"

#: Prefix on every external-reference identifier.
REFERENCE_ID_PREFIX: Final[str] = "kf-"

#: Prefix on every evidence identifier.
EVIDENCE_ID_PREFIX: Final[str] = "ke-"

#: Prefix on every provenance identifier.
PROVENANCE_ID_PREFIX: Final[str] = "kp-"

#: Prefix on every relation identifier.
RELATION_ID_PREFIX: Final[str] = "kr-"

#: Prefix on every collection identifier.
COLLECTION_ID_PREFIX: Final[str] = "kc-"

#: Prefix on every snapshot identifier.
SNAPSHOT_ID_PREFIX: Final[str] = "kn-"

#: Prefix on every structured-claim identifier. Added under ADR-0039.
CLAIM_ID_PREFIX: Final[str] = "kq-"

#: Prefix on every claim-to-evidence attestation identifier. Added under ADR-0039.
ATTESTATION_ID_PREFIX: Final[str] = "kx-"


def canonical_payload(value: Any, *, field: str = "payload") -> Any:
    """Return a value proven to be canonically serialisable.

    Every payload this package fingerprints passes through here first. The check
    is a real serialisation rather than a type inspection, because the failure it
    prevents is subtle: an object JSON cannot represent would otherwise be rendered
    by its ``repr``, which frequently embeds a memory address, which would make the
    identifier depend on where the object happened to live in RAM. That knowledge
    item would look perfectly normal and would never reproduce.

    It is also the first half of §18's content-safety rule. Content that survives
    this check is data - strings, numbers, booleans, nulls, lists and mappings -
    and a callable, a code object or an instance carrying ``__reduce__`` never gets
    past it. See :func:`aqrp.knowledge.guard.check_content_is_data` for the second
    half.

    Args:
        value: The candidate payload.
        field: Name used in the error message, so a caller knows which field of a
            large item was the problem.

    Returns:
        The value, unchanged. Nothing is coerced: a payload that needs coercing is
        one whose stored form would differ from the form the caller believes they
        stored.

    Raises:
        KnowledgeSpecError: If the value cannot be canonically serialised.

    Example:
        >>> canonical_payload({"b": 1, "a": [2, 3]})
        {'b': 1, 'a': [2, 3]}
    """
    try:
        canonical_json(value)
    except SerializationError as exc:
        message = "value is not canonically serialisable and cannot be stored as knowledge"
        raise KnowledgeSpecError(
            message,
            context={"field": field, "type": type(value).__name__, "reason": str(exc)},
            cause=exc,
        ) from exc
    return value


def content_digest(payload: Any, *, field: str = "content") -> str:
    """Return the fingerprint of a knowledge item's structured content.

    Args:
        payload: Any canonically serialisable value.
        field: Name used if the value is not serialisable.

    Returns:
        The hex digest of the canonical JSON form. Key order, insertion order and
        the process that built the mapping are all irrelevant to it, which is what
        makes §6's promise hold: two identical knowledge objects produce the same
        content identity.

    Raises:
        KnowledgeSpecError: If the payload cannot be canonically serialised.

    Example:
        >>> content_digest({"a": 1, "b": 2}) == content_digest({"b": 2, "a": 1})
        True
    """
    return hash_value(canonical_payload(payload, field=field))


def normalise_label(label: str) -> str:
    """Return a label in the form the item identity is derived from.

    Args:
        label: The human-written title of the item.

    Returns:
        The label with surrounding whitespace removed, internal runs of whitespace
        collapsed to one space, and case folded. Three normalisations and no more:
        each of them corresponds to a difference a human reader would not consider
        a difference, and anything further - stripping punctuation, stemming,
        removing stop words - starts guessing at meaning, which §21 forbids.

        The *stored* label keeps whatever the caller wrote. Only the identity is
        derived from the normalised form, so that "Feature X carries signal" and
        "feature x carries  signal" are one item with two labels rather than two
        items nobody can reconcile.

    Raises:
        KnowledgeSpecError: If nothing remains after normalising.

    Example:
        >>> normalise_label("  Feature X   carries Signal ")
        'feature x carries signal'
    """
    collapsed = " ".join(label.split()).casefold()
    if not collapsed:
        message = "a knowledge item needs a label; an unlabelled claim cannot be cited"
        raise KnowledgeSpecError(message, context={"label": label})
    return collapsed


def _digest(prefix: str, payload: Mapping[str, Any]) -> str:
    """Return a prefixed digest over a payload that already includes the version.

    Args:
        prefix: The register's prefix.
        payload: The identity-bearing mapping.

    Returns:
        The identifier.
    """
    return f"{prefix}{hash_value({'engine': KNOWLEDGE_ENGINE_VERSION, **payload})}"


def item_identity(
    *, knowledge_type: str, label: str, scope: Mapping[str, Any] | None = None
) -> str:
    """Return the identifier of one logical piece of knowledge.

    Args:
        knowledge_type: The member of
            :class:`~aqrp.knowledge.enums.KnowledgeType`, as its value.
        label: The human title. Normalised by :func:`normalise_label` before it
            reaches the digest.
        scope: What the claim is stated *within* - typically the dataset,
            instrument, regime or experiment it is about. Two findings with the
            same words about two different instruments are two findings, and
            without a scope they would collapse into one.

    Returns:
        The identifier under the ``ki-`` prefix. This is the coarsest identity in
        the module: every version of the item shares it, so the base can be asked
        for the history of a claim without knowing how many times it was restated.

    Raises:
        KnowledgeSpecError: If the label is empty or the scope is not canonically
            serialisable.

    Example:
        >>> first = item_identity(knowledge_type="observation", label="Feature X carries signal")
        >>> first == item_identity(knowledge_type="observation", label="feature x carries signal")
        True
        >>> first.startswith("ki-")
        True
    """
    return _digest(
        ITEM_ID_PREFIX,
        {
            "type": knowledge_type,
            "label": normalise_label(label),
            "scope": canonical_payload(dict(scope or {}), field="scope"),
        },
    )


def version_identity(  # noqa: PLR0913 - each argument is one independent part of a version
    item_id: str,
    *,
    content_fingerprint: str,
    provenance_fingerprint: str,
    revision: int,
    parent_version: str = "",
    status: str = "",
    quality: str = "",
    author: str = "",
    annotation_fingerprint: str = "",
) -> str:
    """Return the identifier of one immutable statement of an item.

    Args:
        item_id: The logical item this states.
        content_fingerprint: The digest of the structured content, from
            :func:`content_digest`.
        provenance_fingerprint: The digest of the provenance, from
            :func:`provenance_identity`. Present so that §6 holds literally: a
            **changed source produces a different version**, even when the words
            did not change. Two people asserting the same sentence from two
            different runs have stated two different things.
        revision: The ordinal within the item, declared by the caller. In the
            identity so that a caller who deliberately restates without changing
            anything still gets a distinct version - and so that a caller who
            changes nothing and declares nothing gets the same one back.
        parent_version: The version this revises, when it revises one. In the
            identity because a version reached by amending another is a different
            thing from an identical version stated from scratch, and the base
            should be able to say which happened.
        status: The lifecycle status, as its value. In the identity because
            retracting a claim is a new version rather than an edit to the old
            one - §16 requires the historical record to survive.
        quality: The validity label, as its value. In the identity for the same
            reason: moving a claim from unverified to verified is an assertion
            somebody made, and it deserves its own version rather than a silent
            field update.
        author: Who or what asserted it, as an opaque string.
        annotation_fingerprint: The digest of the version's summary, tags and
            categories, from
            :meth:`~aqrp.knowledge.item.KnowledgeVersion.annotation_fingerprint`.

            This is a deliberate departure from Module 022, where a digest never
            covers a tag because adding a label to an experiment must not create a
            second experiment. The reasoning does not carry over. There, tags
            annotate a study that exists independently of them; here the version
            *is* the record, it is immutable by contract (§6), and the alternative
            would be a store that mutates a stored version in place whenever
            somebody re-tags it. Re-tagging therefore produces revision *n+1* with
            an identical ``content_fingerprint`` - which is cheap, fully auditable,
            and still groups with the original under
            :func:`duplicate_key`, because that key is computed from content and
            provenance and not from how the item was filed.

    Returns:
        The identifier under the ``kv-`` prefix.

    Example:
        >>> content = content_digest({"claim": "no edge after costs"})
        >>> left = version_identity(
        ...     "ki-x", content_fingerprint=content, provenance_fingerprint="kp-y", revision=0
        ... )
        >>> right = version_identity(
        ...     "ki-x", content_fingerprint=content, provenance_fingerprint="kp-y", revision=0
        ... )
        >>> left == right
        True
        >>> other = version_identity(
        ...     "ki-x", content_fingerprint=content, provenance_fingerprint="kp-z", revision=0
        ... )
        >>> other == left
        False
    """
    return _digest(
        VERSION_ID_PREFIX,
        {
            "item": item_id,
            "content": content_fingerprint,
            "provenance": provenance_fingerprint,
            "revision": revision,
            "parent": parent_version,
            "status": status,
            "quality": quality,
            "author": author,
            "annotations": annotation_fingerprint,
        },
    )


def duplicate_key(*, content_fingerprint: str, provenance_fingerprint: str) -> str:
    """Return the key two versions share when they are the same logical content.

    §9 of the contract asks for a deterministic duplicate identity based on
    canonical content *plus* provenance. Both halves are needed. Content alone
    would call two independent observations of the same phenomenon one
    observation, destroying the fact that two runs found it. Provenance alone
    would call every claim from one run the same claim.

    Args:
        content_fingerprint: The content digest.
        provenance_fingerprint: The provenance digest.

    Returns:
        The unprefixed digest. Nothing merges on it: it is the key a caller groups
        by, and :meth:`~aqrp.knowledge.store.InMemoryKnowledgeStore.duplicate_groups`
        reports the groups. Two items that merely *look* similar have different
        keys and are never brought together - §9 forbids automatic merging, and a
        key that tolerated near-matches would perform one.

    Example:
        >>> duplicate_key(content_fingerprint="a", provenance_fingerprint="b") == duplicate_key(
        ...     content_fingerprint="a", provenance_fingerprint="b"
        ... )
        True
    """
    return hash_value(
        {
            "engine": KNOWLEDGE_ENGINE_VERSION,
            "content": content_fingerprint,
            "provenance": provenance_fingerprint,
        }
    )


def source_identity(
    *,
    kind: str,
    reference_id: str,
    reference_version: str = "",
    locator: str = "",
) -> str:
    """Return the identifier of one place knowledge came from.

    Args:
        kind: The member of :class:`~aqrp.knowledge.enums.SourceKind`, as a value.
        reference_id: The identifier the producing module minted - a dataset
            identity, an experiment version, a run identifier, an artefact
            identity. Treated as an opaque string and never parsed: this package
            does not import the modules that mint them, so it has no business
            asserting what their shape is.
        reference_version: That thing's version, where it has one. Separate from
            the identifier because §4 asks specifically which *dataset version*
            was involved, and an answer that could not distinguish two versions
            would not be an answer.
        locator: Where inside it - a section, a table, a fold, a column.

    Returns:
        The identifier under the ``ks-`` prefix.

    Example:
        >>> source_identity(kind="dataset", reference_id="ds-1").startswith("ks-")
        True
    """
    return _digest(
        SOURCE_ID_PREFIX,
        {
            "kind": kind,
            "reference": reference_id,
            "version": reference_version,
            "locator": locator,
        },
    )


def reference_identity(
    *,
    kind: str,
    citation: str,
    locator: str = "",
    external_id: str = "",
) -> str:
    """Return the identifier of one citation.

    Args:
        kind: The member of :class:`~aqrp.knowledge.enums.SourceKind`, as a value.
        citation: The citation text as written.
        locator: The page, section or paragraph.
        external_id: A DOI, ISBN, URL or ticket, as supplied.

    Returns:
        The identifier under the ``kf-`` prefix.

    Example:
        >>> reference_identity(kind="document", citation="Lo (2004)").startswith("kf-")
        True
    """
    return _digest(
        REFERENCE_ID_PREFIX,
        {
            "kind": kind,
            "citation": citation,
            "locator": locator,
            "external": external_id,
        },
    )


def evidence_identity(
    *,
    kind: str,
    source_id: str,
    artifact_id: str = "",
    locator: str = "",
    digest: str = "",
) -> str:
    """Return the identifier of one piece of supporting evidence.

    Args:
        kind: The member of :class:`~aqrp.knowledge.enums.EvidenceKind`, as a
            value.
        source_id: What produced it. Required where evidence is built: evidence
            floating free of what was observed is not evidence.
        artifact_id: The recorded output it lives in, where there is one.
        locator: The section, table, metric or fold within it.
        digest: The evidence fingerprint - the digest of the payload the caller
            read, so that a later reader can tell whether the evidence they are
            looking at is the evidence that was cited.

    Returns:
        The identifier under the ``ke-`` prefix.

    Example:
        >>> evidence_identity(kind="backtest", source_id="ks-1").startswith("ke-")
        True
    """
    return _digest(
        EVIDENCE_ID_PREFIX,
        {
            "kind": kind,
            "source": source_id,
            "artifact": artifact_id,
            "locator": locator,
            "digest": digest,
        },
    )


def provenance_identity(payload: Mapping[str, Any]) -> str:
    """Return the identifier of one provenance record.

    Args:
        payload: The provenance's canonical form - its origin, every source,
            artefact, dataset, experiment, run and model it names, the declared
            transformations and the chain.

    Returns:
        The identifier under the ``kp-`` prefix. It is folded into every version
        identity, which is how §6's rule that a changed source produces a
        different version is enforced rather than asked for.

    Raises:
        KnowledgeSpecError: If the payload is not canonically serialisable.

    Example:
        >>> provenance_identity({"origin": "unknown"}).startswith("kp-")
        True
    """
    return _digest(PROVENANCE_ID_PREFIX, canonical_payload(dict(payload), field="provenance"))


def relation_identity(*, kind: str, source_id: str, target_id: str, symmetric: bool) -> str:
    """Return the identifier of one edge.

    Args:
        kind: The member of :class:`~aqrp.knowledge.enums.RelationKind`, as a
            value.
        source_id: The node the edge runs from.
        target_id: The node it runs to.
        symmetric: Whether the kind reads the same backwards. When it does, the
            endpoints are sorted before hashing, so "A contradicts B" and "B
            contradicts A" are one edge. Recording a disagreement from both sides
            is the normal thing for two researchers to do, and an archive that
            counted it twice would report twice as many contradictions as it holds.

    Returns:
        The identifier under the ``kr-`` prefix.

    Example:
        >>> left = relation_identity(
        ...     kind="contradicts", source_id="kv-a", target_id="kv-b", symmetric=True
        ... )
        >>> right = relation_identity(
        ...     kind="contradicts", source_id="kv-b", target_id="kv-a", symmetric=True
        ... )
        >>> left == right
        True
    """
    endpoints = sorted((source_id, target_id)) if symmetric else [source_id, target_id]
    return _digest(RELATION_ID_PREFIX, {"kind": kind, "endpoints": endpoints})


def collection_identity(*, name: str, purpose: str, member_ids: Sequence[str]) -> str:
    """Return the identifier of one named grouping.

    Args:
        name: The grouping's name.
        purpose: What it is for, in one line.
        member_ids: The versions in it. Order-independent: the same members listed
            in another order are the same grouping.

    Returns:
        The identifier under the ``kc-`` prefix. Membership is in the identity, so
        adding a member produces a new collection rather than editing one - which
        is what lets a report cite "the collection as it stood" and have that mean
        something.

    Example:
        >>> collection_identity(name="eurusd", purpose="p", member_ids=["b", "a"]) == (
        ...     collection_identity(name="eurusd", purpose="p", member_ids=["a", "b"])
        ... )
        True
    """
    return _digest(
        COLLECTION_ID_PREFIX,
        {"name": name, "purpose": purpose, "members": sorted(set(member_ids))},
    )


def snapshot_identity(*, schema_version: str, digest: str) -> str:
    """Return the identifier of one captured knowledge state.

    Args:
        schema_version: The schema the documents in it were written under.
        digest: The digest over every document the snapshot carries.

    Returns:
        The identifier under the ``kn-`` prefix. §14 requires the same logical
        state to produce the same fingerprint; it does, because no timestamp and
        no capture order reaches this.

    Example:
        >>> snapshot_identity(schema_version="1.0.0", digest="d").startswith("kn-")
        True
    """
    return _digest(SNAPSHOT_ID_PREFIX, {"schema": schema_version, "digest": digest})


def claim_identity(
    *,
    subject: str,
    predicate: str,
    object_value: str,
    statement: str,
    knowledge_type: str,
    scope: Mapping[str, Any] | None = None,
) -> str:
    """Return the identifier of one structured claim.

    Args:
        subject: What the claim is about, normalised by the caller's record.
        predicate: What is asserted of it.
        object_value: The value or object asserted, rendered canonically.
        statement: The claim in the author's own words.
        knowledge_type: The member of
            :class:`~aqrp.knowledge.enums.KnowledgeType`, as a value.
        scope: The conditions the claim is stated within - instrument, regime,
            timeframe. Part of the identity because "X beats Y" on daily bars and
            "X beats Y" intraday are two claims, and an archive that gave them one
            identifier would silently overwrite one with the other.

    Returns:
        The identifier under the ``kq-`` prefix.

        **The state, the assurance, the validity interval, the evidence and the
        author are all excluded.** They are what a claim *acquires*; the triple,
        the statement, the kind and the scope are what it *is*. Two researchers
        who write down the same claim under the same conditions have written down
        the same claim, whatever either of them currently believes about it - and
        that is the property that lets the archive notice they did.

    Example:
        >>> claim_identity(
        ...     subject="ema-cross",
        ...     predicate="outperforms",
        ...     object_value="buy-and-hold",
        ...     statement="EMA crossover beat buy-and-hold on the 2015-2020 sample.",
        ...     knowledge_type="result",
        ... ).startswith("kq-")
        True
    """
    return _digest(
        CLAIM_ID_PREFIX,
        {
            "subject": subject,
            "predicate": predicate,
            "object": object_value,
            "statement": statement,
            "type": knowledge_type,
            "scope": canonical_payload(dict(scope or {}), field="claim.scope"),
        },
    )


def attestation_identity(
    *,
    claim_id: str,
    evidence_id: str,
    stance: str,
    methodology: str = "",
    observed_from: str = "",
    observed_until: str = "",
) -> str:
    """Return the identifier of one claim-to-evidence attestation.

    Args:
        claim_id: The ``kq-`` claim the evidence bears on.
        evidence_id: The ``ke-`` evidence.
        stance: The member of
            :class:`~aqrp.knowledge.enums.EvidenceStance`, as a value.
        methodology: How the evidence was obtained or read.
        observed_from: Start of the observation window, as ISO-8601 text.
        observed_until: End of it, as ISO-8601 text.

    Returns:
        The identifier under the ``kx-`` prefix.

        The stance is inside the identity, which is what stops the same evidence
        being filed for and against one claim under one identifier: those are two
        attestations, they disagree, and §7 requires the disagreement to survive.

    Example:
        >>> attestation_identity(claim_id="kq-1", evidence_id="ke-1", stance="supports").startswith(
        ...     "kx-"
        ... )
        True
    """
    return _digest(
        ATTESTATION_ID_PREFIX,
        {
            "claim": claim_id,
            "evidence": evidence_id,
            "stance": stance,
            "methodology": methodology,
            "observed_from": observed_from,
            "observed_until": observed_until,
        },
    )
