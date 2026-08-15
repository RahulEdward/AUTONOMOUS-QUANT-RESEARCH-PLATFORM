"""The dependency graph: what has to be computed before what.

A feature set is not a list, it is a graph. A z-score of an ATR needs the ATR;
a lag of that z-score needs the z-score; a ratio of two moving averages needs
both. Computing them in the order somebody happened to type them works until it
does not, and when it does not the symptom is a ``NotFoundError`` four features
into a run rather than an error before any work started.

So the specifications are sorted before anything is computed::

    plan = build_graph(specs, registry)
    plan.order  # a valid computation order
    plan.levels  # and the sets that can be computed at the same time
    plan.warmup  # the longest chain's warm-up, not the longest feature's

**Cycles are refused with the cycle named.** ``a <- b <- a`` is a
:class:`~aqrp.core.errors.ValidationError` naming both, in the same shape
:meth:`aqrp.core.container.Container` uses for a dependency cycle. A resolver
that looped would hang a pipeline rather than report a bad specification.

**Missing inputs are refused before any work starts.** A specification naming an
input nothing produces is an error at plan time, with the available names
listed. That check is why a four-minute feature run does not fail at minute
three.

**Levels are what makes parallelism safe.** Features at the same level share no
dependency, so they can be computed at the same time; features at different
levels cannot. This is Kahn's algorithm with the frontier kept rather than
discarded, and it costs nothing extra.

**Warm-up composes along the chain.** A 20-bar z-score of a 14-bar ATR cannot be
computed for 33 bars, not 20: the ATR's own warm-up shifts the z-score's window
along. Summing the chain is the only accounting that is right, and getting it
wrong in the cheap direction feeds a model rows computed from a partial window.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.core.errors import ValidationError

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from aqrp.features.registry import FeatureRegistry
    from aqrp.features.spec import FeatureSpec

__all__ = ["FeaturePlan", "build_graph"]


@dataclass(frozen=True, slots=True)
class FeaturePlan:
    """A resolved, ordered feature set.

    Attributes:
        order: The specifications in a valid computation order, with defaults
            applied.
        levels: Index ranges into :attr:`order`, one per dependency level. Every
            specification in a level depends only on earlier levels, so a level
            may be computed in parallel.
        produces: Column name to the index in :attr:`order` that produces it.
        warmup: Column name to its composed warm-up along its dependency chain.

    Example:
        >>> plan = FeaturePlan(order=(), levels=(), produces={}, warmup={})
        >>> plan.longest_warmup
        0
        >>> len(plan)
        0
    """

    order: tuple[FeatureSpec, ...]
    levels: tuple[tuple[int, ...], ...]
    produces: dict[str, int]
    warmup: dict[str, int]

    def __len__(self) -> int:
        """Return how many specifications the plan holds."""
        return len(self.order)

    @property
    def longest_warmup(self) -> int:
        """Return the largest composed warm-up in the plan.

        Returns:
            How many leading rows are not meaningful for *every* feature, which
            is what :meth:`aqrp.features.frame.FeatureFrame.trimmed` removes.
        """
        return max(self.warmup.values(), default=0)

    @property
    def depth(self) -> int:
        """Return how many dependency levels the plan has.

        Returns:
            One for a flat set of independent features; more when features
            consume each other. Also the number of sequential steps a parallel
            build cannot avoid.
        """
        return len(self.levels)

    def names(self) -> tuple[str, ...]:
        """Return every column the plan produces, in computation order."""
        return tuple(self.produces)

    def describe(self) -> dict[str, Any]:
        """Return the plan as a JSON-ready mapping.

        Returns:
            The order, the levels and the composed warm-ups.
        """
        return {
            "features": len(self.order),
            "depth": self.depth,
            "longest_warmup": self.longest_warmup,
            "order": [spec.describe() for spec in self.order],
            "levels": [[self.order[index].name for index in level] for level in self.levels],
            "warmup": dict(sorted(self.warmup.items())),
        }

    def lines(self) -> list[str]:
        """Return the plan as human-readable lines.

        Returns:
            One line per level, naming the features computed in it.
        """
        return [
            (
                f"{len(self.order)} feature(s) in {self.depth} level(s), "
                f"longest warm-up {self.longest_warmup}"
            ),
            *[
                f"  level {number}: " + ", ".join(self.order[index].name for index in level)
                for number, level in enumerate(self.levels)
            ],
        ]


def build_graph(specs: Sequence[FeatureSpec], registry: FeatureRegistry) -> FeaturePlan:
    """Resolve, order and level a feature set.

    Args:
        specs: The specifications, in any order.
        registry: Where the factories are looked up.

    Returns:
        The plan.

    Raises:
        NotFoundError: If a specification names an unregistered factory.
        ValidationError: If two specifications produce the same column name, if
            a specification names an input nothing produces, or if the
            dependencies form a cycle.

    Example:
        >>> from aqrp.features import REGISTRY
        >>> from aqrp.features.spec import FeatureSpec
        >>> plan = build_graph(
        ...     [
        ...         FeatureSpec.of("transform.zscore", inputs=("returns_log_1",), window=20),
        ...         FeatureSpec.of("returns.log", periods=1),
        ...     ],
        ...     REGISTRY,
        ... )
        >>> [spec.name for spec in plan.order]
        ['returns_log_1', 'transform_zscore_20']
        >>> plan.depth
        2
        >>> plan.warmup["transform_zscore_20"]
        20
    """
    resolved = _resolve(specs, registry)
    produces = _column_owners(resolved, registry)
    dependencies = _dependencies(resolved, produces)
    order, levels = _topological(resolved, dependencies)

    ordered = tuple(resolved[index] for index in order)
    position = {index: rank for rank, index in enumerate(order)}
    warmup = _composed_warmup(resolved, registry, dependencies, order, produces)

    return FeaturePlan(
        order=ordered,
        levels=tuple(tuple(position[index] for index in level) for level in levels),
        produces={name: position[index] for name, index in produces.items()},
        warmup=warmup,
    )


def _resolve(specs: Sequence[FeatureSpec], registry: FeatureRegistry) -> list[FeatureSpec]:
    """Apply each factory's defaults to its specification.

    Args:
        specs: The specifications.
        registry: Where the factories are looked up.

    Returns:
        The resolved specifications, in the order given.

    Raises:
        NotFoundError: If a factory is not registered.
        ValidationError: If a specification names an undeclared parameter.
    """
    return [registry.get(spec.factory).resolve(spec) for spec in specs]


def _column_owners(specs: Sequence[FeatureSpec], registry: FeatureRegistry) -> dict[str, int]:
    """Map every column a plan will produce to the specification producing it.

    Args:
        specs: The resolved specifications.
        registry: Where the factories are looked up.

    Returns:
        Column name to index into ``specs``.

    Raises:
        ValidationError: If two specifications produce the same column. Refused
            rather than resolved by order, because two features claiming one
            name is an aliasing bug and the second silently winning is how a
            study reports the wrong parameterisation.
    """
    owners: dict[str, int] = {}
    for index, spec in enumerate(specs):
        for name in registry.get(spec.factory).column_names(spec):
            if name in owners:
                message = "two features produce the same column name; give one an alias"
                raise ValidationError(
                    message,
                    context={
                        "column": name,
                        "first": str(specs[owners[name]]),
                        "second": str(spec),
                    },
                )
            owners[name] = index
    return owners


def _dependencies(specs: Sequence[FeatureSpec], produces: dict[str, int]) -> list[frozenset[int]]:
    """Resolve each specification's inputs into indices.

    Args:
        specs: The resolved specifications.
        produces: Column name to producing index.

    Returns:
        One frozen set of prerequisite indices per specification.

    Raises:
        ValidationError: If an input names a column nothing produces. Checked
            here, before any computation, which is why a four-minute feature run
            does not fail at minute three.
    """
    resolved: list[frozenset[int]] = []
    for index, spec in enumerate(specs):
        prerequisites: set[int] = set()
        for name in spec.inputs:
            owner = produces.get(name)
            if owner is None:
                message = "a feature names an input that nothing in the set produces"
                raise ValidationError(
                    message,
                    context={
                        "feature": spec.name,
                        "input": name,
                        "available": sorted(produces)[:20],
                    },
                )
            if owner == index:
                message = "a feature names itself as an input"
                raise ValidationError(message, context={"feature": spec.name})
            prerequisites.add(owner)
        resolved.append(frozenset(prerequisites))
    return resolved


def _topological(
    specs: Sequence[FeatureSpec], dependencies: Sequence[frozenset[int]]
) -> tuple[list[int], list[tuple[int, ...]]]:
    """Order the specifications and group them into dependency levels.

    Args:
        specs: The resolved specifications.
        dependencies: One prerequisite set per specification.

    Returns:
        A valid order, and the frontier at each step.

    Raises:
        ValidationError: If the dependencies form a cycle, naming the features
            still unresolved when the frontier emptied.

    Kahn's algorithm with the frontier kept rather than discarded. Within a
    level the original order is preserved, so a plan built twice from the same
    list is identical - which is what makes a plan's fingerprint stable and a
    parallel build's output independent of scheduling.
    """
    remaining = {index: set(prerequisites) for index, prerequisites in enumerate(dependencies)}
    order: list[int] = []
    levels: list[tuple[int, ...]] = []
    settled: set[int] = set()

    while remaining:
        frontier = tuple(index for index in sorted(remaining) if not (remaining[index] - settled))
        if not frontier:
            message = "feature dependencies form a cycle"
            raise ValidationError(
                message,
                context={"features": sorted(specs[index].name for index in remaining)},
            )
        levels.append(frontier)
        order.extend(frontier)
        settled.update(frontier)
        for index in frontier:
            del remaining[index]

    return (order, levels)


def _composed_warmup(
    specs: Sequence[FeatureSpec],
    registry: FeatureRegistry,
    dependencies: Sequence[frozenset[int]],
    order: Iterable[int],
    produces: dict[str, int],
) -> dict[str, int]:
    """Add each feature's own warm-up to the longest warm-up it depends on.

    Args:
        specs: The resolved specifications.
        registry: Where the factories are looked up.
        dependencies: One prerequisite set per specification.
        order: A valid computation order.
        produces: Column name to producing index.

    Returns:
        Column name to composed warm-up.

    A 20-bar z-score of a 14-bar ATR is not meaningful for 33 bars rather than
    20: the ATR's own warm-up shifts the z-score's window along by 13, so the
    first bar with a full 20-observation window is the 34th. Summing along the
    chain is the only accounting right in every case, and the cheap alternative
    - taking the maximum - feeds a model rows computed from a partial window.
    """
    per_index: dict[int, int] = {}
    composed: dict[str, int] = {}
    for index in order:
        spec = specs[index]
        own = registry.get(spec.factory).warmup_for(spec)
        inherited = max((per_index[parent] for parent in dependencies[index]), default=0)
        per_index[index] = own + inherited
    for name, index in produces.items():
        composed[name] = per_index[index]
    return composed
