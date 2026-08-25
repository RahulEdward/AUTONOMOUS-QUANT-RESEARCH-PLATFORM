"""Asking the store what it holds, in terms of what the records actually carry.

§15 of this module's contract lists what retrieval must support - type, scope,
episode, source, provenance, status, priority, tags, related identity, an explicit
time range, exact text - and then lists what it must never be:

    no semantic ranking, no embeddings, no vector databases, no LLM retrieval, no
    learned relevance, no automatic "most useful memory" scoring, no invented
    relevance score

Everything here is shaped by the second list. :class:`MemoryFilter` names values a
stored version must **literally carry**. :class:`MemoryQuery` adds an ordering and
a window the caller states. :class:`MemoryResult` reports what matched and how many
matched before the window was applied.

**There is no relevance anywhere.** :class:`~aqrp.memory.enums.MemorySortField` has
thirteen members and every one is a field the record carries;
:func:`~aqrp.memory.guard.check_ordering_is_declared` refuses an ordering that
arrives as a free-form string, which is the only way a computed one could get in.

**Matching rules, stated once so they are not guessed at:**

* An empty field is **not** a constraint. A filter naming no types matches every
  type.
* Fields combine with **AND**; values within a field combine with **OR**.
* ``tags_any`` and ``tags_all`` are separate fields, because they are different
  questions and the store must not guess which the caller meant.
* Text comparison is one of four literal ones, with case sensitivity stated. No
  stemming, tokenising, synonyms, edit distance, embeddings or similarity.
* **Scope matching does not walk upward unless asked.** ``scope`` alone matches
  memories in exactly that scope; ``include_ancestors`` widens it to the scopes
  that enclose it, and ``include_descendants`` narrows it to the ones inside it.
  Both are the caller's word, both appear in the query fingerprint, and both are
  recorded in an assembled context's selection policy - which is what §5's "a
  memory belonging to one experiment must not silently become global memory"
  requires in the one place it could otherwise be violated by accident.

**Ordering is total.** Every sort key ends with a tie-break on the version
identifier, so two processes asked the same question of the same store return the
same list - not merely the same set. A listing whose order depends on insertion is
a listing two people cannot compare, and comparing listings is most of what an
audit does.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.memory.enums import (
    MemoryGrounding,
    MemoryPriority,
    MemorySortField,
    MemoryStatus,
    MemoryType,
    ProvenanceOrigin,
    ReferenceRole,
    SortDirection,
    TextMatch,
)
from aqrp.memory.errors import MemoryQueryError
from aqrp.memory.guard import check_ordering_is_declared
from aqrp.memory.serialization import sorted_tuple
from aqrp.utils.hashing import canonical_json, hash_value

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from datetime import datetime

    from aqrp.memory.item import MemoryVersion
    from aqrp.memory.scope import MemoryScope

__all__ = [
    "MemoryFilter",
    "MemoryQuery",
    "MemoryResult",
    "ReferenceCriterion",
    "TextCriterion",
    "apply_order",
    "latest_by_item",
]

#: The fields :class:`TextCriterion` can compare against, and what each reads.
#: A closed list, because a text search over an arbitrary attribute name would be
#: a search over whatever the caller happened to spell - including one that does
#: not exist, which would match nothing and look like an empty store.
_TEXT_FIELDS: tuple[str, ...] = ("label", "summary", "content", "stated_confidence", "tags")


@dataclass(frozen=True, slots=True, kw_only=True)
class TextCriterion:
    """A literal comparison against text a version carries.

    Attributes:
        term: What to look for. Compared as written.
        match: Which of the four literal comparisons to use.
        case_sensitive: Whether case matters. Stated rather than assumed, because
            the two answers give different result sets and neither is obviously
            right.
        fields: Which stored text to compare against. Any of ``label``,
            ``summary``, ``content``, ``stated_confidence`` and ``tags``.
            ``content`` compares against the canonical JSON of the content, which
            is the honest thing to compare when the content is structured: it finds
            a string wherever it sits in the mapping, and it never pretends to
            understand what the mapping means.

    Raises:
        MemoryQueryError: If the term is empty or a field is not one of the five.

    Example:
        >>> criterion = TextCriterion(term="embargo", fields=("label",))
        >>> criterion.matches_text("Embargo length matters")
        True
        >>> TextCriterion(term="embargo", case_sensitive=True).matches_text("Embargo")
        False
    """

    term: str
    match: TextMatch = TextMatch.CONTAINS
    case_sensitive: bool = False
    fields: tuple[str, ...] = ("label", "summary")

    def __post_init__(self) -> None:
        """Refuse a text criterion that cannot be answered.

        Raises:
            MemoryQueryError: If the term is blank, or a named field is not one
                this module can compare. An empty term matches everything under
                ``CONTAINS`` and nothing under ``EXACT``, and a caller who wrote
                one meant neither.
        """
        if not self.term.strip():
            message = "a text criterion states a term; an empty one is not a question"
            raise MemoryQueryError(message, context={"term": self.term})
        unknown = sorted(set(self.fields) - set(_TEXT_FIELDS))
        if unknown:
            message = "a text criterion names fields the record carries"
            raise MemoryQueryError(
                message, context={"unknown": unknown, "known": list(_TEXT_FIELDS)}
            )
        if not self.fields:
            message = "a text criterion names at least one field to compare"
            raise MemoryQueryError(message, context={"term": self.term})

    def matches_text(self, value: str) -> bool:
        """Return whether one stored string matches this criterion.

        Args:
            value: The stored text.

        Returns:
            Whether the literal comparison holds, with case folded first when the
            criterion is case-insensitive.
        """
        haystack = value if self.case_sensitive else value.casefold()
        needle = self.term if self.case_sensitive else self.term.casefold()
        return self.match.compare(haystack, needle)

    def matches(self, version: MemoryVersion) -> bool:
        """Return whether any named field of a version matches.

        Args:
            version: The stored recording.

        Returns:
            Whether the term is found in any of the named fields. Fields combine
            with **OR**: a criterion naming ``label`` and ``summary`` asks whether
            either one matches, which is what a person searching means.
        """
        for name in self.fields:
            if name == "label" and self.matches_text(version.item.label):
                return True
            if name == "summary" and self.matches_text(version.summary):
                return True
            if name == "stated_confidence" and self.matches_text(version.stated_confidence):
                return True
            if name == "content" and self.matches_text(canonical_json(dict(version.content))):
                return True
            if name == "tags" and any(self.matches_text(tag) for tag in version.tags):
                return True
        return False

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical form, for the query fingerprint."""
        return {
            "term": self.term,
            "match": self.match.value,
            "case_sensitive": self.case_sensitive,
            "fields": list(self.fields),
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class ReferenceCriterion:
    """A requirement that a version stand in a stated relation to a stated thing.

    §15 asks for retrieval by *related identity*, and this is it: "every memory
    derived from ``mv-7``", "every memory that corrects ``mv-3``", "every memory
    about ``ds-1``".

    Attributes:
        role: The relation the version must carry.
        target_id: What it must point at.

    Raises:
        MemoryQueryError: If the target is not named.

    Example:
        >>> criterion = ReferenceCriterion(role=ReferenceRole.DERIVED_FROM, target_id="mv-7")
        >>> criterion.target_id
        'mv-7'
    """

    role: ReferenceRole
    target_id: str

    def __post_init__(self) -> None:
        """Refuse a criterion that points at nothing.

        Raises:
            MemoryQueryError: If the target is blank.
        """
        if not self.target_id.strip():
            message = "a reference criterion names what the memory must point at"
            raise MemoryQueryError(message, context={"role": self.role.value})

    def matches(self, version: MemoryVersion) -> bool:
        """Return whether a version carries the stated reference.

        Args:
            version: The stored recording.

        Returns:
            Whether it holds a reference with this role and target. Enumeration of
            what somebody recorded; nothing here looks for a link nobody drew.
        """
        return self.target_id in version.targets(self.role)

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical form, for the query fingerprint."""
        return {"role": self.role.value, "target_id": self.target_id}


@dataclass(frozen=True, slots=True, kw_only=True)
class MemoryFilter:
    """What a stored recording must literally carry to match.

    Every field is a value the record holds. There is no field meaning "similar
    to", "about", "roughly" or "most relevant", because there is no such value on
    a record and computing one would be the ranking §15 forbids.

    Attributes:
        item_ids: Logical memories to match.
        version_ids: Recordings to match.
        memory_types: Kinds of memory.
        groundings: How the platform came to hold them.
        statuses: Where the recordings stand.
        priorities: Declared handling priorities.
        origins: Provenance origins.
        scope: The scope to match. On its own it matches that scope exactly.
        include_ancestors: Whether to also match memories in the scopes that
            *enclose* ``scope``. The caller's word, never taken on their behalf -
            see the module docstring and §5.
        include_descendants: Whether to also match memories in the scopes *inside*
            ``scope``.
        episode_ids: Episodes to match.
        tags_any: Match a recording carrying at least one of these tags.
        tags_all: Match a recording carrying all of these tags. Separate from
            ``tags_any`` because they are different questions.
        authors: Who recorded it.
        source_ids: Source identifiers on the provenance.
        source_reference_ids: The opaque identifiers those sources name - a dataset,
            a run, an experiment.
        derived_from: Memories the recording names as sources.
        session_ids: Sessions named on the provenance.
        run_ids: Runs named on the provenance.
        revisions: Exact revision ordinals.
        sequences: Exact declared recency ordinals.
        created_from: Earliest ``created_at``, inclusive.
        created_to: Latest ``created_at``, inclusive.
        text: A literal text comparison.
        reference: A required relation to a stated thing.

    Raises:
        MemoryQueryError: If the time range ends before it begins.

    Example:
        >>> selector = MemoryFilter(memory_types=(MemoryType.LESSON,))
        >>> selector.is_empty
        False
        >>> MemoryFilter().is_empty
        True
    """

    item_ids: tuple[str, ...] = ()
    version_ids: tuple[str, ...] = ()
    memory_types: tuple[MemoryType, ...] = ()
    groundings: tuple[MemoryGrounding, ...] = ()
    statuses: tuple[MemoryStatus, ...] = ()
    priorities: tuple[MemoryPriority, ...] = ()
    origins: tuple[ProvenanceOrigin, ...] = ()
    scope: MemoryScope | None = None
    include_ancestors: bool = False
    include_descendants: bool = False
    episode_ids: tuple[str, ...] = ()
    tags_any: tuple[str, ...] = ()
    tags_all: tuple[str, ...] = ()
    authors: tuple[str, ...] = ()
    source_ids: tuple[str, ...] = ()
    source_reference_ids: tuple[str, ...] = ()
    derived_from: tuple[str, ...] = ()
    session_ids: tuple[str, ...] = ()
    run_ids: tuple[str, ...] = ()
    revisions: tuple[int, ...] = ()
    sequences: tuple[int, ...] = ()
    created_from: datetime | None = None
    created_to: datetime | None = None
    text: TextCriterion | None = None
    reference: ReferenceCriterion | None = None

    def __post_init__(self) -> None:
        """Refuse a filter that cannot be answered.

        Raises:
            MemoryQueryError: If the time range ends before it begins, or
                ``include_ancestors`` or ``include_descendants`` is asked for with
                no scope to widen or narrow. The second is refused rather than
                ignored: a caller who asked to look upward and got exactly the same
                result would have no way to tell.
        """
        if (
            self.created_from is not None
            and self.created_to is not None
            and self.created_to < self.created_from
        ):
            message = "a time range ends after it begins"
            raise MemoryQueryError(
                message,
                context={
                    "created_from": self.created_from.isoformat(),
                    "created_to": self.created_to.isoformat(),
                },
            )
        if (self.include_ancestors or self.include_descendants) and self.scope is None:
            message = "widening a scope needs a scope to widen"
            raise MemoryQueryError(
                message,
                context={
                    "include_ancestors": self.include_ancestors,
                    "include_descendants": self.include_descendants,
                },
            )

    @property
    def is_empty(self) -> bool:
        """Return whether this filter constrains nothing.

        Returns:
            Whether every field is unset. An empty filter matches everything, which
            is a legitimate question - "what does the store hold?" - and worth being
            able to detect, because the index cannot narrow it and should not try.
        """
        return not any(
            (
                self.item_ids,
                self.version_ids,
                self.memory_types,
                self.groundings,
                self.statuses,
                self.priorities,
                self.origins,
                self.scope is not None,
                self.episode_ids,
                self.tags_any,
                self.tags_all,
                self.authors,
                self.source_ids,
                self.source_reference_ids,
                self.derived_from,
                self.session_ids,
                self.run_ids,
                self.revisions,
                self.sequences,
                self.created_from is not None,
                self.created_to is not None,
                self.text is not None,
                self.reference is not None,
            )
        )

    def matches(self, version: MemoryVersion) -> bool:
        """Return whether one recording satisfies every constraint.

        Args:
            version: The stored recording.

        Returns:
            Whether it matches. Fields combine with AND and values within a field
            with OR, and an unset field constrains nothing.

        Example:
            >>> from aqrp.memory.item import MemoryItem, MemoryVersion
            >>> item = MemoryItem(memory_type=MemoryType.LESSON, label="costs dominate")
            >>> version = MemoryVersion(item=item, tags=("fx", "costs"))
            >>> MemoryFilter(tags_all=("fx", "costs")).matches(version)
            True
            >>> MemoryFilter(tags_all=("fx", "equities")).matches(version)
            False
        """
        return (
            self._matches_identity(version)
            and self._matches_vocabulary(version)
            and self._matches_scope(version)
            and self._matches_labels(version)
            and self._matches_provenance(version)
            and self._matches_window(version)
            and (self.text is None or self.text.matches(version))
            and (self.reference is None or self.reference.matches(version))
        )

    def _matches_identity(self, version: MemoryVersion) -> bool:
        """Return whether the identity constraints hold.

        Args:
            version: The stored recording.

        Returns:
            Whether the identifiers, revisions and sequences match.
        """
        return (
            _in(version.item_id, self.item_ids)
            and _in(version.version_id, self.version_ids)
            and _in(version.revision, self.revisions)
            and _in(version.sequence, self.sequences)
            and _in(version.episode_id, self.episode_ids)
        )

    def _matches_vocabulary(self, version: MemoryVersion) -> bool:
        """Return whether the closed-vocabulary constraints hold.

        Args:
            version: The stored recording.

        Returns:
            Whether the type, grounding, status, priority and origin match.
        """
        return (
            _in(version.memory_type, self.memory_types)
            and _in(version.grounding, self.groundings)
            and _in(version.status, self.statuses)
            and _in(version.priority, self.priorities)
            and _in(version.provenance.origin, self.origins)
        )

    def _matches_scope(self, version: MemoryVersion) -> bool:
        """Return whether the scope constraint holds.

        Args:
            version: The stored recording.

        Returns:
            Whether the memory is in the named scope, or - only when the caller
            asked - in a scope that encloses it or one inside it. **The default is
            exact.** §5 requires a memory recorded inside an experiment not to
            become global memory, and a lookup that walked upward on its own would
            do exactly that, invisibly, on every query.
        """
        if self.scope is None:
            return True
        if version.scope == self.scope:
            return True
        if self.include_descendants and self.scope.contains(version.scope):
            return True
        return bool(self.include_ancestors and version.scope.contains(self.scope))

    def _matches_labels(self, version: MemoryVersion) -> bool:
        """Return whether the tag and author constraints hold.

        Args:
            version: The stored recording.

        Returns:
            Whether the tags and author match.
        """
        held = set(version.tags)
        if self.tags_any and not held & set(self.tags_any):
            return False
        if self.tags_all and not set(self.tags_all) <= held:
            return False
        return _in(version.author, self.authors)

    def _matches_provenance(self, version: MemoryVersion) -> bool:
        """Return whether the provenance constraints hold.

        Args:
            version: The stored recording.

        Returns:
            Whether the sources, derivations, session and run match.
        """
        provenance = version.provenance
        if self.source_ids and not set(self.source_ids) & set(provenance.source_ids):
            return False
        if self.source_reference_ids and not set(self.source_reference_ids) & set(
            provenance.source_reference_ids
        ):
            return False
        if self.derived_from and not set(self.derived_from) & set(version.derived_from_ids):
            return False
        return _in(provenance.session_id, self.session_ids) and _in(provenance.run_id, self.run_ids)

    def _matches_window(self, version: MemoryVersion) -> bool:
        """Return whether the recording falls in the stated time range.

        Args:
            version: The stored recording.

        Returns:
            Whether ``created_at`` is inside the range, inclusive at both ends. The
            one place a timestamp is read for anything other than display - and the
            caller stated the range, which is what §15 means by an *explicit* time
            range.
        """
        if self.created_from is not None and version.created_at < self.created_from:
            return False
        return not (self.created_to is not None and version.created_at > self.created_to)

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical form, for the query fingerprint."""
        return {
            "item_ids": sorted(self.item_ids),
            "version_ids": sorted(self.version_ids),
            "memory_types": sorted(member.value for member in self.memory_types),
            "groundings": sorted(member.value for member in self.groundings),
            "statuses": sorted(member.value for member in self.statuses),
            "priorities": sorted(member.value for member in self.priorities),
            "origins": sorted(member.value for member in self.origins),
            "scope": self.scope.path if self.scope is not None else None,
            "include_ancestors": self.include_ancestors,
            "include_descendants": self.include_descendants,
            "episode_ids": sorted(self.episode_ids),
            "tags_any": sorted(self.tags_any),
            "tags_all": sorted(self.tags_all),
            "authors": sorted(self.authors),
            "source_ids": sorted(self.source_ids),
            "source_reference_ids": sorted(self.source_reference_ids),
            "derived_from": sorted(self.derived_from),
            "session_ids": sorted(self.session_ids),
            "run_ids": sorted(self.run_ids),
            "revisions": sorted(self.revisions),
            "sequences": sorted(self.sequences),
            "created_from": (
                self.created_from.isoformat() if self.created_from is not None else None
            ),
            "created_to": self.created_to.isoformat() if self.created_to is not None else None,
            "text": self.text.to_dict() if self.text is not None else None,
            "reference": self.reference.to_dict() if self.reference is not None else None,
        }

    @property
    def fingerprint(self) -> str:
        """Return the digest of this filter."""
        return hash_value(self.to_dict())


@dataclass(frozen=True, slots=True, kw_only=True)
class MemoryQuery:
    """One question, with the ordering and window the caller stated.

    Attributes:
        selector: What must match.
        order_by: How to order the result. Defaults to item then revision, which is
            a stable structural order and **not** a claim about importance. Every
            member must be a :class:`~aqrp.memory.enums.MemorySortField`; an
            ordering that arrives as a free-form string is refused by
            :func:`~aqrp.memory.guard.check_ordering_is_declared`.
        direction: Which way the ordering runs.
        limit: How many to return, or ``None`` for all.
        offset: How many to skip.
        latest_only: Whether to keep only the highest revision of each memory.

    Raises:
        MemoryQueryError: If the limit or offset is negative.
        ForbiddenCapabilityError: If the ordering is not made of declared fields.

    Example:
        >>> query = MemoryQuery(
        ...     selector=MemoryFilter(memory_types=(MemoryType.FAILURE,)),
        ...     order_by=(MemorySortField.SEQUENCE,),
        ... )
        >>> query.fingerprint == MemoryQuery(
        ...     selector=MemoryFilter(memory_types=(MemoryType.FAILURE,)),
        ...     order_by=(MemorySortField.SEQUENCE,),
        ... ).fingerprint
        True
    """

    selector: MemoryFilter = field(default_factory=MemoryFilter)
    order_by: tuple[MemorySortField, ...] = (MemorySortField.ITEM_ID, MemorySortField.REVISION)
    direction: SortDirection = SortDirection.ASCENDING
    limit: int | None = None
    offset: int = 0
    latest_only: bool = False

    def __post_init__(self) -> None:
        """Refuse a query that cannot be answered as asked.

        Raises:
            MemoryQueryError: If the limit or offset is negative.
            ForbiddenCapabilityError: If the ordering names anything that is not a
                declared field.
        """
        object.__setattr__(self, "order_by", check_ordering_is_declared(self.order_by))
        if self.limit is not None and self.limit < 0:
            message = "a query limit counts upward from zero"
            raise MemoryQueryError(message, context={"limit": self.limit})
        if self.offset < 0:
            message = "a query offset counts upward from zero"
            raise MemoryQueryError(message, context={"offset": self.offset})

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical form, for the fingerprint and for the record of a context."""
        return {
            "selector": self.selector.to_dict(),
            "order_by": [member.value for member in self.order_by],
            "direction": self.direction.value,
            "limit": self.limit,
            "offset": self.offset,
            "latest_only": self.latest_only,
        }

    @property
    def fingerprint(self) -> str:
        """Return the digest of the whole question.

        Returns:
            The digest. The cache key, and the value an assembled context records as
            its selection policy - which is what lets a reader ask whether two
            decisions were taken on the same view of the store.
        """
        return hash_value(self.to_dict())


@dataclass(frozen=True, slots=True, kw_only=True)
class MemoryResult:
    """What a question returned, and how much it left behind.

    Attributes:
        versions: The recordings, in the query's own order.
        matched: How many matched **before** the window was applied. Reported
            because a result of ten from forty matches is a different object from a
            result of ten from ten, and a caller that could not tell would be acting
            on a slice it did not know was a slice.
        query_fingerprint: The question that produced it.

    Example:
        >>> result = MemoryResult(versions=(), matched=0, query_fingerprint="q")
        >>> len(result), result.is_truncated
        (0, False)
    """

    versions: tuple[MemoryVersion, ...]
    matched: int
    query_fingerprint: str

    def __len__(self) -> int:
        """Return how many recordings were returned."""
        return len(self.versions)

    def __iter__(self) -> Iterator[MemoryVersion]:
        """Iterate the recordings in the query's order."""
        return iter(self.versions)

    @property
    def is_truncated(self) -> bool:
        """Return whether the window left something out."""
        return len(self.versions) < self.matched

    @property
    def version_ids(self) -> tuple[str, ...]:
        """Return the identifiers, in the query's order."""
        return tuple(version.version_id for version in self.versions)

    @property
    def item_ids(self) -> tuple[str, ...]:
        """Return the logical memories represented, sorted and distinct."""
        return sorted_tuple(version.item_id for version in self.versions)

    def describe(self) -> dict[str, Any]:
        """Return the result as a JSON-ready mapping."""
        return {
            "returned": len(self.versions),
            "matched": self.matched,
            "is_truncated": self.is_truncated,
            "query_fingerprint": self.query_fingerprint,
            "version_ids": list(self.version_ids),
        }


def _in(value: Any, allowed: Sequence[Any]) -> bool:
    """Return whether a value satisfies a constraint that may be unset.

    Args:
        value: The stored value.
        allowed: The permitted values, empty for "no constraint".

    Returns:
        ``True`` when the constraint is unset, otherwise whether the value is
        among the permitted ones. An empty field is not a constraint, which is
        stated once here rather than at each of the fifteen call sites.
    """
    return not allowed or value in allowed


def _sort_key(version: MemoryVersion, fields: Sequence[MemorySortField]) -> tuple[Any, ...]:
    """Return the ordering key for one recording.

    Args:
        version: The stored recording.
        fields: The declared ordering.

    Returns:
        The key, always ending with the version identifier so the ordering is
        total. Two recordings equal on every declared field are still ordered, and
        ordered the same way by every process that asks.
    """
    readings: dict[MemorySortField, Any] = {
        MemorySortField.ITEM_ID: version.item_id,
        MemorySortField.VERSION_ID: version.version_id,
        MemorySortField.REVISION: version.revision,
        MemorySortField.SEQUENCE: version.sequence,
        MemorySortField.CREATED_AT: version.created_at,
        MemorySortField.LABEL: version.item.label,
        MemorySortField.MEMORY_TYPE: version.memory_type.value,
        MemorySortField.GROUNDING: version.grounding.value,
        MemorySortField.STATUS: version.status.value,
        MemorySortField.PRIORITY: version.priority.rank,
        MemorySortField.SCOPE_PATH: version.scope.path,
        MemorySortField.EPISODE_ID: version.episode_id,
        MemorySortField.CONTENT_FINGERPRINT: version.content_fingerprint,
    }
    return (*(readings[member] for member in fields), version.version_id)


def apply_order(
    versions: Sequence[MemoryVersion],
    *,
    order_by: Sequence[MemorySortField],
    direction: SortDirection = SortDirection.ASCENDING,
) -> tuple[MemoryVersion, ...]:
    """Return recordings in a declared order.

    Args:
        versions: The recordings to order.
        order_by: The declared ordering.
        direction: Which way it runs.

    Returns:
        The ordered recordings. A descending sort is the **exact reverse** of the
        ascending one, tie-break included, so two callers comparing listings compare
        the same list read from two ends.

    Raises:
        ForbiddenCapabilityError: If the ordering is not made of declared fields.

    Example:
        >>> from aqrp.memory.item import MemoryItem, MemoryVersion
        >>> item = MemoryItem(memory_type=MemoryType.WORKING, label="scratch")
        >>> first = MemoryVersion(item=item, sequence=1)
        >>> second = MemoryVersion(item=item, sequence=2)
        >>> ordered = apply_order([second, first], order_by=[MemorySortField.SEQUENCE])
        >>> [version.sequence for version in ordered]
        [1, 2]
    """
    declared = check_ordering_is_declared(order_by)
    ordered = sorted(versions, key=lambda version: _sort_key(version, declared))
    return tuple(reversed(ordered)) if direction is SortDirection.DESCENDING else tuple(ordered)


def latest_by_item(versions: Sequence[MemoryVersion]) -> tuple[MemoryVersion, ...]:
    """Return only the highest revision of each memory.

    Args:
        versions: The recordings to reduce.

    Returns:
        One recording per logical memory, in identifier order. Ties on revision -
        which can happen when two branches were recorded from one parent - are
        broken by version identifier, so the answer is the same on every machine.

    Example:
        >>> from aqrp.memory.item import MemoryItem, MemoryVersion
        >>> item = MemoryItem(memory_type=MemoryType.WORKING, label="scratch")
        >>> first = MemoryVersion(item=item)
        >>> second = first.revise(content={"x": 1}, reason="found something")
        >>> [version.revision for version in latest_by_item([first, second])]
        [1]
    """
    newest: dict[str, MemoryVersion] = {}
    for version in versions:
        held = newest.get(version.item_id)
        if held is None:
            newest[version.item_id] = version
            continue
        if (version.revision, version.version_id) > (held.revision, held.version_id):
            newest[version.item_id] = version
    return tuple(newest[key] for key in sorted(newest))
