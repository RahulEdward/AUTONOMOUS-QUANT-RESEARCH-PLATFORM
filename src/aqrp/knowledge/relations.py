"""How pieces of knowledge stand to one another, stated and never inferred.

:class:`KnowledgeRelation` is one stated edge. :class:`KnowledgeRelationGraph`
holds them and enforces the five refusals §5 of the contract asks for.

**Every edge is recorded by a caller.** Nothing here guesses a relationship from a
shared tag, a similar label, an overlapping fingerprint or the fact that two items
were stored in the same call. A guessed edge is indistinguishable in the graph from
a stated one, and a graph that cannot tell them apart cannot be audited - which is
the whole reason the graph exists. §21 forbids the machinery that would make
guessing possible in the first place: there is no similarity anywhere in this file.

**Five things are refused, and none of them is repaired.**

*A dangling reference.* An edge naming a node the store does not hold. Checked by
:meth:`KnowledgeRelationGraph.validate` against a set of known identifiers, and by
the store on every write.

*A self-reference.* No relation kind means anything read from a node to itself, and
one recorded would corrupt the cycle check for the four kinds that need it.

*A cycle, in the four kinds that must stay acyclic.* ``derived_from``,
``supersedes``, ``depends_on`` and ``produced_by`` each describe a derivation or a
precedence, and a cycle in any of them makes ancestor traversal non-terminating.
The other six may cycle honestly: three claims can each contradict the next, and
that is a fact about the knowledge rather than a defect in the graph.

*A duplicate conflicting edge.* ``supports`` and ``contradicts`` cannot both hold
between one pair, and neither can ``duplicates`` and ``contradicts``. An archive
that accepted both would record a disagreement and its own denial under the same
two identifiers.

*A repeat of an edge already recorded.* Not an error - identity is derived from
the kind and the endpoints, so re-recording the same edge is a no-op returning what
is already there.

**Traversal is deterministic.** Neighbours are visited in identifier order and
results are returned in identifier order, so two processes asked the same question
of the same graph return the same list. Insertion order is never used: it depends
on what a process happened to do first, and a listing that depends on that is a
listing two people cannot compare.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.knowledge.enums import RelationKind
from aqrp.knowledge.errors import KnowledgeSpecError, RelationError
from aqrp.knowledge.identity import canonical_payload, relation_identity
from aqrp.knowledge.serialization import (
    field_mapping,
    field_str,
    read_schema_version,
    require_text,
    sorted_mapping,
    stamp,
)
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping

__all__ = ["KnowledgeRelation", "KnowledgeRelationGraph"]


@dataclass(frozen=True, slots=True, kw_only=True)
class KnowledgeRelation:
    """One stated relationship between two knowledge nodes.

    Attributes:
        kind: How the two stand to one another.
        source_id: The node the edge runs from - a ``kv-`` version identifier, or a
            ``ki-`` item identifier where the relationship holds for the item as a
            whole rather than for one statement of it.
        target_id: The node it runs to.
        detail: Why the relationship holds, in the recording researcher's words.
        author: Who recorded it.
        metadata: Structured metadata. Not in the identity.

    Raises:
        KnowledgeSpecError: If an endpoint is blank or the metadata is not
            canonically serialisable.
        RelationError: If the edge is a self-reference.

    Example:
        >>> edge = KnowledgeRelation(
        ...     kind=RelationKind.CONTRADICTS, source_id="kv-a", target_id="kv-b"
        ... )
        >>> str(edge)
        'kv-a --contradicts--> kv-b'
        >>> mirrored = KnowledgeRelation(
        ...     kind=RelationKind.CONTRADICTS, source_id="kv-b", target_id="kv-a"
        ... )
        >>> edge.relation_id == mirrored.relation_id
        True
    """

    kind: RelationKind
    source_id: str
    target_id: str
    detail: str = ""
    author: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse an edge that names nothing or names one thing twice.

        Raises:
            KnowledgeSpecError: If an endpoint is blank or the metadata is not
                canonically serialisable.
            RelationError: If both endpoints are the same identifier.
        """
        object.__setattr__(
            self,
            "source_id",
            require_text(self.source_id, field="source_id", subject="a knowledge relation"),
        )
        object.__setattr__(
            self,
            "target_id",
            require_text(self.target_id, field="target_id", subject="a knowledge relation"),
        )
        if self.source_id == self.target_id:
            message = (
                "a knowledge node cannot stand in a relation to itself; no kind in "
                "the vocabulary means anything read from a node back to the same node"
            )
            raise RelationError(
                message, context={"node_id": self.source_id, "kind": self.kind.value}
            )
        canonical_payload(dict(self.metadata), field="relation.metadata")

    @property
    def relation_id(self) -> str:
        """Return this edge's deterministic identifier.

        Returns:
            The identifier under the ``kr-`` prefix, over the kind and the
            endpoints. For the three symmetric kinds the endpoints are sorted
            first, so a disagreement recorded from both sides is one edge rather
            than two - which is what stops the base reporting twice as many
            contradictions as it holds.
        """
        return relation_identity(
            kind=self.kind.value,
            source_id=self.source_id,
            target_id=self.target_id,
            symmetric=self.kind.is_symmetric,
        )

    @property
    def endpoints(self) -> tuple[str, str]:
        """Return the two nodes in the order the identity uses.

        Returns:
            The pair, sorted for a symmetric kind and as written otherwise.
        """
        if self.kind.is_symmetric:
            left, right = sorted((self.source_id, self.target_id))
            return (left, right)
        return (self.source_id, self.target_id)

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
        return stamp(
            {
                "kind": self.kind.value,
                "source_id": self.source_id,
                "target_id": self.target_id,
                "detail": self.detail,
                "author": self.author,
                "metadata": sorted_mapping(self.metadata),
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> KnowledgeRelation:
        """Rebuild an edge from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed edge.

        Raises:
            KnowledgeSpecError: If the schema version is unsupported or the kind
                is not a member of the vocabulary.
        """
        read_schema_version(payload, record="relation")
        raw = field_str(payload, "kind")
        try:
            kind = RelationKind(raw)
        except ValueError as exc:
            message = "stored relation kind is not a member of the vocabulary"
            raise KnowledgeSpecError(
                message,
                context={"value": raw, "known": [item.value for item in RelationKind]},
                cause=exc,
            ) from exc
        return cls(
            kind=kind,
            source_id=field_str(payload, "source_id"),
            target_id=field_str(payload, "target_id"),
            detail=field_str(payload, "detail"),
            author=field_str(payload, "author"),
            metadata=field_mapping(payload, "metadata"),
        )

    def describe(self) -> dict[str, Any]:
        """Return the edge as a JSON-ready mapping, identifier included."""
        return {
            **self.to_dict(),
            "relation_id": self.relation_id,
            "is_symmetric": self.kind.is_symmetric,
            "is_acyclic": self.kind.is_acyclic,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.source_id} --{self.kind.value}--> {self.target_id}"


class KnowledgeRelationGraph:
    """The append-only graph of stated relationships.

    Example:
        >>> graph = KnowledgeRelationGraph()
        >>> _ = graph.add(
        ...     KnowledgeRelation(
        ...         kind=RelationKind.DERIVED_FROM, source_id="kv-b", target_id="kv-a"
        ...     )
        ... )
        >>> _ = graph.add(
        ...     KnowledgeRelation(
        ...         kind=RelationKind.DERIVED_FROM, source_id="kv-c", target_id="kv-b"
        ...     )
        ... )
        >>> graph.ancestors("kv-c", RelationKind.DERIVED_FROM)
        ('kv-a', 'kv-b')
        >>> try:
        ...     graph.add(
        ...         KnowledgeRelation(
        ...             kind=RelationKind.DERIVED_FROM, source_id="kv-a", target_id="kv-c"
        ...         )
        ...     )
        ... except RelationError as error:
        ...     print(error.message)
        that edge would create a cycle in a relation kind that must stay acyclic
    """

    __slots__ = ("_by_pair", "_edges", "_incoming", "_outgoing")

    def __init__(self, relations: Iterable[KnowledgeRelation] = ()) -> None:
        """Build a graph, optionally pre-loaded.

        Args:
            relations: Edges to add immediately, in order.

        Raises:
            RelationError: If an edge would create a cycle or contradict one
                already added.
        """
        self._edges: dict[str, KnowledgeRelation] = {}
        self._outgoing: dict[tuple[str, RelationKind], set[str]] = {}
        self._incoming: dict[tuple[str, RelationKind], set[str]] = {}
        self._by_pair: dict[tuple[str, str], set[RelationKind]] = {}
        for relation in relations:
            self.add(relation)

    def __len__(self) -> int:
        """Return how many distinct edges are held."""
        return len(self._edges)

    def __iter__(self) -> Iterator[KnowledgeRelation]:
        """Iterate the edges in identifier order."""
        return iter(self.relations())

    def __contains__(self, relation_id: object) -> bool:
        """Return whether an edge identifier is held."""
        return relation_id in self._edges

    def add(self, relation: KnowledgeRelation) -> KnowledgeRelation:
        """Record a relationship.

        Args:
            relation: The edge to add.

        Returns:
            The stored edge. Adding an edge already held is a no-op returning what
            is there - identity is derived from the kind and the endpoints, so a
            repeat is the same edge by definition.

        Raises:
            RelationError: If the edge contradicts one already recorded between
                the same pair, or would close a cycle in an acyclic kind. The
                offending pair or path is in the context, and nothing is repaired:
                an edge silently dropped is indistinguishable afterwards from one
                nobody drew.
        """
        existing = self._edges.get(relation.relation_id)
        if existing is not None:
            return existing
        self._check_not_contradictory(relation)
        if relation.kind.is_acyclic:
            self._check_no_cycle(relation)
        self._edges[relation.relation_id] = relation
        source, target = relation.endpoints
        self._outgoing.setdefault((source, relation.kind), set()).add(target)
        self._incoming.setdefault((target, relation.kind), set()).add(source)
        self._by_pair.setdefault(self._pair_key(relation), set()).add(relation.kind)
        return relation

    @staticmethod
    def _pair_key(relation: KnowledgeRelation) -> tuple[str, str]:
        """Return the unordered key two endpoints share.

        Args:
            relation: The edge.

        Returns:
            The endpoints, sorted. Unordered on purpose: "A supports B" and "B
            contradicts A" are about the same pair and must be seen as such by the
            incompatibility check.
        """
        left, right = sorted((relation.source_id, relation.target_id))
        return (left, right)

    def _check_not_contradictory(self, relation: KnowledgeRelation) -> None:
        """Refuse an edge whose kind denies one already recorded for the pair.

        Args:
            relation: The candidate edge.

        Raises:
            RelationError: If an incompatible kind is already held.
        """
        held = self._by_pair.get(self._pair_key(relation), set())
        clash = held & relation.kind.incompatible_with
        if clash:
            message = (
                "that edge contradicts a relationship already recorded between "
                "the same pair; the base records a disagreement or its denial, "
                "never both under one pair of identifiers"
            )
            raise RelationError(
                message,
                context={
                    "kind": relation.kind.value,
                    "existing": sorted(item.value for item in clash),
                    "source_id": relation.source_id,
                    "target_id": relation.target_id,
                },
            )

    def _check_no_cycle(self, relation: KnowledgeRelation) -> None:
        """Refuse an edge that would close a loop in an acyclic kind.

        Args:
            relation: The candidate edge.

        Raises:
            RelationError: If the target already reaches the source.
        """
        source, target = relation.endpoints
        if source == target or self._reaches(target, source, relation.kind):
            message = "that edge would create a cycle in a relation kind that must stay acyclic"
            raise RelationError(
                message,
                context={
                    "kind": relation.kind.value,
                    "source_id": relation.source_id,
                    "target_id": relation.target_id,
                },
            )

    def _reaches(self, start: str, goal: str, kind: RelationKind) -> bool:
        """Return whether one node reaches another following one kind of edge.

        Args:
            start: Where to begin.
            goal: What to look for.
            kind: Which edges to follow.

        Returns:
            Whether a path exists. Depth-first over sorted neighbours, so the
            traversal is deterministic even though the answer is a boolean.
        """
        seen: set[str] = set()
        stack = [start]
        while stack:
            node = stack.pop()
            if node == goal:
                return True
            if node in seen:
                continue
            seen.add(node)
            stack.extend(sorted(self._outgoing.get((node, kind), set()), reverse=True))
        return False

    def get(self, relation_id: str) -> KnowledgeRelation | None:
        """Return one edge, or ``None`` when it is not held.

        Args:
            relation_id: The ``kr-`` identifier.

        Returns:
            The edge, or ``None``.
        """
        return self._edges.get(relation_id)

    def relations(
        self,
        *,
        node_id: str | None = None,
        kind: RelationKind | None = None,
    ) -> tuple[KnowledgeRelation, ...]:
        """Return edges, in identifier order.

        Args:
            node_id: Restrict to edges touching one node, in either direction.
            kind: Restrict to one kind.

        Returns:
            The matching edges, sorted by identifier. Never by insertion.
        """
        found = [
            relation
            for relation in self._edges.values()
            if (kind is None or relation.kind is kind)
            and (node_id is None or node_id in (relation.source_id, relation.target_id))
        ]
        return tuple(sorted(found, key=lambda relation: relation.relation_id))

    def neighbours(
        self, node_id: str, kind: RelationKind, *, incoming: bool = False
    ) -> tuple[str, ...]:
        """Return the nodes one step away, in identifier order.

        Args:
            node_id: Where to start.
            kind: Which edges to follow.
            incoming: Follow edges backwards instead of forwards.

        Returns:
            The neighbouring identifiers, sorted.
        """
        table = self._incoming if incoming else self._outgoing
        return tuple(sorted(table.get((node_id, kind), set())))

    def ancestors(self, node_id: str, kind: RelationKind) -> tuple[str, ...]:
        """Return every node reachable by following one kind forwards.

        For ``derived_from``, following forwards from a node reaches everything it
        was derived from - which is what an audit asks for first.

        Args:
            node_id: Where to start.
            kind: Which edges to follow.

        Returns:
            The reachable identifiers, sorted, excluding the starting node.
        """
        return self._walk(node_id, kind, incoming=False)

    def descendants(self, node_id: str, kind: RelationKind) -> tuple[str, ...]:
        """Return every node that reaches this one by following one kind.

        Args:
            node_id: Where to start.
            kind: Which edges to follow.

        Returns:
            The reachable identifiers, sorted, excluding the starting node.
        """
        return self._walk(node_id, kind, incoming=True)

    def _walk(self, node_id: str, kind: RelationKind, *, incoming: bool) -> tuple[str, ...]:
        """Return the transitive closure from one node, deterministically.

        Args:
            node_id: Where to start.
            kind: Which edges to follow.
            incoming: Follow edges backwards instead of forwards.

        Returns:
            The reachable identifiers, sorted, excluding the start.
        """
        table = self._incoming if incoming else self._outgoing
        seen: set[str] = set()
        stack = sorted(table.get((node_id, kind), set()), reverse=True)
        while stack:
            node = stack.pop()
            if node in seen:
                continue
            seen.add(node)
            stack.extend(sorted(table.get((node, kind), set()), reverse=True))
        seen.discard(node_id)
        return tuple(sorted(seen))

    def dangling(self, known_ids: Iterable[str]) -> tuple[KnowledgeRelation, ...]:
        """Return every edge naming a node that is not held.

        Args:
            known_ids: The identifiers that exist - version identifiers, item
                identifiers, or both.

        Returns:
            The offending edges, in identifier order. **Reported, never repaired**:
            §5 forbids silently fixing an invalid relationship, and an edge this
            module deleted on a caller's behalf is a relationship the caller
            recorded and can no longer see.

        Example:
            >>> graph = KnowledgeRelationGraph(
            ...     [
            ...         KnowledgeRelation(
            ...             kind=RelationKind.SUPPORTS, source_id="kv-a", target_id="kv-ghost"
            ...         )
            ...     ]
            ... )
            >>> [edge.target_id for edge in graph.dangling(["kv-a"])]
            ['kv-ghost']
        """
        known = set(known_ids)
        found = [
            relation
            for relation in self._edges.values()
            if relation.source_id not in known or relation.target_id not in known
        ]
        return tuple(sorted(found, key=lambda relation: relation.relation_id))

    def validate(self, known_ids: Iterable[str]) -> tuple[str, ...]:
        """Return a description of every structural problem found.

        Args:
            known_ids: The identifiers that exist.

        Returns:
            One line per problem, sorted. Empty when the graph is sound. A report
            rather than an exception, because a caller deciding what to do about a
            damaged graph needs the whole picture and the first problem found is
            rarely the worst one.
        """
        return tuple(
            sorted(
                f"{relation.relation_id}: names a node that is not held ({relation})"
                for relation in self.dangling(known_ids)
            )
        )

    def to_list(self) -> list[dict[str, Any]]:
        """Return every edge in canonical form, in identifier order."""
        return [relation.to_dict() for relation in self.relations()]

    @classmethod
    def from_list(cls, payload: Iterable[Mapping[str, Any]]) -> KnowledgeRelationGraph:
        """Rebuild a graph from the list :meth:`to_list` produced.

        Args:
            payload: The canonical documents.

        Returns:
            The reconstructed graph.

        Raises:
            RelationError: If the stored edges are not a valid graph. Refused
                rather than partially loaded: half a graph is worse than none,
                because traversal over it returns answers that look complete.
        """
        return cls(KnowledgeRelation.from_dict(entry) for entry in payload)

    def fingerprint(self) -> str:
        """Return a digest over every edge in the graph.

        Returns:
            The digest of the canonical edge list. Order-independent because the
            list is emitted in identifier order, so two graphs built by two
            processes in two orders fingerprint identically.
        """
        return hash_value([relation.relation_id for relation in self.relations()])
