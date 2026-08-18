"""Module 020 - Strategy validation and robustness.

**Status: planned.** This package is declared in ``architecture.yaml`` and
reserved by the roadmap; it is created by Module 020. The scope and the
boundary rules below are already binding: they are what the architecture
checker enforces, and what any implementation must satisfy.

It was previously reserved under the name ``validation``. That name now belongs
to Module 018, which validates *data*; this package validates *results*, and the
two are different questions asked of different objects. The split is recorded in
`ADR-0026 <../../../docs/adr/0026-data-validation-is-module-018.md>`_.

Scope
    The package that decides whether a result is real. Walk-forward analysis,
    combinatorial purged cross-validation, embargoing, Monte Carlo permutation,
    the deflated Sharpe ratio and the probability of backtest overfitting. Its
    default posture is refusal: a candidate is rejected unless it survives
    every gate.

Planned surface
    * ``RobustnessProtocol`` - the protocol every scheme implements.
    * ``WalkForward`` / ``PurgedKFold`` with embargo handling.
    * ``DeflatedSharpe`` and ``ProbabilityOfBacktestOverfitting``.
    * ``RobustnessReport`` - the verdict, with every gate's evidence.

Boundary
    Layer: **application**.
    Depends on statistics and the strategy framework. Nothing may bypass a
    gate: the research orchestrator only publishes what this package passed.

See ``docs/ROADMAP.md`` for this module's dependencies, deliverables and
completion criteria.
"""

from __future__ import annotations

__all__: list[str] = []
