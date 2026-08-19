"""Grid search: exactly the domain that was declared, in one deterministic order.

The whole method is one sentence - visit every configuration the search space
contains - and every property that matters follows from taking that sentence
literally.

**It enumerates the declared domain and never widens it.** There is no refinement
pass, no "zoom in on the promising region", no automatic bisection between the two
best points. Each of those would visit configurations the caller did not declare,
and a grid that quietly grew is a grid whose recorded coverage - the trial count
every multiple-testing correction depends on - is wrong.

**The order is a property of the specification, not of the machine.** Parameters
are nested in the space's dependency order with ties broken by identifier, each
domain is walked in its declared order, and a conditional parameter is enumerated
only inside the branches where it is active. Two runs of the same specification
produce the same candidates in the same sequence on any machine.

**A continuum is refused rather than discretised.** A real parameter with no step
has no enumeration, and inventing sixteen points would be this searcher choosing the
resolution of somebody else's study. The refusal names the parameter and suggests
either a step or a stochastic searcher.

**It stops when the domain is exhausted, and the engine stops it sooner.** A budget
smaller than the grid truncates it, the run records ``MAX_CANDIDATES`` rather than
``SEARCH_EXHAUSTED``, and the distinction is exactly the one a reader needs: a
truncated grid did not cover its domain.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from aqrp.optimization.enums import SearchFamily
from aqrp.optimization.searchers.base import BaseSearcher, SearcherSpec
from aqrp.optimization.space import MAX_ENUMERATED_CONFIGURATIONS

if TYPE_CHECKING:
    from collections.abc import Iterator

    from aqrp.optimization.space import Configuration

__all__ = ["GRID_SEARCHER", "GridSearcher"]

#: What ``grid`` is, as the CLI prints it and as a result records it.
GRID_SEARCHER: Final[SearcherSpec] = SearcherSpec(
    searcher_id="grid",
    name="Grid search",
    family=SearchFamily.ENUMERATIVE,
    definition=(
        "Visits exactly the configurations the declared domains contain, nesting the "
        "parameters in dependency order and walking each domain in declaration order. "
        "A conditional parameter is enumerated only in the branches where it is active."
    ),
    limitations=(
        "Cannot enumerate a real interval with no declared step. Coverage is exactly "
        "the declared domain and says nothing about values outside it, and a run whose "
        "budget is smaller than the grid does not cover the domain at all - read the "
        "termination reason before quoting coverage."
    ),
    requires_seed=False,
    supports_conditional=True,
)


class GridSearcher(BaseSearcher):
    """Proposes every configuration the space contains, once each, in order.

    Example:
        >>> from aqrp.optimization.budget import BudgetSpec
        >>> from aqrp.optimization.space import ParameterSpec, SearchSpace
        >>> space = SearchSpace(parameters=(ParameterSpec.integer("n", low=1, high=3, step=1),))
        >>> searcher = GridSearcher()
        >>> searcher.start(space, seed=0, budget=BudgetSpec(), options={})
        >>> [item["n"] for item in searcher.ask(10)]
        [1, 2, 3]
        >>> searcher.is_exhausted
        True
    """

    def __init__(self) -> None:
        """Build a grid searcher that has not yet been started."""
        super().__init__()
        self._stream: Iterator[Configuration] | None = None
        self._exhausted = False

    @property
    def spec(self) -> SearcherSpec:
        """Return what this searcher is."""
        return GRID_SEARCHER

    def _on_start(self) -> None:
        """Open the enumeration over the space.

        The enumeration is lazy: a grid of four hundred thousand configurations is
        walked one candidate at a time, so a run with a budget of fifty does fifty
        candidates' worth of work rather than materialising the domain first.
        """
        limit = int(self.option("limit", fallback=MAX_ENUMERATED_CONFIGURATIONS))
        self._stream = self.space.expand(limit=limit)
        self._exhausted = False

    def ask(self, count: int) -> tuple[Configuration, ...]:
        """Return the next configurations in the enumeration.

        Args:
            count: How many are wanted.

        Returns:
            Up to ``count`` configurations. Fewer - including none - when the domain
            is exhausted, which the engine reads as the end of the search.
        """
        if self._stream is None or count <= 0:
            return ()
        produced: list[Configuration] = []
        for configuration in self._stream:
            produced.append(configuration)
            if len(produced) >= count:
                break
        else:
            self._exhausted = True
        self._produced += len(produced)
        return tuple(produced)

    @property
    def is_exhausted(self) -> bool:
        """Return whether the whole declared domain has been proposed."""
        return self._exhausted
