"""Statistics commands: ``list``, ``show``, ``compute``, ``conventions``.

The operator's window onto Module 019. Two of the four touch no data at all -
``list`` and ``show`` answer "what can be measured, and what exactly does it mean?"
from the metric catalogue - and that is deliberate: the commonest failure this
package exists to prevent is two numbers quoted under one name that were not
computed the same way, and the fix for it is a definition a person can read before
they quote anything.

``compute`` measures an equity curve supplied as a CSV file: a ``timestamp`` column
and an ``equity`` column, in chronological order. That is the whole input, and it is
the honest one - this package measures completed results, and the CLI has no
backtest command to produce one. A caller with a real
:class:`~aqrp.engine.result.BacktestResult` uses the library, where the trades, the
exposure column and the recorded costs come with it.

``conventions`` prints how a set of options resolves: which annualisation, which
risk-free rate, which divisors, which policies, and the configuration identifier
they fingerprint to. It exists because every one of those must be recorded beside a
number, and a reader who cannot see them cannot reproduce it.

There is deliberately no command that ranks strategies, no command that selects a
best metric, and no command that searches anything. Those belong to Modules 020 and
above, which sit over this one and call into it.
"""

from __future__ import annotations

import csv
from pathlib import Path  # noqa: TC003 - Typer resolves option annotations at runtime
from typing import TYPE_CHECKING, Annotated

import numpy as np
import typer
from rich.table import Table

from aqrp.core.errors import PlatformError
from aqrp.statistics import (
    AnnualisationPolicy,
    MetricStatus,
    Observations,
    PerformanceAnalyzer,
    PerformanceRequest,
    PeriodGrain,
    RiskFreePolicy,
    StatisticsConfig,
    default_registry,
)

if TYPE_CHECKING:
    from aqrp.interfaces.cli.context import CliContext
    from aqrp.statistics import PerformanceResult

__all__ = ["build_app", "register"]

#: Exit code used when the command ran and could not produce statistics - an
#: unreadable file, an unknown metric, a curve with no returns in it. Distinct from
#: the code an unusable environment uses.
EXIT_UNMEASURABLE = 1

#: The annualisation conventions ``--annualise`` accepts, by name. Named rather
#: than numeric so that choosing 252 is a choice a reader can see in the command
#: line, which is the whole point of the option.
_CONVENTIONS = {
    "none": AnnualisationPolicy(),
    "trading-days": AnnualisationPolicy.trading_days(),
    "calendar-days": AnnualisationPolicy.calendar_days(),
    "weekly": AnnualisationPolicy.per_year(52, label="52 weeks per year"),
    "monthly": AnnualisationPolicy.per_year(12, label="12 months per year"),
    "hourly-24-7": AnnualisationPolicy.hours_24_7(),
    "calendar-time": AnnualisationPolicy.calendar_time(),
}


def build_app() -> typer.Typer:
    """Return the ``statistics`` sub-application.

    Returns:
        The Typer application, ready to mount.
    """
    app = typer.Typer(
        help="Measure a completed result. Never ranks, searches or selects.",
        no_args_is_help=True,
    )
    register(app)
    return app


def register(app: typer.Typer) -> None:
    """Attach the statistics commands to an application.

    Args:
        app: The Typer application to extend.
    """
    app.command(name="list")(list_metrics)
    app.command()(show)
    app.command()(compute)
    app.command()(conventions)


def list_metrics(
    ctx: typer.Context,
    namespace: Annotated[
        str, typer.Option("--namespace", "-n", help="Show only one namespace.")
    ] = "",
    annualised: Annotated[
        bool, typer.Option("--annualised", help="Show only metrics that need a convention.")
    ] = False,
) -> None:
    """List the metrics that can be computed, with their units and dependencies."""
    cli: CliContext = ctx.obj
    registry = default_registry()
    specs = [
        spec
        for spec in registry.specs()
        if (not namespace or spec.namespace == namespace) and (not annualised or spec.annualised)
    ]
    if cli.as_json:
        cli.emit(
            {
                "fingerprint": registry.fingerprint(),
                "count": len(specs),
                "metrics": [spec.describe() for spec in specs],
            }
        )
        return

    table = Table(title=f"{len(specs)} of {len(registry)} metric(s)", box=None)
    for heading in ("metric", "category", "unit", "annualised", "needs"):
        table.add_column(heading, overflow="fold")
    for spec in specs:
        table.add_row(
            spec.metric_id,
            spec.category.value,
            spec.unit.value,
            "yes" if spec.annualised else "-",
            ", ".join(item.value for item in spec.requires) or "-",
        )
    cli.console.print(table)


def show(
    ctx: typer.Context,
    metric_id: Annotated[str, typer.Argument(help="The metric's stable identifier.")],
) -> None:
    """Print one metric's full definition, unit, dependencies and version."""
    cli: CliContext = ctx.obj
    registry = default_registry()
    try:
        spec = registry.require(metric_id).spec()
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=EXIT_UNMEASURABLE) from error
    if cli.as_json:
        cli.emit(spec.describe())
        return
    cli.console.print(f"[bold]{spec.metric_id}[/bold] - {spec.name}")
    cli.console.print(f"  category     {spec.category.value}")
    cli.console.print(f"  unit         {spec.unit.value}")
    cli.console.print(f"  requires     {', '.join(item.value for item in spec.requires) or '-'}")
    cli.console.print(f"  annualised   {'yes' if spec.annualised else 'no'}")
    cli.console.print(f"  benchmark    {'required' if spec.needs_benchmark else 'not needed'}")
    cli.console.print(f"  trades       {'required' if spec.needs_trades else 'not needed'}")
    cli.console.print(f"  direction    {spec.direction}")
    cli.console.print(f"  version      {spec.version}")
    cli.console.print(f"  definition   {spec.definition}")


def compute(
    ctx: typer.Context,
    source: Annotated[Path, typer.Argument(help="CSV with 'timestamp' and 'equity' columns.")],
    annualise: Annotated[
        str, typer.Option(help="Annualisation convention; 'none' leaves it undeclared.")
    ] = "none",
    risk_free: Annotated[
        float, typer.Option(help="Constant annual risk-free rate, as a fraction.")
    ] = 0.0,
    metric: Annotated[
        list[str] | None,
        typer.Option("--metric", "-m", help="Compute only this metric; repeat for several."),
    ] = None,
    grain: Annotated[
        str, typer.Option(help="Add a time breakdown: day, week, month, quarter, year.")
    ] = "",
    limit: Annotated[int, typer.Option(help="How many values to render.")] = 40,
) -> None:
    """Measure an equity curve supplied as a CSV file."""
    cli: CliContext = ctx.obj
    observations = _load(cli, source)
    config = _config(cli, annualise, risk_free)
    request = PerformanceRequest(
        observations=observations,
        config=config,
        metrics=tuple(metric or ()),
        grains=_grains(cli, grain),
        name=source.stem,
    )
    try:
        result = PerformanceAnalyzer(config).analyze(request)
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=EXIT_UNMEASURABLE) from error
    _render(cli, result, limit)


def conventions(
    ctx: typer.Context,
    annualise: Annotated[str, typer.Option(help="Annualisation convention.")] = "none",
    risk_free: Annotated[float, typer.Option(help="Constant annual risk-free rate.")] = 0.0,
) -> None:
    """Print how a set of options resolves, and the identifier it fingerprints to."""
    cli: CliContext = ctx.obj
    config = _config(cli, annualise, risk_free)
    if cli.as_json:
        cli.emit({"config_id": config.config_id, **config.describe()})
        return
    cli.console.print(f"[bold]{config.config_id}[/bold]")
    for line in config.lines():
        cli.console.print(f"  {line}")
    cli.console.print(f"  available       {', '.join(sorted(_CONVENTIONS))}")


def _config(cli: CliContext, annualise: str, risk_free: float) -> StatisticsConfig:
    """Build a configuration from the command-line options.

    Args:
        cli: The CLI context, for error rendering.
        annualise: The named annualisation convention.
        risk_free: A constant annual risk-free rate.

    Returns:
        The configuration.

    Raises:
        typer.Exit: With code 1 when the convention is not one of the named ones.
            Refused rather than defaulted: a convention chosen because a name was
            mistyped is exactly the silent assumption this package exists to
            prevent.
    """
    policy = _CONVENTIONS.get(annualise)
    if policy is None:
        cli.console.print(
            f"[red]unknown annualisation convention {annualise!r}; "
            f"choose one of {', '.join(sorted(_CONVENTIONS))}[/red]"
        )
        raise typer.Exit(code=EXIT_UNMEASURABLE)
    rate = RiskFreePolicy.zero() if risk_free == 0.0 else RiskFreePolicy.constant(risk_free)
    return StatisticsConfig(annualisation=policy, risk_free=rate)


def _grains(cli: CliContext, grain: str) -> tuple[PeriodGrain, ...]:
    """Resolve the requested time breakdown.

    Args:
        cli: The CLI context, for error rendering.
        grain: The grain's name, or the empty string for none.

    Returns:
        The grain as a one-element tuple, or an empty tuple.

    Raises:
        typer.Exit: With code 1 when the name is not a grain.
    """
    if not grain:
        return ()
    try:
        return (PeriodGrain(grain),)
    except ValueError as error:
        cli.console.print(
            f"[red]unknown grain {grain!r}; choose one of "
            f"{', '.join(item.value for item in PeriodGrain)}[/red]"
        )
        raise typer.Exit(code=EXIT_UNMEASURABLE) from error


def _load(cli: CliContext, source: Path) -> Observations:
    """Read an equity curve from a CSV file.

    Args:
        cli: The CLI context, for error rendering.
        source: The file, with a ``timestamp`` column and an ``equity`` column.

    Returns:
        The normalised observations. Nothing is sorted and nothing is filled: the
        rows are measured in the order the file holds them, and a file out of
        chronological order is refused rather than repaired.

    Raises:
        typer.Exit: With code 1 when the file cannot be read, holds neither
            required column, or is not in chronological order.
    """
    try:
        with source.open(newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        if not rows:
            message = "the file holds no rows"
            raise PlatformError(message, context={"source": str(source)})  # noqa: TRY301
        missing = {"timestamp", "equity"} - set(rows[0])
        if missing:
            message = "the file must hold a 'timestamp' column and an 'equity' column"
            raise PlatformError(  # noqa: TRY301
                message, context={"source": str(source), "missing": sorted(missing)}
            )
        stamps = np.array([row["timestamp"] for row in rows], dtype="datetime64[ns]")
        equity = np.array([float(row["equity"]) for row in rows], dtype=np.float64)
        return Observations.of(timestamps=stamps, equity=equity)
    except (OSError, ValueError, PlatformError) as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=EXIT_UNMEASURABLE) from error


def _render(cli: CliContext, result: PerformanceResult, limit: int) -> None:
    """Print a performance result as a table or as JSON.

    Args:
        cli: The CLI context.
        result: The result to render.
        limit: How many values to show.
    """
    if cli.as_json:
        cli.emit(result.describe())
        return

    cli.console.print(f"[bold]{result.identity}[/bold]")
    for line in result.config.lines():
        cli.console.print(f"  {line}")
    tally = result.counts()
    cli.console.print(
        f"  [green]{tally['defined']} defined[/green], "
        f"[yellow]{tally['undefined']} undefined[/yellow], "
        f"{tally['not_applicable']} not applicable"
    )

    table = Table(box=None)
    for heading in ("metric", "value", "unit", "n"):
        table.add_column(heading, overflow="fold")
    for value in result.defined[:limit]:
        table.add_row(
            value.metric_id,
            "-" if value.value is None else f"{value.value:,.6g}",
            value.unit.value,
            str(value.sample_size),
        )
    cli.console.print(table)

    for value in result.of_status(MetricStatus.UNDEFINED):
        cli.console.print(f"  [yellow]undefined[/yellow] {value.metric_id}: {value.reason}")
    for warning in result.warnings:
        cli.console.print(f"  [yellow]warning[/yellow] {warning}")

    for grain, breakdown in result.periods.items():
        periods = Table(title=f"by {grain.value}", box=None)
        for heading in ("period", "return", "max drawdown", "observations"):
            periods.add_column(heading, overflow="fold")
        for period in breakdown.periods:
            periods.add_row(
                period.key,
                "-" if period.period_return is None else f"{period.period_return:+.4%}",
                "-" if period.max_drawdown is None else f"{period.max_drawdown:.4%}",
                str(period.observations),
            )
        cli.console.print(periods)
