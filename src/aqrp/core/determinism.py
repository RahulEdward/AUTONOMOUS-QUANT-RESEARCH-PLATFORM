"""Deterministic randomness.

A research result that cannot be reproduced is not a result. Every stochastic
operation in the platform - train/test splits, bootstrap resampling, population
initialisation in an optimiser, dropout in a model - draws from a generator
whose seed is recorded alongside the result.

The mechanism is *seed derivation* rather than a single global seed. A root
seed is recorded once per run; every component derives its own generator from
that root plus a namespace string:

    >>> root = 20260803
    >>> derive_seed(root, "walk_forward", "fold-3") != derive_seed(root, "bootstrap")
    True

This gives three properties a single global seed cannot:

* Components are order-independent: adding a new consumer of randomness does
  not shift the numbers every other component sees.
* Parallel workers are reproducible: worker ``k`` derives from ``(root, k)``
  and never shares mutable generator state.
* A single fold can be re-run in isolation and produce identical numbers.
"""

from __future__ import annotations

import hashlib
import os
import random
from importlib.util import find_spec
from typing import Any, Final

from aqrp.core.constants import ENV_PREFIX
from aqrp.core.errors import ValidationError

__all__ = [
    "MAX_SEED",
    "SeedScope",
    "derive_seed",
    "numpy_available",
    "seed_all",
    "seeded_random",
    "validate_seed",
]

#: Upper bound (exclusive) for seeds. 2**32 is the widest value accepted by
#: every RNG the platform integrates with, including NumPy's legacy API.
MAX_SEED: Final[int] = 2**32

#: Environment variable an operator sets to pin the root seed for a whole
#: process tree, for example when reproducing a run on another machine.
ENV_SEED: Final[str] = f"{ENV_PREFIX}SEED"


def validate_seed(seed: int) -> int:
    """Validate that ``seed`` is usable by every supported RNG.

    Args:
        seed: The candidate root seed.

    Returns:
        The seed, unchanged.

    Raises:
        ValidationError: If the seed is negative or too large.
    """
    if not 0 <= seed < MAX_SEED:
        message = "seed out of range"
        raise ValidationError(message, context={"seed": seed, "max": MAX_SEED})
    return seed


def derive_seed(root: int, *namespace: str | int) -> int:
    """Derive a stable child seed from a root seed and a namespace path.

    The derivation is a keyed digest, so child seeds are uncorrelated with each
    other and with the root: knowing one stream tells you nothing about the
    next, which matters when the same root is reused across thousands of folds.

    Args:
        root: The run's root seed.
        *namespace: Path components identifying the consumer, for example
            ``("optimizer", "population", 7)``. Components are stringified, so
            integers and strings can be mixed freely.

    Returns:
        A seed in ``[0, MAX_SEED)``, stable across processes, platforms and
        Python versions (it depends only on BLAKE2b of the encoded path).

    Example:
        >>> derive_seed(42, "fold", 1) == derive_seed(42, "fold", 1)
        True
    """
    validate_seed(root)
    path = "/".join(str(part) for part in namespace)
    material = f"{root}:{path}".encode()
    digest = hashlib.blake2b(material, digest_size=8).digest()
    return int.from_bytes(digest, "big") % MAX_SEED


def seeded_random(root: int, *namespace: str | int) -> random.Random:
    """Return a private :class:`random.Random` for one consumer.

    A private instance is returned rather than seeding the module-level
    generator, because module-level state is shared by every library in the
    process and its sequence therefore depends on unrelated code.

    Args:
        root: The run's root seed.
        *namespace: Path components identifying the consumer.

    Returns:
        A generator seeded with the derived seed.
    """
    return random.Random(derive_seed(root, *namespace))  # noqa: S311 - research RNG, not crypto


def numpy_available() -> bool:
    """Return whether NumPy is importable in this environment.

    Returns:
        ``True`` when the ``numpy`` module can be found. Probed with
        :func:`importlib.util.find_spec` so that the kernel never imports a
        numeric stack it may not need.
    """
    return find_spec("numpy") is not None


class SeedScope:
    """A recorded root seed plus the generators derived from it.

    An instance is created once per run by the composition root, recorded in
    the experiment metadata, and passed to any component that needs randomness.
    Holding the scope - rather than a bare integer - makes the dependency
    visible in signatures and prevents components from inventing their own
    seeds.

    Example:
        >>> scope = SeedScope(20260803)
        >>> a = scope.generator("bootstrap")
        >>> b = SeedScope(20260803).generator("bootstrap")
        >>> a.random() == b.random()
        True
    """

    __slots__ = ("_root",)

    def __init__(self, root: int) -> None:
        """Initialise the scope.

        Args:
            root: The run's root seed.

        Raises:
            ValidationError: If the seed is out of range.
        """
        self._root = validate_seed(root)

    @property
    def root(self) -> int:
        """Return the root seed, for recording in experiment metadata."""
        return self._root

    def child_seed(self, *namespace: str | int) -> int:
        """Derive a seed for a named consumer.

        Args:
            *namespace: Path components identifying the consumer.

        Returns:
            The derived seed.
        """
        return derive_seed(self._root, *namespace)

    def generator(self, *namespace: str | int) -> random.Random:
        """Return a private generator for a named consumer.

        Args:
            *namespace: Path components identifying the consumer.

        Returns:
            A seeded :class:`random.Random`.
        """
        return seeded_random(self._root, *namespace)

    def as_metadata(self) -> dict[str, Any]:
        """Return the block recorded in experiment metadata.

        Returns:
            A mapping describing the seeding of this run, including whether
            ``PYTHONHASHSEED`` was pinned - unpinned hash randomisation makes
            iteration order of sets non-reproducible across processes, which
            silently breaks otherwise-deterministic pipelines.
        """
        return {
            "root_seed": self._root,
            "python_hash_seed": os.environ.get("PYTHONHASHSEED"),
            "numpy_available": numpy_available(),
        }

    def __repr__(self) -> str:
        """Return an unambiguous representation for logs and test output."""
        return f"SeedScope(root={self._root})"


def seed_all(root: int) -> dict[str, bool]:
    """Seed every global generator the platform can reach.

    This is a *compatibility* measure for third-party code that draws from
    module-level generators and offers no way to inject one. First-party code
    must use :class:`SeedScope` instead; global seeding is not composable and
    breaks down as soon as two components interleave.

    Args:
        root: The run's root seed.

    Returns:
        A mapping of generator name to whether it was successfully seeded, so
        the caller can record exactly what determinism was achieved rather than
        assuming it.
    """
    validate_seed(root)
    seeded: dict[str, bool] = {"stdlib_random": False, "numpy_legacy": False}

    random.seed(root)
    seeded["stdlib_random"] = True

    if numpy_available():
        import numpy as np  # noqa: PLC0415 - optional dependency probed above

        np.random.seed(root % MAX_SEED)
        seeded["numpy_legacy"] = True

    return seeded
