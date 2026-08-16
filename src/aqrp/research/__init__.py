"""Module 023 - Research orchestration.

**Status: planned.** This package is declared in ``architecture.yaml`` and
reserved by the roadmap; it is created by Module 023. The scope and the
boundary rules below are already binding: they are what the architecture
checker enforces, and what any implementation must satisfy.

Scope
    Composes the lower layers into a study: state a hypothesis, define the
    search, run it, validate it, record it, report it. This is where the
    platform's method is encoded - the order of operations that makes a result
    trustworthy - rather than left to whoever writes the script.

Planned surface
    * ``Study`` - a hypothesis with its search, gates and success criteria.
    * ``ResearchPipeline`` - the ordered stages of a study.
    * ``HypothesisRegistry`` - what has been asked, and what was answered.
    * ``StudyReport`` - the publishable artefact.

Boundary
    Layer: **application**.
    The top of the application layer: it may use every research package below
    it, and nothing below may use it.

See ``docs/ROADMAP.md`` for this module's dependencies, deliverables and
completion criteria.
"""

from __future__ import annotations

__all__: list[str] = []
