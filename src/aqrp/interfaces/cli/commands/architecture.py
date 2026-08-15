"""Architecture commands: ``architecture check``, ``layers``, ``modules``.

These expose the executable contract to an operator rather than to CI. ``check``
is what a developer runs before opening a pull request; ``layers`` and
``modules`` answer "where does this new code belong?" without requiring anyone
to read the YAML.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import typer
from rich.table import Table

from aqrp.architecture.checker import check_architecture
from aqrp.architecture.contract import load_contract
from aqrp.core.errors import PlatformError

if TYPE_CHECKING:
    from aqrp.interfaces.cli.context import CliContext

__all__ = ["build_app"]


def build_app() -> typer.Typer:
    """Build the ``architecture`` sub-application.

    Returns:
        The Typer application holding the architecture commands.
    """
    app = typer.Typer(help="Inspect and enforce the architecture contract.", no_args_is_help=True)
    app.command("check")(check)
    app.command("layers")(layers)
    app.command("modules")(modules)
    return app


def check(ctx: typer.Context) -> None:
    """Verify the source tree against the architecture contract."""
    cli: CliContext = ctx.obj
    try:
        report = check_architecture(root=cli.root)
    except PlatformError as exc:
        if cli.as_json:
            cli.emit({"ok": False, **exc.to_dict()})
        else:
            cli.console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=2) from exc

    if cli.as_json:
        cli.emit(
            {
                "ok": report.ok,
                "modules_scanned": report.modules_scanned,
                "internal_imports": len(report.edges),
                "violations": [
                    {"kind": item.kind, "detail": item.detail, "location": item.location}
                    for item in report.violations
                ],
            }
        )
    elif report.ok:
        cli.console.print(f"[green]{report.summary()}[/green]")
    else:
        cli.console.print(f"[red]{report.summary()}[/red]")
        for violation in report.violations:
            cli.console.print(f"  - {violation}")

    if not report.ok:
        raise typer.Exit(code=1)


def layers(ctx: typer.Context) -> None:
    """Show the layer stack and what each layer may import."""
    cli: CliContext = ctx.obj
    contract = load_contract(cli.root)

    if cli.as_json:
        cli.emit(
            {
                "layers": [
                    {
                        "index": layer.index,
                        "name": layer.name,
                        "packages": list(layer.packages),
                        "may_import": list(layer.may_import),
                        "allow_intra_layer": layer.allow_intra_layer,
                        "summary": layer.summary,
                    }
                    for layer in contract.layers
                ]
            }
        )
        return

    table = Table(title="Architecture layers (inner first)", box=None)
    table.add_column("#", justify="right")
    table.add_column("layer", style="bold")
    table.add_column("packages")
    table.add_column("may import")
    for layer in contract.layers:
        table.add_row(
            str(layer.index),
            layer.name,
            ", ".join(layer.packages),
            ", ".join(layer.may_import) or "-",
        )
    cli.console.print(table)


def modules(ctx: typer.Context) -> None:
    """Show the roadmap modules, their status and their dependencies."""
    cli: CliContext = ctx.obj
    contract = load_contract(cli.root)

    if cli.as_json:
        cli.emit(
            {
                "modules": [
                    {
                        "number": module.number,
                        "name": module.name,
                        "status": module.status,
                        "complexity": module.complexity,
                        "packages": list(module.packages),
                        "depends_on": list(module.depends_on),
                    }
                    for module in contract.modules
                ]
            }
        )
        return

    styles = {"complete": "green", "in_progress": "yellow", "planned": "dim"}
    table = Table(title="Roadmap modules", box=None)
    table.add_column("#", justify="right")
    table.add_column("module", style="bold")
    table.add_column("status")
    table.add_column("size", justify="center")
    table.add_column("depends on")
    for module in contract.modules:
        table.add_row(
            f"{module.number:03d}",
            module.name,
            f"[{styles.get(module.status, 'white')}]{module.status}[/]",
            module.complexity,
            ", ".join(f"{item:03d}" for item in module.depends_on) or "-",
        )
    cli.console.print(table)
