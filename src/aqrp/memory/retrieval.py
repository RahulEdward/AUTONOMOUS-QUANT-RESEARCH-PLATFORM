"""The named ways to ask, one per dimension §15 lists.

:class:`MemoryRetrieval` is a thin, explicit facade over a store. Every method
builds a :class:`~aqrp.memory.query.MemoryQuery`, hands it to the store and returns
the result - and every one of them takes the ordering as an argument, because §15
says ordering must be *explicitly requested* and a convenience method that picked
one would be picking it for every caller who ever used it.

§15 lists eleven dimensions retrieval must support - memory type, scope, episode,
source, provenance, status, priority, tags, related identity, an explicit time range
and exact text - and there is one method here for each. They exist so that the
common questions are asked the same way twice, not because they add capability: a
caller who wants two dimensions at once builds a
:class:`~aqrp.memory.query.MemoryFilter` and calls :meth:`MemoryRetrieval.fetch`.

**Nothing here ranks and nothing here scores.** There is no ``most_relevant``, no
``best_matches``, no ``top`` and no default that sorts by anything a reader would
mistake for importance. The default ordering is item then revision, which is
structural, stable and obviously not a judgement.

**Fetching and recalling are different acts.** :meth:`MemoryRetrieval.fetch`
browses. :meth:`MemoryRetrieval.recall` records a ``RECALLED`` ledger event for
every memory it returns, because a memory that is about to influence a decision
should leave a trace of having been consulted - §16's whole purpose. The methods
here all take a ``recall`` flag so a caller states which they are doing.

:class:`MemoryRecall` is the citable record of one such act: the question, the
answer **in the order it was answered**, how many matched before the window, and
who asked. It has a content-derived identity with no clock in it, so a recall
replayed against an unchanged store carries the same identifier - which is what
lets a later reader check that a decision citing a recall was looking at what the
recall says it was.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.memory.enums import (
    MemoryPriority,
    MemorySortField,
    MemoryStatus,
    MemoryType,
    ReferenceRole,
    SortDirection,
    TextMatch,
)
from aqrp.memory.identity import recall_identity
from aqrp.memory.query import (
    MemoryFilter,
    MemoryQuery,
    MemoryResult,
    ReferenceCriterion,
    TextCriterion,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from aqrp.memory.scope import MemoryScope
    from aqrp.memory.store import MemoryStore

__all__ = ["DEFAULT_ORDER", "MemoryRecall", "MemoryRetrieval"]

#: The ordering used when a caller does not state one. Item then revision: a
#: structural order that puts every recording of one memory together, oldest first.
#: Deliberately not ``CREATED_AT`` and deliberately not ``PRIORITY`` - both would
#: read as a claim about which memory matters more, and §15 forbids this module
#: making one.
DEFAULT_ORDER: tuple[MemorySortField, ...] = (
    MemorySortField.ITEM_ID,
    MemorySortField.REVISION,
)


class MemoryRetrieval:
    """One named method per dimension §15 requires, over one store.

    Args:
        store: The store to ask.

    Example:
        >>> from aqrp.memory.enums import MemoryType
        >>> from aqrp.memory.item import MemoryItem, MemoryVersion
        >>> from aqrp.memory.store import InProcessMemoryStore
        >>> store = InProcessMemoryStore()
        >>> item = MemoryItem(memory_type=MemoryType.LESSON, label="costs dominate")
        >>> _ = store.put_version(MemoryVersion(item=item, tags=("fx",)))
        >>> retrieval = MemoryRetrieval(store=store)
        >>> len(retrieval.by_type(MemoryType.LESSON))
        1
        >>> len(retrieval.by_tag("equities"))
        0
    """

    __slots__ = ("_store",)

    def __init__(self, *, store: MemoryStore) -> None:
        """Bind a retrieval facade to one store.

        Args:
            store: The store to ask.
        """
        self._store = store

    @property
    def store(self) -> MemoryStore:
        """Return the store this facade asks."""
        return self._store

    def fetch(
        self, request: MemoryQuery, *, recall: bool = False, reason: str = ""
    ) -> MemoryResult:
        """Answer an arbitrary question.

        Args:
            request: The question.
            recall: Whether to record a ``RECALLED`` ledger event for each memory
                returned. ``False`` browses; ``True`` records that the memories were
                consulted.
            reason: What they were recalled for.

        Returns:
            The result, in the query's declared order.
        """
        if recall:
            return self._store.recall(request, reason=reason)
        return self._store.query(request)

    def _ask(
        self,
        selector: MemoryFilter,
        *,
        order_by: Sequence[MemorySortField] | None,
        direction: SortDirection,
        limit: int | None,
        latest_only: bool,
        recall: bool,
        reason: str,
    ) -> MemoryResult:
        """Build and run one query.

        Args:
            selector: What must match.
            order_by: The declared ordering, or ``None`` for :data:`DEFAULT_ORDER`.
            direction: Which way it runs.
            limit: How many to return.
            latest_only: Whether to keep only the highest revision of each memory.
            recall: Whether to record a recall.
            reason: What the memories were recalled for.

        Returns:
            The result.
        """
        request = MemoryQuery(
            selector=selector,
            order_by=tuple(order_by) if order_by is not None else DEFAULT_ORDER,
            direction=direction,
            limit=limit,
            latest_only=latest_only,
        )
        return self.fetch(request, recall=recall, reason=reason)

    def by_type(
        self,
        *memory_types: MemoryType,
        order_by: Sequence[MemorySortField] | None = None,
        direction: SortDirection = SortDirection.ASCENDING,
        limit: int | None = None,
        latest_only: bool = False,
        recall: bool = False,
        reason: str = "",
    ) -> MemoryResult:
        """Return memories of stated kinds.

        Args:
            *memory_types: The kinds to match. Combine with OR.
            order_by: The declared ordering.
            direction: Which way it runs.
            limit: How many to return.
            latest_only: Keep only the highest revision of each memory.
            recall: Record a recall.
            reason: What they were recalled for.

        Returns:
            The result.
        """
        return self._ask(
            MemoryFilter(memory_types=tuple(memory_types)),
            order_by=order_by,
            direction=direction,
            limit=limit,
            latest_only=latest_only,
            recall=recall,
            reason=reason,
        )

    def by_scope(
        self,
        scope: MemoryScope,
        *,
        include_ancestors: bool = False,
        include_descendants: bool = False,
        order_by: Sequence[MemorySortField] | None = None,
        direction: SortDirection = SortDirection.ASCENDING,
        limit: int | None = None,
        recall: bool = False,
        reason: str = "",
    ) -> MemoryResult:
        """Return memories belonging to a scope.

        Args:
            scope: The scope to match.
            include_ancestors: Also match memories in the scopes that enclose it.
                **Off by default**, and the caller's word when it is on: §5 requires
                a memory recorded inside an experiment not to become global memory,
                and a lookup that walked upward on its own would do exactly that on
                every query, invisibly.
            include_descendants: Also match memories in the scopes inside it.
            order_by: The declared ordering.
            direction: Which way it runs.
            limit: How many to return.
            recall: Record a recall.
            reason: What they were recalled for.

        Returns:
            The result.

        Example:
            >>> from aqrp.memory.enums import MemoryScopeKind, MemoryType
            >>> from aqrp.memory.item import MemoryItem, MemoryVersion
            >>> from aqrp.memory.scope import MemoryScope
            >>> from aqrp.memory.store import InProcessMemoryStore
            >>> project = MemoryScope.of((MemoryScopeKind.PROJECT, "aqrp"))
            >>> run = project.child(MemoryScopeKind.RUN, "rr-1")
            >>> store = InProcessMemoryStore()
            >>> _ = store.put_version(
            ...     MemoryVersion(
            ...         item=MemoryItem(
            ...             memory_type=MemoryType.CONTEXT, label="ran on M5", scope=run
            ...         )
            ...     )
            ... )
            >>> retrieval = MemoryRetrieval(store=store)
            >>> len(retrieval.by_scope(project))
            0
            >>> len(retrieval.by_scope(project, include_descendants=True))
            1
        """
        return self._ask(
            MemoryFilter(
                scope=scope,
                include_ancestors=include_ancestors,
                include_descendants=include_descendants,
            ),
            order_by=order_by,
            direction=direction,
            limit=limit,
            latest_only=False,
            recall=recall,
            reason=reason,
        )

    def by_episode(
        self,
        *episode_ids: str,
        order_by: Sequence[MemorySortField] | None = None,
        direction: SortDirection = SortDirection.ASCENDING,
        limit: int | None = None,
        recall: bool = False,
        reason: str = "",
    ) -> MemoryResult:
        """Return memories recorded during stated episodes.

        Args:
            *episode_ids: The episodes.
            order_by: The declared ordering.
            direction: Which way it runs.
            limit: How many to return.
            recall: Record a recall.
            reason: What they were recalled for.

        Returns:
            The result.
        """
        return self._ask(
            MemoryFilter(episode_ids=tuple(episode_ids)),
            order_by=order_by,
            direction=direction,
            limit=limit,
            latest_only=False,
            recall=recall,
            reason=reason,
        )

    def by_source(
        self,
        *reference_ids: str,
        order_by: Sequence[MemorySortField] | None = None,
        direction: SortDirection = SortDirection.ASCENDING,
        limit: int | None = None,
        recall: bool = False,
        reason: str = "",
    ) -> MemoryResult:
        """Return memories whose provenance names stated sources.

        Args:
            *reference_ids: The opaque identifiers the sources point at - a dataset,
                a run, an experiment, a knowledge version.
            order_by: The declared ordering.
            direction: Which way it runs.
            limit: How many to return.
            recall: Record a recall.
            reason: What they were recalled for.

        Returns:
            The result.
        """
        return self._ask(
            MemoryFilter(source_reference_ids=tuple(reference_ids)),
            order_by=order_by,
            direction=direction,
            limit=limit,
            latest_only=False,
            recall=recall,
            reason=reason,
        )

    def by_provenance(
        self,
        *,
        session_ids: Sequence[str] = (),
        run_ids: Sequence[str] = (),
        derived_from: Sequence[str] = (),
        order_by: Sequence[MemorySortField] | None = None,
        direction: SortDirection = SortDirection.ASCENDING,
        limit: int | None = None,
        recall: bool = False,
        reason: str = "",
    ) -> MemoryResult:
        """Return memories by where they came from.

        Args:
            session_ids: Sessions named on the provenance.
            run_ids: Runs named on the provenance.
            derived_from: Memories the recording names as sources.
            order_by: The declared ordering.
            direction: Which way it runs.
            limit: How many to return.
            recall: Record a recall.
            reason: What they were recalled for.

        Returns:
            The result.
        """
        return self._ask(
            MemoryFilter(
                session_ids=tuple(session_ids),
                run_ids=tuple(run_ids),
                derived_from=tuple(derived_from),
            ),
            order_by=order_by,
            direction=direction,
            limit=limit,
            latest_only=False,
            recall=recall,
            reason=reason,
        )

    def by_status(
        self,
        *statuses: MemoryStatus,
        order_by: Sequence[MemorySortField] | None = None,
        direction: SortDirection = SortDirection.ASCENDING,
        limit: int | None = None,
        recall: bool = False,
        reason: str = "",
    ) -> MemoryResult:
        """Return memories in stated states.

        Args:
            *statuses: The states to match.
            order_by: The declared ordering.
            direction: Which way it runs.
            limit: How many to return.
            recall: Record a recall.
            reason: What they were recalled for.

        Returns:
            The result.
        """
        return self._ask(
            MemoryFilter(statuses=tuple(statuses)),
            order_by=order_by,
            direction=direction,
            limit=limit,
            latest_only=False,
            recall=recall,
            reason=reason,
        )

    def by_priority(
        self,
        *priorities: MemoryPriority,
        order_by: Sequence[MemorySortField] | None = None,
        direction: SortDirection = SortDirection.ASCENDING,
        limit: int | None = None,
        recall: bool = False,
        reason: str = "",
    ) -> MemoryResult:
        """Return memories the caller declared at stated priorities.

        Args:
            *priorities: The declared priorities to match. A handling instruction
                the caller wrote, never a computed importance.
            order_by: The declared ordering.
            direction: Which way it runs.
            limit: How many to return.
            recall: Record a recall.
            reason: What they were recalled for.

        Returns:
            The result.
        """
        return self._ask(
            MemoryFilter(priorities=tuple(priorities)),
            order_by=order_by,
            direction=direction,
            limit=limit,
            latest_only=False,
            recall=recall,
            reason=reason,
        )

    def by_tag(
        self,
        *tags: str,
        require_all: bool = False,
        order_by: Sequence[MemorySortField] | None = None,
        direction: SortDirection = SortDirection.ASCENDING,
        limit: int | None = None,
        recall: bool = False,
        reason: str = "",
    ) -> MemoryResult:
        """Return memories filed under stated tags.

        Args:
            *tags: The tags.
            require_all: Whether every tag must be present. Two different questions
                and the caller says which; the store never guesses.
            order_by: The declared ordering.
            direction: Which way it runs.
            limit: How many to return.
            recall: Record a recall.
            reason: What they were recalled for.

        Returns:
            The result.
        """
        selector = (
            MemoryFilter(tags_all=tuple(tags))
            if require_all
            else MemoryFilter(tags_any=tuple(tags))
        )
        return self._ask(
            selector,
            order_by=order_by,
            direction=direction,
            limit=limit,
            latest_only=False,
            recall=recall,
            reason=reason,
        )

    def related_to(
        self,
        target_id: str,
        *,
        role: ReferenceRole = ReferenceRole.RELATES_TO,
        order_by: Sequence[MemorySortField] | None = None,
        direction: SortDirection = SortDirection.ASCENDING,
        limit: int | None = None,
        recall: bool = False,
        reason: str = "",
    ) -> MemoryResult:
        """Return memories standing in a stated relation to a stated thing.

        Args:
            target_id: What they must point at.
            role: The relation they must carry.
            order_by: The declared ordering.
            direction: Which way it runs.
            limit: How many to return.
            recall: Record a recall.
            reason: What they were recalled for.

        Returns:
            The result. Enumeration of links somebody recorded; nothing here looks
            for a relationship nobody drew.
        """
        return self._ask(
            MemoryFilter(reference=ReferenceCriterion(role=role, target_id=target_id)),
            order_by=order_by,
            direction=direction,
            limit=limit,
            latest_only=False,
            recall=recall,
            reason=reason,
        )

    def in_time_range(
        self,
        *,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        order_by: Sequence[MemorySortField] | None = None,
        direction: SortDirection = SortDirection.ASCENDING,
        limit: int | None = None,
        recall: bool = False,
        reason: str = "",
    ) -> MemoryResult:
        """Return memories recorded inside a stated range.

        Args:
            created_from: Earliest ``created_at``, inclusive.
            created_to: Latest ``created_at``, inclusive.
            order_by: The declared ordering.
            direction: Which way it runs.
            limit: How many to return.
            recall: Record a recall.
            reason: What they were recalled for.

        Returns:
            The result. §15 asks for an **explicit** time range, and both ends are
            the caller's: there is no "recent", no default window and no lookback.

        Raises:
            MemoryQueryError: If the range ends before it begins.
        """
        return self._ask(
            MemoryFilter(created_from=created_from, created_to=created_to),
            order_by=order_by,
            direction=direction,
            limit=limit,
            latest_only=False,
            recall=recall,
            reason=reason,
        )

    def by_text(  # noqa: PLR0913 - the term, the comparison and the ordering are all stated
        self,
        term: str,
        *,
        match: TextMatch = TextMatch.CONTAINS,
        case_sensitive: bool = False,
        fields: Sequence[str] = ("label", "summary"),
        order_by: Sequence[MemorySortField] | None = None,
        direction: SortDirection = SortDirection.ASCENDING,
        limit: int | None = None,
        recall: bool = False,
        reason: str = "",
    ) -> MemoryResult:
        """Return memories whose stored text literally matches a term.

        Args:
            term: What to look for, compared as written.
            match: Which of the four literal comparisons.
            case_sensitive: Whether case matters.
            fields: Which stored text to compare.
            order_by: The declared ordering.
            direction: Which way it runs.
            limit: How many to return.
            recall: Record a recall.
            reason: What they were recalled for.

        Returns:
            The result. **Literal**: a caller searching for "mean reversion" does not
            find a memory labelled "reversion to the mean". That is the intended
            behaviour rather than a gap - §15 forbids semantic retrieval, and
            anything cleverer would return different memories to two people who typed
            the same question differently.

        Raises:
            MemoryQueryError: If the term is empty or a field is not one the record
                carries.
        """
        return self._ask(
            MemoryFilter(
                text=TextCriterion(
                    term=term,
                    match=match,
                    case_sensitive=case_sensitive,
                    fields=tuple(fields),
                )
            ),
            order_by=order_by,
            direction=direction,
            limit=limit,
            latest_only=False,
            recall=recall,
            reason=reason,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class MemoryRecall:
    """The record of one recall: what was asked, what came back, and who asked.

    A :class:`~aqrp.memory.query.MemoryResult` is an answer. A recall is the
    *citable fact that the answer was given*, and the two are separate because a
    decision recorded as "made after consulting memory" is only checkable if the
    consultation left something a later reader can pull up.

    **The order is inside the identity.** rev. §11 requires ordering to be explicit and
    deterministic, and the consequence is that the same versions returned in a
    different order came out of a different question. Folding the order into the
    identifier makes that consequence structural rather than a convention.

    **There is no clock in it.** Two identical recalls of an unchanged store share
    an identifier. That is deliberate: it makes a recall replayable, and it keeps
    rev. §14's rule - clock time never determines logical identity - true of this record
    as well as of the memories it names. When a caller has a timestamp they put it
    in ``occurred_at``, which is carried and not fingerprinted.

    Attributes:
        query_fingerprint: The question that was asked.
        version_ids: What came back, in the order it came back.
        matched: How many matched before the window was applied. Carried because a
            recall of ten from forty is a different act from a recall of ten from
            ten, and a reader who could not tell would be citing a slice without
            knowing it was one.
        actor: Who asked, where the caller named somebody.
        occurred_at: When, **as the caller supplied it**. Empty otherwise, and
            never filled in from a clock.

    Example:
        >>> recall = MemoryRecall(
        ...     query_fingerprint="q1",
        ...     version_ids=("mv-a", "mv-b"),
        ...     matched=7,
        ...     actor="researcher",
        ... )
        >>> recall.recall_id.startswith("mr-")
        True
        >>> recall.is_partial
        True
        >>> reversed_recall = MemoryRecall(
        ...     query_fingerprint="q1",
        ...     version_ids=("mv-b", "mv-a"),
        ...     matched=7,
        ...     actor="researcher",
        ... )
        >>> recall.recall_id == reversed_recall.recall_id
        False
    """

    query_fingerprint: str
    version_ids: tuple[str, ...] = ()
    matched: int = 0
    actor: str = ""
    occurred_at: str = ""

    @property
    def recall_id(self) -> str:
        """Return this recall's content-derived identifier.

        Returns:
            The identifier under the ``mr-`` prefix, over the question, the
            answer in order, the match count and the actor. ``occurred_at`` is
            **not** in it, so the same recall performed twice on an unchanged store
            is one identifier and not two.
        """
        return recall_identity(
            query_fingerprint=self.query_fingerprint,
            version_ids=self.version_ids,
            matched=self.matched,
            actor=self.actor,
        )

    @property
    def returned(self) -> int:
        """Return how many recordings came back.

        Returns:
            The length of ``version_ids``.
        """
        return len(self.version_ids)

    @property
    def is_partial(self) -> bool:
        """Return whether the window left matches behind.

        Returns:
            Whether fewer came back than matched. A flag rather than a computation
            the caller repeats, and reported rather than corrected: rev. §11 returns the
            ordered set the caller asked for and does not widen a window it thinks
            is too narrow.
        """
        return self.returned < self.matched

    @classmethod
    def of(
        cls,
        result: MemoryResult,
        *,
        actor: str = "",
        occurred_at: str = "",
    ) -> MemoryRecall:
        """Return the recall record for a result that was just returned.

        Args:
            result: What the query returned.
            actor: Who asked, where the caller knows.
            occurred_at: When, as the caller supplied it.

        Returns:
            The recall, taking the version identifiers **in the result's own
            order**. Nothing is re-sorted here: the result was ordered by the
            query, and re-ordering it in the record of the recall would mean the
            record described a different act from the one performed.

        Example:
            >>> from aqrp.memory.query import MemoryResult
            >>> MemoryRecall.of(
            ...     MemoryResult(versions=(), matched=0, query_fingerprint="q")
            ... ).returned
            0
        """
        return cls(
            query_fingerprint=result.query_fingerprint,
            version_ids=tuple(version.version_id for version in result.versions),
            matched=result.matched,
            actor=actor,
            occurred_at=occurred_at,
        )

    def as_payload(self) -> dict[str, Any]:
        """Return the canonical mapping a document or ledger event stores.

        Returns:
            The recall's fields plus its identifier, keys sorted.
        """
        return {
            "actor": self.actor,
            "matched": self.matched,
            "occurred_at": self.occurred_at,
            "query_fingerprint": self.query_fingerprint,
            "recall_id": self.recall_id,
            "version_ids": list(self.version_ids),
        }
