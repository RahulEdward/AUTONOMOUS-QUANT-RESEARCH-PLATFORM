"""Module 022 - Experiment tracking and reproducibility.

**Status: planned.** This package is declared in ``architecture.yaml`` and
reserved by the roadmap; it is created by Module 022. The scope and the
boundary rules below are already binding: they are what the architecture
checker enforces, and what any implementation must satisfy.

Scope
    Implements the platform's central promise: any recorded result can be
    reproduced. Captures configuration fingerprint, root seed, code version,
    dataset fingerprint, environment and outcome, and refuses to record a
    result whose envelope is incomplete.

Planned surface
    * ``ExperimentTracker`` - the recording lifecycle.
    * ``RunManifest`` - the complete reproducibility envelope.
    * ``ArtifactRegistry`` - fingerprinted outputs.
    * ``Reproducer`` - re-execution of a recorded run, with verification.

Boundary
    Layer: **application**.
    Implements ``aqrp.ports.experiments`` semantics at the application level;
    storage is an adapter concern.

See ``docs/ROADMAP.md`` for this module's dependencies, deliverables and
completion criteria.
"""

from __future__ import annotations

__all__: list[str] = []
