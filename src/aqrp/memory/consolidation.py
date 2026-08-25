"""Moving records between layers, and never inventing one on the way.

§10 of this module's contract has two lists. Consolidation **may** merge explicitly
identical memories, promote an episode into a persistent memory, mark a memory as
superseded, create a derived memory with explicit provenance, and archive expired
working memory. Consolidation **must not** invent facts, infer causality, decide
truth, rank profitability, optimise a strategy, choose the best experiment or
rewrite history.

Every operation on :class:`MemoryConsolidator` is on the first list, and the
constraints that keep it off the second are structural rather than a matter of
care:

* :meth:`~MemoryConsolidator.merge` refuses anything whose members do not share a
  :attr:`~aqrp.memory.item.MemoryVersion.duplicate_key`. "Explicitly identical"
  means the same content on the same provenance, and nothing else is merged, ever.
  Two memories that merely *look* similar have different keys.
* :meth:`~MemoryConsolidator.promote_episode` and
  :meth:`~MemoryConsolidator.derive` take the content from the **caller**. There is
  no parameter they could take instead, and no code path that reads a sequence of
  events and produces a conclusion.
* Every derived record carries
  :meth:`~aqrp.memory.provenance.MemoryProvenance.consolidated_from`, which refuses
  to be built without naming its sources - §10's "every derived memory must
  reference its source memories", enforced at construction.
* Nothing edits. Every operation produces new versions and appends ledger events;
  the records it drew on are marked ``CONSOLIDATED`` by a successor that carries
  their content unchanged.

:class:`ConsolidationOutcome` is what each returns: the kind, the inputs, the
outputs and the ledger events, so a caller can record the whole operation rather
than reconstruct it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.memory.enums import (
    ActorKind,
    ConsolidationKind,
    MemoryEventKind,
    MemoryGrounding,
    MemoryStatus,
    MemoryType,
    ReferenceRole,
)
from aqrp.memory.errors import ConsolidationError
from aqrp.memory.item import MemoryItem, MemoryVersion
from aqrp.memory.provenance import MemoryProvenance
from aqrp.memory.retention import MemoryRetentionPolicy
from aqrp.memory.serialization import require_text, sorted_tuple
from aqrp.memory.source import MemoryReference

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from aqrp.memory.episode import MemoryEpisode
    from aqrp.memory.ledger import MemoryEvent, MemoryLedger
    from aqrp.memory.scope import MemoryScope

__all__ = ["ConsolidationOutcome", "MemoryConsolidator"]


@dataclass(frozen=True, slots=True, kw_only=True)
class ConsolidationOutcome:
    """What one consolidation did, in full.

    Attributes:
        kind: Which of the five operations was performed.
        sources: The recordings it drew on.
        produced: The new recordings it created, if any.
        marked: The successors it created for the records it drew on - normally
            ``CONSOLIDATED`` or ``ARCHIVED`` versions carrying unchanged content.
        events: The ledger events appended.
        reason: What the caller said about it.

    Example:
        >>> outcome = ConsolidationOutcome(kind=ConsolidationKind.ARCHIVE)
        >>> outcome.produced
        ()
    """

    kind: ConsolidationKind
    sources: tuple[MemoryVersion, ...] = ()
    produced: tuple[MemoryVersion, ...] = ()
    marked: tuple[MemoryVersion, ...] = ()
    events: tuple[MemoryEvent, ...] = ()
    reason: str = ""

    @property
    def source_ids(self) -> tuple[str, ...]:
        """Return the recordings it drew on, sorted."""
        return sorted_tuple(version.version_id for version in self.sources)

    def describe(self) -> dict[str, Any]:
        """Return the outcome as a JSON-ready mapping."""
        return {
            "kind": self.kind.value,
            "reason": self.reason,
            "sources": list(self.source_ids),
            "produced": [version.version_id for version in self.produced],
            "marked": [version.version_id for version in self.marked],
            "events": [event.event_id for event in self.events],
        }


class MemoryConsolidator:
    """The five things §10 permits, and nothing else.

    Args:
        ledger: The ledger to append lifecycle events to. Held rather than passed
            per call, because an operation that produced records without a ledger
            entry would be a consolidation nobody could audit - and making the
            ledger a constructor argument means there is no way to call one without
            it.

    Example:
        >>> from aqrp.memory.enums import MemoryType
        >>> from aqrp.memory.ledger import MemoryLedger
        >>> ledger = MemoryLedger()
        >>> consolidator = MemoryConsolidator(ledger=ledger)
        >>> item = MemoryItem(memory_type=MemoryType.EPISODIC, label="fold 3 result")
        >>> recorded = MemoryVersion(item=item, content={"net": -0.4})
        >>> outcome = consolidator.derive(
        ...     sources=[recorded],
        ...     memory_type=MemoryType.SEMANTIC,
        ...     label="costs dominated fold 3",
        ...     content={"stated": "net was negative after costs"},
        ...     author="rk",
        ...     reason="folded the run note into a durable memory",
        ... )
        >>> outcome.kind
        <ConsolidationKind.DERIVE: 'derive'>
        >>> outcome.produced[0].derived_from_ids == (recorded.version_id,)
        True
        >>> [event.kind.value for event in outcome.events]
        ['created', 'consolidated']
    """

    __slots__ = ("_ledger",)

    def __init__(self, *, ledger: MemoryLedger) -> None:
        """Build a consolidator writing into one ledger.

        Args:
            ledger: The append-only ledger.
        """
        self._ledger = ledger

    @property
    def ledger(self) -> MemoryLedger:
        """Return the ledger this consolidator writes into."""
        return self._ledger

    def merge(
        self,
        versions: Sequence[MemoryVersion],
        *,
        author: str = "",
        reason: str = "",
        actor_kind: ActorKind = ActorKind.SYSTEM,
    ) -> ConsolidationOutcome:
        """Fold explicitly identical recordings into one derived memory.

        Args:
            versions: The recordings to merge. **All must share a duplicate key** -
                the same content on the same provenance.
            author: Who performed it.
            reason: Why.
            actor_kind: What sort of thing the author is.

        Returns:
            The outcome: one derived recording naming every source, plus a
            ``CONSOLIDATED`` successor for each source carrying its content
            unchanged.

        Raises:
            ConsolidationError: If fewer than two recordings were given, or they do
                not all share a duplicate key. The second is the substantive
                refusal: §10 permits merging *explicitly identical* memories, and a
                merge that tolerated near-matches would discard one of two sets of
                source references - two independent recordings of one phenomenon
                being more valuable than one recording asserted twice.

        Example:
            >>> from aqrp.memory.enums import MemoryType
            >>> from aqrp.memory.ledger import MemoryLedger
            >>> consolidator = MemoryConsolidator(ledger=MemoryLedger())
            >>> item = MemoryItem(memory_type=MemoryType.WORKING, label="same note")
            >>> one = MemoryVersion(item=item, content={"x": 1})
            >>> two = MemoryVersion(item=item, content={"x": 1}, sequence=2)
            >>> one.duplicate_key == two.duplicate_key
            True
            >>> consolidator.merge([one, two], author="rk").kind
            <ConsolidationKind.MERGE: 'merge'>
        """
        if len(versions) < 2:  # noqa: PLR2004 - a merge of one is not a merge
            message = "a merge needs at least two recordings"
            raise ConsolidationError(message, context={"supplied": len(versions)})
        keys = {version.duplicate_key for version in versions}
        if len(keys) != 1:
            message = (
                "only explicitly identical memories are merged; these differ in "
                "content or provenance and merging them would discard one of them"
            )
            raise ConsolidationError(
                message,
                context={
                    "duplicate_keys": sorted(keys),
                    "version_ids": sorted(version.version_id for version in versions),
                },
            )
        first = versions[0]
        derived = self._build_derived(
            sources=versions,
            memory_type=first.memory_type,
            label=first.item.label,
            scope=first.scope,
            content=dict(first.content),
            grounding=first.grounding,
            retention=first.retention,
            author=author,
            actor_kind=actor_kind,
            transformations=("merged explicitly identical recordings",),
        )
        return self._finish(
            kind=ConsolidationKind.MERGE,
            sources=tuple(versions),
            derived=derived,
            author=author,
            reason=reason or "merged explicitly identical recordings",
        )

    def promote_episode(  # noqa: PLR0913 - the caller supplies every part of the new memory
        self,
        episode: MemoryEpisode,
        *,
        sources: Sequence[MemoryVersion],
        memory_type: MemoryType,
        label: str,
        content: Mapping[str, Any],
        grounding: MemoryGrounding = MemoryGrounding.REPORTED,
        retention: MemoryRetentionPolicy | None = None,
        author: str = "",
        reason: str = "",
        actor_kind: ActorKind = ActorKind.SYSTEM,
    ) -> ConsolidationOutcome:
        """Turn an episode into a persistent memory whose content the caller wrote.

        Args:
            episode: The episode being promoted.
            sources: The recordings from it that the new memory rests on.
            memory_type: What kind of memory this is. Declared, never inferred.
            label: Its title.
            content: **What it says, supplied by the caller.** There is no
                parameter this could take instead: §7 says conclusions are supplied
                and §10 forbids consolidation inventing facts, so reading the
                episode's events and producing a summary is not something this
                method can do.
            grounding: How the platform came to hold it. Defaults to ``REPORTED``,
                which is the honest default for a memory somebody wrote from a run
                they watched.
            retention: How long to keep it. Permanent by default.
            author: Who performed the promotion.
            reason: Why.
            actor_kind: What sort of thing the author is.

        Returns:
            The outcome, with the new memory referring to the episode and to every
            source recording.

        Raises:
            ConsolidationError: If no content was supplied, or no sources were
                named. Both are the same refusal wearing two hats: a memory
                promoted out of an episode with nothing in it and nothing behind it
                is a claim this module would have manufactured.

        Example:
            >>> from aqrp.memory.enums import MemoryType
            >>> from aqrp.memory.episode import MemoryEpisode
            >>> from aqrp.memory.ledger import MemoryLedger
            >>> consolidator = MemoryConsolidator(ledger=MemoryLedger())
            >>> episode = MemoryEpisode(label="EURUSD sweep", origin_key="rr-1")
            >>> note = MemoryVersion(
            ...     item=MemoryItem(
            ...         memory_type=MemoryType.EPISODIC,
            ...         label="fold 3 was negative",
            ...         episode_id=episode.episode_id,
            ...     )
            ... )
            >>> outcome = consolidator.promote_episode(
            ...     episode,
            ...     sources=[note],
            ...     memory_type=MemoryType.LESSON,
            ...     label="costs dominate on M5",
            ...     content={"observation": "net negative after costs", "limitations": "one run"},
            ...     author="rk",
            ... )
            >>> outcome.produced[0].memory_type
            <MemoryType.LESSON: 'lesson'>
        """
        if not dict(content):
            message = (
                "a promoted memory says what the caller wrote; this module never "
                "reads an episode and produces a conclusion"
            )
            raise ConsolidationError(
                message, context={"episode_id": episode.episode_id, "label": label}
            )
        if not sources:
            message = "a promoted memory names the recordings it rests on"
            raise ConsolidationError(message, context={"episode_id": episode.episode_id})
        derived = self._build_derived(
            sources=sources,
            memory_type=memory_type,
            label=label,
            scope=episode.scope,
            content=dict(content),
            grounding=grounding,
            retention=retention or MemoryRetentionPolicy.permanent(),
            author=author,
            actor_kind=actor_kind,
            transformations=(f"promoted from episode {episode.episode_id}",),
            extra_references=(MemoryReference.to_episode(episode.episode_id),),
        )
        return self._finish(
            kind=ConsolidationKind.PROMOTE,
            sources=tuple(sources),
            derived=derived,
            author=author,
            reason=reason or f"promoted episode {episode.episode_id}",
        )

    def derive(  # noqa: PLR0913 - the caller supplies every part of the new memory
        self,
        *,
        sources: Sequence[MemoryVersion],
        memory_type: MemoryType,
        label: str,
        content: Mapping[str, Any],
        scope: MemoryScope | None = None,
        grounding: MemoryGrounding = MemoryGrounding.INFERRED,
        retention: MemoryRetentionPolicy | None = None,
        author: str = "",
        reason: str = "",
        actor_kind: ActorKind = ActorKind.SYSTEM,
    ) -> ConsolidationOutcome:
        """Record a new memory drawn from stated source memories.

        Args:
            sources: The recordings it comes from. Required.
            memory_type: What kind of memory this is. Declared, never inferred.
            label: Its title.
            content: **What it says, supplied by the caller.**
            scope: Where it belongs. Defaults to the first source's scope, which
                keeps a derived memory inside the scope it came from rather than
                widening it - §5's rule applied to derivation.
            grounding: How the platform came to hold it. Defaults to ``INFERRED``,
                because a memory somebody drew out of other memories is a
                conclusion they reached: claiming ``OBSERVED`` here would need a
                witness, and :func:`~aqrp.memory.guard.check_grounding` will ask for
                one on the way into the store.
            retention: How long to keep it.
            author: Who derived it.
            reason: Why.
            actor_kind: What sort of thing the author is.

        Returns:
            The outcome.

        Raises:
            ConsolidationError: If no sources or no content were supplied.
        """
        if not sources:
            message = "a derived memory names the memories it was derived from"
            raise ConsolidationError(message, context={"label": label})
        if not dict(content):
            message = "a derived memory says what the caller wrote"
            raise ConsolidationError(message, context={"label": label})
        derived = self._build_derived(
            sources=sources,
            memory_type=memory_type,
            label=label,
            scope=scope if scope is not None else sources[0].scope,
            content=dict(content),
            grounding=grounding,
            retention=retention or MemoryRetentionPolicy.permanent(),
            author=author,
            actor_kind=actor_kind,
            transformations=("derived from stated source memories",),
        )
        return self._finish(
            kind=ConsolidationKind.DERIVE,
            sources=tuple(sources),
            derived=derived,
            author=author,
            reason=reason or "derived from stated source memories",
        )

    def supersede(
        self,
        *,
        previous: MemoryVersion,
        successor: MemoryVersion,
        author: str = "",
        reason: str = "",
    ) -> ConsolidationOutcome:
        """Mark one recording as replaced by a stated successor.

        Args:
            previous: The recording being replaced.
            successor: What replaces it.
            author: Who recorded it.
            reason: Why.

        Returns:
            The outcome, carrying the ``SUPERSEDED`` successor of ``previous``.
            Its content is unchanged: being replaced does not change what a memory
            said.

        Raises:
            ConsolidationError: If the two are the same recording.

        Example:
            >>> from aqrp.memory.enums import MemoryType
            >>> from aqrp.memory.ledger import MemoryLedger
            >>> consolidator = MemoryConsolidator(ledger=MemoryLedger())
            >>> item = MemoryItem(memory_type=MemoryType.PROCEDURAL, label="split protocol")
            >>> old = MemoryVersion(item=item, content={"embargo": 5})
            >>> new = MemoryVersion(item=item, content={"embargo": 20}, sequence=1)
            >>> outcome = consolidator.supersede(previous=old, successor=new, author="rk")
            >>> outcome.marked[0].status
            <MemoryStatus.SUPERSEDED: 'superseded'>
        """
        if previous.version_id == successor.version_id:
            message = "a recording does not supersede itself"
            raise ConsolidationError(message, context={"version_id": previous.version_id})
        marked = previous.supersede(successor_id=successor.version_id, author=author, reason=reason)
        event = self._ledger.record(
            kind=MemoryEventKind.SUPERSEDED,
            item_id=previous.item_id,
            previous_version=previous.version_id,
            new_version=marked.version_id,
            reason=reason,
        )
        return ConsolidationOutcome(
            kind=ConsolidationKind.SUPERSEDE,
            sources=(previous,),
            marked=(marked,),
            events=(event,),
            reason=reason,
        )

    def archive(
        self, versions: Sequence[MemoryVersion], *, author: str = "", reason: str = ""
    ) -> ConsolidationOutcome:
        """Move expired recordings into the archived set, unchanged.

        The one operation that removes nothing and produces nothing new. §10 permits
        archiving expired working memory, and archiving here means exactly what §14
        says it should: the record stays, its content stays, and its status says it
        is no longer in play.

        Args:
            versions: The expired recordings.
            author: Who archived them.
            reason: Why.

        Returns:
            The outcome, carrying an ``ARCHIVED`` successor for each.

        Raises:
            ConsolidationError: If any recording has not expired. Archiving a live
                memory is a different act with different consequences, and one that
                happened silently would take a memory out of every default listing
                without anybody deciding to.

        Example:
            >>> from datetime import UTC, datetime
            >>> from aqrp.memory.enums import MemoryType
            >>> from aqrp.memory.ledger import MemoryLedger
            >>> from aqrp.memory.retention import MemoryRetentionPolicy, RetentionState
            >>> consolidator = MemoryConsolidator(ledger=MemoryLedger())
            >>> item = MemoryItem(memory_type=MemoryType.WORKING, label="scratch")
            >>> live = MemoryVersion(item=item, retention=MemoryRetentionPolicy.for_run("rr-1"))
            >>> state = RetentionState(at=datetime(2026, 1, 1, tzinfo=UTC), ended_runs=("rr-1",))
            >>> expired = live.expire(decision=live.evaluate_retention(state))
            >>> consolidator.archive([expired]).marked[0].status
            <MemoryStatus.ARCHIVED: 'archived'>
        """
        live = [
            version.version_id for version in versions if version.status is not MemoryStatus.EXPIRED
        ]
        if live:
            message = "only an expired recording is archived by a consolidation"
            raise ConsolidationError(message, context={"not_expired": sorted(live)})
        marked: list[MemoryVersion] = []
        events: list[MemoryEvent] = []
        for version in versions:
            archived = version.archive(reason=reason, author=author)
            marked.append(archived)
            events.append(
                self._ledger.record(
                    kind=MemoryEventKind.ARCHIVED,
                    item_id=version.item_id,
                    previous_version=version.version_id,
                    new_version=archived.version_id,
                    reason=reason,
                )
            )
        return ConsolidationOutcome(
            kind=ConsolidationKind.ARCHIVE,
            sources=tuple(versions),
            marked=tuple(marked),
            events=tuple(events),
            reason=reason,
        )

    def _build_derived(  # noqa: PLR0913 - a derived memory is defined by all of these
        self,
        *,
        sources: Sequence[MemoryVersion],
        memory_type: MemoryType,
        label: str,
        scope: MemoryScope,
        content: Mapping[str, Any],
        grounding: MemoryGrounding,
        retention: MemoryRetentionPolicy,
        author: str,
        actor_kind: ActorKind,
        transformations: Sequence[str],
        extra_references: Sequence[MemoryReference] = (),
    ) -> MemoryVersion:
        """Build the new recording a consolidation produces.

        Args:
            sources: The recordings it rests on.
            memory_type: What kind of memory it is.
            label: Its title.
            scope: Where it belongs.
            content: What it says.
            grounding: How the platform came to hold it.
            retention: How long it is kept.
            author: Who produced it.
            actor_kind: What sort of thing that is.
            transformations: What the consolidation declared it did.
            extra_references: Anything else the new memory points at.

        Returns:
            The new recording, in ``DRAFT``, carrying a ``CONSOLIDATED`` provenance
            naming every source and a ``DERIVED_FROM`` reference to each. Both,
            deliberately: the provenance is what refuses to be built without them,
            and the references are what a filter searches.
        """
        source_ids = sorted_tuple(version.version_id for version in sources)
        provenance = MemoryProvenance.consolidated_from(
            source_ids, actor=author, actor_kind=actor_kind, transformations=transformations
        )
        references = (
            *(
                MemoryReference.to_memory(identifier, role=ReferenceRole.DERIVED_FROM)
                for identifier in source_ids
            ),
            *extra_references,
        )
        return MemoryVersion(
            item=MemoryItem(
                memory_type=memory_type,
                label=require_text(label, field="label", subject="a derived memory"),
                scope=scope,
            ),
            content=content,
            grounding=grounding,
            provenance=provenance,
            references=references,
            retention=retention,
            author=author,
            author_kind=actor_kind,
        )

    def _finish(
        self,
        *,
        kind: ConsolidationKind,
        sources: tuple[MemoryVersion, ...],
        derived: MemoryVersion,
        author: str,
        reason: str,
    ) -> ConsolidationOutcome:
        """Mark the sources, append the ledger events and return the outcome.

        Args:
            kind: Which operation was performed.
            sources: The recordings it drew on.
            derived: The recording it produced.
            author: Who performed it.
            reason: Why.

        Returns:
            The outcome. The ``CREATED`` event for the new record comes first and
            the ``CONSOLIDATED`` events for the sources follow, which is the order
            things actually happened in: the derived record has to exist before a
            source can name it.
        """
        events: list[MemoryEvent] = [
            self._ledger.record(
                kind=MemoryEventKind.CREATED,
                item_id=derived.item_id,
                new_version=derived.version_id,
                reason=reason,
                provenance=derived.provenance,
            )
        ]
        marked: list[MemoryVersion] = []
        for version in sources:
            consolidated = version.consolidate(
                derived_version_id=derived.version_id, author=author, reason=reason
            )
            marked.append(consolidated)
            events.append(
                self._ledger.record(
                    kind=MemoryEventKind.CONSOLIDATED,
                    item_id=version.item_id,
                    previous_version=version.version_id,
                    new_version=consolidated.version_id,
                    reason=reason,
                )
            )
        return ConsolidationOutcome(
            kind=kind,
            sources=sources,
            produced=(derived,),
            marked=tuple(marked),
            events=tuple(events),
            reason=reason,
        )
