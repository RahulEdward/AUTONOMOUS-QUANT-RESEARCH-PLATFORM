"""Module 024 - Long-term memory.

**Status: planned.** This package is declared in ``architecture.yaml`` and
reserved by the roadmap; it is created by Module 024. The scope and the
boundary rules below are already binding: they are what the architecture
checker enforces, and what any implementation must satisfy.

Scope
    Working memory for agents, distinct from the knowledge base: what is
    currently being investigated, what was recently tried, what is worth
    revisiting. Bounded and summarised on purpose - an agent that carries
    unbounded history spends its budget re-reading it.

Planned surface
    * ``MemoryStore`` - append, recall and forget with retention policy.
    * ``MemoryEntry`` - a timestamped, tagged, scored observation.
    * ``Retrieval`` - relevance ranking against a current question.
    * ``Consolidation`` - promotion of durable memories into knowledge.

Boundary
    Layer: **application**.
    Persists through ``aqrp.ports.storage``. Never queried by research code
    directly; agents own it.

See ``docs/ROADMAP.md`` for this module's dependencies, deliverables and
completion criteria.
"""

from __future__ import annotations

__all__: list[str] = []
