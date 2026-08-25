"""Asking the knowledge base a question, and getting the same answer twice.

Retrieval here is **exact and structural**. A :class:`KnowledgeFilter` names
values a stored version must literally carry; a :class:`KnowledgeQuery` adds an
ordering the caller states and a window they state; a :class:`KnowledgeResult`
reports what matched and how many matched before the window was applied.

**There is no relevance anywhere in this file**, and that is §8 and §21 of the
contract rather than an oversight. Nothing scores a match. Nothing weighs one
field against another. Nothing sorts by how well a record fitted the question.
:class:`~aqrp.knowledge.enums.SortField` has nine members and every one of them is
a field the record actually carries, so a caller who wants an order says which
order they want. A store that returned "the best matches first" would be making a
judgement about what the researcher meant, and doing it invisibly.

**Matching is unambiguous by construction.**

*An empty field is not a constraint.* A filter that names no types matches every
type. This is stated rather than inferred: the alternative - an empty tuple
matching nothing - would make a partially built filter silently return an empty
result, which is the failure mode hardest to notice.

*Fields are combined with AND, values within a field with OR.* A filter naming two
types and one tag matches a version of either type that carries that tag. There is
no way to express OR *between* fields, deliberately: it would need a query
algebra, and a caller who needs one runs two queries and unions the results
themselves, where the union is visible.

*Tags come in two flavours because both are needed and they are not the same
question.* ``tags_any`` matches a version carrying at least one; ``tags_all``
matches one carrying every one. Naming them separately is what stops the store
guessing which the caller meant.

*Text matching is four literal comparisons.* Equal, starts-with, ends-with,
contains, with case sensitivity stated. No stemming, no tokenising, no synonyms,
no edit distance, no embedding, no similarity.

**Ordering is total.** Every sort ends with a tie-break on the version identifier,
so two processes asked the same question of the same store return the same list in
the same order - not merely the same set. A listing whose order depends on
insertion is a listing two people cannot compare, and comparing listings is most of
what an audit does.

**A query has a fingerprint.** Two structurally identical questions fingerprint
identically, which is what lets a result be cached against the question that
produced it and what lets a report record which question it asked.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.knowledge.enums import (
    KnowledgeQuality,
    KnowledgeStatus,
    KnowledgeType,
    ProvenanceOrigin,
    RelationKind,
    SortDirection,
    SortField,
    TextMatch,
)
from aqrp.knowledge.errors import KnowledgeQueryError
from aqrp.knowledge.guard import check_ordering_is_declared
from aqrp.knowledge.identity import KNOWLEDGE_ENGINE_VERSION
from aqrp.knowledge.serialization import stamp, timestamp_to_text
from aqrp.utils.hashing import canonical_json, hash_value

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from aqrp.knowledge.item import KnowledgeVersion

__all__ = [
    "KnowledgeFilter",
    "KnowledgeQuery",
    "KnowledgeResult",
    "RelationCriterion",
    "TextCriterion",
    "apply_order",
    "latest_by_item",
]


@dataclass(frozen=True, slots=True, kw_only=True)
class TextCriterion:
    """One literal comparison against a stored string.

    Attributes:
        term: What to look for. Required.
        match: Which of the four comparisons to make.
        case_sensitive: Whether case matters. ``False`` by default, because a
            researcher searching for "eurusd" means the same thing as one searching
            for "EURUSD"; case folding is applied to both sides equally, which is
            the only normalisation this module performs anywhere.
        fields: Which parts of a version to look in - any of ``label``,
            ``summary``, ``detail`` and ``content``. Stated rather than assumed: a
            search that silently included the content of every stored item would
            return matches a caller did not ask for and could not explain.

    Raises:
        KnowledgeQueryError: If the term is blank or a field name is not one of the
            four.

    Example:
        >>> criterion = TextCriterion(term="EURUSD", match=TextMatch.CONTAINS)
        >>> criterion.matches_text("mean reversion in eurusd")
        True
        >>> TextCriterion(term="EURUSD", case_sensitive=True).matches_text("eurusd")
        False
    """

    term: str
    match: TextMatch = TextMatch.CONTAINS
    case_sensitive: bool = False
    fields: tuple[str, ...] = ("label", "summary")

    #: The parts of a version a text criterion may look in.
    SEARCHABLE_FIELDS = ("content", "detail", "label", "summary")

    def __post_init__(self) -> None:
        """Refuse a criterion that cannot be evaluated.

        Raises:
            KnowledgeQueryError: If the term is blank or a field is unknown.
        """
        if not self.term.strip():
            message = "a text criterion needs a term; an empty one matches everything or nothing"
            raise KnowledgeQueryError(message, context={"match": self.match.value})
        unknown = sorted(set(self.fields) - set(TextCriterion.SEARCHABLE_FIELDS))
        if unknown:
            message = "a text criterion names a field a knowledge version does not carry"
            raise KnowledgeQueryError(
                message,
                context={"unknown": unknown, "searchable": list(TextCriterion.SEARCHABLE_FIELDS)},
            )

    def matches_text(self, value: str) -> bool:
        """Return whether one string satisfies this criterion.

        Args:
            value: The stored text.

        Returns:
            Whether the literal comparison holds, after case folding when the
            criterion is case-insensitive.
        """
        if self.case_sensitive:
            return self.match.compare(value, self.term)
        return self.match.compare(value.casefold(), self.term.casefold())

    def matches(self, version: KnowledgeVersion) -> bool:
        """Return whether any of the named fields of a version satisfies this.

        Args:
            version: The stored statement.

        Returns:
            Whether at least one named field matches. ``content`` is compared
            against its canonical JSON text, which is a literal comparison over a
            deterministic rendering rather than an interpretation of the structure.
        """
        haystacks: list[str] = []
        for name in self.fields:
            if name == "label":
                haystacks.append(version.item.label)
            elif name == "summary":
                haystacks.append(version.summary)
            elif name == "detail":
                haystacks.extend(entry.detail for entry in version.evidence)
            else:
                haystacks.append(canonical_json(dict(version.content)))
        return any(self.matches_text(text) for text in haystacks)

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical form."""
        return {
            "term": self.term,
            "match": self.match.value,
            "case_sensitive": self.case_sensitive,
            "fields": list(self.fields),
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class RelationCriterion:
    """A requirement that a version stand in a stated relation to a stated node.

    Attributes:
        kind: Which relation.
        counterpart_id: The node at the other end.
        incoming: Whether the edge runs towards the version rather than away from
            it.

    Example:
        >>> criterion = RelationCriterion(kind=RelationKind.SUPPORTS, counterpart_id="kv-a")
        >>> criterion.counterpart_id
        'kv-a'
    """

    kind: RelationKind
    counterpart_id: str
    incoming: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical form."""
        return {
            "kind": self.kind.value,
            "counterpart_id": self.counterpart_id,
            "incoming": self.incoming,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class KnowledgeFilter:
    """Everything a stored version must literally carry to match.

    Every field defaults to empty, and **an empty field is not a constraint**. The
    fields combine with AND; values within one field combine with OR.

    Attributes:
        item_ids: Match only these logical items.
        version_ids: Match only these statements.
        knowledge_types: Match only these kinds.
        statuses: Match only these statuses.
        qualities: Match only these validity labels.
        origins: Match only these provenance origins.
        tags_any: Match a version carrying at least one of these tags.
        tags_all: Match a version carrying every one of these tags.
        categories: Match a version whose item is filed under any of these.
        authors: Match only these authors.
        source_ids: Match a version whose provenance names any of these sources.
        artifact_ids: Match a version whose provenance names any of these
            artefacts.
        dataset_ids: Match a version whose provenance names any of these datasets.
        experiment_ids: Match a version whose provenance names any of these
            experiments.
        run_ids: Match a version whose provenance names any of these runs.
        model_ids: Match a version whose provenance names any of these models.
        evidence_ids: Match a version citing any of these pieces of evidence.
        revisions: Match only these revision ordinals.
        created_from: Match a version written at or after this instant.
        created_to: Match a version written at or before this instant.
        text: A literal text comparison, where the caller asked for one.
        relation: A structural requirement about the relation graph. Evaluated by
            the store, which is the only thing holding the graph.

    Raises:
        KnowledgeQueryError: If the date range ends before it begins.

    Example:
        >>> from aqrp.knowledge.enums import KnowledgeType
        >>> selector = KnowledgeFilter(
        ...     knowledge_types=(KnowledgeType.RESULT,), tags_all=("negative",)
        ... )
        >>> selector.is_empty
        False
        >>> KnowledgeFilter().is_empty
        True
    """

    item_ids: tuple[str, ...] = ()
    version_ids: tuple[str, ...] = ()
    knowledge_types: tuple[KnowledgeType, ...] = ()
    statuses: tuple[KnowledgeStatus, ...] = ()
    qualities: tuple[KnowledgeQuality, ...] = ()
    origins: tuple[ProvenanceOrigin, ...] = ()
    tags_any: tuple[str, ...] = ()
    tags_all: tuple[str, ...] = ()
    categories: tuple[str, ...] = ()
    authors: tuple[str, ...] = ()
    source_ids: tuple[str, ...] = ()
    artifact_ids: tuple[str, ...] = ()
    dataset_ids: tuple[str, ...] = ()
    experiment_ids: tuple[str, ...] = ()
    run_ids: tuple[str, ...] = ()
    model_ids: tuple[str, ...] = ()
    evidence_ids: tuple[str, ...] = ()
    revisions: tuple[int, ...] = ()
    created_from: datetime | None = None
    created_to: datetime | None = None
    text: TextCriterion | None = None
    relation: RelationCriterion | None = None

    def __post_init__(self) -> None:
        """Refuse a date range that cannot contain anything.

        Raises:
            KnowledgeQueryError: If the range ends before it begins.
        """
        if (
            self.created_from is not None
            and self.created_to is not None
            and self.created_to < self.created_from
        ):
            message = "a date range that ends before it begins can never match"
            raise KnowledgeQueryError(
                message,
                context={
                    "created_from": timestamp_to_text(self.created_from),
                    "created_to": timestamp_to_text(self.created_to),
                },
            )

    @property
    def is_empty(self) -> bool:
        """Return whether this filter constrains nothing.

        Returns:
            Whether every field is empty, in which case the filter matches every
            stored version.
        """
        return not any(self.to_dict().values())

    def matches(self, version: KnowledgeVersion) -> bool:
        """Return whether one stored version satisfies every stated constraint.

        The relation criterion is **not** evaluated here: this record has no view
        of the relation graph, and a match function that quietly ignored a stated
        constraint would be the most misleading thing in the module. The store
        applies it, and :attr:`needs_graph` says so.

        Args:
            version: The stored statement.

        Returns:
            Whether every non-empty field is satisfied.
        """
        return (
            self._matches_identity(version)
            and self._matches_labels(version)
            and self._matches_provenance(version)
            and self._matches_window(version)
            and (self.text is None or self.text.matches(version))
        )

    def _matches_identity(self, version: KnowledgeVersion) -> bool:
        """Return whether the identity and vocabulary constraints hold.

        Args:
            version: The stored statement.

        Returns:
            Whether they hold.
        """
        return (
            _in(version.item_id, self.item_ids)
            and _in(version.version_id, self.version_ids)
            and _in(version.item.knowledge_type, self.knowledge_types)
            and _in(version.status, self.statuses)
            and _in(version.quality, self.qualities)
            and _in(version.revision, self.revisions)
            and _in(version.author, self.authors)
        )

    def _matches_labels(self, version: KnowledgeVersion) -> bool:
        """Return whether the tag and category constraints hold.

        Args:
            version: The stored statement.

        Returns:
            Whether they hold.
        """
        tags = set(version.tags)
        if self.tags_any and not tags & set(self.tags_any):
            return False
        if self.tags_all and not set(self.tags_all) <= tags:
            return False
        return not (self.categories and not set(self.categories) & set(version.item.categories))

    def _matches_provenance(self, version: KnowledgeVersion) -> bool:
        """Return whether the provenance constraints hold.

        Args:
            version: The stored statement.

        Returns:
            Whether they hold.
        """
        provenance = version.provenance
        if not _in(provenance.origin, self.origins):
            return False
        if self.source_ids and not set(self.source_ids) & set(provenance.source_ids):
            return False
        if self.artifact_ids and not set(self.artifact_ids) & set(provenance.artifact_ids):
            return False
        if self.evidence_ids and not set(self.evidence_ids) & set(version.evidence_ids):
            return False
        return (
            _in(provenance.dataset_id, self.dataset_ids)
            and _in(provenance.experiment_id, self.experiment_ids)
            and _in(provenance.run_id, self.run_ids)
            and _in(provenance.model_id, self.model_ids)
        )

    def _matches_window(self, version: KnowledgeVersion) -> bool:
        """Return whether the date window holds.

        Args:
            version: The stored statement.

        Returns:
            Whether it holds. The window is applied to ``created_at``, which is
            metadata: it is the one place in the module where a clock reading
            affects an answer, and it does so only because §8 asks for a date range
            filter where a caller explicitly supplies one.
        """
        if self.created_from is not None and version.created_at < self.created_from:
            return False
        return not (self.created_to is not None and version.created_at > self.created_to)

    @property
    def needs_graph(self) -> bool:
        """Return whether answering this filter requires the relation graph.

        Returns:
            Whether a relation criterion was stated.
        """
        return self.relation is not None

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical form, with empty fields omitted.

        Returns:
            Only the constraints actually stated, so that the fingerprint of a
            filter does not change when a field is added to this class.
        """
        payload: dict[str, Any] = {
            "item_ids": list(self.item_ids),
            "version_ids": list(self.version_ids),
            "knowledge_types": [value.value for value in self.knowledge_types],
            "statuses": [value.value for value in self.statuses],
            "qualities": [value.value for value in self.qualities],
            "origins": [value.value for value in self.origins],
            "tags_any": list(self.tags_any),
            "tags_all": list(self.tags_all),
            "categories": list(self.categories),
            "authors": list(self.authors),
            "source_ids": list(self.source_ids),
            "artifact_ids": list(self.artifact_ids),
            "dataset_ids": list(self.dataset_ids),
            "experiment_ids": list(self.experiment_ids),
            "run_ids": list(self.run_ids),
            "model_ids": list(self.model_ids),
            "evidence_ids": list(self.evidence_ids),
            "revisions": list(self.revisions),
            "created_from": (
                timestamp_to_text(self.created_from) if self.created_from is not None else ""
            ),
            "created_to": (
                timestamp_to_text(self.created_to) if self.created_to is not None else ""
            ),
            "text": self.text.to_dict() if self.text is not None else {},
            "relation": self.relation.to_dict() if self.relation is not None else {},
        }
        return {key: value for key, value in payload.items() if value}

    def fingerprint(self) -> str:
        """Return a digest of the stated constraints.

        Returns:
            The digest. Two structurally identical filters fingerprint identically
            whatever order their fields were built in.
        """
        return hash_value({"engine": KNOWLEDGE_ENGINE_VERSION, "filter": self.to_dict()})


@dataclass(frozen=True, slots=True, kw_only=True)
class KnowledgeQuery:
    """A filter, an explicit ordering and an explicit window.

    Attributes:
        selector: What must match.
        order_by: The fields to sort on, in priority order. Defaults to item then
            revision, which reads as "each claim's history, oldest statement
            first" - the ordering a person almost always wants and the one they
            would otherwise have to remember to ask for.
        direction: Which way the sort runs. One direction for all fields, because
            per-field directions are the beginning of a query algebra and a caller
            who needs one can sort the returned tuple themselves.
        limit: How many to return; ``None`` returns everything.
        offset: How many to skip first.
        latest_only: Keep only the highest revision of each item. Applied *after*
            the filter and *before* the window, which is stated because the other
            orders give different answers.

    Raises:
        KnowledgeQueryError: If the limit or offset is negative, or no ordering is
            given.

    Example:
        >>> query = KnowledgeQuery(selector=KnowledgeFilter(), limit=10)
        >>> query.order_by
        (<SortField.ITEM_ID: 'item_id'>, <SortField.REVISION: 'revision'>)
        >>> repeat = KnowledgeQuery(selector=KnowledgeFilter(), limit=10)
        >>> query.fingerprint() == repeat.fingerprint()
        True
    """

    selector: KnowledgeFilter = field(default_factory=KnowledgeFilter)
    order_by: tuple[SortField, ...] = (SortField.ITEM_ID, SortField.REVISION)
    direction: SortDirection = SortDirection.ASCENDING
    limit: int | None = None
    offset: int = 0
    latest_only: bool = False

    def __post_init__(self) -> None:
        """Refuse a query that cannot be answered as asked.

        Raises:
            KnowledgeQueryError: If the window is negative or no ordering is given.
            ForbiddenCapabilityError: If the ordering names anything that is not a
                declared sort field - the check that stops a relevance score
                arriving as a string.
        """
        if self.limit is not None and self.limit < 0:
            message = "a query limit counts results and cannot be negative"
            raise KnowledgeQueryError(message, context={"limit": self.limit})
        if self.offset < 0:
            message = "a query offset counts results and cannot be negative"
            raise KnowledgeQueryError(message, context={"offset": self.offset})
        if not self.order_by:
            message = (
                "a query states its ordering; an unordered result is one two "
                "readers cannot compare, and this module never picks an order for you"
            )
            raise KnowledgeQueryError(message, context={"known": [f.value for f in SortField]})
        check_ordering_is_declared(self.order_by)

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical form."""
        return stamp(
            {
                "selector": self.selector.to_dict(),
                "order_by": [value.value for value in self.order_by],
                "direction": self.direction.value,
                "limit": self.limit,
                "offset": self.offset,
                "latest_only": self.latest_only,
            }
        )

    def fingerprint(self) -> str:
        """Return a digest of the whole question.

        Returns:
            The digest. It is what a cache keys on and what a report records, so
            that "which question produced this table?" has an answer.
        """
        return hash_value({"engine": KNOWLEDGE_ENGINE_VERSION, "query": self.to_dict()})


@dataclass(frozen=True, slots=True, kw_only=True)
class KnowledgeResult:
    """What a query returned, and what it would have returned without the window.

    Attributes:
        versions: The matching statements, in the order the query asked for.
        matched: How many matched the filter before the limit and offset were
            applied. Reported separately because a caller who asked for ten and got
            ten needs to know whether there were eleven or eleven thousand, and a
            result that hid that would make a partial view look complete.
        query_fingerprint: The digest of the question that produced this.

    Example:
        >>> empty = KnowledgeResult(versions=(), matched=0, query_fingerprint="f")
        >>> empty.is_truncated
        False
        >>> len(empty)
        0
    """

    versions: tuple[KnowledgeVersion, ...]
    matched: int
    query_fingerprint: str

    def __len__(self) -> int:
        """Return how many statements were returned."""
        return len(self.versions)

    def __iter__(self) -> Any:
        """Iterate the returned statements, in the query's order."""
        return iter(self.versions)

    @property
    def is_truncated(self) -> bool:
        """Return whether the window hid some matches.

        Returns:
            Whether fewer statements were returned than matched.
        """
        return len(self.versions) < self.matched

    @property
    def version_ids(self) -> tuple[str, ...]:
        """Return the returned identifiers, in the query's order.

        Returns:
            The ``kv-`` identifiers. Not sorted: the order is the query's, and
            re-sorting here would discard the thing the caller asked for.
        """
        return tuple(version.version_id for version in self.versions)

    def describe(self) -> dict[str, Any]:
        """Return the result as a JSON-ready mapping."""
        return stamp(
            {
                "matched": self.matched,
                "returned": len(self.versions),
                "is_truncated": self.is_truncated,
                "query_fingerprint": self.query_fingerprint,
                "versions": [version.describe() for version in self.versions],
            }
        )


def _in(value: Any, allowed: Sequence[Any]) -> bool:
    """Return whether a value satisfies a possibly-empty constraint.

    Args:
        value: The stored value.
        allowed: The permitted values; empty means unconstrained.

    Returns:
        ``True`` when nothing was stated, otherwise whether the value is among the
        stated ones. Written once because "empty means unconstrained" is the rule
        the whole filter rests on, and an inconsistent implementation of it in one
        field would be almost impossible to notice.
    """
    return not allowed or value in allowed


def _sort_key(version: KnowledgeVersion, fields: Sequence[SortField]) -> tuple[Any, ...]:
    """Return the tuple a version sorts on.

    Args:
        version: The stored statement.
        fields: The sort fields, in priority order.

    Returns:
        The key, ending with the version identifier so that the ordering is total.
        Every element is a value the record carries; none is computed from the
        query, which is what keeps this from being a relevance score.
    """
    readings: dict[SortField, Any] = {
        SortField.ITEM_ID: version.item_id,
        SortField.VERSION_ID: version.version_id,
        SortField.REVISION: version.revision,
        SortField.CREATED_AT: version.created_at,
        SortField.LABEL: version.item.normalised_label,
        SortField.KNOWLEDGE_TYPE: version.item.knowledge_type.value,
        SortField.STATUS: version.status.value,
        SortField.QUALITY: version.quality.value,
        SortField.CONTENT_FINGERPRINT: version.content_fingerprint,
    }
    return (*(readings[name] for name in fields), version.version_id)


def apply_order(
    versions: Sequence[KnowledgeVersion],
    *,
    order_by: Sequence[SortField],
    direction: SortDirection = SortDirection.ASCENDING,
) -> tuple[KnowledgeVersion, ...]:
    """Return statements in the order a caller asked for.

    Args:
        versions: The statements to order.
        order_by: The fields, in priority order.
        direction: Which way the sort runs.

    Returns:
        The ordered statements. The sort is total - every key ends with the version
        identifier - so the result is fully determined by the input and the stated
        order, and two processes return the same list rather than the same set.

    Raises:
        KnowledgeQueryError: If no ordering is given.

    Example:
        >>> from aqrp.knowledge.enums import KnowledgeType
        >>> from aqrp.knowledge.item import KnowledgeItem, KnowledgeVersion
        >>> item = KnowledgeItem(knowledge_type=KnowledgeType.FACT, label="a fact")
        >>> first = KnowledgeVersion(item=item, content={"n": 1})
        >>> second = first.revise(content={"n": 2})
        >>> ordered = apply_order([second, first], order_by=[SortField.REVISION])
        >>> [version.revision for version in ordered]
        [0, 1]
    """
    if not order_by:
        message = "an ordering names at least one field"
        raise KnowledgeQueryError(message, context={"known": [f.value for f in SortField]})
    return tuple(
        sorted(
            versions,
            key=lambda version: _sort_key(version, order_by),
            reverse=direction is SortDirection.DESCENDING,
        )
    )


def latest_by_item(versions: Sequence[KnowledgeVersion]) -> tuple[KnowledgeVersion, ...]:
    """Return the highest revision of each item, in item-identifier order.

    Args:
        versions: The statements to reduce.

    Returns:
        One statement per item. Ties on the revision ordinal - which two callers
        can produce independently, since the ordinal is declared - are broken on
        the version identifier, so the answer does not depend on which of the two
        was stored first.

    Example:
        >>> from aqrp.knowledge.enums import KnowledgeType
        >>> from aqrp.knowledge.item import KnowledgeItem, KnowledgeVersion
        >>> item = KnowledgeItem(knowledge_type=KnowledgeType.FACT, label="a fact")
        >>> first = KnowledgeVersion(item=item, content={"n": 1})
        >>> second = first.revise(content={"n": 2})
        >>> [version.revision for version in latest_by_item([first, second])]
        [1]
    """
    newest: dict[str, KnowledgeVersion] = {}
    for version in versions:
        held = newest.get(version.item_id)
        candidate = (version.revision, version.version_id)
        if held is None or candidate > (held.revision, held.version_id):
            newest[version.item_id] = version
    return tuple(newest[item_id] for item_id in sorted(newest))
