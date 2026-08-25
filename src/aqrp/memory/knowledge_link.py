"""The one place this package touches Module 025, and what it refuses to do there.

§20 of this module's contract asks for integration with the knowledge base and
says, in the same breath, what integration means here:

    Memory may contain ``KnowledgeRef`` rather than duplicating ``KnowledgeItem``.

So this is the **only** module in :mod:`aqrp.memory` that imports
:mod:`aqrp.knowledge`, and it holds three things: a reference type, a way to turn a
memory into a knowledge statement, and a way to record that a knowledge statement
was the source of a memory. Nothing else in the package knows Module 025 exists, and
every other reference to a knowledge record travels as an opaque string.

**Why one seam rather than ten.** A memory layer that imported the knowledge base in
a dozen files would end up re-implementing half of it - a local copy of a claim
here, a cached label there - and the two would drift. Keeping the import to one
module makes the dependency auditable by reading one file, and makes the answer to
"can memory reach into knowledge?" a one-line grep rather than a survey.

**The direction is fixed and it is one-way.** Module 026 depends on Module 025;
Module 025 is forbidden :mod:`aqrp.memory` by the
``knowledge-stores-and-does-not-conclude`` boundary. Memory writes *into* knowledge
and reads *from* it; the knowledge base can never reach back. That is what makes
consolidation-into-knowledge a call rather than a second mechanism.

**Promotion does not conclude anything.** :func:`promote_to_knowledge` builds a
:class:`~aqrp.knowledge.item.KnowledgeVersion` from a memory whose content and
knowledge type the **caller** supplies. It does not read a memory and decide what
kind of knowledge it is, does not decide a memory is worth promoting, and does not
set a quality label - Module 025 refuses an unattributed ``VERIFIED`` on its own
(§17 there), and this passes ``UNVERIFIED`` unless the caller says otherwise and
names themselves.

A promoted memory carries ``DERIVED`` knowledge provenance naming the memory it came
from, so a reader of the knowledge base can always get back to the memory, the
episode and the run.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.knowledge.enums import (
    ActorKind as KnowledgeActorKind,
    KnowledgeQuality,
    KnowledgeStatus,
    KnowledgeType,
    ProvenanceOrigin,
    SourceKind,
)
from aqrp.knowledge.item import KnowledgeItem, KnowledgeVersion
from aqrp.knowledge.provenance import KnowledgeProvenance
from aqrp.knowledge.source import KnowledgeSource
from aqrp.memory.enums import ReferenceKind, ReferenceRole, SourceKind as MemorySourceKind
from aqrp.memory.errors import MemorySpecError
from aqrp.memory.source import MemoryReference, MemorySource

if TYPE_CHECKING:
    from collections.abc import Mapping

    from aqrp.memory.item import MemoryVersion

__all__ = [
    "KnowledgeRef",
    "knowledge_source",
    "promote_to_knowledge",
]


@dataclass(frozen=True, slots=True, kw_only=True)
class KnowledgeRef:
    """A pointer to a record in the Module 025 knowledge base.

    §20's ``KnowledgeRef``: a memory carries one of these instead of a copy of a
    :class:`~aqrp.knowledge.item.KnowledgeItem`. Two reasons, and the second is the
    one that matters. A copy would be stale the moment the knowledge record was
    revised - and Module 025 revises by producing a new version rather than editing,
    so the copy would not even be *wrong*, it would be a silently outdated statement
    that still looked current. And a copy would make this package a second knowledge
    store, which §9 forbids in as many words.

    Attributes:
        item_id: The ``ki-`` identifier of the logical claim, where the memory
            refers to the claim rather than to one statement of it.
        version_id: The ``kv-`` identifier of one immutable statement, where the
            memory refers to a specific statement - which is usually what a memory
            means, because "what we believed at the time" is the useful thing.
        label: The knowledge record's label as it read when the reference was made.
            **Rendering only.** Stored so a listing of memories is readable without
            opening the knowledge base, never compared, never matched against, and
            never treated as current.
        detail: What the caller wrote about the link.

    Raises:
        MemorySpecError: If neither identifier is given.

    Example:
        >>> reference = KnowledgeRef(version_id="kv-7", label="no edge after costs")
        >>> reference.target_id
        'kv-7'
        >>> reference.is_versioned
        True
        >>> KnowledgeRef(item_id="ki-3").target_id
        'ki-3'
    """

    item_id: str = ""
    version_id: str = ""
    label: str = ""
    detail: str = ""

    def __post_init__(self) -> None:
        """Refuse a reference that points at nothing.

        Raises:
            MemorySpecError: If neither an item nor a version identifier is given. A
                label alone is not a reference: it is a piece of text that looks like
                one, which is worse than nothing because a reader would follow it.
        """
        if not (self.item_id.strip() or self.version_id.strip()):
            message = "a knowledge reference names an item or a version; a label is not a pointer"
            raise MemorySpecError(message, context={"label": self.label})

    @property
    def target_id(self) -> str:
        """Return the identifier this reference points at.

        Returns:
            The version identifier when there is one, otherwise the item
            identifier. The version wins because it is the more specific answer: a
            memory that recorded what was believed at a moment refers to the
            statement made at that moment, not to whatever the claim says now.
        """
        return self.version_id.strip() or self.item_id.strip()

    @property
    def is_versioned(self) -> bool:
        """Return whether this points at one statement rather than at a claim."""
        return bool(self.version_id.strip())

    def as_reference(self, *, role: ReferenceRole = ReferenceRole.ABOUT) -> MemoryReference:
        """Return this as a reference a memory version can carry.

        Args:
            role: What the memory says about the knowledge record. ``ABOUT`` by
                default; ``DERIVED_FROM`` when the memory was produced from it.

        Returns:
            The reference, of kind ``KNOWLEDGE``, carrying the identifier as an
            opaque string. From here on nothing parses it - the rest of this package
            treats a knowledge identifier exactly as it treats a dataset identifier.

        Example:
            >>> KnowledgeRef(version_id="kv-7").as_reference().kind
            <ReferenceKind.KNOWLEDGE: 'knowledge'>
        """
        return MemoryReference(
            kind=ReferenceKind.KNOWLEDGE,
            role=role,
            target_id=self.target_id,
            detail=self.detail or self.label,
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical form."""
        return {
            "item_id": self.item_id,
            "version_id": self.version_id,
            "label": self.label,
            "detail": self.detail,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"knowledge:{self.target_id}" + (f" ({self.label})" if self.label else "")


def knowledge_source(reference: KnowledgeRef) -> MemorySource:
    """Return a memory source naming a knowledge record.

    Args:
        reference: What the memory came from.

    Returns:
        A :class:`~aqrp.memory.source.MemorySource` of kind ``KNOWLEDGE``. Used when
        a memory was written *from* something the knowledge base already held - the
        common case for a context memory assembled at the start of a run.

    Example:
        >>> source = knowledge_source(KnowledgeRef(version_id="kv-7"))
        >>> source.kind
        <SourceKind.KNOWLEDGE: 'knowledge'>
        >>> source.reference_id
        'kv-7'
    """
    return MemorySource(
        kind=MemorySourceKind.KNOWLEDGE,
        reference_id=reference.target_id,
        detail=reference.label,
    )


def promote_to_knowledge(  # noqa: PLR0913 - one argument per field Module 025 records
    version: MemoryVersion,
    *,
    knowledge_type: KnowledgeType,
    label: str = "",
    content: Mapping[str, Any] | None = None,
    author: str = "",
    quality: KnowledgeQuality = KnowledgeQuality.UNVERIFIED,
    status: KnowledgeStatus = KnowledgeStatus.DRAFT,
    scope: Mapping[str, Any] | None = None,
    summary: str = "",
    tags: tuple[str, ...] = (),
) -> KnowledgeVersion:
    """Build a knowledge statement from a memory, naming the memory as its source.

    This is §10's "durable memories are consolidated into knowledge" and Module
    025's write path being *called* rather than duplicated. The knowledge base's own
    rules apply on the way in: an unattributed ``VERIFIED`` is refused there, a
    ``DERIVED`` provenance naming nothing is refused there, and the statement is
    immutable once stored.

    **What this does not do.** It does not decide that a memory is worth promoting,
    does not read the memory's content and choose a knowledge type, does not write a
    summary, and does not set a quality label above what the caller stated. Every one
    of those is a judgement, and §§10 and 26 put all four outside this module.

    Args:
        version: The memory being promoted.
        knowledge_type: What kind of knowledge this is, in Module 025's vocabulary.
            **Declared by the caller.** The two vocabularies do not map onto each
            other - a memory ``LESSON`` might be a knowledge ``OBSERVATION``, a
            ``LIMITATION`` or a ``METHODOLOGY`` depending on what it says - and a
            translation table here would be this module deciding what a memory means.
        label: The knowledge label. Defaults to the memory's own label, which is the
            caller's text either way.
        content: The knowledge content. Defaults to the memory's content, which is
            again the caller's text; supplied explicitly when the caller wants the
            durable record to say something more careful than the working note did.
        author: Who is asserting the knowledge. Defaults to the memory's own author
            for an ordinary promotion - but a ``quality`` that Module 025 requires an
            author for is refused unless this is given **explicitly**. Inheriting it
            would attribute a verification to whoever happened to write the working
            note, which is a claim they did not make.
        quality: The validity label the caller asserts. ``UNVERIFIED`` by default -
            promoting a memory does not verify it, and a default of anything else
            would make promotion into a quiet upgrade.
        status: The knowledge status. ``DRAFT`` by default, so promotion produces
            something a person still has to assert.
        scope: What the claim is stated within, in Module 025's terms. Defaults to
            the memory's scope path under a ``memory_scope`` key, which keeps §5's
            scoping visible on the other side of the boundary.
        summary: A one-line summary the author wrote.
        tags: How to file it.

    Returns:
        A :class:`~aqrp.knowledge.item.KnowledgeVersion`, **not yet stored**. The
        caller stores it, because writing into the knowledge base is the caller's
        act and a function that did it silently would make a memory sweep capable of
        adding claims to the archive.

    Raises:
        MemorySpecError: If the memory has no content and none was supplied - a
            knowledge statement with nothing in it is a label somebody would cite -
            or if a quality requiring an author is claimed without naming one here.
        QualityLabelError: If Module 025 refuses the label for its own reasons.
            Raised there, deliberately not caught here.

    Example:
        >>> from aqrp.knowledge.enums import KnowledgeType
        >>> from aqrp.memory.enums import MemoryType
        >>> from aqrp.memory.item import MemoryItem, MemoryVersion
        >>> remembered = MemoryVersion(
        ...     item=MemoryItem(
        ...         memory_type=MemoryType.LESSON, label="costs dominate the edge on M5"
        ...     ),
        ...     content={"observation": "net negative after costs", "limitations": "one run"},
        ...     author="rk",
        ... )
        >>> stated = promote_to_knowledge(
        ...     remembered, knowledge_type=KnowledgeType.OBSERVATION, author="rk"
        ... )
        >>> stated.item.knowledge_type
        <KnowledgeType.OBSERVATION: 'observation'>
        >>> stated.quality
        <KnowledgeQuality.UNVERIFIED: 'unverified'>
        >>> stated.provenance.origin
        <ProvenanceOrigin.DERIVED: 'derived'>
        >>> remembered.version_id in stated.provenance.derived_from
        True

        Claiming a label that needs a witness needs one named here, rather than
        borrowed from whoever wrote the note:

        >>> from aqrp.knowledge.enums import KnowledgeQuality
        >>> promote_to_knowledge(
        ...     remembered,
        ...     knowledge_type=KnowledgeType.OBSERVATION,
        ...     quality=KnowledgeQuality.VERIFIED,
        ... )
        Traceback (most recent call last):
        ...
        aqrp.memory.errors.MemorySpecError: promoting a memory does not verify it...
    """
    if quality.requires_author and not author.strip():
        message = (
            "promoting a memory does not verify it; a label that needs a witness "
            "names the person making that assertion rather than borrowing the "
            "author of the memory"
        )
        raise MemorySpecError(
            message,
            context={
                "version_id": version.version_id,
                "quality": quality.value,
                "memory_author": version.author,
            },
        )
    payload = dict(content) if content is not None else dict(version.content)
    if not payload:
        message = "a promoted memory needs content; an empty knowledge statement is a label"
        raise MemorySpecError(
            message, context={"version_id": version.version_id, "label": version.item.label}
        )
    item = KnowledgeItem(
        knowledge_type=knowledge_type,
        label=label or version.item.label,
        scope=dict(scope) if scope is not None else {"memory_scope": version.scope.path},
    )
    provenance = KnowledgeProvenance(
        origin=ProvenanceOrigin.DERIVED,
        sources=(
            KnowledgeSource(
                kind=SourceKind.ARTIFACT,
                reference_id=version.version_id,
                locator=version.item_id,
                detail="promoted from an AQRP memory record",
            ),
        ),
        derived_from=(version.version_id,),
        run_id=version.provenance.run_id,
        transformations=("promoted from memory",),
        author=author or version.author,
    )
    return KnowledgeVersion(
        item=item,
        content=payload,
        provenance=provenance,
        status=status,
        quality=quality,
        author=author or version.author,
        author_kind=KnowledgeActorKind.SYSTEM,
        summary=summary,
        tags=tags,
    )
