"""Module 016 - Strategy framework.

**Status: planned.** This package is declared in ``architecture.yaml`` and
reserved by the roadmap; it is created by Module 016. The scope and the
boundary rules below are already binding: they are what the architecture
checker enforces, and what any implementation must satisfy.

Scope
    How a trading idea is expressed, parameterised, validated and executed. A
    strategy declares the data it needs, the parameters it accepts and the
    signals it produces; the framework supplies everything else. The
    declaration is what allows the platform to check automatically that a rule
    is executable in real time.

Planned surface
    * ``Strategy`` - the protocol every trading rule implements.
    * ``StrategySpec`` - declared inputs, parameters and constraints.
    * ``ParameterSpace`` - the searchable domain handed to optimisers.
    * ``StrategyRegistry`` - name-to-implementation lookup.

Boundary
    Layer: **application**.
    Consumes indicators and features; emits orders. It never touches the
    portfolio directly, so a strategy cannot silently bypass risk limits.

See ``docs/ROADMAP.md`` for this module's dependencies, deliverables and
completion criteria.
"""

from __future__ import annotations

__all__: list[str] = []
