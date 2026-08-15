"""Module 030 - MetaTrader 5 export.

**Status: planned.** This package is declared in ``architecture.yaml`` and
reserved by the roadmap; it is created by Module 030. The scope and the
boundary rules below are already binding: they are what the architecture
checker enforces, and what any implementation must satisfy.

Scope
    Translates a validated strategy into a MetaTrader 5 Expert Advisor, and
    verifies the translation. The verification is the hard part and the reason
    this is a module rather than a script: the generated EA must be shown to
    reproduce the platform's own backtest within a stated tolerance before it
    is trusted.

Planned surface
    * ``ExpertAdvisorGenerator`` - MQL5 emission from a strategy spec.
    * ``MQL5Template`` - the audited code templates.
    * ``TerminalAdapter`` - communication with a running terminal.
    * ``ParityReport`` - platform-versus-terminal backtest reconciliation.

Boundary
    Layer: **infrastructure**.
    Reads strategy specifications; emits source. It never imports the engine,
    so a translation bug cannot be masked by shared code.

See ``docs/ROADMAP.md`` for this module's dependencies, deliverables and
completion criteria.
"""

from __future__ import annotations

__all__: list[str] = []
