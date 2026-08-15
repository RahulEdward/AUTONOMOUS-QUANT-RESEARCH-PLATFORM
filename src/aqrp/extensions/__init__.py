"""Module 031 - Optional subsystems.

**Status: planned.** This package is declared in ``architecture.yaml`` and
reserved by the roadmap; it is created by Module 031. The scope and the
boundary rules below are already binding: they are what the architecture
checker enforces, and what any implementation must satisfy.

Scope
    The sanctioned namespace for capability that is genuinely optional:
    experimental research methods, firm-specific integrations, alternative back
    ends. Extensions may be enabled per deployment and may be removed without
    touching anything else - which is precisely the property that keeps
    experimental code out of the core.

Planned surface
    * One subpackage per extension, each self-contained.
    * ``ExtensionSpec`` - declared capability, configuration and status.
    * Deprecation and removal policy for experimental capability.

Boundary
    Layer: **extensibility**.
    Extensions consume the same public API as third-party plugins. They have no
    privileged access, so nothing can come to depend on one.

See ``docs/ROADMAP.md`` for this module's dependencies, deliverables and
completion criteria.
"""

from __future__ import annotations

__all__: list[str] = []
