"""The search methods this module implements, and the registry that finds them.

Two: :class:`~aqrp.optimization.searchers.grid.GridSearcher`, which visits exactly
the declared domain, and
:class:`~aqrp.optimization.searchers.random.RandomSearcher`, which draws from it
under an explicit seed. Both satisfy
:class:`~aqrp.optimization.searchers.base.Searcher`, which is an ask/tell protocol
precisely so that the methods that are *not* here - Bayesian optimisation,
evolutionary and population search, successive halving - can be added later without
the engine changing.

Bayesian optimisation is deliberately absent rather than merely unbuilt: a surrogate
model is a model, models belong to Module 022, and building one here would put a
fitted object inside the layer whose job is to record what was tried.

Registries are constructed, never global. :func:`default_registry` returns a fresh
one holding the two built-in searchers; a caller who registers their own method
affects their own run and nobody else's.
"""

from __future__ import annotations

from aqrp.optimization.searchers.base import (
    BaseSearcher,
    Searcher,
    SearcherRegistry,
    SearcherSpec,
)
from aqrp.optimization.searchers.grid import GRID_SEARCHER, GridSearcher
from aqrp.optimization.searchers.random import (
    RANDOM_SEARCHER,
    RNG_ALGORITHM,
    RandomSearcher,
)

__all__ = [
    "GRID_SEARCHER",
    "RANDOM_SEARCHER",
    "RNG_ALGORITHM",
    "BaseSearcher",
    "GridSearcher",
    "RandomSearcher",
    "Searcher",
    "SearcherRegistry",
    "SearcherSpec",
    "all_searchers",
    "default_registry",
]


def default_registry() -> SearcherRegistry:
    """Return a fresh registry holding every searcher this module implements.

    Returns:
        A new :class:`~aqrp.optimization.searchers.base.SearcherRegistry` with
        ``grid`` and ``random``. New each call, because a registry shared by every
        caller in a process is a registry whose contents depend on what else the
        process happened to do.

    Example:
        >>> registry = default_registry()
        >>> registry.ids()
        ('grid', 'random')
    """
    registry = SearcherRegistry()
    registry.register("grid", GridSearcher)
    registry.register("random", RandomSearcher)
    return registry


def all_searchers() -> tuple[SearcherSpec, ...]:
    """Return the declaration of every built-in searcher, in identifier order.

    Returns:
        The specifications - what each method does, and what it cannot tell you.
        What ``aqrp optimize list-searchers`` renders.

    Example:
        >>> [item.searcher_id for item in all_searchers()]
        ['grid', 'random']
    """
    return default_registry().specs()
