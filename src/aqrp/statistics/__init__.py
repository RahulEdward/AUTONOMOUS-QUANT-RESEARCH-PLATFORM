"""Module 017 - Performance statistics.

**Status: planned.** This package is declared in ``architecture.yaml`` and
reserved by the roadmap; it is created by Module 017. The scope and the
boundary rules below are already binding: they are what the architecture
checker enforces, and what any implementation must satisfy.

Scope
    The measurement layer: returns, risk-adjusted ratios, drawdown analytics,
    tail measures, exposure and trade statistics. Every metric declares its
    annualisation convention and its assumptions, so two numbers reported under
    one name are actually comparable.

Planned surface
    * ``Metric`` - a named, documented, unit-aware measurement.
    * ``PerformanceSummary`` - the standard report block.
    * ``DrawdownAnalysis`` - depth, duration and recovery.
    * ``TradeStatistics`` - per-trade distributions and streaks.

Boundary
    Layer: **application**.
    Pure functions over an equity curve and a trade list. No I/O, so every
    metric is verifiable against a hand-computed example.

See ``docs/ROADMAP.md`` for this module's dependencies, deliverables and
completion criteria.
"""

from __future__ import annotations

__all__: list[str] = []
