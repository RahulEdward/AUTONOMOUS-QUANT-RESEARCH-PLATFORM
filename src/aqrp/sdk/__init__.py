"""Module 032 - Public Python SDK.

**Status: planned.** This package is declared in ``architecture.yaml`` and
reserved by the roadmap; it is created by Module 032. The scope and the
boundary rules below are already binding: they are what the architecture
checker enforces, and what any implementation must satisfy.

Scope
    The stable, curated surface a notebook or an external service programs
    against, versioned independently of the internals. It exists so that
    internal refactoring does not break every notebook in the firm: what the
    SDK exposes is a promise, what lives under ``aqrp.*`` is an implementation
    detail.

Planned surface
    * ``Session`` - one-call platform access for notebooks.
    * Re-exported domain types and result objects.
    * ``@public`` - the deprecation policy applied to the surface.
    * Typed stubs and a compatibility matrix per released version.

Boundary
    Layer: **interfaces**.
    Depends on the composition root; nothing depends on it. Breaking changes
    here require a major version.

See ``docs/ROADMAP.md`` for this module's dependencies, deliverables and
completion criteria.
"""

from __future__ import annotations

__all__: list[str] = []
