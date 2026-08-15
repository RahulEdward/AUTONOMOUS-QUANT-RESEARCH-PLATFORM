"""Module 025 - Autonomous research agents.

**Status: planned.** This package is declared in ``architecture.yaml`` and
reserved by the roadmap; it is created by Module 025. The scope and the
boundary rules below are already binding: they are what the architecture
checker enforces, and what any implementation must satisfy.

Scope
    The loop that makes the platform autonomous: propose a hypothesis from the
    knowledge base, design a study, run it, interpret the outcome, record what
    was learned, and choose what to ask next. Agents are bounded by explicit
    budgets and by the same validation gates as a human researcher - an
    autonomous system that can lower its own bar will.

Planned surface
    * ``Agent`` - the protocol for an autonomous researcher.
    * ``HypothesisGenerator`` - proposals grounded in recorded results.
    * ``ExperimentPlanner`` - study design under a compute budget.
    * ``AgentPolicy`` - budgets, stopping rules and escalation.

Boundary
    Layer: **application**.
    Drives ``aqrp.research`` and reads ``aqrp.knowledge`` and ``aqrp.memory``.
    It cannot reach past them into the engine.

See ``docs/ROADMAP.md`` for this module's dependencies, deliverables and
completion criteria.
"""

from __future__ import annotations

__all__: list[str] = []
