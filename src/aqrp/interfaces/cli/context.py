"""Shared state for CLI invocations.

Every command needs the same three things: the global options the user typed,
a way to render output as either a table or JSON, and a lazily built
application. Putting them in one object passed through Typer's context keeps
each command function to its actual job.

Laziness matters here. ``aqrp version`` must work in a directory with no
configuration at all, and ``aqrp config validate`` must be able to *report* a
configuration error rather than crash while constructing itself. So the
application is built on first request, not when the CLI starts.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from rich.console import Console

from aqrp.bootstrap.application import Application, create_application
from aqrp.utils.serialization import dump_json

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["CliContext"]


@dataclass(slots=True)
class CliContext:
    """Global CLI options and lazily constructed platform access.

    Attributes:
        profile: Profile requested with ``--profile``.
        overrides: Values supplied with ``--set key=value``.
        root: Project root supplied with ``--root``.
        as_json: Render machine-readable output instead of tables.
        colour: Whether ANSI colour is permitted.
    """

    profile: str | None = None
    overrides: dict[str, Any] = field(default_factory=dict)
    root: Path | None = None
    as_json: bool = False
    colour: bool = True
    _application: Application | None = field(default=None, repr=False)
    _console: Console | None = field(default=None, repr=False)

    @property
    def console(self) -> Console:
        """Return the output console, created on first use.

        Returns:
            A :class:`rich.console.Console` honouring ``--no-colour``.
        """
        if self._console is None:
            self._console = Console(no_color=not self.colour, soft_wrap=False)
        return self._console

    def application(self, *, setup_logging: bool = False) -> Application:
        """Return the platform instance, building it on first request.

        Args:
            setup_logging: Configure the logging topology. Off by default for
                CLI use: a command that prints a table should not also start
                writing log files, and its diagnostics belong on the terminal.

        Returns:
            The wired application, cached for the rest of the invocation.

        Raises:
            ConfigurationError: If configuration cannot be resolved.
        """
        if self._application is None:
            self._application = create_application(
                profile=self.profile,
                overrides=self.overrides,
                root=self.root,
                setup_logging=setup_logging,
                colour=self.colour,
            )
        return self._application

    def emit(self, payload: Any) -> None:
        """Print a machine-readable payload.

        Args:
            payload: A JSON-serialisable value.
        """
        self.console.print_json(dump_json(payload, indent=None))
