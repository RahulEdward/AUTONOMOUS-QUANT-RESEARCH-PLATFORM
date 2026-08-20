"""What a searcher is, and the registry the engine finds one in.

A searcher proposes configurations. It does not evaluate them, does not measure
anything, does not decide whether one is better than another and does not know what
the objectives are. That separation is what lets the engine record every candidate
a search produced: the thing that proposes and the thing that judges are different
objects, and only the engine sees both.

**The protocol is ask/tell, so that adaptive methods fit without rewriting the
engine.** :meth:`Searcher.ask` returns the next batch of configurations;
:meth:`Searcher.tell` hands back what they produced. Grid and random search ignore
``tell`` entirely. A Bayesian, evolutionary or successive-halving searcher - none of
which is implemented here, and the first of which belongs to Module 024 because a
surrogate model is a model - reads it and proposes accordingly. The engine's loop,
its budget enforcement, its identity derivation, its caching and its recording are
all indifferent to which kind it is holding.

**A searcher declares what it is.** A :class:`SearcherSpec` carries the family, a
definition, whether a seed is required, whether conditional parameters are
supported, and - like a Module 020 check - its **limitations**, printed by the CLI
beside its definition and at the same weight. A grid that cannot enumerate a
continuum says so; a random search that makes no coverage guarantee says so.

**The registry is passed in, never global.** The engine takes a registry or builds
the default one; nothing mutates a process-wide registry, because a searcher
registered by one caller must not change what another caller in the same process
searches with.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from aqrp.optimization.errors import SearcherNotFoundError
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence

    from aqrp.optimization.budget import BudgetSpec
    from aqrp.optimization.candidate import CandidateResult
    from aqrp.optimization.enums import SearchFamily
    from aqrp.optimization.space import Configuration, SearchSpace

__all__ = ["BaseSearcher", "Searcher", "SearcherRegistry", "SearcherSpec"]


@dataclass(frozen=True, slots=True, kw_only=True)
class SearcherSpec:
    """Everything about a searcher except the configurations it proposes.

    Attributes:
        searcher_id: The stable identifier a specification names.
        name: A short human name.
        family: What kind of search it performs.
        definition: One or two sentences saying exactly what it does.
        limitations: What it cannot tell you. Printed beside the definition,
            because a search method quoted without its limitations is how a grid
            over three parameters becomes "we tested the parameter space".
        requires_seed: Whether the method draws from the run's seed. A method that
            does is refused a run with no candidate budget, because it does not
            terminate on its own.
        supports_conditional: Whether the method handles conditional parameters.
        version: The searcher's own version, bumped when the sequence it produces
            for a given seed and space changes.

    Example:
        >>> from aqrp.optimization.enums import SearchFamily
        >>> spec = SearcherSpec(
        ...     searcher_id="grid",
        ...     name="Grid search",
        ...     family=SearchFamily.ENUMERATIVE,
        ...     definition="Visits every configuration the declared domains contain.",
        ...     limitations="Cannot enumerate a real interval with no step.",
        ... )
        >>> spec.family
        <SearchFamily.ENUMERATIVE: 'enumerative'>
    """

    searcher_id: str
    name: str
    family: SearchFamily
    definition: str
    limitations: str = ""
    requires_seed: bool = False
    supports_conditional: bool = True
    version: str = "1.0.0"

    def fingerprint(self) -> str:
        """Return the digest identifying this searcher's definition."""
        return hash_value(
            {
                "searcher_id": self.searcher_id,
                "family": str(self.family),
                "requires_seed": self.requires_seed,
                "supports_conditional": self.supports_conditional,
                "version": self.version,
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the declaration as a JSON-ready mapping."""
        return {
            "searcher_id": self.searcher_id,
            "name": self.name,
            "family": str(self.family),
            "definition": self.definition,
            "limitations": self.limitations,
            "requires_seed": self.requires_seed,
            "supports_conditional": self.supports_conditional,
            "version": self.version,
            "fingerprint": self.fingerprint(),
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.searcher_id} ({self.family.value})"


@runtime_checkable
class Searcher(Protocol):
    """What the engine requires of anything that proposes configurations.

    Four methods and one property. A searcher is asked for candidates in batches,
    told what they produced, and asked whether it has anything left. It never sees
    an objective, a constraint or a metric, and there is no method by which it could
    ask for one.
    """

    @property
    def spec(self) -> SearcherSpec:
        """Return what this searcher is."""
        ...

    def start(
        self,
        space: SearchSpace,
        *,
        seed: int,
        budget: BudgetSpec,
        options: Mapping[str, Any],
    ) -> None:
        """Prepare to search one space.

        Args:
            space: What may vary.
            seed: The run's recorded seed.
            budget: The run's bounds, which a searcher may read to size its own
                plan but must never exceed - the engine enforces them regardless.
            options: The searcher's own options, as JSON scalars.
        """
        ...

    def ask(self, count: int) -> tuple[Configuration, ...]:
        """Return the next configurations to evaluate.

        Args:
            count: How many are wanted. A searcher may return fewer, including
                none, which the engine reads as exhaustion.

        Returns:
            The configurations, in the order they were proposed.
        """
        ...

    def tell(self, results: Sequence[CandidateResult]) -> None:
        """Receive what the last batch produced.

        Args:
            results: The results, in the order the configurations were proposed -
                never in the order they happened to finish, so that a parallel run
                tells a searcher exactly what a sequential one would.
        """
        ...

    @property
    def is_exhausted(self) -> bool:
        """Return whether the searcher has nothing left to propose."""
        ...


class BaseSearcher(ABC):
    """The half of a searcher that is the same for every method.

    Holds the space, the seed, the budget and the options; implements ``tell`` as a
    no-op, because an enumerative or stochastic method has nothing to learn; and
    leaves :meth:`ask` and :attr:`is_exhausted` to the subclass.
    """

    def __init__(self) -> None:
        """Build a searcher that has not yet been started."""
        self._space: SearchSpace | None = None
        self._seed = 0
        self._options: dict[str, Any] = {}
        self._produced = 0
        self._budget: BudgetSpec | None = None

    @property
    @abstractmethod
    def spec(self) -> SearcherSpec:
        """Return what this searcher is."""

    @property
    def space(self) -> SearchSpace:
        """Return the space being searched.

        Returns:
            The space.

        Raises:
            SearcherNotFoundError: If the searcher was never started. A programming
                error rather than a research one, and reported as such.
        """
        if self._space is None:
            message = "this searcher has not been started"
            raise SearcherNotFoundError(message, context={"searcher_id": self.spec.searcher_id})
        return self._space

    @property
    def seed(self) -> int:
        """Return the seed the run supplied."""
        return self._seed

    @property
    def produced(self) -> int:
        """Return how many configurations have been proposed so far."""
        return self._produced

    def start(
        self,
        space: SearchSpace,
        *,
        seed: int,
        budget: BudgetSpec,
        options: Mapping[str, Any],
    ) -> None:
        """Prepare to search one space.

        Args:
            space: What may vary.
            seed: The run's recorded seed.
            budget: The run's bounds.
            options: The searcher's own options.
        """
        self._space = space
        self._seed = seed
        self._options = dict(options)
        self._produced = 0
        self._budget = budget
        self._on_start()

    def _on_start(self) -> None:  # noqa: B027 - an optional hook, not a contract every method owes
        """Hook for a subclass that must prepare something when the search starts."""

    def option(self, name: str, *, fallback: Any) -> Any:
        """Return one searcher option.

        Args:
            name: The option's name.
            fallback: What to return when the caller supplied none.

        Returns:
            The option's value.
        """
        return self._options.get(name, fallback)

    def tell(self, results: Sequence[CandidateResult]) -> None:  # noqa: B027 - a non-adaptive method genuinely has nothing to do here
        """Receive what the last batch produced.

        Args:
            results: The results, in proposal order. Ignored by every searcher in
                this module: neither a grid nor a random search adapts, and a method
                that pretended to would be an adaptive method wearing a
                non-adaptive name.
        """

    @abstractmethod
    def ask(self, count: int) -> tuple[Configuration, ...]:
        """Return the next configurations to evaluate.

        Args:
            count: How many are wanted.

        Returns:
            The configurations.
        """

    @property
    @abstractmethod
    def is_exhausted(self) -> bool:
        """Return whether the searcher has nothing left to propose."""

    def describe(self) -> dict[str, Any]:
        """Return what the searcher is and what it has done."""
        return {
            **self.spec.describe(),
            "seed": self._seed,
            "produced": self._produced,
            "options": dict(self._options),
        }

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"{type(self).__name__}(produced={self._produced})"


class SearcherRegistry:
    """The searchers a run may choose from.

    Example:
        >>> registry = SearcherRegistry()
        >>> len(registry)
        0
        >>> registry.get("grid") is None
        True
    """

    __slots__ = ("_factories",)

    def __init__(self, factories: Mapping[str, Callable[[], Searcher]] | None = None) -> None:
        """Build a registry.

        Args:
            factories: Searcher identifier to a zero-argument callable returning a
                fresh searcher. A factory rather than an instance, because a
                searcher holds the state of one search and two runs sharing one
                would interleave their candidate sequences.
        """
        self._factories: dict[str, Callable[[], Searcher]] = dict(factories or {})

    def register(self, searcher_id: str, factory: Callable[[], Searcher]) -> None:
        """Add a searcher.

        Args:
            searcher_id: The identifier a specification names.
            factory: A zero-argument callable returning a fresh searcher.

        Raises:
            SearcherNotFoundError: If the identifier is already registered. Refused
                rather than replaced: a study that named ``grid`` and got somebody
                else's grid is a study whose record is wrong.
        """
        if searcher_id in self._factories:
            message = "a searcher is already registered under this identifier"
            raise SearcherNotFoundError(
                message,
                context={"searcher_id": searcher_id, "registered": sorted(self._factories)},
            )
        self._factories[searcher_id] = factory

    def __len__(self) -> int:
        """Return how many searchers are registered."""
        return len(self._factories)

    def __contains__(self, searcher_id: object) -> bool:
        """Return whether a searcher is registered."""
        return searcher_id in self._factories

    def __iter__(self) -> Iterator[str]:
        """Iterate the registered identifiers, sorted."""
        return iter(sorted(self._factories))

    def ids(self) -> tuple[str, ...]:
        """Return every registered identifier, sorted."""
        return tuple(sorted(self._factories))

    def get(self, searcher_id: str) -> Searcher | None:
        """Return a fresh searcher.

        Args:
            searcher_id: The identifier.

        Returns:
            A new instance, or ``None`` when nothing is registered under it.
        """
        factory = self._factories.get(searcher_id)
        return None if factory is None else factory()

    def require(self, searcher_id: str) -> Searcher:
        """Return a fresh searcher, refusing an unknown identifier.

        Args:
            searcher_id: The identifier.

        Returns:
            A new instance.

        Raises:
            SearcherNotFoundError: If nothing is registered under it, listing what
                is.
        """
        found = self.get(searcher_id)
        if found is None:
            message = "no searcher is registered under this identifier"
            raise SearcherNotFoundError(
                message,
                context={"searcher_id": searcher_id, "available": list(self.ids())},
            )
        return found

    def specs(self) -> tuple[SearcherSpec, ...]:
        """Return every registered searcher's declaration, in identifier order."""
        return tuple(self.require(identifier).spec for identifier in self.ids())

    def fingerprint(self) -> str:
        """Return a digest over every registered searcher's definition.

        Returns:
            A hex digest, so that a cached result produced under an older definition
            of a searcher is never served to a run under the newer one.
        """
        return hash_value({"searchers": [item.fingerprint() for item in self.specs()]})

    def extend(self, entries: Iterable[tuple[str, Callable[[], Searcher]]]) -> None:
        """Add several searchers.

        Args:
            entries: Identifier and factory pairs.
        """
        for searcher_id, factory in entries:
            self.register(searcher_id, factory)

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"SearcherRegistry({list(self.ids())})"
