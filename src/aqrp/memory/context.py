"""What was put in front of a decision, and what was kept back.

§16 of this module's contract asks for a deterministic context builder, and then
gives the reason it exists in one sentence:

    This prevents hidden memory from influencing later decisions.

An assembled :class:`MemoryContext` therefore records **what was included, what was
excluded and why, the selection policy, the memory identities and the snapshot
fingerprint**. All five, because a context that recorded only its contents answers
half the question: a reader looking at a decision made three years ago needs to know
not only which memories were in front of it but which ones were not, and whether
that was because they did not match, because they had expired, or because a limit
of ten cut off the eleventh.

**The exclusions are the point.** A context of ten memories assembled from forty
matches is a different object from one assembled from ten matches, and the
difference is invisible unless somebody wrote it down. Every excluded memory carries
an :class:`~aqrp.memory.enums.ExclusionReason` from a closed vocabulary, and every
member of that vocabulary is a structural fact - none of them is "not relevant
enough", because nothing here measures relevance.

**Assembly records a recall.** Building a context is the moment memories start
influencing something, so :func:`assemble_context` asks the store to recall rather
than to browse, and the ledger gains a ``RECALLED`` event per included memory. §17
lists ``RECALLED`` for exactly this.

**The context is a value, and it is fingerprinted.** Two contexts assembled from the
same store under the same policy share an ``mx-`` identifier, which is what makes
"was this decision taken on the context I am looking at?" a comparison rather than
an argument.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.memory.enums import ExclusionReason, MemoryStatus
from aqrp.memory.identity import canonical_payload, context_identity
from aqrp.memory.query import MemoryFilter, MemoryQuery
from aqrp.memory.serialization import sorted_mapping, sorted_tuple, stamp

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from aqrp.memory.episode import MemoryEpisode
    from aqrp.memory.item import MemoryVersion
    from aqrp.memory.store import MemoryStore

__all__ = ["ExcludedMemory", "MemoryContext", "assemble_context"]


@dataclass(frozen=True, slots=True, kw_only=True)
class ExcludedMemory:
    """One memory that could have been included and was not, with the reason.

    Attributes:
        version_id: The recording that was left out.
        item_id: The logical memory it records.
        reason: Why. A member of the closed vocabulary, never free text: a reason
            somebody typed is a reason nobody can group by, and the point of
            recording exclusions is to be able to ask how many were cut by a limit.
        detail: Anything the caller wants to add, in one line.

    Example:
        >>> excluded = ExcludedMemory(
        ...     version_id="mv-1", item_id="mi-1", reason=ExclusionReason.LIMIT_REACHED
        ... )
        >>> excluded.reason.value
        'limit_reached'
    """

    version_id: str
    item_id: str
    reason: ExclusionReason
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical form."""
        return {
            "version_id": self.version_id,
            "item_id": self.item_id,
            "reason": self.reason.value,
            "detail": self.detail,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class MemoryContext:
    """A recorded view of memory, assembled for something to act on.

    Attributes:
        included: The recordings put in front of the decision, in the order the
            selection policy produced.
        excluded: The candidates left out, each with a structural reason.
        selection_policy: The query that produced it, as its canonical form, so a
            reader can see exactly what was asked - including whether the scope was
            widened and what the limit was.
        query_fingerprint: The digest of that query.
        snapshot_fingerprint: The logical fingerprint of the store the context was
            assembled from, so a reader can tell whether the store has changed since.
        episode_id: The episode the context belongs to, where there is one.
        state_version_ids: The recordings among the included ones that describe
            system state, called out separately because "what the system was" and
            "what the programme had learned" are read differently.
        supplied_context: Anything the caller added by hand - a question being
            worked on, an instruction, a constraint. Recorded as part of the context
            so that a reader is not left wondering what else was in the room.
        label: A name for the context, for reports.

    Example:
        >>> context = MemoryContext(
        ...     selection_policy={"selector": {}}, query_fingerprint="q", snapshot_fingerprint="s"
        ... )
        >>> context.context_id.startswith("mx-")
        True
        >>> context.included_count, context.excluded_count
        (0, 0)
    """

    included: tuple[MemoryVersion, ...] = ()
    excluded: tuple[ExcludedMemory, ...] = ()
    selection_policy: Mapping[str, Any] = field(default_factory=dict)
    query_fingerprint: str = ""
    snapshot_fingerprint: str = ""
    episode_id: str = ""
    state_version_ids: tuple[str, ...] = ()
    supplied_context: Mapping[str, Any] = field(default_factory=dict)
    label: str = ""

    def __post_init__(self) -> None:
        """Refuse a context carrying something that cannot be recorded.

        Raises:
            MemorySpecError: If the supplied context is not canonically
                serialisable. It goes into the identity, so it has to be data.
        """
        canonical_payload(dict(self.supplied_context), field="context.supplied")
        object.__setattr__(self, "state_version_ids", sorted_tuple(self.state_version_ids))

    @property
    def included_ids(self) -> tuple[str, ...]:
        """Return the included recordings, in the order they were assembled."""
        return tuple(version.version_id for version in self.included)

    @property
    def included_item_ids(self) -> tuple[str, ...]:
        """Return the logical memories included, sorted and distinct."""
        return sorted_tuple(version.item_id for version in self.included)

    @property
    def excluded_ids(self) -> tuple[str, ...]:
        """Return the excluded recordings, sorted."""
        return sorted_tuple(entry.version_id for entry in self.excluded)

    @property
    def included_count(self) -> int:
        """Return how many recordings were included."""
        return len(self.included)

    @property
    def excluded_count(self) -> int:
        """Return how many candidates were left out."""
        return len(self.excluded)

    def exclusions_by_reason(self) -> dict[str, tuple[str, ...]]:
        """Return the excluded recordings, grouped by why.

        Returns:
            A mapping from reason to the recordings excluded for it, sorted
            throughout. The question this exists to answer is "how much did the
            limit cut?", and a flat list of exclusions cannot answer it.

        Example:
            >>> context = MemoryContext(
            ...     excluded=(
            ...         ExcludedMemory(
            ...             version_id="mv-1",
            ...             item_id="mi-1",
            ...             reason=ExclusionReason.LIMIT_REACHED,
            ...         ),
            ...     )
            ... )
            >>> context.exclusions_by_reason()
            {'limit_reached': ('mv-1',)}
        """
        grouped: dict[str, list[str]] = {}
        for entry in self.excluded:
            grouped.setdefault(entry.reason.value, []).append(entry.version_id)
        return {key: tuple(sorted(grouped[key])) for key in sorted(grouped)}

    @property
    def context_id(self) -> str:
        """Return the identifier of this assembled context.

        Returns:
            The identifier under the ``mx-`` prefix, over what was included, what was
            excluded and why, the selection policy and the store's fingerprint. Two
            assemblies of the same view share it; one taken after the store changed
            does not.
        """
        return context_identity(
            {
                "included": list(self.included_ids),
                "excluded": [entry.to_dict() for entry in self.excluded],
                "selection_policy": dict(self.selection_policy),
                "query": self.query_fingerprint,
                "snapshot": self.snapshot_fingerprint,
                "episode": self.episode_id,
                "state": list(self.state_version_ids),
                "supplied": dict(self.supplied_context),
            }
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical form.

        Returns:
            The document. It carries the **identifiers** of the included memories
            rather than the memories themselves: a context is a record of a
            selection, and embedding the records would make it a second copy of the
            store that could drift from the first.
        """
        return stamp(
            {
                "label": self.label,
                "included": list(self.included_ids),
                "excluded": [entry.to_dict() for entry in self.excluded],
                "selection_policy": dict(self.selection_policy),
                "query_fingerprint": self.query_fingerprint,
                "snapshot_fingerprint": self.snapshot_fingerprint,
                "episode_id": self.episode_id,
                "state_version_ids": list(self.state_version_ids),
                "supplied_context": sorted_mapping(self.supplied_context),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the context as a JSON-ready mapping, counts included."""
        return {
            **self.to_dict(),
            "context_id": self.context_id,
            "included_count": self.included_count,
            "excluded_count": self.excluded_count,
            "exclusions_by_reason": self.exclusions_by_reason(),
        }

    def __len__(self) -> int:
        """Return how many recordings were included."""
        return len(self.included)

    def __str__(self) -> str:
        """Return a compact human rendering."""
        name = self.label or self.context_id
        return f"{name} ({self.included_count} included, {self.excluded_count} excluded)"


def assemble_context(  # noqa: PLR0913 - each argument is one part of a recorded selection
    store: MemoryStore,
    *,
    request: MemoryQuery,
    label: str = "",
    episode: MemoryEpisode | None = None,
    supplied_context: Mapping[str, Any] | None = None,
    exclude_ids: Sequence[str] = (),
    exclude_expired: bool = True,
    exclude_retracted: bool = True,
    recall: bool = True,
    reason: str = "",
) -> MemoryContext:
    """Assemble a context from a store, recording what was left out and why.

    The caller controls the selection entirely: the query says what matches, the
    ordering, and how many. This adds two structural filters that a caller almost
    always wants and would otherwise have to remember - expired and retracted
    memories are left out by default - and **records them as exclusions** rather
    than applying them silently.

    Args:
        store: The store to assemble from.
        request: What to select. Its canonical form becomes the context's selection
            policy, so the scope, the ordering, the limit and whether ancestors were
            included are all visible in the record.
        label: A name for the context.
        episode: The episode the context belongs to, where there is one.
        supplied_context: Anything the caller is adding by hand.
        exclude_ids: Recordings the caller wants left out by name.
        exclude_expired: Leave out memories whose retention policy has been met.
        exclude_retracted: Leave out memories somebody withdrew.
        recall: Record a ``RECALLED`` ledger event per included memory. ``True`` by
            default, because assembling a context is the moment memory starts
            influencing something and §16 exists so that leaves a trace.
        reason: What the memories were recalled for.

    Returns:
        The context, carrying the included memories, every exclusion with its
        reason, the selection policy, the query fingerprint and the store's snapshot
        fingerprint.

    Example:
        >>> from aqrp.memory.enums import MemoryStatus, MemoryType
        >>> from aqrp.memory.item import MemoryItem, MemoryVersion
        >>> from aqrp.memory.query import MemoryQuery
        >>> from aqrp.memory.store import InProcessMemoryStore
        >>> store = InProcessMemoryStore()
        >>> live = store.put_version(
        ...     MemoryVersion(
        ...         item=MemoryItem(memory_type=MemoryType.LESSON, label="costs dominate"),
        ...         status=MemoryStatus.ACTIVE,
        ...     )
        ... )
        >>> withdrawn = store.put_version(
        ...     MemoryVersion(
        ...         item=MemoryItem(memory_type=MemoryType.LESSON, label="costs are trivial"),
        ...         status=MemoryStatus.RETRACTED,
        ...     )
        ... )
        >>> context = assemble_context(
        ...     store, request=MemoryQuery(), label="pre-run brief", reason="starting rr-2"
        ... )
        >>> context.included_ids == (live.version_id,)
        True
        >>> context.exclusions_by_reason()
        {'retracted': (...,)}
        >>> context.snapshot_fingerprint == store.snapshot().fingerprint
        True
    """
    found = store.query(request)
    named = set(exclude_ids)
    included: list[MemoryVersion] = []
    excluded: list[ExcludedMemory] = []
    for version in found.versions:
        left_out = _exclusion_for(
            version,
            named=named,
            exclude_expired=exclude_expired,
            exclude_retracted=exclude_retracted,
        )
        if left_out is None:
            included.append(version)
            continue
        excluded.append(
            ExcludedMemory(version_id=version.version_id, item_id=version.item_id, reason=left_out)
        )
    excluded.extend(_limit_exclusions(found.matched, len(found.versions)))
    if recall and included:
        store.recall(
            _narrowed(request, [version.version_id for version in included]), reason=reason
        )
    return MemoryContext(
        included=tuple(included),
        excluded=tuple(excluded),
        selection_policy=request.to_dict(),
        query_fingerprint=found.query_fingerprint,
        snapshot_fingerprint=store.snapshot().fingerprint,
        episode_id=episode.episode_id if episode is not None else "",
        state_version_ids=tuple(
            version.version_id for version in included if version.memory_type.value == "state"
        ),
        supplied_context=dict(supplied_context or {}),
        label=label,
    )


def _exclusion_for(
    version: MemoryVersion,
    *,
    named: set[str],
    exclude_expired: bool,
    exclude_retracted: bool,
) -> ExclusionReason | None:
    """Return why a matched recording is being left out, or ``None``.

    Args:
        version: The matched recording.
        named: Recordings the caller excluded by name.
        exclude_expired: Whether to leave out expired memories.
        exclude_retracted: Whether to leave out withdrawn ones.

    Returns:
        The reason, or ``None`` when the recording is included.
    """
    if version.version_id in named or version.item_id in named:
        return ExclusionReason.EXPLICITLY_EXCLUDED
    if exclude_expired and version.status is MemoryStatus.EXPIRED:
        return ExclusionReason.EXPIRED
    if exclude_retracted and version.status is MemoryStatus.RETRACTED:
        return ExclusionReason.RETRACTED
    return None


def _limit_exclusions(matched: int, returned: int) -> list[ExcludedMemory]:
    """Return a record of what the query's own window cut off.

    Args:
        matched: How many satisfied the filter.
        returned: How many the window returned.

    Returns:
        A single placeholder entry recording the count, or an empty list. The
        recordings themselves are not named because the query never returned them -
        asking the store for them again would be a second, different question - but
        the *count* is recorded, because a context of ten from forty is a different
        object from one of ten from ten and a reader must be able to tell.
    """
    cut = matched - returned
    if cut <= 0:
        return []
    return [
        ExcludedMemory(
            version_id=f"<{cut} not returned>",
            item_id="",
            reason=ExclusionReason.LIMIT_REACHED,
            detail=f"{cut} further recordings matched and fell outside the stated window",
        )
    ]


def _narrowed(request: MemoryQuery, version_ids: Sequence[str]) -> MemoryQuery:
    """Return a query selecting exactly the recordings a context included.

    Args:
        request: The original question.
        version_ids: What was included.

    Returns:
        A query naming those recordings, used to record the recall. Narrowed rather
        than reusing the original so the ledger gains one ``RECALLED`` event per
        *included* memory rather than one per match - the memories that were
        excluded did not influence anything, and recording them as recalled would
        say they had.
    """
    return MemoryQuery(
        selector=MemoryFilter(version_ids=tuple(version_ids)),
        order_by=request.order_by,
        direction=request.direction,
    )
