"""Feature commands: ``list``, ``describe``, ``build``.

The operator's window onto the feature catalogue. ``list`` answers "what can I
compute?" against the registry as it is *in this deployment*, including anything
a plugin registered - which is the only reliable answer, because a catalogue
printed from a document is a catalogue that is wrong as soon as someone extends
it.

``build`` runs a small feature set over a real file and prints the frame's
metadata and validation. It exists because the commonest feature-engineering
failure is a window longer than the sample, and that failure produces a column
of ``nan`` rather than an error - which one glance at the warm-up column shows
and no amount of reading the specification does.
"""

from __future__ import annotations

from pathlib import Path  # noqa: TC003 - Typer resolves option annotations at runtime
from typing import TYPE_CHECKING, Annotated

import typer
from rich.table import Table

from aqrp.core.errors import PlatformError
from aqrp.data import DataLoader, LoadOptions
from aqrp.domain.chunks import concatenate
from aqrp.features import (
    REGISTRY,
    FeatureContext,
    FeaturePipeline,
    FeatureSpec,
    PipelineOptions,
)

if TYPE_CHECKING:
    from aqrp.interfaces.cli.context import CliContext

__all__ = ["build_app", "register"]


def build_app() -> typer.Typer:
    """Return the ``features`` sub-application.

    Returns:
        The Typer application, ready to mount.
    """
    app = typer.Typer(
        help="Inspect the feature catalogue and build feature sets.",
        no_args_is_help=True,
    )
    register(app)
    return app


def register(app: typer.Typer) -> None:
    """Attach the feature commands to an application.

    Args:
        app: The Typer application to extend.
    """
    app.command("list")(list_features)
    app.command()(describe)
    app.command()(build)


def list_features(
    ctx: typer.Context,
    family: Annotated[str, typer.Option(help="Show only one family, e.g. volatility.")] = "",
) -> None:
    """List every registered feature."""
    cli: CliContext = ctx.obj
    definitions = [REGISTRY.get(name) for name in REGISTRY.names(family=family)]

    if cli.as_json:
        cli.emit(
            {
                "count": len(definitions),
                "families": list(REGISTRY.families()),
                "features": [definition.describe() for definition in definitions],
            }
        )
        return

    if not definitions:
        cli.console.print(f"[yellow]No features in family '{family}'.[/yellow]")
        cli.console.print(f"Families: {', '.join(REGISTRY.families())}")
        return

    table = Table(title=f"{len(definitions)} feature(s)", box=None)
    for column in ("factory", "kind", "parameters", "summary"):
        table.add_column(column, overflow="fold")
    for definition in definitions:
        table.add_row(
            definition.name,
            definition.kind.value
            + (" [red]LABEL[/red]" if definition.kind.is_forward_looking else ""),
            ", ".join(f"{key}={value!r}" for key, value in sorted(definition.defaults.items()))
            or "-",
            definition.summary,
        )
    cli.console.print(table)


def describe(
    ctx: typer.Context,
    factory: Annotated[str, typer.Argument(help="Factory name, e.g. volatility.atr.")],
) -> None:
    """Show one feature's parameters, outputs and requirements."""
    cli: CliContext = ctx.obj
    try:
        definition = REGISTRY.get(factory)
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=1) from error

    if cli.as_json:
        cli.emit(definition.describe())
        return

    table = Table(title=definition.name, show_header=False, box=None)
    for label, value in definition.describe().items():
        table.add_row(f"[bold]{label}[/bold]", str(value) if value not in ((), [], {}) else "-")
    cli.console.print(table)


def build(
    ctx: typer.Context,
    source: Annotated[Path, typer.Argument(help="Market-data file to featurise.")],
    feature: Annotated[
        list[str] | None,
        typer.Option("--feature", "-f", help="Factory name; repeat for several."),
    ] = None,
    workers: Annotated[int, typer.Option(help="Threads for independent features.")] = 1,
    trim: Annotated[bool, typer.Option(help="Drop the warm-up rows from the output.")] = False,
) -> None:
    """Build a feature set over a file and report the frame and its validation."""
    cli: CliContext = ctx.obj
    factories = feature or ["returns.log", "volatility.atr", "trend.slope", "volume.relative"]
    try:
        pipeline = FeaturePipeline(
            specs=tuple(FeatureSpec.of(name) for name in factories),
            options=PipelineOptions(workers=workers, trim_warmup=trim),
        )
        chunks = list(DataLoader(LoadOptions()).stream(source))
        result = pipeline.build(FeatureContext(chunk=concatenate(chunks)))
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=1) from error

    if cli.as_json:
        cli.emit(result.describe())
    else:
        for line in result.lines():
            cli.console.print(line)
    if not result.is_usable:
        raise typer.Exit(code=1)
