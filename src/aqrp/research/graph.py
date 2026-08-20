"""The plan's steps, ordered once, the same way, every time.

A :class:`StageGraph` is built from a plan's steps and answers three questions: is
this graph runnable, what order do the stages go in, and which stages may run at the
same time. It is built once per run, before anything executes, and it refuses rather
than repairs.

**Five things are refused, and each one is a way a study could silently become a
different study.**

*Duplicate step names.* Two nodes answering to one name make every dependency on
that name ambiguous.

*Unknown dependencies.* A step depending on something the plan does not declare
would either be dropped or block forever, and both are worse than a refusal.

*Cycles.* The offending path is in the error, because "there is a cycle" is not an
actionable message. A cycle also makes ordering non-terminating, which is to say it
makes the run unauditable at exactly the moment somebody looks at it.

*Two producers for one output key.* A dependent naming that key could not say which
producer it meant, and whichever the scheduler happened to reach first would win.
This is the "ambiguous execution order" refusal: the ambiguity that matters is not
about *when* two independent stages run - that is resolved deterministically below -
but about *which value* a name refers to.

*An input nothing produces, or an input from a step this one does not depend on.*
The second is the important one and the least obvious. A stage may read only the
outputs of steps it declared a dependency on. Without that rule a stage could read a
value produced elsewhere in the graph with no edge recording the influence, and the
lineage - which is assembled from the edges - would be a complete-looking account of
an incomplete truth. This is §15's "no hidden temporary result may influence a later
stage without appearing in lineage", enforced rather than asked for.

**The order is deterministic, and the tie-break is written down.** Ordering is
Kahn's algorithm over the dependency edges. When several stages become ready at
once - which is the normal case, and the whole basis of parallel execution - they
are emitted in ascending **step name** order. Names are unique within a plan, so the
tie-break is total: there is never a coin to flip. The plan author's declaration
order is deliberately *not* the tie-break, because that would make reordering two
independent lines of a document change the recorded order of a study.

**Parallelism cannot change the order in the record.** :meth:`StageGraph.waves`
groups the same canonical order into sets that may run together, and every result is
reassembled into :attr:`StageGraph.order` before anything reads it. A four-wide run
and a sequential run produce the same sequence of stage results, in the same
positions, with the same identities.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from aqrp.research.errors import DependencyError, ResearchPlanError

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from aqrp.research.plan import ResearchPlan
    from aqrp.research.step import ResearchStep

__all__ = ["StageGraph"]


class StageGraph:
    """The runnable, ordered form of a plan's steps.

    Example:
        >>> from aqrp.research.enums import StageKind
        >>> from aqrp.research.stage import DependencySpec, StageSpec
        >>> from aqrp.research.step import ResearchStep
        >>> def step(name, after=(), outputs=(), inputs=()):
        ...     return ResearchStep(
        ...         name=name,
        ...         stage=StageSpec(
        ...             kind=StageKind.CUSTOM,
        ...             operation="noop",
        ...             inputs=inputs,
        ...             outputs=outputs,
        ...         ),
        ...         depends_on=tuple(DependencySpec(step=item) for item in after),
        ...     )
        >>> graph = StageGraph(
        ...     (
        ...         step("build", outputs=("data",)),
        ...         step("check", after=("build",), inputs=("data",), outputs=("report",)),
        ...         step("run", after=("build",), inputs=("data",), outputs=("result",)),
        ...     )
        ... )
        >>> graph.order
        ('build', 'check', 'run')
        >>> graph.waves()
        (('build',), ('check', 'run'))
        >>> graph.producer_of("result")
        'run'
    """

    __slots__ = ("_dependents", "_order", "_producers", "_steps")

    def __init__(self, steps: Sequence[ResearchStep]) -> None:
        """Build and validate the graph.

        Args:
            steps: The plan's steps, in any order.

        Raises:
            ResearchPlanError: If the steps are empty or a name is repeated.
            DependencyError: If a dependency names an unknown step, if two steps
                produce one output key, if a step reads an output nothing produces,
                if a step reads an output from a step it does not depend on, or if
                the graph contains a cycle.
        """
        if not steps:
            message = "a research graph needs at least one step"
            raise ResearchPlanError(message, context={"field": "steps"})
        self._steps: dict[str, ResearchStep] = {}
        for step in steps:
            if step.name in self._steps:
                message = "a research graph names each step once"
                raise ResearchPlanError(message, context={"step": step.name})
            self._steps[step.name] = step
        self._producers = self._resolve_producers()
        self._check_dependencies()
        self._check_inputs()
        self._dependents = self._resolve_dependents()
        self._order = self._topological_order()

    @classmethod
    def of(cls, plan: ResearchPlan) -> StageGraph:
        """Build the graph of a plan.

        Args:
            plan: The plan.

        Returns:
            The graph.

        Raises:
            ResearchPlanError: If the plan's steps are malformed.
            DependencyError: If the graph is not runnable.
        """
        return cls(plan.steps)

    # -- construction -----------------------------------------------------

    def _resolve_producers(self) -> dict[str, str]:
        """Map every declared output key to the step that produces it.

        Returns:
            The mapping.

        Raises:
            DependencyError: If two steps declare the same output key. This is the
                ambiguity refusal: a dependent naming that key could not say which
                producer it meant, and the answer would depend on which the
                scheduler reached first.
        """
        producers: dict[str, str] = {}
        for name, step in self._steps.items():
            for key in step.stage.outputs:
                existing = producers.get(key)
                if existing is not None:
                    message = (
                        "two steps declare the same output key, so a reader of it is ambiguous"
                    )
                    raise DependencyError(
                        message,
                        context={"output": key, "producers": sorted((existing, name))},
                    )
                producers[key] = name
        return producers

    def _check_dependencies(self) -> None:
        """Refuse an edge that names a step the graph does not hold.

        Raises:
            DependencyError: If a dependency names an unknown step.
        """
        for name, step in self._steps.items():
            for dependency in step.depends_on:
                if dependency.step not in self._steps:
                    message = "a step depends on a step the plan does not declare"
                    raise DependencyError(
                        message,
                        context={
                            "step": name,
                            "depends_on": dependency.step,
                            "declared": sorted(self._steps),
                        },
                    )

    def _check_inputs(self) -> None:
        """Refuse an input that is unproduced, or produced by a step not depended on.

        Raises:
            DependencyError: If a step reads an output key nothing produces, or
                reads one produced by a step it declared no dependency on.
        """
        for name, step in self._steps.items():
            declared = {dependency.step for dependency in step.depends_on}
            for key in step.stage.inputs:
                producer = self._producers.get(key)
                if producer is None:
                    message = (
                        "a step reads an output key no step in the plan produces; the "
                        "value would have to come from outside the graph, where nothing "
                        "records it"
                    )
                    raise DependencyError(
                        message,
                        context={
                            "step": name,
                            "input": key,
                            "produced": sorted(self._producers),
                        },
                    )
                if producer == name:
                    message = "a step cannot read its own output"
                    raise DependencyError(message, context={"step": name, "input": key})
                if producer not in declared:
                    message = (
                        "a step reads an output of a step it does not depend on; every "
                        "influence on a stage must appear as an edge, or the lineage is "
                        "an incomplete account"
                    )
                    raise DependencyError(
                        message,
                        context={
                            "step": name,
                            "input": key,
                            "produced_by": producer,
                            "depends_on": sorted(declared),
                        },
                    )

    def _resolve_dependents(self) -> dict[str, tuple[str, ...]]:
        """Map every step to the steps that depend on it.

        Returns:
            The mapping, with each list in ascending name order so that traversal is
            deterministic.
        """
        dependents: dict[str, list[str]] = {name: [] for name in self._steps}
        for name, step in self._steps.items():
            for dependency in step.depends_on:
                dependents[dependency.step].append(name)
        return {name: tuple(sorted(items)) for name, items in dependents.items()}

    def _topological_order(self) -> tuple[str, ...]:
        """Return the one canonical execution order.

        Kahn's algorithm, with ready steps emitted in ascending name order. Names are
        unique within a plan, so the tie-break is total and the order is a function
        of the graph alone - not of the plan author's declaration order, not of
        dictionary iteration, and not of anything that could differ between two
        processes.

        Returns:
            Every step name, in canonical order.

        Raises:
            DependencyError: If the graph contains a cycle. The path that closes the
                loop is in the error's context.
        """
        remaining = {
            name: {dependency.step for dependency in step.depends_on}
            for name, step in self._steps.items()
        }
        ordered: list[str] = []
        while remaining:
            ready = sorted(name for name, pending in remaining.items() if not pending)
            if not ready:
                message = "the plan's dependencies contain a cycle"
                raise DependencyError(message, context={"cycle": list(self._find_cycle(remaining))})
            for name in ready:
                del remaining[name]
                ordered.append(name)
            for pending in remaining.values():
                pending.difference_update(ready)
        return tuple(ordered)

    def _find_cycle(self, remaining: Mapping[str, set[str]]) -> tuple[str, ...]:
        """Return one cycle among the steps that could not be ordered.

        Args:
            remaining: The steps still holding unsatisfied dependencies.

        Returns:
            The path that closes a loop, first node repeated at the end so the loop
            is visible. Empty if none is found, which cannot happen when Kahn's
            algorithm has stalled but is handled rather than asserted.
        """
        colour: dict[str, int] = {}
        path: list[str] = []

        def walk(node: str) -> tuple[str, ...]:
            colour[node] = 1
            path.append(node)
            for nxt in sorted(remaining.get(node, ())):
                if nxt not in remaining:
                    continue
                if colour.get(nxt) == 1:
                    return (*path[path.index(nxt) :], nxt)
                if colour.get(nxt) is None:
                    found = walk(nxt)
                    if found:
                        return found
            colour[node] = 2
            path.pop()
            return ()

        for node in sorted(remaining):
            if colour.get(node) is None:
                found = walk(node)
                if found:
                    return found
        return ()

    # -- reading ----------------------------------------------------------

    @property
    def order(self) -> tuple[str, ...]:
        """Return the canonical execution order.

        Returns:
            Every step name. This is the order stage results appear in, whatever the
            execution mode - a parallel run reassembles into it rather than reporting
            completion order.
        """
        return self._order

    @property
    def names(self) -> tuple[str, ...]:
        """Return every step name, in canonical order. An alias for :attr:`order`."""
        return self._order

    def step(self, name: str) -> ResearchStep:
        """Return one step by name.

        Args:
            name: The step's name.

        Returns:
            The step.

        Raises:
            DependencyError: If the graph holds no such step.
        """
        try:
            return self._steps[name]
        except KeyError as error:
            message = "the graph holds no step with that name"
            raise DependencyError(
                message, context={"step": name, "declared": sorted(self._steps)}, cause=error
            ) from error

    def steps(self) -> tuple[ResearchStep, ...]:
        """Return every step, in canonical order."""
        return tuple(self._steps[name] for name in self._order)

    def dependents_of(self, name: str) -> tuple[str, ...]:
        """Return the steps that depend directly on one step.

        Args:
            name: The step's name.

        Returns:
            The dependent names, in ascending order.
        """
        return self._dependents.get(name, ())

    def descendants_of(self, name: str) -> tuple[str, ...]:
        """Return every step reachable downstream from one step.

        Args:
            name: The step's name.

        Returns:
            The reachable names, in canonical order. Used when a required stage
            fails and every stage that could have consumed it must be skipped.
        """
        seen: set[str] = set()
        frontier = [name]
        while frontier:
            current = frontier.pop()
            for nxt in self._dependents.get(current, ()):
                if nxt not in seen:
                    seen.add(nxt)
                    frontier.append(nxt)
        return tuple(item for item in self._order if item in seen)

    def producer_of(self, output_key: str) -> str | None:
        """Return the step that produces one output key.

        Args:
            output_key: The key.

        Returns:
            The producing step's name, or ``None`` when nothing produces it.
        """
        return self._producers.get(output_key)

    @property
    def producers(self) -> dict[str, str]:
        """Return every output key mapped to its producing step, in key order."""
        return dict(sorted(self._producers.items()))

    @property
    def roots(self) -> tuple[str, ...]:
        """Return the steps with no dependencies, in canonical order."""
        return tuple(name for name in self._order if not self._steps[name].depends_on)

    @property
    def leaves(self) -> tuple[str, ...]:
        """Return the steps nothing depends on, in canonical order."""
        return tuple(name for name in self._order if not self._dependents.get(name))

    def waves(self, *, among: Iterable[str] | None = None) -> tuple[tuple[str, ...], ...]:
        """Return the groups of steps that may run at the same time.

        Args:
            among: Restrict to a subset of steps, keeping only edges between them.
                Used by the scheduler after some stages have already finished.

        Returns:
            A tuple of waves, each a tuple of step names in ascending order. Every
            step in a wave is independent of every other step in it, so a bounded
            parallel executor can run a whole wave at once. Flattening the waves
            reproduces :attr:`order` exactly, which is the property that makes the
            two execution modes equivalent.
        """
        subset = set(self._order if among is None else among)
        remaining = {
            name: {
                dependency.step
                for dependency in self._steps[name].depends_on
                if dependency.step in subset
            }
            for name in self._order
            if name in subset
        }
        grouped: list[tuple[str, ...]] = []
        while remaining:
            ready = tuple(sorted(name for name, pending in remaining.items() if not pending))
            if not ready:  # pragma: no cover - the constructor already refused cycles
                message = "the plan's dependencies contain a cycle"
                raise DependencyError(message, context={"cycle": list(self._find_cycle(remaining))})
            grouped.append(ready)
            for name in ready:
                del remaining[name]
            for pending in remaining.values():
                pending.difference_update(ready)
        return tuple(grouped)

    @property
    def depth(self) -> int:
        """Return how many waves the graph has.

        Returns:
            The length of the critical path, in stages. The lower bound on how long
            a run takes however wide it is.
        """
        return len(self.waves())

    @property
    def max_width(self) -> int:
        """Return the largest number of stages that may run at once."""
        return max((len(wave) for wave in self.waves()), default=0)

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view.

        Returns:
            The order, the waves, the producers, the roots, the leaves and the shape.
        """
        return {
            "depth": self.depth,
            "leaves": list(self.leaves),
            "max_width": self.max_width,
            "order": list(self._order),
            "producers": self.producers,
            "roots": list(self.roots),
            "step_count": len(self._steps),
            "waves": [list(wave) for wave in self.waves()],
        }

    def lines(self) -> tuple[str, ...]:
        """Return the operator-readable rendering, one wave per line."""
        return tuple(
            f"wave {index}  {', '.join(wave)}" for index, wave in enumerate(self.waves(), start=1)
        )

    def __len__(self) -> int:
        """Return how many steps the graph holds."""
        return len(self._steps)

    def __contains__(self, name: object) -> bool:
        """Return whether a step name is held."""
        return name in self._steps

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"StageGraph(steps={len(self._steps)}, depth={self.depth}, width={self.max_width})"
