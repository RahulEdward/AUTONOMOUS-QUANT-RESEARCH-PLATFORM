"""Where a stage's randomness comes from, and what happens when nothing declared it.

One frozen value, :class:`SeedPolicy`, and one derivation rule. The rule is the
whole module: **a stage's seed is a digest of the run's root seed and the step's
identity, and of nothing else.**

That has three consequences worth stating separately, because each is a property
somebody will otherwise assume and be wrong about.

**Order does not reach a seed.** A stage is not handed "the third draw from the
run's generator". It is handed a number derived from its own identity, so a plan
whose steps are reordered, or whose independent stages complete in a different
order because four threads were used instead of one, hands every stage exactly the
seed it would have had. A run that seeded stages from a shared generator would
produce different numbers under parallel execution and would be, quietly, a
different study.

**A retry gets the same seed as the attempt it replaces.** The derivation covers
the step, not the attempt, because a retry exists to repeat work that failed for a
reason outside the study - a transient read, an exhausted handle - and a retry that
silently changed the random draw would be a second sample dressed as a repetition.
A caller who genuinely wants a different draw declares a second step.

**An undeclared seed is refused, not invented.** :meth:`SeedPolicy.seed_for`
raises when no root seed exists and the policy does not permit unseeded work.
Where it is permitted, the run is marked non-deterministic and the reproducibility
assessment falls to ``PARTIAL`` at best - never to ``EXACT``, because a study whose
random draws are unreproducible cannot be reproduced, whatever else is recorded.

The derivation itself is :func:`aqrp.core.determinism.derive_seed`, not a second
implementation of it. Module 001 already owns "given a root and a namespace path,
produce a stable, uncorrelated child seed in the range every RNG the platform
integrates with accepts"; a second keyed digest in this package would be a second
answer to a question the kernel has already answered, and the two would drift.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.core.determinism import MAX_SEED, derive_seed as derive_kernel_seed
from aqrp.research.errors import ResearchPlanError
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["SEED_MODULUS", "SeedPolicy", "derive_seed"]

#: The range a derived seed falls in: ``0 <= seed < 2**32``. Not this module's
#: choice - it is :data:`aqrp.core.determinism.MAX_SEED`, the widest value every RNG
#: the platform integrates with accepts. Re-exported here so a caller reading this
#: module does not have to know where it comes from, and aliased rather than
#: redefined so it cannot drift from the kernel's.
SEED_MODULUS = MAX_SEED


def derive_seed(root: int, step_id: str) -> int:
    """Return the seed for one step of a run.

    Args:
        root: The run's declared root seed.
        step_id: The step's identity.

    Returns:
        A non-negative integer below :data:`SEED_MODULUS`, derived from the two
        arguments and nothing else - no clock, no counter, no position in a list.
        The derivation is the kernel's :func:`aqrp.core.determinism.derive_seed`,
        under the ``research/stage`` namespace, so a research stage's seed is
        uncorrelated with an optimiser's fold seed drawn from the same root.

    Raises:
        ValidationError: If the root seed is outside the platform's accepted range.

    Example:
        >>> derive_seed(7, "rs-abc") == derive_seed(7, "rs-abc")
        True
        >>> derive_seed(7, "rs-abc") == derive_seed(7, "rs-abd")
        False
        >>> 0 <= derive_seed(7, "rs-abc") < SEED_MODULUS
        True
    """
    return derive_kernel_seed(root, "research", "stage", step_id)


@dataclass(frozen=True, slots=True, kw_only=True)
class SeedPolicy:
    """The randomness a plan declared.

    Attributes:
        root_seed: The run's root seed. ``None`` means the plan declared none,
            which is recorded honestly rather than replaced with a default -
            a default seed is still a seed nobody wrote down.
        overrides: Per-step seeds the plan stated explicitly, by step name. An
            override is used verbatim; it is not mixed with the root, because a
            plan that wrote down ``4242`` meant ``4242``.
        allow_unseeded: Whether a stage may proceed with no seed at all. Mirrors
            :attr:`~aqrp.research.policy.ResearchPolicy.allow_unseeded_randomness`
            and is resolved from it when a plan is built, so that the two can never
            disagree.

    Raises:
        ResearchPlanError: If the root seed or any override is negative.

    Example:
        >>> policy = SeedPolicy(root_seed=11)
        >>> policy.is_declared
        True
        >>> policy.seed_for("rs-a", name="build") == derive_seed(11, "rs-a")
        True
        >>> SeedPolicy().seed_for("rs-a", name="build", requires_randomness=False) is None
        True
    """

    root_seed: int | None = None
    overrides: Mapping[str, int] = field(default_factory=dict)
    allow_unseeded: bool = False

    def __post_init__(self) -> None:
        """Validate the declaration where it is written.

        Raises:
            ResearchPlanError: If a declared seed is outside the accepted range.
        """
        if self.root_seed is not None and not 0 <= self.root_seed < SEED_MODULUS:
            message = "a seed must be in the range every RNG the platform accepts"
            raise ResearchPlanError(
                message,
                context={"field": "root_seed", "value": self.root_seed, "max": SEED_MODULUS},
            )
        for name, value in self.overrides.items():
            if not 0 <= value < SEED_MODULUS:
                message = "a seed must be in the range every RNG the platform accepts"
                raise ResearchPlanError(
                    message,
                    context={
                        "field": "overrides",
                        "step": name,
                        "value": value,
                        "max": SEED_MODULUS,
                    },
                )

    @property
    def is_declared(self) -> bool:
        """Return whether the plan declared a root seed.

        Returns:
            ``True`` when a root seed exists. Per-step overrides alone do not make
            a plan seeded: a plan with an override for one step and nothing for the
            other five has five unseeded steps.
        """
        return self.root_seed is not None

    def seed_for(
        self,
        step_id: str,
        *,
        name: str,
        requires_randomness: bool = True,
    ) -> int | None:
        """Return the seed one step runs under.

        Args:
            step_id: The step's identity, which the derivation covers.
            name: The step's declared name, used to look up an override.
            requires_randomness: Whether the stage actually draws random numbers.
                A stage that does not is handed ``None`` and no refusal happens,
                because an unseeded deterministic stage is not a reproducibility
                problem.

        Returns:
            The override when the plan declared one, the derived seed when a root
            seed exists, or ``None`` when neither does and the stage draws nothing.

        Raises:
            ResearchPlanError: If the stage requires randomness, no seed is
                available, and the policy does not permit unseeded work. Refusing
                here rather than at the draw is deliberate: the alternative is a
                result that looks reproducible and is not.
        """
        override = self.overrides.get(name)
        if override is not None:
            return override
        if self.root_seed is not None:
            return derive_seed(self.root_seed, step_id)
        if not requires_randomness or self.allow_unseeded:
            return None
        message = (
            "this stage uses randomness and the plan declared no seed; declare one, "
            "or set allow_unseeded_randomness to run non-deterministically on purpose"
        )
        raise ResearchPlanError(message, context={"step": name, "step_id": step_id})

    def fingerprint(self) -> str:
        """Return the digest of the declaration.

        Returns:
            The digest, over the root seed, the overrides and the permission flag.
        """
        return hash_value({"kind": "research-seeds", **self.describe()})

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view.

        Returns:
            The root seed, the overrides in sorted order, and whether unseeded work
            is permitted.
        """
        return {
            "allow_unseeded": self.allow_unseeded,
            "overrides": dict(sorted(self.overrides.items())),
            "root_seed": self.root_seed,
        }

    def __str__(self) -> str:
        """Render the policy as a short operator-readable line."""
        root = "none" if self.root_seed is None else str(self.root_seed)
        return f"seeds: root={root}, overrides={len(self.overrides)}"
