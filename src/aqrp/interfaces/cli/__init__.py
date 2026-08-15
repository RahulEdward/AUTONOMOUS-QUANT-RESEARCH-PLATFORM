"""The command-line interface.

Entry point for operators and for the schedulers that drive the platform. See
:mod:`aqrp.interfaces.cli.main` for the command tree and the exit-code
contract.

Submodules:
    commands: One module per command group.
    context: Global options and lazily built platform access.
    main: Application assembly and the top-level error boundary.
"""

from __future__ import annotations

from aqrp.interfaces.cli.main import app, build_app, run

__all__ = ["app", "build_app", "run"]
