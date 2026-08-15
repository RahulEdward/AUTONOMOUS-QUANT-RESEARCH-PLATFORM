"""Configuration commands: ``config show``, ``validate``, ``sources``, ``schema``.

Configuration bugs are diagnosed by answering three questions, and there is one
command for each:

* *What does the platform actually believe?* - ``config show``, which prints the
  effective tree after every layer has been merged, with secrets masked.
* *Where did it come from?* - ``config sources``, which lists the layers in
  precedence order and marks which exist.
* *What am I allowed to set?* - ``config schema``, which lists every field with
  its type, default and description.

``config validate`` is the same resolution the platform performs at start-up,
run on demand, so a deployment can be checked before anything is launched
rather than at the moment it fails.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Any

import typer
from rich.syntax import Syntax
from rich.table import Table

from aqrp.config.loader import ConfigLoader
from aqrp.config.models import PlatformConfig
from aqrp.core.errors import PlatformError
from aqrp.utils.collections import get_path
from aqrp.utils.serialization import dump_yaml

if TYPE_CHECKING:
    from pydantic.fields import FieldInfo

    from aqrp.interfaces.cli.context import CliContext

__all__ = ["build_app"]


def build_app() -> typer.Typer:
    """Build the ``config`` sub-application.

    Returns:
        The Typer application holding the configuration commands.
    """
    app = typer.Typer(help="Inspect and validate configuration.", no_args_is_help=True)
    app.command("show")(show)
    app.command("validate")(validate)
    app.command("sources")(sources)
    app.command("schema")(schema)
    return app


def show(
    ctx: typer.Context,
    path: Annotated[
        str,
        typer.Argument(help="Dotted path to display, for example logging.console."),
    ] = "",
) -> None:
    """Print the effective configuration, with secrets masked."""
    cli: CliContext = ctx.obj
    config = cli.application().config
    payload: Any = config.redacted_dump()

    if path:
        payload = get_path(payload, path, default=None)
        if payload is None:
            cli.console.print(f"[red]no such configuration path:[/red] {path}")
            raise typer.Exit(code=1)

    if cli.as_json:
        cli.emit(payload)
        return
    cli.console.print(Syntax(dump_yaml(payload), "yaml", background_color="default"))


def validate(ctx: typer.Context) -> None:
    """Resolve and validate configuration without starting the platform."""
    cli: CliContext = ctx.obj
    loader = ConfigLoader(profile=cli.profile, overrides=cli.overrides, root=cli.root)
    try:
        loaded = loader.load()
    except PlatformError as exc:
        if cli.as_json:
            cli.emit({"valid": False, **exc.to_dict()})
        else:
            cli.console.print(f"[red]invalid:[/red] {exc.message}")
            for line in exc.context.get("errors", []):
                cli.console.print(f"  - {line}")
        raise typer.Exit(code=1) from exc

    payload = {"valid": True, **loaded.provenance()}
    if cli.as_json:
        cli.emit(payload)
        return
    cli.console.print(
        f"[green]valid[/green]  profile={loaded.profile.value} fingerprint={loaded.fingerprint}"
    )


def sources(ctx: typer.Context) -> None:
    """List the configuration layers in precedence order."""
    cli: CliContext = ctx.obj
    loader = ConfigLoader(profile=cli.profile, overrides=cli.overrides, root=cli.root)
    described = [source.describe() for source in loader.sources()]

    if cli.as_json:
        cli.emit({"profile": loader.profile.value, "layers": described})
        return

    table = Table(title="Configuration layers (lowest precedence first)", box=None)
    table.add_column("#", justify="right")
    table.add_column("source")
    for index, description in enumerate(described, start=1):
        table.add_row(str(index), description)
    cli.console.print(table)


def schema(ctx: typer.Context) -> None:
    """List every configuration field with its type, default and purpose."""
    cli: CliContext = ctx.obj
    fields = list(_walk_model(PlatformConfig, prefix=""))

    if cli.as_json:
        cli.emit({"fields": fields})
        return

    table = Table(title="Configuration schema", box=None)
    table.add_column("path", style="bold")
    table.add_column("type")
    table.add_column("default")
    table.add_column("description")
    for entry in fields:
        table.add_row(entry["path"], entry["type"], entry["default"], entry["description"])
    cli.console.print(table)


def _walk_model(model: type[PlatformConfig] | Any, *, prefix: str) -> list[dict[str, str]]:
    """Flatten a pydantic model into one row per leaf field.

    Args:
        model: The model class to walk.
        prefix: Dotted path prefix accumulated by the recursion.

    Returns:
        One mapping per leaf field, in declaration order - which is the order
        the models are written in, and therefore the order that reads best.
    """
    rows: list[dict[str, str]] = []
    for name, info in model.model_fields.items():
        path = f"{prefix}.{name}" if prefix else name
        annotation = info.annotation
        if _is_model(annotation):
            rows.extend(_walk_model(annotation, prefix=path))
            continue
        rows.append(
            {
                "path": path,
                "type": _render_type(annotation),
                "default": _render_default(info),
                "description": info.description or "",
            }
        )
    return rows


def _is_model(annotation: Any) -> bool:
    """Return whether an annotation is a nested configuration section.

    Args:
        annotation: The field annotation.

    Returns:
        ``True`` when the annotation is a pydantic model class.
    """
    return isinstance(annotation, type) and hasattr(annotation, "model_fields")


def _render_type(annotation: Any) -> str:
    """Render a field annotation compactly.

    Args:
        annotation: The field annotation.

    Returns:
        A short type description suitable for a table cell.
    """
    if annotation is None:
        return "any"
    name = getattr(annotation, "__name__", None)
    return name if isinstance(name, str) else str(annotation).replace("typing.", "")


def _render_default(info: FieldInfo) -> str:
    """Render a field's default value.

    Args:
        info: The pydantic field metadata.

    Returns:
        The default rendered for display; factory-built defaults are shown as
        ``<section>`` rather than being constructed, since constructing them
        here would run validators for the sake of a help table.
    """
    if info.default_factory is not None:
        return "<section>"
    if info.is_required():
        return "<required>"
    return repr(info.default)
