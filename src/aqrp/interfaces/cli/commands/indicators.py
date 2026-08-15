"""Indicator commands: ``list``, ``search``, ``inspect``, ``validate``, ``run``, ``benchmark``.

The operator's window onto the indicator catalogue. ``list`` and ``search``
answer "what can I compute?" against the registry as it is *in this deployment*,
which is the only reliable answer once a plugin has extended it.

``inspect`` prints the whole contract for one indicator - its version, its
parameters and their bounds, its outputs and their warm-ups, what it reuses and
where the convention comes from. It exists because the commonest question about
an indicator is not how to call it but *which* definition of it this is, and
that question has a different answer in every package.

``validate`` checks a parameter set without computing anything, which is what a
sweep generator wants before it queues ten thousand runs.

``run`` computes a set over a real file and prints the frame and its validation,
and ``benchmark`` measures cold and warm cache over the same data. Both exist
for the same reason Module 011's ``features build`` does: the commonest failure
is a window longer than the sample, which produces a column of ``nan`` rather
than an error.
"""

from __future__ import annotations

import json
import time
from pathlib import Path  # noqa: TC003 - Typer resolves option annotations at runtime
from typing import TYPE_CHECKING, Annotated, Any

import typer
from rich.table import Table

from aqrp.core.errors import PlatformError, ValidationError
from aqrp.data import DataLoader, LoadOptions
from aqrp.domain.chunks import concatenate
from aqrp.features import FeatureContext, PipelineOptions
from aqrp.indicators import INDICATORS, IndicatorCache, IndicatorCategory, IndicatorPipeline

if TYPE_CHECKING:
    from aqrp.interfaces.cli.context import CliContext

__all__ = ["build_app", "register"]

#: What ``run`` and ``benchmark`` compute when the caller names nothing. Chosen
#: to span four categories and three smoothing conventions, so that a single
#: invocation exercises the shapes a deployment is most likely to get wrong.
DEFAULT_SET: tuple[str, ...] = ("sma", "ema", "rsi", "atr", "macd", "bollinger_bands")


def build_app() -> typer.Typer:
    """Return the ``indicators`` sub-application.

    Returns:
        The Typer application, ready to mount.
    """
    app = typer.Typer(
        help="Inspect the indicator catalogue and compute indicator sets.",
        no_args_is_help=True,
    )
    register(app)
    return app


def register(app: typer.Typer) -> None:
    """Attach the indicator commands to an application.

    Args:
        app: The Typer application to extend.
    """
    app.command("list")(list_indicators)
    app.command()(search)
    app.command()(inspect)
    app.command()(validate)
    app.command()(run)
    app.command()(benchmark)


def list_indicators(
    ctx: typer.Context,
    category: Annotated[str, typer.Option(help="Show only one category, e.g. momentum.")] = "",
) -> None:
    """List every registered indicator."""
    cli: CliContext = ctx.obj
    try:
        selected = IndicatorCategory(category) if category else None
    except ValueError as error:
        cli.console.print(
            f"[red]unknown category '{category}'; "
            f"choose from {', '.join(sorted(INDICATORS.categories()))}[/red]"
        )
        raise typer.Exit(code=1) from error

    definitions = [INDICATORS.get(name) for name in INDICATORS.list(category=selected)]
    if cli.as_json:
        cli.emit(
            {
                "count": len(definitions),
                "categories": INDICATORS.categories(),
                "indicators": [definition.describe() for definition in definitions],
            }
        )
        return

    if not definitions:
        cli.console.print(f"[yellow]No indicators in category '{category}'.[/yellow]")
        return

    table = Table(title=f"{len(definitions)} indicator(s)", box=None)
    for column in ("name", "version", "category", "parameters", "outputs", "summary"):
        table.add_column(column, overflow="fold")
    for definition in definitions:
        table.add_row(
            definition.name,
            definition.version,
            definition.category.value,
            ", ".join(f"{key}={value!r}" for key, value in definition.schema.defaults().items())
            or "-",
            ", ".join(definition.output_names()),
            definition.summary,
        )
    cli.console.print(table)


def search(
    ctx: typer.Context,
    text: Annotated[str, typer.Argument(help="Phrase to look for in names and descriptions.")],
) -> None:
    """Find indicators whose description mentions a phrase."""
    cli: CliContext = ctx.obj
    names = INDICATORS.search(text)
    if cli.as_json:
        cli.emit({"query": text, "count": len(names), "indicators": list(names)})
        return
    if not names:
        cli.console.print(f"[yellow]Nothing matches '{text}'.[/yellow]")
        return
    for name in names:
        cli.console.print(f"{name} - {INDICATORS.get(name).summary}")


def inspect(
    ctx: typer.Context,
    indicator: Annotated[str, typer.Argument(help="Indicator name, e.g. macd.")],
    parameter: Annotated[
        list[str] | None,
        typer.Option("--set", "-s", help="Override a parameter: -s period=21. Repeatable."),
    ] = None,
) -> None:
    """Show one indicator's contract, at its defaults or at a parameterisation."""
    cli: CliContext = ctx.obj
    try:
        bound = INDICATORS.get(indicator).bind(**_parse_parameters(parameter or []))
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=1) from error

    metadata = bound.metadata()
    if cli.as_json:
        cli.emit(metadata)
        return

    definition = bound.definition
    cli.console.print(f"[bold]{definition.name}[/bold] {definition.version} - {definition.summary}")
    cli.console.print(f"category: {definition.category.value}   warm-up: {bound.warmup} bar(s)")
    cli.console.print(f"formula:  {definition.formula}")
    cli.console.print(f"reference: {definition.reference}")
    cli.console.print(
        f"look-ahead: {definition.look_ahead.value}   "
        f"streaming: {definition.streaming.value}   "
        f"vectorised: {definition.vectorised}   deterministic: {definition.deterministic}"
    )

    parameters = Table(title="parameters", box=None)
    for column in ("name", "type", "value", "range", "description"):
        parameters.add_column(column, overflow="fold")
    for declaration in definition.schema:
        parameters.add_row(
            declaration.name,
            declaration.kind.value,
            repr(bound.value(declaration.name)),
            str(declaration).split("(", 1)[-1].rstrip(")"),
            declaration.description,
        )
    cli.console.print(parameters)
    for constraint in definition.schema.constraints:
        cli.console.print(f"  ! {constraint}")

    outputs = Table(title="outputs", box=None)
    for column in ("output", "column", "warm-up", "dtype", "description"):
        outputs.add_column(column, overflow="fold")
    for output in definition.outputs:
        outputs.add_row(
            output.name,
            bound.column_for(output.name),
            str(output.warmup_for(bound)),
            output.dtype,
            output.description,
        )
    cli.console.print(outputs)
    cli.console.print(f"reuses: {', '.join(definition.reuses) or '-'}")


def validate(
    ctx: typer.Context,
    indicator: Annotated[str, typer.Argument(help="Indicator name, e.g. macd.")],
    parameter: Annotated[
        list[str] | None,
        typer.Option("--set", "-s", help="A parameter: -s fast=30. Repeatable."),
    ] = None,
) -> None:
    """Check a parameter set without computing anything."""
    cli: CliContext = ctx.obj
    supplied = _parse_parameters(parameter or [])
    try:
        resolved = INDICATORS.validate(indicator, supplied)
    except PlatformError as error:
        if cli.as_json:
            cli.emit({"indicator": indicator, "valid": False, "error": error.to_dict()})
        else:
            cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=1) from error

    if cli.as_json:
        cli.emit({"indicator": indicator, "valid": True, "parameters": resolved})
        return
    cli.console.print(f"[green]{indicator}: valid[/green]")
    for name, value in resolved.items():
        marker = "*" if name in supplied else " "
        cli.console.print(f" {marker} {name} = {value!r}")


def run(
    ctx: typer.Context,
    source: Annotated[Path, typer.Argument(help="Market-data file to compute over.")],
    indicator: Annotated[
        list[str] | None,
        typer.Option("--indicator", "-i", help="Indicator name; repeat for several."),
    ] = None,
    workers: Annotated[int, typer.Option(help="Threads for independent indicators.")] = 1,
    trim: Annotated[bool, typer.Option(help="Drop the warm-up rows from the output.")] = False,
) -> None:
    """Compute an indicator set over a file and report the frame and its validation."""
    cli: CliContext = ctx.obj
    try:
        pipeline = IndicatorPipeline.of(
            *(indicator or DEFAULT_SET),
            options=PipelineOptions(workers=workers, trim_warmup=trim),
        )
        result = pipeline.build(FeatureContext(chunk=_load(source)))
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=1) from error

    if cli.as_json:
        cli.emit(result.describe())
    else:
        for line in result.lines():
            cli.console.print(line)
        for line in result.frame.lines():
            cli.console.print(line)
    if not result.is_usable:
        raise typer.Exit(code=1)


def benchmark(
    ctx: typer.Context,
    source: Annotated[Path, typer.Argument(help="Market-data file to measure over.")],
    indicator: Annotated[
        list[str] | None,
        typer.Option("--indicator", "-i", help="Indicator name; repeat for several."),
    ] = None,
    symbol: Annotated[str, typer.Option(help="Instrument, which the cache key covers.")] = "",
) -> None:
    """Measure an indicator set cold and warm against the indicator cache."""
    cli: CliContext = ctx.obj
    try:
        pipeline = IndicatorPipeline.of(
            *(indicator or DEFAULT_SET), options=PipelineOptions(validate=False)
        )
        context = FeatureContext(chunk=_load(source))
        cache = IndicatorCache()
        cold = _timed(pipeline, context, cache, symbol)
        warm = _timed(pipeline, context, cache, symbol)
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=1) from error

    statistics = cache.statistics()
    payload: dict[str, Any] = {
        "bars": len(context),
        "indicators": len(pipeline),
        "columns": len(pipeline.columns()),
        "cold_seconds": cold,
        "warm_seconds": warm,
        "speedup": cold / warm if warm > 0 else 0.0,
        "cache": statistics.describe(),
    }
    if cli.as_json:
        cli.emit(payload)
        return
    cli.console.print(
        f"{payload['indicators']} indicator(s), {payload['columns']} column(s) "
        f"over {payload['bars']:,} bars"
    )
    cli.console.print(f"cold: {cold * 1000:.1f} ms    warm: {warm * 1000:.1f} ms")
    cli.console.print(statistics.summary())


def _timed(
    pipeline: IndicatorPipeline, context: FeatureContext, cache: IndicatorCache, symbol: str
) -> float:
    """Compute every indicator through the cache and return the elapsed seconds.

    Args:
        pipeline: The indicator set.
        context: What the indicators read.
        cache: The cache to consult.
        symbol: The instrument, which the cache key covers.

    Returns:
        Wall-clock seconds.
    """
    started = time.perf_counter()
    for binding in pipeline:
        cache.compute(binding, context, symbol=symbol)
    return time.perf_counter() - started


def _load(source: Path) -> Any:
    """Read a market-data file into one chunk.

    Args:
        source: The file.

    Returns:
        The bars.

    Raises:
        PlatformError: If the file cannot be read.
    """
    return concatenate(list(DataLoader(LoadOptions()).stream(source)))


def _parse_parameters(values: list[str]) -> dict[str, Any]:
    """Parse repeated ``--set key=value`` options.

    Args:
        values: The raw option strings.

    Returns:
        The parameters, with JSON-parseable values converted - so ``period=21``
        is an integer, ``multiplier=2.5`` a float and ``source=close`` a string.
        The indicator's own schema then checks the type, so a value that parses
        to the wrong one is refused with the parameter named rather than
        silently coerced.

    Raises:
        ValidationError: If an option is not ``key=value``.
    """
    parsed: dict[str, Any] = {}
    for item in values:
        key, separator, value = item.partition("=")
        if not separator or not key.strip():
            message = "an indicator parameter override is key=value"
            raise ValidationError(message, context={"option": item})
        try:
            parsed[key.strip()] = json.loads(value)
        except json.JSONDecodeError:
            parsed[key.strip()] = value
    return parsed
