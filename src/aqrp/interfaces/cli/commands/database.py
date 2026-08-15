"""Database commands: ``status``, ``migrate``, ``check``, ``backup``, ``vacuum``.

The operator's interface to the store. Each command wraps one function from
:mod:`aqrp.database` and adds nothing but rendering - the CLI layer is thin by
contract, and an operation that only exists behind a command is an operation
the platform's own code cannot perform.

``migrate`` is separate from start-up on purpose. Bringing a schema forward is
a deliberate act with a report attached; doing it automatically would mean any
invocation, including ``--help``, could alter a production database.
"""

from __future__ import annotations

from pathlib import Path  # noqa: TC003 - Typer resolves option annotations at runtime
from typing import TYPE_CHECKING, Annotated, Any

import typer
from rich.table import Table

from aqrp.core.errors import PlatformError
from aqrp.database.engine import Database
from aqrp.database.maintenance import (
    backup as run_backup,
    integrity_check,
    table_statistics,
    vacuum as run_vacuum,
)
from aqrp.database.migrations import migrate as run_migrate, migration_history, plan_migrations

if TYPE_CHECKING:
    from aqrp.interfaces.cli.context import CliContext

__all__ = ["build_app", "register"]


def build_app() -> typer.Typer:
    """Return the ``db`` sub-application.

    Returns:
        The Typer application, ready to mount.
    """
    app = typer.Typer(help="Inspect and maintain the platform database.", no_args_is_help=True)
    register(app)
    return app


def register(app: typer.Typer) -> None:
    """Attach the database commands to an application.

    Args:
        app: The Typer application to extend.
    """
    app.command()(status)
    app.command()(migrate)
    app.command()(history)
    app.command()(check)
    app.command()(backup)
    app.command()(vacuum)


def _database(ctx: typer.Context) -> Database:
    """Resolve the engine from the CLI context.

    Args:
        ctx: The Typer context.

    Returns:
        The started engine.

    Raises:
        typer.Exit: If the application cannot be built.
    """
    cli: CliContext = ctx.obj
    try:
        application = cli.application(setup_logging=False)
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=1) from error

    database = application.container.resolve(Database)
    database.start()
    return database


def status(ctx: typer.Context) -> None:
    """Show connection health, schema version and table sizes."""
    cli: CliContext = ctx.obj
    database = _database(ctx)
    try:
        health = database.health_check()
        plan = plan_migrations(database)
        tables = table_statistics(database)
        payload: dict[str, Any] = {
            **health.as_dict(),
            "pending_migrations": [m.version for m in plan.pending],
            "drift": list(plan.drift),
            "tables": [
                {"name": entry.name, "rows": entry.rows, "indexes": entry.indexes}
                for entry in tables
            ],
            "statistics": database.statistics.as_dict(),
        }

        if cli.as_json:
            cli.emit(payload)
            return

        summary = Table(title="Database", show_header=False, box=None)
        summary.add_row("[bold]backend[/bold]", health.backend)
        summary.add_row("[bold]target[/bold]", health.target)
        summary.add_row(
            "[bold]healthy[/bold]",
            "[green]yes[/green]" if health.healthy else f"[red]no: {health.detail}[/red]",
        )
        summary.add_row("[bold]schema[/bold]", str(health.schema_version))
        summary.add_row("[bold]pool[/bold]", f"{health.pool_available}/{health.pool_size} idle")
        if plan.pending:
            summary.add_row(
                "[bold]pending[/bold]",
                f"[yellow]{', '.join(str(m.version) for m in plan.pending)}[/yellow]",
            )
        for detail in plan.drift:
            summary.add_row("[bold]drift[/bold]", f"[red]{detail}[/red]")
        cli.console.print(summary)

        if tables:
            grid = Table(title="Tables", box=None)
            grid.add_column("table", style="bold")
            grid.add_column("rows", justify="right")
            grid.add_column("indexes", justify="right")
            for entry in tables:
                grid.add_row(entry.name, f"{entry.rows:,}", str(entry.indexes))
            cli.console.print(grid)
    finally:
        database.stop()


def migrate(
    ctx: typer.Context,
    dry_run: Annotated[
        bool,
        typer.Option(help="Report what would be applied without applying it."),
    ] = False,
) -> None:
    """Bring the schema up to the version this build understands."""
    cli: CliContext = ctx.obj
    database = _database(ctx)
    try:
        if dry_run:
            plan = plan_migrations(database)
            if cli.as_json:
                cli.emit(
                    {
                        "current": plan.current,
                        "target": plan.target,
                        "pending": [{"version": m.version, "name": m.name} for m in plan.pending],
                        "drift": list(plan.drift),
                    }
                )
            else:
                for line in plan.describe():
                    cli.console.print(line)
            return

        report = run_migrate(database)
        if cli.as_json:
            cli.emit(report.as_dict())
        elif report.changed:
            cli.console.print(
                f"[green]applied {report.applied} -> schema v{report.to_version}[/green] "
                f"in {report.duration_ms:.0f} ms"
            )
        else:
            cli.console.print(f"schema is already at v{report.to_version}")
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=1) from error
    finally:
        database.stop()


def history(ctx: typer.Context) -> None:
    """List the migrations recorded in this database."""
    cli: CliContext = ctx.obj
    database = _database(ctx)
    try:
        entries = migration_history(database)
        if cli.as_json:
            cli.emit({"migrations": entries})
            return

        if not entries:
            cli.console.print("no migrations have been applied")
            return

        grid = Table(title="Migrations", box=None)
        for column in ("version", "name", "applied", "checksum"):
            grid.add_column(column)
        for entry in entries:
            grid.add_row(
                str(entry["version"]),
                str(entry["name"]),
                str(entry["applied_at"]),
                str(entry["checksum"]),
            )
        cli.console.print(grid)
    finally:
        database.stop()


def check(ctx: typer.Context) -> None:
    """Verify database integrity and the platform's own invariants."""
    cli: CliContext = ctx.obj
    database = _database(ctx)
    try:
        report = integrity_check(database)
        if cli.as_json:
            cli.emit(report.as_dict())
        else:
            colour = "green" if report.sound else "red"
            for line in report.describe():
                cli.console.print(f"[{colour}]{line}[/{colour}]")

        if not report.sound:
            raise typer.Exit(code=1)
    finally:
        database.stop()


def backup(
    ctx: typer.Context,
    destination: Annotated[
        Path,
        typer.Argument(help="Where to write the snapshot."),
    ],
) -> None:
    """Take a consistent snapshot of the database."""
    cli: CliContext = ctx.obj
    database = _database(ctx)
    try:
        report = run_backup(database, destination)
        if cli.as_json:
            cli.emit(report.as_dict())
        else:
            cli.console.print(
                f"[green]wrote {report.path}[/green] "
                f"({report.size_bytes / (1024 * 1024):.1f} MiB "
                f"in {report.duration_ms:.0f} ms)"
            )
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=1) from error
    finally:
        database.stop()


def vacuum(ctx: typer.Context) -> None:
    """Rebuild the database, reclaiming space and defragmenting.

    Not cheap: the whole file is rewritten and a second copy exists on disk
    while it runs. Offered as a command rather than run on a timer for that
    reason.
    """
    cli: CliContext = ctx.obj
    database = _database(ctx)
    try:
        result = run_vacuum(database)
        if cli.as_json:
            cli.emit(result)
        else:
            reclaimed = int(result["reclaimed_bytes"])
            cli.console.print(
                f"[green]reclaimed {reclaimed / (1024 * 1024):.1f} MiB[/green] "
                f"in {result['duration_ms']:.0f} ms"
            )
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=1) from error
    finally:
        database.stop()
