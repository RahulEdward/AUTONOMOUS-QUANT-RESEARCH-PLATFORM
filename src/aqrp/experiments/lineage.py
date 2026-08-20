"""What came from what, stated explicitly and never inferred.

Lineage is the edge set of the archive:

.. code-block:: text

    Experiment
        |  produced
        v
    Run
        |  produced
        v
    BacktestResult
        |  measured
        v
    PerformanceResult
        |  perturbed
        v
    RobustnessResult

and, arriving from the side, an ``OptimizationResult`` that a run was created
from - ``searched`` - or that a run produced.

**Every edge is recorded by a caller.** Nothing here guesses a relationship from
a timestamp, a name or a shared fingerprint. A guessed edge is indistinguishable
in the archive from a stated one, and an audit that cannot tell them apart is not
an audit.

**Every edge carries a reason.** Nine of them, closed vocabulary. "A came from B"
without saying *how* is a graph nobody can read three years later.

**The graph is acyclic by construction.** An edge that would close a loop is
refused with the offending path in the exception. This is not tidiness: ancestor
and descendant traversal are the two operations an audit performs first, and a
cycle makes both non-terminating - which is to say, makes the archive unreadable
at exactly the moment somebody looks hard at it.

**Traversal is deterministic.** Neighbours are visited in identifier order and
results are returned in identifier order, so two processes asked the same question
of the same graph return the same list. Insertion order is never used; it depends
on what a process happened to do first.

**Nothing is hidden.** There is no implicit edge, no derived edge and no edge this
module adds on a caller's behalf. What the graph holds is what somebody wrote
down.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.experiments.enums import DerivationReason
from aqrp.experiments.errors import ExperimentSpecError, LineageError
from aqrp.experiments.identity import canonical_payload
from aqrp.experiments.serialization import field_mapping, field_str, sorted_mapping, stamp
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping

__all__ = ["LineageEdge", "LineageGraph"]


@dataclass(frozen=True, slots=True, kw_only=True)
class LineageEdge:
    """One stated derivation.

    Attributes:
        parent_id: What it came from.
        child_id: What was derived.
        reason: How, from the closed vocabulary.
        detail: Free text - which fold, which perturbation, which candidate.
        metadata: Structured metadata about the derivation.

    Raises:
        ExperimentSpecError: If either endpoint is empty, if they are the same
            identifier, or if the metadata is not canonically serialisable.

    Example:
        >>> edge = LineageEdge(parent_id="rn-a", child_id="af-b", reason=DerivationReason.PRODUCED)
        >>> str(edge)
        'rn-a --produced--> af-b'
    """

    parent_id: str
    child_id: str
    reason: DerivationReason
    detail: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Reject a malformed edge where it is built.

        Raises:
            ExperimentSpecError: If an endpoint is empty or the edge is a self-loop.
        """
        if not self.parent_id or not self.child_id:
            message = "a lineage edge needs both endpoints"
            raise ExperimentSpecError(
                message, context={"parent_id": self.parent_id, "child_id": self.child_id}
            )
        if self.parent_id == self.child_id:
            message = "a record cannot be derived from itself"
            raise ExperimentSpecError(message, context={"record_id": self.parent_id})
        canonical_payload(dict(self.metadata), field="edge.metadata")

    def fingerprint(self) -> str:
        """Return the digest of this edge.

        Returns:
            A digest over the two endpoints and the reason. The detail and the
            metadata are excluded: they annotate the relationship, and two archives
            that recorded the same derivation recorded the same derivation.
        """
        return hash_value(
            {"parent": self.parent_id, "child": self.child_id, "reason": self.reason.value}
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
        return {
            "parent_id": self.parent_id,
            "child_id": self.child_id,
            "reason": self.reason.value,
            "detail": self.detail,
            "metadata": sorted_mapping(self.metadata),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> LineageEdge:
        """Rebuild an edge from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed edge.

        Raises:
            ExperimentSpecError: If the reason is not a member of the vocabulary.
        """
        raw = field_str(payload, "reason")
        try:
            reason = DerivationReason(raw)
        except ValueError as exc:
            message = "stored derivation reason is not a member of the vocabulary"
            raise ExperimentSpecError(
                message,
                context={"value": raw, "known": [item.value for item in DerivationReason]},
                cause=exc,
            ) from exc
        return cls(
            parent_id=field_str(payload, "parent_id"),
            child_id=field_str(payload, "child_id"),
            reason=reason,
            detail=field_str(payload, "detail"),
            metadata=field_mapping(payload, "metadata"),
        )

    def describe(self) -> dict[str, Any]:
        """Return the edge as a JSON-ready mapping."""
        return {**self.to_dict(), "fingerprint": self.fingerprint()}

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.parent_id} --{self.reason.value}--> {self.child_id}"


class LineageGraph:
    """The append-only, acyclic derivation graph.

    Example:
        >>> graph = LineageGraph()
        >>> _ = graph.add(
        ...     LineageEdge(parent_id="a", child_id="b", reason=DerivationReason.PRODUCED)
        ... )
        >>> _ = graph.add(
        ...     LineageEdge(parent_id="b", child_id="c", reason=DerivationReason.MEASURED)
        ... )
        >>> graph.ancestors("c")
        ('a', 'b')
        >>> graph.descendants("a")
        ('b', 'c')
        >>> try:
        ...     graph.add(LineageEdge(parent_id="c", child_id="a", reason=DerivationReason.DERIVED))
        ... except LineageError as error:
        ...     print(error.message)
        that edge would create a lineage cycle
    """

    __slots__ = ("_children", "_edges", "_parents")

    def __init__(self, edges: Iterable[LineageEdge] = ()) -> None:
        """Build a graph, optionally pre-loaded.

        Args:
            edges: Edges to add immediately, in order.

        Raises:
            LineageError: If an edge would create a cycle.
        """
        self._edges: dict[tuple[str, str, str], LineageEdge] = {}
        self._parents: dict[str, set[str]] = {}
        self._children: dict[str, set[str]] = {}
        for edge in edges:
            self.add(edge)

    def add(self, edge: LineageEdge) -> LineageEdge:
        """Record a derivation.

        Args:
            edge: The edge to add.

        Returns:
            The stored edge. Adding the same parent, child and reason twice is a
            no-op returning what is already there.

        Raises:
            LineageError: If the edge would close a cycle. The path that closes it
                is in the exception's context, because "there is a cycle" without
                the path is a message nobody can act on.
        """
        key = (edge.parent_id, edge.child_id, edge.reason.value)
        existing = self._edges.get(key)
        if existing is not None:
            return existing
        loop = self._path(edge.child_id, edge.parent_id)
        if loop is not None:
            message = "that edge would create a lineage cycle"
            raise LineageError(
                message,
                context={
                    "parent_id": edge.parent_id,
                    "child_id": edge.child_id,
                    "path": [*loop, edge.child_id],
                },
            )
        self._edges[key] = edge
        self._children.setdefault(edge.parent_id, set()).add(edge.child_id)
        self._parents.setdefault(edge.child_id, set()).add(edge.parent_id)
        self._children.setdefault(edge.child_id, set())
        self._parents.setdefault(edge.parent_id, set())
        return edge

    # -- traversal --------------------------------------------------------

    def parents(self, record_id: str) -> tuple[str, ...]:
        """Return the immediate parents of a record, in identifier order."""
        return tuple(sorted(self._parents.get(record_id, ())))

    def children(self, record_id: str) -> tuple[str, ...]:
        """Return the immediate children of a record, in identifier order."""
        return tuple(sorted(self._children.get(record_id, ())))

    def ancestors(self, record_id: str) -> tuple[str, ...]:
        """Return every record this one transitively descends from.

        Args:
            record_id: Where to start.

        Returns:
            The ancestors in identifier order. The starting record is never in the
            result - the graph is acyclic, so it cannot be its own ancestor.
        """
        return self._reachable(record_id, self._parents)

    def descendants(self, record_id: str) -> tuple[str, ...]:
        """Return every record transitively derived from this one.

        Args:
            record_id: Where to start.

        Returns:
            The descendants in identifier order.
        """
        return self._reachable(record_id, self._children)

    def _reachable(self, start: str, adjacency: Mapping[str, set[str]]) -> tuple[str, ...]:
        """Return everything reachable from a node, excluding the node.

        Args:
            start: Where to begin.
            adjacency: Either the parent map or the child map.

        Returns:
            The reachable identifiers, sorted. Iterative rather than recursive so
            that a deep archive cannot exhaust the interpreter stack, and sorted
            at the frontier so the traversal order is the same in every process.
        """
        seen: set[str] = set()
        frontier = sorted(adjacency.get(start, ()))
        while frontier:
            node = frontier.pop()
            if node in seen:
                continue
            seen.add(node)
            frontier.extend(sorted(item for item in adjacency.get(node, ()) if item not in seen))
        seen.discard(start)
        return tuple(sorted(seen))

    def _path(self, start: str, target: str) -> list[str] | None:
        """Return a downward path from one record to another, if there is one.

        Args:
            start: Where to begin.
            target: What to reach.

        Returns:
            The identifiers along the path, ``start`` first and ``target`` last, or
            ``None`` when the target is not reachable.
        """
        if start == target:
            return [start]
        stack: list[tuple[str, list[str]]] = [(start, [start])]
        seen: set[str] = set()
        while stack:
            node, path = stack.pop()
            if node in seen:
                continue
            seen.add(node)
            for child in sorted(self._children.get(node, ())):
                if child == target:
                    return [*path, child]
                stack.append((child, [*path, child]))
        return None

    def path(self, parent_id: str, child_id: str) -> tuple[str, ...]:
        """Return a derivation path between two records.

        Args:
            parent_id: The ancestor.
            child_id: The descendant.

        Returns:
            The identifiers along the path, or an empty tuple when the second does
            not descend from the first.
        """
        found = self._path(parent_id, child_id)
        return tuple(found) if found else ()

    def edges_from(self, record_id: str) -> tuple[LineageEdge, ...]:
        """Return the edges leaving a record, in a deterministic order."""
        return tuple(
            sorted(
                (edge for edge in self._edges.values() if edge.parent_id == record_id),
                key=lambda item: (item.child_id, item.reason.value),
            )
        )

    def edges_into(self, record_id: str) -> tuple[LineageEdge, ...]:
        """Return the edges arriving at a record, in a deterministic order."""
        return tuple(
            sorted(
                (edge for edge in self._edges.values() if edge.child_id == record_id),
                key=lambda item: (item.parent_id, item.reason.value),
            )
        )

    def edges(self) -> tuple[LineageEdge, ...]:
        """Return every edge, in a deterministic order."""
        return tuple(
            sorted(
                self._edges.values(),
                key=lambda item: (item.parent_id, item.child_id, item.reason.value),
            )
        )

    def nodes(self) -> tuple[str, ...]:
        """Return every identifier that participates in an edge, in order."""
        return tuple(sorted(set(self._parents) | set(self._children)))

    def roots(self) -> tuple[str, ...]:
        """Return the records that descend from nothing.

        Returns:
            The identifiers with no parent. An experiment is a legitimate root; a
            performance result is not, and one appearing here is what
            :meth:`orphans` is looking for.
        """
        return tuple(sorted(node for node in self.nodes() if not self._parents.get(node)))

    def leaves(self) -> tuple[str, ...]:
        """Return the records nothing was derived from."""
        return tuple(sorted(node for node in self.nodes() if not self._children.get(node)))

    def orphans(self, known_ids: Iterable[str]) -> tuple[str, ...]:
        """Return known records that participate in no edge at all.

        Args:
            known_ids: Every identifier the archive holds.

        Returns:
            Those absent from the graph entirely, in identifier order. A record
            with no lineage is not necessarily wrong - the first experiment in an
            archive has no parent - but it is always worth knowing about, because
            the usual cause is an edge somebody forgot to record.
        """
        present = set(self.nodes())
        return tuple(sorted(item for item in known_ids if item not in present))

    def has_cycle(self) -> bool:
        """Return whether the graph contains a cycle.

        Returns:
            ``False``, unless the graph was assembled by something other than
            :meth:`add` - which refuses the edge that would create one. Verification
            calls this on graphs read back from storage, where the guarantee does
            not hold because the bytes came from outside.
        """
        return self.cycle() is not None

    def cycle(self) -> tuple[str, ...] | None:
        """Return the identifiers of a cycle, if the graph holds one.

        Returns:
            The path around a cycle, or ``None``. Found by Kahn's algorithm: peel
            off the nodes with no remaining parents until nothing can be peeled;
            whatever is left is inside a cycle or downstream of one.
        """
        remaining = {node: set(self._parents.get(node, ())) for node in self.nodes()}
        frontier = sorted(node for node, parents in remaining.items() if not parents)
        while frontier:
            node = frontier.pop()
            del remaining[node]
            for child in sorted(self._children.get(node, ())):
                parents = remaining.get(child)
                if parents is None:
                    continue
                parents.discard(node)
                if not parents:
                    frontier.append(child)
        if not remaining:
            return None
        start = sorted(remaining)[0]
        for child in sorted(self._children.get(start, ())):
            found = self._path(child, start)
            if found is not None:
                return (start, *found)
        return (start,)

    # -- identity and serialisation ---------------------------------------

    def fingerprint(self) -> str:
        """Return the digest of the whole graph.

        Returns:
            A digest over every edge's fingerprint in deterministic order. Two
            graphs holding the same derivations fingerprint alike whatever order
            they were built in.
        """
        return hash_value([edge.fingerprint() for edge in self.edges()])

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
        return stamp({"edges": [edge.to_dict() for edge in self.edges()]})

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> LineageGraph:
        """Rebuild a graph from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed graph.

        Raises:
            ExperimentSpecError: If the schema version is unknown.
            LineageError: If the stored edges contain a cycle. Refused on read
                rather than accepted and reported, because every traversal method
                on a cyclic graph would otherwise be a trap.
        """
        from aqrp.experiments.serialization import read_schema_version  # noqa: PLC0415

        read_schema_version(payload, record="lineage")
        raw: Iterable[Any] = payload.get("edges") or ()
        return cls(LineageEdge.from_dict(item) for item in raw)

    def describe(self) -> dict[str, Any]:
        """Return the graph as a JSON-ready mapping."""
        return {
            "edge_count": len(self._edges),
            "node_count": len(self.nodes()),
            "roots": list(self.roots()),
            "leaves": list(self.leaves()),
            "edges": [edge.describe() for edge in self.edges()],
            "fingerprint": self.fingerprint(),
        }

    def lines(self) -> tuple[str, ...]:
        """Return the graph as lines, for a terminal."""
        return tuple(str(edge) for edge in self.edges())

    def __len__(self) -> int:
        """Return how many edges the graph holds."""
        return len(self._edges)

    def __iter__(self) -> Iterator[LineageEdge]:
        """Iterate the edges in deterministic order."""
        return iter(self.edges())

    def __eq__(self, other: object) -> bool:
        """Return whether two graphs hold the same edges.

        Args:
            other: The graph to compare with.

        Returns:
            ``True`` when the edge sets are equal. Insertion order is irrelevant,
            which is what makes a graph read back from storage equal to the one
            that was written.
        """
        if not isinstance(other, LineageGraph):
            return NotImplemented
        return self.edges() == other.edges()

    def __hash__(self) -> int:
        """Return a hash over the edge set, consistent with :meth:`__eq__`."""
        return hash(self.edges())

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"LineageGraph(edges={len(self._edges)}, nodes={len(self.nodes())})"
