"""Module 027 - Charting.

**Status: planned.** This package is declared in ``architecture.yaml`` and
reserved by the roadmap; it is created by Module 027. The scope and the
boundary rules below are already binding: they are what the architecture
checker enforces, and what any implementation must satisfy.

Scope
    Deterministic chart generation: equity curves, drawdown envelopes, return
    distributions, parameter surfaces, walk-forward timelines. Determinism is a
    requirement, not a nicety - a chart that differs between runs of the same
    study cannot be used as evidence.

Planned surface
    * ``Chart`` - a specification, separate from its rendering.
    * ``ChartRenderer`` - static image and interactive back ends.
    * ``ChartTheme`` - one visual language across every artefact.
    * The standard chart catalogue used by tear sheets.

Boundary
    Layer: **application**.
    Takes plain data structures, never a live portfolio, so charts can be
    regenerated from stored results alone.

See ``docs/ROADMAP.md`` for this module's dependencies, deliverables and
completion criteria.
"""

from __future__ import annotations

__all__: list[str] = []
