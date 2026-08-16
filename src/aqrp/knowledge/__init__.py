"""Module 024 - Knowledge base.

**Status: planned.** This package is declared in ``architecture.yaml`` and
reserved by the roadmap; it is created by Module 024. The scope and the
boundary rules below are already binding: they are what the architecture
checker enforces, and what any implementation must satisfy.

Scope
    The platform's accumulated understanding: which hypotheses were tested,
    which failed and why, which regimes a strategy family survives, which
    features carry signal. Negative results are first-class here - they are the
    majority of what a research programme learns, and discarding them is how a
    firm pays repeatedly for the same lesson.

Planned surface
    * ``KnowledgeBase`` - queryable store of findings.
    * ``Finding`` - a claim with its evidence and confidence.
    * ``Provenance`` - the runs supporting each claim.
    * ``Contradiction`` - detection of findings that cannot both hold.

Boundary
    Layer: **application**.
    Reads experiment records through ``aqrp.ports.experiments``; stores through
    ``aqrp.ports.storage``.

See ``docs/ROADMAP.md`` for this module's dependencies, deliverables and
completion criteria.
"""

from __future__ import annotations

__all__: list[str] = []
