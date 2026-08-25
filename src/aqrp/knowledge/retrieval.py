"""The named lookups §14 asks for, each one exact and each one ordered.

§14 lists nine retrieval entry points and then states the property that matters:
**retrieval must be deterministic, and equal inputs must produce equal ordering.**
It then forbids, by name, relevance ranking, a "best match", semantic similarity,
embeddings, a vector database and learned retrieval.

Module 025 already answers that with :class:`~aqrp.knowledge.query.KnowledgeQuery`
- twenty-two filter fields, a total order with a version-identifier tie-break on
every sort, and a fingerprint over the whole question. What it does not have is
the nine names, and a caller who wants "every version citing this source" has to
know which of the twenty-two fields to reach for. These functions are that
shorthand and nothing more: each builds a :class:`KnowledgeQuery`, hands it to the
store, and returns what comes back.

**They add no ordering of their own.** Every one takes ``order_by`` and
``direction`` and defaults them to :data:`DEFAULT_ORDER` - item, then revision,
then the identifier tie-break the query layer appends. A default that varied by
function would be a ranking chosen by whoever wrote the function, which is the
thing §14 forbids, and it would be invisible at the call site.

**They are functions rather than store methods on purpose.** Adding nine methods
to the :class:`~aqrp.knowledge.store.KnowledgeStore` protocol would break every
implementation of it, including the two Module 025 shipped, and §25 forbids
changing completed behaviour. A free function that takes a store composes with any
implementation and changes none.

Two of the nine do work the query layer cannot express, and both read structured
content rather than a filter field: :func:`find_by_subject` matches a claim's
subject, and :func:`find_by_validity` matches a validity interval. Both are exact
comparisons over values the record carries - a string equality and an interval
containment - and neither is a similarity test.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from aqrp.knowledge.claim import CLAIM_CONTENT_KEY
from aqrp.knowledge.enums import (
    ClaimState,
    KnowledgeStatus,
    KnowledgeType,
    SortDirection,
    SortField,
)
from aqrp.knowledge.query import KnowledgeFilter, KnowledgeQuery, RelationCriterion, apply_order
from aqrp.knowledge.validity import TemporalValidity

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from aqrp.knowledge.enums import RelationKind
    from aqrp.knowledge.item import KnowledgeItem, KnowledgeVersion
    from aqrp.knowledge.snapshot import KnowledgeSnapshot
    from aqrp.knowledge.store import KnowledgeStore

__all__ = [
    "DEFAULT_ORDER",
    "find_by_kind",
    "find_by_relation",
    "find_by_source",
    "find_by_state",
    "find_by_status",
    "find_by_subject",
    "find_by_validity",
    "get",
    "get_version",
    "retrieve_snapshot",
]

#: The ordering every lookup here uses unless the caller states another. Item
#: first, then revision, which puts an item's history in order within a listing of
#: many items. The query layer appends the version identifier, so the order is
#: total whatever a caller asks for.
DEFAULT_ORDER: Final[tuple[SortField, ...]] = (SortField.ITEM_ID, SortField.REVISION)


def get(store: KnowledgeStore, item_id: str) -> KnowledgeItem:
    """Return one knowledge item by identifier.

    Args:
        store: The store to read.
        item_id: The ``ki-`` identifier.

    Returns:
        The item.

    Raises:
        KnowledgeNotFoundError: If the store does not hold it. Raised rather than
            returning ``None``: a caller asking for a specific identifier has one
            in hand, and a silent ``None`` turns a dangling reference into an
            attribute error somewhere else.

    Example:
        >>> from aqrp.knowledge.enums import KnowledgeType
        >>> from aqrp.knowledge.item import KnowledgeItem
        >>> from aqrp.knowledge.store import InMemoryKnowledgeStore
        >>> store = InMemoryKnowledgeStore()
        >>> held = store.put_item(KnowledgeItem(knowledge_type=KnowledgeType.FACT, label="a fact"))
        >>> get(store, held.item_id) == held
        True
    """
    return store.get_item(item_id)


def get_version(store: KnowledgeStore, version_id: str) -> KnowledgeVersion:
    """Return one stored statement by identifier.

    Args:
        store: The store to read.
        version_id: The ``kv-`` identifier.

    Returns:
        The version, exactly as it was written. Immutable, so what comes back is
        what a reader three years ago would have seen.

    Raises:
        KnowledgeNotFoundError: If the store does not hold it.
    """
    return store.get_version(version_id)


def find_by_kind(
    store: KnowledgeStore,
    *kinds: KnowledgeType,
    latest_only: bool = False,
    order_by: Sequence[SortField] = DEFAULT_ORDER,
    direction: SortDirection = SortDirection.ASCENDING,
) -> tuple[KnowledgeVersion, ...]:
    """Return every statement of one or more knowledge kinds.

    Args:
        store: The store to read.
        *kinds: The kinds to match. None given matches every kind.
        latest_only: Return only the highest revision of each item.
        order_by: The sort fields, in priority order.
        direction: Which way the sort runs.

    Returns:
        The matching statements, in the stated order.

    Example:
        >>> from aqrp.knowledge.enums import KnowledgeType
        >>> from aqrp.knowledge.item import KnowledgeItem, KnowledgeVersion
        >>> from aqrp.knowledge.store import InMemoryKnowledgeStore
        >>> store = InMemoryKnowledgeStore()
        >>> item = KnowledgeItem(knowledge_type=KnowledgeType.RESULT, label="no edge")
        >>> _ = store.put_version(KnowledgeVersion(item=item, content={}))
        >>> len(find_by_kind(store, KnowledgeType.RESULT))
        1
        >>> len(find_by_kind(store, KnowledgeType.DEFINITION))
        0
    """
    return _run(
        store,
        KnowledgeFilter(knowledge_types=tuple(kinds)),
        latest_only=latest_only,
        order_by=order_by,
        direction=direction,
    )


def find_by_source(
    store: KnowledgeStore,
    *source_ids: str,
    latest_only: bool = False,
    order_by: Sequence[SortField] = DEFAULT_ORDER,
    direction: SortDirection = SortDirection.ASCENDING,
) -> tuple[KnowledgeVersion, ...]:
    """Return every statement whose provenance names one of these sources.

    Args:
        store: The store to read.
        *source_ids: The ``ks-`` identifiers to match. None given matches
            everything, which is the query layer's "empty means unconstrained"
            rule rather than a special case here.
        latest_only: Return only the highest revision of each item.
        order_by: The sort fields, in priority order.
        direction: Which way the sort runs.

    Returns:
        The matching statements, in the stated order.
    """
    return _run(
        store,
        KnowledgeFilter(source_ids=tuple(source_ids)),
        latest_only=latest_only,
        order_by=order_by,
        direction=direction,
    )


def find_by_status(
    store: KnowledgeStore,
    *statuses: KnowledgeStatus,
    latest_only: bool = False,
    order_by: Sequence[SortField] = DEFAULT_ORDER,
    direction: SortDirection = SortDirection.ASCENDING,
) -> tuple[KnowledgeVersion, ...]:
    """Return every statement in one or more version lifecycle states.

    The *version* lifecycle - draft, active, superseded, retracted, archived.
    A claim's own state is :func:`find_by_state`, and the two are different
    questions: a version can be ``ACTIVE`` while the claim it carries is
    ``CONTESTED``.

    Args:
        store: The store to read.
        *statuses: The statuses to match.
        latest_only: Return only the highest revision of each item.
        order_by: The sort fields, in priority order.
        direction: Which way the sort runs.

    Returns:
        The matching statements, in the stated order.
    """
    return _run(
        store,
        KnowledgeFilter(statuses=tuple(statuses)),
        latest_only=latest_only,
        order_by=order_by,
        direction=direction,
    )


def find_by_relation(
    store: KnowledgeStore,
    kind: RelationKind,
    counterpart_id: str,
    *,
    incoming: bool = False,
    latest_only: bool = False,
    order_by: Sequence[SortField] = DEFAULT_ORDER,
    direction: SortDirection = SortDirection.ASCENDING,
) -> tuple[KnowledgeVersion, ...]:
    """Return every statement joined to one node by one kind of edge.

    Args:
        store: The store to read.
        kind: The relation kind.
        counterpart_id: The node at the other end.
        incoming: Follow edges *into* the counterpart rather than out of it.
        latest_only: Return only the highest revision of each item.
        order_by: The sort fields, in priority order.
        direction: Which way the sort runs.

    Returns:
        The matching statements, in the stated order. Only edges somebody recorded
        are followed; nothing here infers an edge from content.
    """
    return _run(
        store,
        KnowledgeFilter(
            relation=RelationCriterion(kind=kind, counterpart_id=counterpart_id, incoming=incoming)
        ),
        latest_only=latest_only,
        order_by=order_by,
        direction=direction,
    )


def find_by_subject(
    store: KnowledgeStore,
    *subjects: str,
    case_sensitive: bool = True,
    latest_only: bool = False,
    order_by: Sequence[SortField] = DEFAULT_ORDER,
    direction: SortDirection = SortDirection.ASCENDING,
) -> tuple[KnowledgeVersion, ...]:
    """Return every statement whose structured subject is one of these.

    Reads the ``subject`` field of a stored
    :class:`~aqrp.knowledge.claim.KnowledgeClaim` or statement shape. An **exact
    string comparison**, optionally case-folded, over a value the record carries -
    not a text search, not a prefix match and not a similarity test. A version
    whose content carries no subject never matches, rather than matching weakly.

    Args:
        store: The store to read.
        *subjects: The subjects to match. None given returns nothing, because
            "every subject" is :func:`find_by_kind` with no kinds and asking for
            no subject in particular here is almost always a bug.
        case_sensitive: Compare exactly when ``True``; case-fold both sides when
            ``False``.
        latest_only: Return only the highest revision of each item.
        order_by: The sort fields, in priority order.
        direction: Which way the sort runs.

    Returns:
        The matching statements, in the stated order.

    Example:
        >>> from aqrp.knowledge.claim import KnowledgeClaim
        >>> from aqrp.knowledge.enums import KnowledgeType
        >>> from aqrp.knowledge.store import InMemoryKnowledgeStore
        >>> store = InMemoryKnowledgeStore()
        >>> claim = KnowledgeClaim(
        ...     subject="ema-cross",
        ...     predicate="outperforms",
        ...     statement="s",
        ...     knowledge_type=KnowledgeType.RESULT,
        ... )
        >>> _ = store.put_version(claim.as_version())
        >>> len(find_by_subject(store, "ema-cross"))
        1
        >>> len(find_by_subject(store, "EMA-CROSS"))
        0
        >>> len(find_by_subject(store, "EMA-CROSS", case_sensitive=False))
        1
    """
    if not subjects:
        return ()
    wanted = {subject if case_sensitive else subject.casefold() for subject in subjects}
    matched = [
        version
        for version in _all(store, latest_only=latest_only)
        if _subject_matches(version, wanted, case_sensitive=case_sensitive)
    ]
    return apply_order(matched, order_by=tuple(order_by), direction=direction)


def find_by_state(
    store: KnowledgeStore,
    *states: ClaimState,
    latest_only: bool = False,
    order_by: Sequence[SortField] = DEFAULT_ORDER,
    direction: SortDirection = SortDirection.ASCENDING,
) -> tuple[KnowledgeVersion, ...]:
    """Return every statement carrying a claim in one of these states.

    The *claim's* state - proposed, supported, contested, refuted, superseded,
    retracted - as an author recorded it. Distinct from :func:`find_by_status`,
    which is the version lifecycle.

    Args:
        store: The store to read.
        *states: The claim states to match. None given returns nothing.
        latest_only: Return only the highest revision of each item.
        order_by: The sort fields, in priority order.
        direction: Which way the sort runs.

    Returns:
        The matching statements, in the stated order. Versions carrying no claim
        never match.
    """
    if not states:
        return ()
    wanted = {state.value for state in states}
    matched = [
        version
        for version in _all(store, latest_only=latest_only)
        if str(_claim_field(version, "state")) in wanted
    ]
    return apply_order(matched, order_by=tuple(order_by), direction=direction)


def find_by_validity(
    store: KnowledgeStore,
    moment: datetime,
    *,
    require_stated: bool = False,
    latest_only: bool = False,
    order_by: Sequence[SortField] = DEFAULT_ORDER,
    direction: SortDirection = SortDirection.ASCENDING,
) -> tuple[KnowledgeVersion, ...]:
    """Return every statement asserted to hold at an instant.

    Args:
        store: The store to read.
        moment: The instant to test. The caller's, always: no clock is read here,
            so the same question asked twice gets the same answer.
        require_stated: When ``True``, a statement that declares no validity
            interval does not match. The default is ``False``, which matches the
            reading in :meth:`~aqrp.knowledge.validity.TemporalValidity.covers` -
            an unstated bound is unbounded, not absent. Both readings are
            defensible and the caller picks, because the archive guessing which
            one a caller meant is how a claim silently acquires an expiry date.
        latest_only: Return only the highest revision of each item.
        order_by: The sort fields, in priority order.
        direction: Which way the sort runs.

    Returns:
        The matching statements, in the stated order.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.knowledge.claim import KnowledgeClaim
        >>> from aqrp.knowledge.enums import KnowledgeType
        >>> from aqrp.knowledge.store import InMemoryKnowledgeStore
        >>> from aqrp.knowledge.validity import TemporalValidity
        >>> store = InMemoryKnowledgeStore()
        >>> claim = KnowledgeClaim(
        ...     subject="s",
        ...     predicate="p",
        ...     statement="st",
        ...     knowledge_type=KnowledgeType.RESULT,
        ...     validity=TemporalValidity(
        ...         valid_from=datetime(2018, 1, 1, tzinfo=UTC),
        ...         valid_until=datetime(2021, 1, 1, tzinfo=UTC),
        ...     ),
        ... )
        >>> _ = store.put_version(claim.as_version())
        >>> len(find_by_validity(store, datetime(2019, 6, 1, tzinfo=UTC)))
        1
        >>> len(find_by_validity(store, datetime(2022, 6, 1, tzinfo=UTC)))
        0
    """
    matched = [
        version
        for version in _all(store, latest_only=latest_only)
        if _covers(version, moment, require_stated=require_stated)
    ]
    return apply_order(matched, order_by=tuple(order_by), direction=direction)


def retrieve_snapshot(
    snapshot: KnowledgeSnapshot,
    *,
    order_by: Sequence[SortField] = DEFAULT_ORDER,
    direction: SortDirection = SortDirection.ASCENDING,
) -> tuple[KnowledgeVersion, ...]:
    """Return the statements a snapshot holds, verified and ordered.

    Args:
        snapshot: The captured state.
        order_by: The sort fields, in priority order.
        direction: Which way the sort runs.

    Returns:
        Exactly the versions the snapshot names, in the stated order.

    Raises:
        SnapshotError: If the snapshot's declared identifiers, documents or
            digests disagree with one another. Verified before anything is
            returned, because a snapshot whose contents drifted from its
            fingerprint is precisely the thing reproducibility rests on not
            happening, and reading it quietly would hide that.

    Example:
        >>> from aqrp.knowledge.enums import KnowledgeType
        >>> from aqrp.knowledge.item import KnowledgeItem, KnowledgeVersion
        >>> from aqrp.knowledge.store import InMemoryKnowledgeStore
        >>> store = InMemoryKnowledgeStore()
        >>> item = KnowledgeItem(knowledge_type=KnowledgeType.FACT, label="a fact")
        >>> _ = store.put_version(KnowledgeVersion(item=item, content={"n": 1}))
        >>> len(retrieve_snapshot(store.snapshot()))
        1
    """
    return apply_order(snapshot.verify().versions(), order_by=tuple(order_by), direction=direction)


def _run(
    store: KnowledgeStore,
    selector: KnowledgeFilter,
    *,
    latest_only: bool,
    order_by: Sequence[SortField],
    direction: SortDirection,
) -> tuple[KnowledgeVersion, ...]:
    """Build and run one query, with the caller's ordering.

    Args:
        store: The store to read.
        selector: The filter.
        latest_only: Whether to reduce to the highest revision of each item.
        order_by: The sort fields.
        direction: The sort direction.

    Returns:
        The matching statements.
    """
    return store.query(
        KnowledgeQuery(
            selector=selector,
            order_by=tuple(order_by),
            direction=direction,
            latest_only=latest_only,
        )
    ).versions


def _all(store: KnowledgeStore, *, latest_only: bool) -> tuple[KnowledgeVersion, ...]:
    """Return every statement in a store, unfiltered.

    Args:
        store: The store to read.
        latest_only: Whether to reduce to the highest revision of each item.

    Returns:
        The statements. Used by the two lookups that read structured content,
        which the filter layer cannot express.
    """
    return _run(
        store,
        KnowledgeFilter(),
        latest_only=latest_only,
        order_by=DEFAULT_ORDER,
        direction=SortDirection.ASCENDING,
    )


def _claim_field(version: KnowledgeVersion, key: str) -> Any:
    """Return one field of a stored claim, or ``None``.

    Args:
        version: The statement.
        key: The field name inside the claim payload.

    Returns:
        The value, or ``None`` when the version carries no claim or no such field.
    """
    payload = version.content.get(CLAIM_CONTENT_KEY)
    if not isinstance(payload, dict):
        return None
    return payload.get(key)


def _subject_matches(version: KnowledgeVersion, wanted: set[str], *, case_sensitive: bool) -> bool:
    """Return whether a statement's subject is one the caller asked for.

    Args:
        version: The statement.
        wanted: The subjects, already case-folded when the comparison is not
            case-sensitive.
        case_sensitive: How to compare.

    Returns:
        Whether any subject-bearing field in the content matches exactly. Looks at
        a claim's ``subject`` and at the statement shapes' ``subject`` and
        ``term``, which are the three fields in this package that mean "what this
        is about".
    """
    for payload in version.content.values():
        if not isinstance(payload, dict):
            continue
        for key in ("subject", "term"):
            value = payload.get(key)
            if not isinstance(value, str):
                continue
            candidate = value if case_sensitive else value.casefold()
            if candidate in wanted:
                return True
    return False


def _covers(version: KnowledgeVersion, moment: datetime, *, require_stated: bool) -> bool:
    """Return whether a statement is asserted to hold at an instant.

    Args:
        version: The statement.
        moment: The instant.
        require_stated: Whether an unstated interval disqualifies the statement.

    Returns:
        Whether any validity interval in the content covers the instant. A
        version carrying none is matched unless ``require_stated`` says otherwise.
    """
    windows = [
        TemporalValidity.from_dict(payload["validity"])
        for payload in version.content.values()
        if isinstance(payload, dict) and isinstance(payload.get("validity"), dict)
    ]
    stated = [window for window in windows if window.is_stated]
    if not stated:
        return not require_stated
    return any(window.covers(moment) for window in stated)
