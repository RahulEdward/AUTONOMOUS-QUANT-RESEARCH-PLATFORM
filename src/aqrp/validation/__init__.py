"""Module 018 - Validation and robustness.

**Status: planned.** This package is declared in ``architecture.yaml`` and
reserved by the roadmap; it is created by Module 018. The scope and the
boundary rules below are already binding: they are what the architecture
checker enforces, and what any implementation must satisfy.

Scope
    The package that decides whether a result is real. Walk-forward analysis,
    combinatorial purged cross-validation, embargoing, Monte Carlo permutation,
    the deflated Sharpe ratio and the probability of backtest overfitting. Its
    default posture is refusal: a candidate is rejected unless it survives
    every gate.

Planned surface
    * ``ValidationProtocol`` - the protocol every scheme implements.
    * ``WalkForward`` / ``PurgedKFold`` with embargo handling.
    * ``DeflatedSharpe`` and ``ProbabilityOfBacktestOverfitting``.
    * ``ValidationReport`` - the verdict, with every gate's evidence.

Boundary
    Layer: **application**.
    Depends on statistics and the strategy framework. Nothing may bypass a
    gate: the research orchestrator only publishes what this package passed.

See ``docs/ROADMAP.md`` for this module's dependencies, deliverables and
completion criteria.
"""

from __future__ import annotations

__all__: list[str] = []
