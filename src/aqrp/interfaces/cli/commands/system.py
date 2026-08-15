"""System commands: ``version``, ``paths``, ``doctor``.

``doctor`` is the one that earns its place. Before a long study is launched -
often on a machine the author has never logged into - it answers, in one
command, whether this deployment can actually run: can configuration be
resolved, are the runtime directories writable, is logging going where it is
supposed to, which plugins loaded, and is the architecture contract intact.

Everything it checks is something that has silently broken a run somewhere.
"""

from __future__ import annotations

import platform
import sys
from typing import TYPE_CHECKING, Annotated, Any

import typer
from rich.table import Table

from aqrp.__about__ import version_info
from aqrp.core.errors import PlatformError
from aqrp.database.engine import Database
from aqrp.database.migrations import plan_migrations
from aqrp.observability.logging.setup import active_runtime

if TYPE_CHECKING:
    from aqrp.interfaces.cli.context import CliContext

__all__ = ["doctor", "paths", "register", "version"]


def register(app: typer.Typer) -> None:
    """Attach the system commands to an application.

    Args:
        app: The Typer application to extend.
    """
    app.command()(version)
    app.command()(paths)
    app.command()(doctor)


def version(ctx: typer.Context) -> None:
    """Show platform version and interpreter information."""
    cli: CliContext = ctx.obj
    payload = {
        **version_info(),
        "python": sys.version.split()[0],
        "implementation": platform.python_implementation(),
        "platform": platform.platform(terse=True),
    }
    if cli.as_json:
        cli.emit(payload)
        return

    table = Table(title="AQRP", show_header=False, box=None)
    for key, value in payload.items():
        table.add_row(f"[bold]{key}[/bold]", str(value))
    cli.console.print(table)


def paths(ctx: typer.Context) -> None:
    """Show where this instance reads from and writes to."""
    cli: CliContext = ctx.obj
    workspace = cli.application().workspace
    described = workspace.describe()

    if cli.as_json:
        cli.emit(described)
        return

    table = Table(title="Workspace", box=None)
    table.add_column("role", style="bold")
    table.add_column("path")
    for role, path in described.items():
        table.add_row(role, path)
    cli.console.print(table)


def doctor(
    ctx: typer.Context,
    strict: Annotated[
        bool,
        typer.Option(help="Exit non-zero on warnings as well as failures."),
    ] = False,
) -> None:
    """Diagnose whether this deployment is ready to run work."""
    cli: CliContext = ctx.obj
    checks: list[dict[str, Any]] = []

    def record(name: str, status: str, detail: str) -> None:
        checks.append({"check": name, "status": status, "detail": detail})

    try:
        app = cli.application(setup_logging=True)
    except PlatformError as exc:
        record("configuration", "fail", str(exc))
        _render(cli, checks)
        raise typer.Exit(code=1) from exc

    record(
        "configuration",
        "ok",
        f"profile={app.profile.value} fingerprint={app.loaded.fingerprint}",
    )

    for directory in app.config.paths.runtime_directories:
        if directory.is_dir():
            record(f"directory:{directory.name}", "ok", str(directory))
        else:
            record(f"directory:{directory.name}", "fail", f"missing: {directory}")

    runtime = active_runtime()
    if runtime is None:
        record("logging", "warn", "logging is not configured")
    else:
        record("logging", "ok", "; ".join(runtime.describe()))

    plugin_names = app.plugins.names()
    record(
        "plugins",
        "ok",
        ", ".join(plugin_names) if plugin_names else "none loaded",
    )

    # The database is checked here rather than only under `aqrp db status`
    # because "can this deployment run work?" is not answerable without it, and
    # an unreachable store is otherwise discovered at the first write - which in
    # a long study is hours in.
    status, detail = _database_check(app.container.resolve(Database))
    record("database", status, detail)

    if app.config.research.max_workers == 0 and app.profile.is_production:
        record("workers", "fail", "research.max_workers must be explicit in production")
    else:
        record("workers", "ok", f"max_workers={app.config.research.max_workers}")

    _render(cli, checks)

    failed = any(check["status"] == "fail" for check in checks)
    warned = any(check["status"] == "warn" for check in checks)
    if failed or (strict and warned):
        raise typer.Exit(code=1)


def _database_check(database: Database) -> tuple[str, str]:
    """Assess the database for the diagnostic table.

    Args:
        database: The engine.

    Returns:
        A ``(status, detail)`` pair. An uncreated schema is a *warning* rather
        than a failure: a fresh deployment has not gone wrong, it has not been
        migrated yet, and the detail says which command fixes it. Checksum
        drift is a failure, because it means two deployments claim the same
        schema version and are not the same.
    """
    database.start()
    try:
        health = database.health_check()
        if not health.healthy:
            return "fail", health.detail or "unreachable"
        if health.schema_version is None:
            return "warn", f"{health.target}: schema not created; run 'aqrp db migrate'"

        plan = plan_migrations(database)
        if plan.drift:
            return "fail", "; ".join(plan.drift)
        if plan.pending:
            pending = ", ".join(str(migration.version) for migration in plan.pending)
            return "warn", f"pending migrations: {pending}"
        detail = (
            f"{health.backend} schema v{health.schema_version} "
            f"({health.latency_ms:.1f} ms, pool {health.pool_size})"
        )
        return "ok", detail
    finally:
        database.stop()


def _render(cli: CliContext, checks: list[dict[str, Any]]) -> None:
    """Render diagnostic results.

    Args:
        cli: The invocation context.
        checks: Collected results.
    """
    if cli.as_json:
        cli.emit({"checks": checks})
        return

    styles = {"ok": "green", "warn": "yellow", "fail": "red"}
    table = Table(title="Diagnostics", box=None)
    table.add_column("check", style="bold")
    table.add_column("status")
    table.add_column("detail")
    for check in checks:
        status = str(check["status"])
        table.add_row(
            str(check["check"]),
            f"[{styles.get(status, 'white')}]{status.upper()}[/]",
            str(check["detail"]),
        )
    cli.console.print(table)
