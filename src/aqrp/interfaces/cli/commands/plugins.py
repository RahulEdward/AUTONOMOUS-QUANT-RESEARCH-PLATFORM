"""Plugin commands: ``plugins list``, ``plugins discover``.

The distinction between the two is the point of having both.

``list`` shows what this instance *loaded*, which is what a run manifest will
record and therefore what actually shaped a result.

``discover`` shows what is *installed and advertised*, without loading
anything. When a plugin is installed but absent from ``list``, the difference
between the two commands localises the cause immediately: denied by
configuration, incompatible API version, or a setup failure.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import typer
from rich.table import Table

from aqrp.core.errors import PlatformError
from aqrp.plugins.loader import discover_entry_point_plugins

if TYPE_CHECKING:
    from aqrp.interfaces.cli.context import CliContext

__all__ = ["build_app"]


def build_app() -> typer.Typer:
    """Build the ``plugins`` sub-application.

    Returns:
        The Typer application holding the plugin commands.
    """
    app = typer.Typer(help="Inspect the plugin system.", no_args_is_help=True)
    app.command("list")(list_loaded)
    app.command("discover")(discover)
    return app


def list_loaded(ctx: typer.Context) -> None:
    """List the plugins this instance loaded."""
    cli: CliContext = ctx.obj
    manifest = cli.application().plugins.manifest()

    if cli.as_json:
        cli.emit({"plugins": manifest})
        return

    if not manifest:
        cli.console.print("[yellow]no plugins loaded[/yellow]")
        return

    table = Table(title="Loaded plugins", box=None)
    for column in ("name", "version", "api_version", "author", "description"):
        table.add_column(column, style="bold" if column == "name" else None)
    for entry in manifest:
        table.add_row(
            str(entry["name"]),
            str(entry["version"]),
            str(entry["api_version"]),
            str(entry["author"]),
            str(entry["description"]),
        )
    cli.console.print(table)


def discover(ctx: typer.Context) -> None:
    """List plugins advertised by installed distributions, without loading them."""
    cli: CliContext = ctx.obj
    try:
        advertised = [plugin.metadata.as_dict() for plugin in discover_entry_point_plugins()]
    except PlatformError as exc:
        if cli.as_json:
            cli.emit({"error": exc.to_dict()})
        else:
            cli.console.print(f"[red]discovery failed:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    if cli.as_json:
        cli.emit({"advertised": advertised})
        return

    if not advertised:
        cli.console.print("[yellow]no plugins advertised under the 'aqrp.plugins' group[/yellow]")
        return

    table = Table(title="Advertised plugins", box=None)
    table.add_column("name", style="bold")
    table.add_column("version")
    table.add_column("api_version")
    for entry in advertised:
        table.add_row(str(entry["name"]), str(entry["version"]), str(entry["api_version"]))
    cli.console.print(table)
