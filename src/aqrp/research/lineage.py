"""Parent artefact → stage → child artefact, recorded for every stage that ran.

A :class:`ResearchLineage` is the complete account of what influenced what inside one
run. It holds two kinds of edge - an artefact into a stage, and a stage into an
artefact - and it is assembled from the stages' own declarations rather than inferred
from the graph.

**That distinction matters more than it looks.** The graph says which steps *may*
influence which; the lineage says which artefacts *did*. A stage that declared two
inputs and used one records one parent, and a reader auditing the study can tell the
difference. Inferring lineage from the plan would produce an edge that was never
exercised, which is a lie in the direction that always flatters.

**No orphaned outputs.** Every artefact in a run either descends from a stage or is
an input the run was handed from outside, and :meth:`ResearchLineage.orphans` returns
anything that is neither. An orphan means a value reached a result without anything
recording where it came from, which is precisely the condition §15 forbids.

**No hidden influence.** The complementary check is
:meth:`ResearchLineage.undeclared_influences`: every artefact a stage consumed must be
one its step declared as an input. Between the two, plus the graph's refusal of an
input from a step not depended on, there is no path by which a temporary result can
reach a later stage without appearing here.

**Cycles are impossible by construction and checked anyway.** Artefacts flow forward
through a DAG whose ordering was fixed before anything ran, so a cycle would mean the
scheduler had gone wrong rather than the plan. It is checked because the cost is one
traversal and the failure it would catch is one nothing downstream could detect.

**Projection into Module 022 is one method and no interpretation.**
:meth:`ResearchLineage.as_record_edges` renders the same edges as
:class:`~aqrp.experiments.lineage.LineageEdge` values for the archive. The mapping is
mechanical: this module records what happened, and the recording layer stores it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.research.errors import DependencyError
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence

    from aqrp.experiments.lineage import LineageEdge
    from aqrp.research.stage import StageResult

__all__ = ["ResearchLineage", "StageLineageEdge"]


@dataclass(frozen=True, slots=True, kw_only=True)
class StageLineageEdge:
    """One recorded influence.

    Attributes:
        source: What the influence came from - an artefact identity, or a stage
            identity.
        target: What it reached.
        source_kind: ``"artifact"`` or ``"stage"``.
        target_kind: ``"artifact"`` or ``"stage"``.
        step: The step the edge belongs to, so an edge is readable without the graph.
        output_key: The output key involved, when the edge names one.
        detail: Why the edge exists, in a word - ``"consumed"``, ``"produced"``.

    Example:
        >>> edge = StageLineageEdge(
        ...     source="ra-1",
        ...     target="sg-1",
        ...     source_kind="artifact",
        ...     target_kind="stage",
        ...     step="measure",
        ...     output_key="backtest",
        ...     detail="consumed",
        ... )
        >>> edge.fingerprint() == edge.fingerprint()
        True
    """

    source: str
    target: str
    source_kind: str
    target_kind: str
    step: str = ""
    output_key: str = ""
    detail: str = ""

    def fingerprint(self) -> str:
        """Return the digest of the edge."""
        return hash_value({"kind": "research-lineage-edge", **self.describe()})

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view."""
        return {
            "detail": self.detail,
            "output_key": self.output_key,
            "source": self.source,
            "source_kind": self.source_kind,
            "step": self.step,
            "target": self.target,
            "target_kind": self.target_kind,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> StageLineageEdge:
        """Rebuild an edge from its document.

        Args:
            payload: A document produced by :meth:`describe`.

        Returns:
            The edge.
        """
        return cls(
            source=str(payload["source"]),
            target=str(payload["target"]),
            source_kind=str(payload["source_kind"]),
            target_kind=str(payload["target_kind"]),
            step=str(payload.get("step", "")),
            output_key=str(payload.get("output_key", "")),
            detail=str(payload.get("detail", "")),
        )

    def __str__(self) -> str:
        """Render the edge as one operator-readable line."""
        label = f" [{self.output_key}]" if self.output_key else ""
        return f"{self.source} -> {self.target}{label} ({self.detail})"


class ResearchLineage:
    """Every recorded influence inside one run.

    Example:
        >>> from aqrp.research.artifacts import StageArtifact
        >>> from aqrp.research.enums import StageKind, StageState
        >>> from aqrp.research.stage import StageResult
        >>> built = StageArtifact(
        ...     key="data",
        ...     kind="dataset_manifest",
        ...     payload={"n": 1},
        ...     step_id="rs-a",
        ...     stage_id="sg-a",
        ... )
        >>> first = StageResult(
        ...     step="build",
        ...     step_id="rs-a",
        ...     stage_id="sg-a",
        ...     kind=StageKind.DATASET,
        ...     state=StageState.COMPLETED,
        ...     attempts=1,
        ... ).with_artifacts([built])
        >>> lineage = ResearchLineage().record(first, consumed=())
        >>> len(lineage)
        1
        >>> lineage.has_cycle()
        False
    """

    __slots__ = ("_edges", "_external")

    def __init__(
        self,
        edges: Iterable[StageLineageEdge] = (),
        *,
        external: Iterable[str] = (),
    ) -> None:
        """Build a lineage.

        Args:
            edges: The edges.
            external: Artefact identities the run was handed from outside it. Named
                so that :meth:`orphans` does not report them: an input supplied by
                the caller has a provenance, it is just not one this run created.
        """
        self._edges: list[StageLineageEdge] = list(edges)
        self._external: set[str] = set(external)

    def record(
        self,
        result: StageResult,
        *,
        consumed: Sequence[tuple[str, str]] = (),
    ) -> ResearchLineage:
        """Return a new lineage with one stage's influences added.

        Args:
            result: The stage's account of itself.
            consumed: The artefacts it read, as ``(output_key, artifact_id)`` pairs,
                in the order the stage read them. Taken from the resolved inputs the
                scheduler handed it, so a stage cannot under-report.

        Returns:
            A new lineage. This one is unchanged.
        """
        stage = result.stage_id or result.step_id
        added = [
            StageLineageEdge(
                source=artifact_id,
                target=stage,
                source_kind="artifact",
                target_kind="stage",
                step=result.step,
                output_key=key,
                detail="consumed",
            )
            for key, artifact_id in consumed
        ]
        added.extend(
            StageLineageEdge(
                source=stage,
                target=artifact.artifact_id,
                source_kind="stage",
                target_kind="artifact",
                step=result.step,
                output_key=artifact.key,
                detail="produced",
            )
            for artifact in result.artifacts
        )
        return ResearchLineage([*self._edges, *added], external=self._external)

    def with_external(self, *artifact_ids: str) -> ResearchLineage:
        """Return a new lineage that knows about externally supplied artefacts.

        Args:
            *artifact_ids: The identities.

        Returns:
            A new lineage. This one is unchanged.
        """
        return ResearchLineage(self._edges, external={*self._external, *artifact_ids})

    # -- reading ----------------------------------------------------------

    @property
    def edges(self) -> tuple[StageLineageEdge, ...]:
        """Return every edge, in the order recorded."""
        return tuple(self._edges)

    def nodes(self) -> tuple[str, ...]:
        """Return every node the lineage mentions, sorted."""
        found: set[str] = set()
        for edge in self._edges:
            found.add(edge.source)
            found.add(edge.target)
        return tuple(sorted(found))

    def parents(self, node: str) -> tuple[str, ...]:
        """Return what flowed directly into a node.

        Args:
            node: An artefact or stage identity.

        Returns:
            The sources, sorted.
        """
        return tuple(sorted({edge.source for edge in self._edges if edge.target == node}))

    def children(self, node: str) -> tuple[str, ...]:
        """Return what flowed directly out of a node.

        Args:
            node: An artefact or stage identity.

        Returns:
            The targets, sorted.
        """
        return tuple(sorted({edge.target for edge in self._edges if edge.source == node}))

    def ancestors(self, node: str) -> tuple[str, ...]:
        """Return everything upstream of a node.

        Args:
            node: An artefact or stage identity.

        Returns:
            The reachable ancestors, sorted. The traversal is bounded by the visited
            set, so it terminates even if a cycle somehow exists.
        """
        return self._reachable(node, forward=False)

    def descendants(self, node: str) -> tuple[str, ...]:
        """Return everything downstream of a node.

        Args:
            node: An artefact or stage identity.

        Returns:
            The reachable descendants, sorted.
        """
        return self._reachable(node, forward=True)

    def _reachable(self, start: str, *, forward: bool) -> tuple[str, ...]:
        """Walk the graph in one direction.

        Args:
            start: Where to begin.
            forward: Whether to follow edges out of a node rather than into it.

        Returns:
            Every node reached, excluding the start, sorted.
        """
        seen: set[str] = set()
        frontier = [start]
        while frontier:
            current = frontier.pop()
            nxt = self.children(current) if forward else self.parents(current)
            for node in nxt:
                if node not in seen:
                    seen.add(node)
                    frontier.append(node)
        seen.discard(start)
        return tuple(sorted(seen))

    def produced_artifacts(self) -> tuple[str, ...]:
        """Return every artefact identity a stage produced, sorted."""
        return tuple(
            sorted({edge.target for edge in self._edges if edge.target_kind == "artifact"})
        )

    def consumed_artifacts(self) -> tuple[str, ...]:
        """Return every artefact identity a stage consumed, sorted."""
        return tuple(
            sorted({edge.source for edge in self._edges if edge.source_kind == "artifact"})
        )

    def orphans(self) -> tuple[str, ...]:
        """Return artefacts that were consumed but never produced or supplied.

        Returns:
            The identities, sorted. Empty is the only acceptable answer for a
            completed run: an artefact that reached a stage from nowhere is a value
            with no recorded provenance, which is the one thing lineage exists to
            make impossible.
        """
        produced = set(self.produced_artifacts())
        return tuple(
            sorted(
                item
                for item in self.consumed_artifacts()
                if item not in produced and item not in self._external
            )
        )

    def undeclared_influences(
        self, results: Sequence[StageResult], declared: Mapping[str, Sequence[str]]
    ) -> tuple[str, ...]:
        """Return stages that consumed an artefact their step did not declare.

        Args:
            results: The stage results.
            declared: Each step's declared input keys, by step name.

        Returns:
            Descriptions of the offending consumptions, sorted. Empty for a sound
            run. Non-empty means a stage read something the plan did not authorise,
            which the scheduler should have made impossible - so a non-empty answer
            is a bug in this package rather than in the plan, and it is checked for
            that reason.
        """
        by_stage = {result.stage_id or result.step_id: result.step for result in results}
        offending: set[str] = set()
        for edge in self._edges:
            if edge.detail != "consumed":
                continue
            step = by_stage.get(edge.target, edge.step)
            allowed = set(declared.get(step, ()))
            if edge.output_key and edge.output_key not in allowed:
                offending.add(f"{step} consumed undeclared input {edge.output_key!r}")
        return tuple(sorted(offending))

    def has_cycle(self) -> bool:
        """Return whether the lineage contains a cycle.

        Returns:
            Whether one exists. Always ``False`` for a run this package scheduled;
            checked because the cost is one traversal and the failure it catches is
            one nothing downstream could detect.
        """
        return self.cycle() is not None

    def cycle(self) -> tuple[str, ...] | None:
        """Return one cycle, if there is one.

        Returns:
            The path that closes a loop, or ``None``.
        """
        colour: dict[str, int] = {}
        path: list[str] = []

        def walk(node: str) -> tuple[str, ...] | None:
            colour[node] = 1
            path.append(node)
            for nxt in self.children(node):
                if colour.get(nxt) == 1:
                    return (*path[path.index(nxt) :], nxt)
                if colour.get(nxt) is None:
                    found = walk(nxt)
                    if found is not None:
                        return found
            colour[node] = 2
            path.pop()
            return None

        for node in self.nodes():
            if colour.get(node) is None:
                found = walk(node)
                if found is not None:
                    return found
        return None

    def check(self, results: Sequence[StageResult], declared: Mapping[str, Sequence[str]]) -> None:
        """Refuse a lineage that is not a complete, acyclic account.

        Args:
            results: The stage results.
            declared: Each step's declared input keys, by step name.

        Raises:
            DependencyError: If an artefact was consumed with no recorded origin, if
                a stage consumed something its step did not declare, or if the graph
                contains a cycle.
        """
        loop = self.cycle()
        if loop is not None:
            message = "the lineage contains a cycle, which a forward-only run cannot produce"
            raise DependencyError(message, context={"cycle": list(loop)})
        orphaned = self.orphans()
        if orphaned:
            message = "an artefact was consumed with no recorded origin"
            raise DependencyError(message, context={"artifacts": list(orphaned)})
        undeclared = self.undeclared_influences(results, declared)
        if undeclared:
            message = "a stage consumed an input its step did not declare"
            raise DependencyError(message, context={"influences": list(undeclared)})

    def as_record_edges(self) -> tuple[LineageEdge, ...]:
        """Render the lineage as Module 022 edges for the archive.

        Returns:
            One :class:`~aqrp.experiments.lineage.LineageEdge` per edge, with
            ``CONFIGURED`` for a consumption and ``PRODUCED`` for a production. A
            mechanical projection: this module records what happened, and the
            recording layer stores it.
        """
        from aqrp.experiments.enums import DerivationReason  # noqa: PLC0415
        from aqrp.experiments.lineage import LineageEdge  # noqa: PLC0415

        return tuple(
            LineageEdge(
                parent_id=edge.source,
                child_id=edge.target,
                reason=(
                    DerivationReason.PRODUCED
                    if edge.detail == "produced"
                    else DerivationReason.CONFIGURED
                ),
                detail=f"{edge.step}:{edge.output_key}" if edge.output_key else edge.step,
            )
            for edge in self._edges
        )

    def fingerprint(self) -> str:
        """Return the digest of the whole lineage.

        Returns:
            The digest over every edge's fingerprint, sorted, so that the order edges
            were recorded in - which differs between a sequential and a parallel run -
            does not reach it.
        """
        return hash_value(
            {
                "edges": sorted(edge.fingerprint() for edge in self._edges),
                "external": sorted(self._external),
                "kind": "research-lineage",
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view."""
        return {
            "consumed": list(self.consumed_artifacts()),
            "edge_count": len(self._edges),
            "edges": [edge.describe() for edge in self._edges],
            "external": sorted(self._external),
            "fingerprint": self.fingerprint(),
            "orphans": list(self.orphans()),
            "produced": list(self.produced_artifacts()),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ResearchLineage:
        """Rebuild a lineage from its document.

        Args:
            payload: A document produced by :meth:`describe`.

        Returns:
            The lineage.
        """
        return cls(
            (StageLineageEdge.from_dict(item) for item in payload.get("edges", ())),
            external=(str(item) for item in payload.get("external", ())),
        )

    def lines(self) -> tuple[str, ...]:
        """Return the operator-readable rendering, one edge per line."""
        return tuple(str(edge) for edge in self._edges)

    def __iter__(self) -> Iterator[StageLineageEdge]:
        """Iterate the edges in the order recorded."""
        return iter(self._edges)

    def __len__(self) -> int:
        """Return how many edges are recorded."""
        return len(self._edges)

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"ResearchLineage(edges={len(self._edges)}, orphans={len(self.orphans())})"
