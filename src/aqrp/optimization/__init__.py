"""Module 020 - Optimisation engine.

**Status: planned.** This package is declared in ``architecture.yaml`` and
reserved by the roadmap; it is created by Module 020. The scope and the
boundary rules below are already binding: they are what the architecture
checker enforces, and what any implementation must satisfy.

Scope
    Searches parameter spaces: grid, random, Bayesian, evolutionary and
    population-based methods behind one interface. Every search records the
    number of configurations it evaluated, because that count is the input to
    the multiple-testing correction that decides whether the winner means
    anything.

Planned surface
    * ``Optimizer`` - the protocol every search strategy implements.
    * ``SearchSpace`` - typed, constrained parameter domains.
    * ``Objective`` - what is maximised, including penalty terms.
    * ``TrialStore`` - every evaluation, not merely the best.

Boundary
    Layer: **application**.
    Optimises anything with an objective function; it does not know that
    strategies exist. Validation gates are applied by ``aqrp.validation``.

See ``docs/ROADMAP.md`` for this module's dependencies, deliverables and
completion criteria.
"""

from __future__ import annotations

__all__: list[str] = []
