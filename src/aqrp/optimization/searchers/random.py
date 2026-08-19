"""Random search: an explicit seed, a recorded derivation, and reproducible draws.

Random search is the one method in this module whose candidates are not implied by
the specification alone, so everything about how the randomness is produced is
written down.

**A seed is required, never generated.** There is no default seed, no clock seed and
no entropy source. A run whose candidates could not be regenerated is a run whose
record cannot be checked, and this searcher refuses rather than inventing one.

**Each draw has its own generator, derived from the run's seed.** The draw for
candidate *n* comes from ``derive_seed(seed, "optimization", "random", space_id,
n)`` - a keyed digest, as Module 001 defines it - rather than from a single
generator advanced *n* times. Three properties follow: candidate *n* is the same
whether it was the first drawn or the four-hundredth; a parallel run draws exactly
what a sequential one does; and resuming a study after two hundred candidates
continues the same sequence rather than starting a new one.

**Every parameter consumes exactly one uniform draw, in dependency order.** An
inactive conditional parameter consumes none. The mapping from a draw to a value is
arithmetic and lives in :meth:`~aqrp.optimization.space.ParameterSpec.sample`, so
the sequence depends on this module rather than on the standard library's
implementation of ``choice`` or ``randrange``.

**Duplicates are refused rather than counted twice.** By default the searcher
redraws - deterministically, from the next draw index - until it finds a
configuration it has not already proposed, up to a stated number of attempts, and
records the attempt count on the candidate. A caller who wants the raw sequence,
duplicates included, sets ``unique=False`` and gets exactly that. Neither choice is
hidden: both appear in the searcher options, which are part of the run's identity.
"""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING, Any, Final

from aqrp.core.determinism import seeded_random
from aqrp.optimization.enums import SearchFamily
from aqrp.optimization.errors import OptimizationConfigError
from aqrp.optimization.searchers.base import BaseSearcher, SearcherSpec

if TYPE_CHECKING:
    from aqrp.optimization.space import Configuration

__all__ = ["RANDOM_SEARCHER", "RNG_ALGORITHM", "RandomSearcher"]

#: The generator behind every draw, recorded on the result. Named rather than
#: assumed, because "random search with seed 7" reproduces nothing unless the reader
#: knows which generator consumed the seed.
RNG_ALGORITHM: Final[str] = "python.random.Random (Mersenne Twister MT19937)"

#: How many times a unique draw is retried before the searcher declares itself
#: exhausted. A space smaller than the budget runs out of new configurations, and
#: saying so is better than spending the rest of the budget on duplicates.
DEFAULT_MAX_ATTEMPTS: Final[int] = 100

#: What ``random`` is, as the CLI prints it and as a result records it.
RANDOM_SEARCHER: Final[SearcherSpec] = SearcherSpec(
    searcher_id="random",
    name="Random search",
    family=SearchFamily.STOCHASTIC,
    definition=(
        "Draws configurations uniformly from each parameter's declared domain, one "
        f"uniform variate per active parameter in dependency order, from {RNG_ALGORITHM} "
        "seeded per draw from the run's recorded seed. The same seed, space and engine "
        "version reproduce the same candidates in the same order."
    ),
    limitations=(
        "Offers no coverage guarantee: a region of the space that no draw landed in "
        "was not searched, and the number of draws is not evidence about the region "
        "between them. Requires an explicit candidate budget, because the method does "
        "not terminate on its own."
    ),
    requires_seed=True,
    supports_conditional=True,
)


class RandomSearcher(BaseSearcher):
    """Draws configurations from the space under the run's recorded seed.

    Example:
        >>> from aqrp.optimization.budget import BudgetSpec
        >>> from aqrp.optimization.space import ParameterSpec, SearchSpace
        >>> space = SearchSpace(parameters=(ParameterSpec.integer("n", low=1, high=8, step=1),))
        >>> first = RandomSearcher()
        >>> first.start(space, seed=20260819, budget=BudgetSpec(max_candidates=4), options={})
        >>> second = RandomSearcher()
        >>> second.start(space, seed=20260819, budget=BudgetSpec(max_candidates=4), options={})
        >>> first.ask(4) == second.ask(4)
        True
    """

    def __init__(self) -> None:
        """Build a random searcher that has not yet been started."""
        super().__init__()
        self._draw = 0
        self._seen: set[str] = set()
        self._exhausted = False
        self._attempts: dict[str, int] = {}

    @property
    def spec(self) -> SearcherSpec:
        """Return what this searcher is."""
        return RANDOM_SEARCHER

    def _on_start(self) -> None:
        """Reset the draw counter and the set of configurations already proposed.

        Raises:
            OptimizationConfigError: If the run declared no candidate or evaluation
                budget. A stochastic search with no bound does not terminate, and
                choosing a sample size for the caller would be choosing how many
                trials their multiple-testing correction has to account for.
        """
        if self._budget is not None and not self._budget.bounds_candidates:
            message = "a random search requires an explicit candidate or evaluation budget"
            raise OptimizationConfigError(
                message,
                context={
                    "searcher_id": self.spec.searcher_id,
                    "hint": "set BudgetSpec(max_candidates=...) or max_evaluations=...",
                },
            )
        self._draw = 0
        self._seen = set()
        self._attempts = {}
        self._exhausted = False

    def ask(self, count: int) -> tuple[Configuration, ...]:
        """Return the next drawn configurations.

        Args:
            count: How many are wanted.

        Returns:
            Up to ``count`` configurations. Fewer - including none - when unique
            draws have run out, which happens when the space holds fewer distinct
            configurations than the budget allows and is reported as exhaustion
            rather than filled with repeats.
        """
        if count <= 0 or self._exhausted:
            return ()
        unique = bool(self.option("unique", fallback=True))
        attempts_allowed = int(self.option("max_attempts", fallback=DEFAULT_MAX_ATTEMPTS))
        produced: list[Configuration] = []
        while len(produced) < count:
            drawn = self._next_unique(unique=unique, attempts_allowed=attempts_allowed)
            if drawn is None:
                self._exhausted = True
                break
            produced.append(drawn)
        self._produced += len(produced)
        return tuple(produced)

    def _next_unique(self, *, unique: bool, attempts_allowed: int) -> Configuration | None:
        """Draw the next configuration, skipping duplicates when asked to.

        Args:
            unique: Whether a configuration already proposed is redrawn.
            attempts_allowed: How many draws to make before giving up.

        Returns:
            The configuration, or ``None`` when no new one was found within the
            allowed attempts.
        """
        for attempt in range(max(attempts_allowed, 1)):
            configuration = self._draw_one()
            fingerprint = configuration.fingerprint()
            if not unique or fingerprint not in self._seen:
                self._seen.add(fingerprint)
                self._attempts[fingerprint] = attempt + 1
                return configuration
        return None

    def _draw_one(self) -> Configuration:
        """Draw one configuration from its own generator.

        Returns:
            The configuration. The generator is derived from the run's seed and the
            draw index, so this draw is the same whatever order the draws were made
            in and whichever thread made it.
        """
        rng = seeded_random(self._seed, "optimization", "random", self.space.space_id, self._draw)
        self._draw += 1
        return self.space.sample(rng)

    def attempts_for(self, fingerprint: str) -> int:
        """Return how many draws it took to reach one configuration.

        Args:
            fingerprint: The configuration's fingerprint.

        Returns:
            The attempt count, or zero when this searcher did not produce it.
            Recorded on the candidate so that a study whose space was nearly
            exhausted can be seen to have been.
        """
        return self._attempts.get(fingerprint, 0)

    @property
    def is_exhausted(self) -> bool:
        """Return whether unique draws have run out."""
        return self._exhausted

    def describe(self) -> dict[str, Any]:
        """Return what the searcher is, what it has drawn and how."""
        return {
            **super().describe(),
            "rng": RNG_ALGORITHM,
            "rng_python": sys.version.split()[0],
            "draws": self._draw,
            "distinct": len(self._seen),
            "derivation": "derive_seed(seed, 'optimization', 'random', space_id, draw_index)",
        }
