"""The perturbation families, and the catalogue a run draws its checks from.

One module per thing a perturbation reads, which is the organisation Module 018's
``checks`` sub-package and Module 019's ``catalogue`` both use:

``base``
    The applier contract, the registry, and the outcome of applying one
    perturbation.
``windows``
    Sample stability, temporal segments, rolling windows, start and end dates -
    every dimension that reduces to a contiguous run of observations.
``trades``
    Trade influence, long/short stability, instrument attribution and reordering -
    every dimension that changes which completed trades are counted.
``costs``
    Execution cost, slippage, spread and commission sensitivity, through Module
    014's re-costing path where a stream is available and through recorded-cost
    multipliers where it is not.
``regimes``
    Regime and session stability, over labels the caller supplied.
``quality``
    Data-quality and missing-data sensitivity, against Module 018's own findings.
``supplied``
    Parameter sensitivity - completed results the caller ran - and the identity
    scenario.

:func:`default_registry` assembles the twenty-one checks these six modules
declare, which between them cover all fifteen robustness families.
It builds a *new* registry on each call rather than returning a module-level
singleton, for the reason Module 019's catalogue does the same: a registry shared
by every caller in a process is a registry whose contents depend on what else the
process happened to import, and a caller's own check would silently change what
another caller's analysis evaluated.
"""

from __future__ import annotations

from aqrp.robustness.perturbations import costs, quality, regimes, supplied, trades, windows
from aqrp.robustness.perturbations.base import (
    Applier,
    PerturbationRegistry,
    PerturbationResult,
    Skip,
)

__all__ = [
    "Applier",
    "PerturbationRegistry",
    "PerturbationResult",
    "Skip",
    "all_checks",
    "default_registry",
]

#: Every module that declares checks, in the order their families are documented.
_MODULES = (supplied, windows, trades, costs, regimes, quality)


def all_checks() -> tuple[tuple[object, Applier], ...]:
    """Return every declared check, as specification and applier pairs.

    Returns:
        The pairs, in declaration order. Used by :func:`default_registry`, and
        exposed so a caller assembling a restricted registry can start from the
        full set rather than reproducing it.
    """
    found: list[tuple[object, Applier]] = []
    for module in _MODULES:
        found.extend(module.CHECKS)
    return tuple(found)


def default_registry() -> PerturbationRegistry:
    """Return a registry holding every check this package declares.

    Returns:
        A new registry each call. Twenty-one checks spanning all fifteen
        robustness families, between them covering eleven perturbation kinds.

    Example:
        >>> registry = default_registry()
        >>> len(registry)
        21
        >>> "check.cost.slippage" in registry
        True
        >>> default_registry() is not default_registry()
        True
    """
    registry = PerturbationRegistry()
    for module in _MODULES:
        for spec, applier in module.CHECKS:
            registry.register(spec, applier)
    return registry
