"""CLI command groups.

One module per command group. Each exposes either a ``build_app`` returning a
Typer sub-application, or a ``register`` attaching top-level commands.

Commands stay thin by contract: parse arguments, call into the platform, render
the result. A command that starts computing something has taken work that
belongs in the application layer, where it can be tested without a terminal.
"""

from __future__ import annotations

__all__: list[str] = []
