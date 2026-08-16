"""Module 027 - Reporting.

**Status: planned.** This package is declared in ``architecture.yaml`` and
reserved by the roadmap; it is created by Module 027. The scope and the
boundary rules below are already binding: they are what the architecture
checker enforces, and what any implementation must satisfy.

Scope
    Turns results into documents a person can act on: study reports, validation
    summaries, performance tear sheets, comparison tables. Every report embeds
    the run manifest, so a report shared without its context still carries
    enough to reproduce what it claims.

Planned surface
    * ``Report`` - a composed document with sections and provenance.
    * ``ReportSection`` - a renderable unit with its own data contract.
    * ``Renderer`` - Markdown, HTML and PDF back ends.
    * ``TearSheet`` - the standard performance summary.

Boundary
    Layer: **application**.
    Consumes statistics and validation output; writes through
    ``aqrp.ports.storage``.

See ``docs/ROADMAP.md`` for this module's dependencies, deliverables and
completion criteria.
"""

from __future__ import annotations

__all__: list[str] = []
