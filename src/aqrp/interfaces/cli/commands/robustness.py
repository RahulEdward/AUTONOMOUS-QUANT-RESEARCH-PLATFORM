"""Robustness commands: ``list``, ``show``, ``analyze``, ``policy``.

The operator's window onto Module 020. Two of the four touch no data at all -
``list`` and ``show`` answer "what can be tested, and what exactly does each check
mean and *not* mean?" from the check catalogue - and that is deliberate. The
commonest failure this package exists to prevent is a robustness table quoted
without its limitations, and the fix is a definition a person can read before they
quote anything. Every check's ``limitations`` field is printed by ``show``, beside
its definition and at the same weight.

``analyze`` runs an analysis over an equity curve supplied as a CSV file - a
``timestamp`` column and an ``equity`` column, in chronological order - against the
scenarios named on the command line. That is the whole input, and it is the honest
one: this package tests completed results, and the CLI has no backtest command to
produce one. A caller with a real :class:`~aqrp.engine.result.BacktestResult` uses
the library, where the trades, the recorded costs and the order stream come with
it - and without those, the trade-influence, side and re-costing scenarios are
*skipped* with that as their reason rather than silently omitted.

``policy`` prints how a set of options resolves: which metrics, which conventions,
which degradation forms, which thresholds, and the configuration identifier they
fingerprint to. It exists because every one of those must be recorded beside a
number, and a reader who cannot see them cannot reproduce it.

There is deliberately no command that searches a multiplier, no command that finds
a best start date, no command that ranks scenarios and no command that selects a
strategy. Those are not omissions to be filled in later; they are the boundary.
"""

from __future__ import annotations

import csv
from pathlib import Path  # noqa: TC003 - Typer resolves option annotations at runtime
from typing import TYPE_CHECKING, Annotated

import numpy as np
import typer
from rich.table import Table

from aqrp.core.errors import PlatformError
from aqrp.robustness import (
    CheckFamily,
    PerturbationSpec,
    Provenance,
    RobustnessAnalyzer,
    RobustnessConfig,
    RobustnessContext,
    RobustnessExperiment,
    ThresholdRule,
    default_registry,
)
from aqrp.statistics import AnnualisationPolicy, Observations, StatisticsConfig

if TYPE_CHECKING:
    from aqrp.interfaces.cli.context import CliContext
    from aqrp.robustness import RobustnessResult

__all__ = ["build_app", "register"]

#: Exit code used when the command ran and could not produce an analysis - an
#: unreadable file, an unknown check, a malformed scenario. Distinct from the code
#: an unusable environment uses.
EXIT_UNTESTABLE = 1

#: The annualisation conventions ``--annualise`` accepts, by name. Named rather
#: than numeric so that choosing 252 is a choice a reader can see in the command
#: line - the same list Module 019's CLI offers, because a robustness table and the
#: performance report beside it must be produced under one convention or neither
#: can be read against the other.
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
    """Return the ``robustness`` sub-application.

    Returns:
        The Typer application, ready to mount.
    """
    app = typer.Typer(
        help=(
            "Test a completed result against explicitly supplied perturbations. "
            "Never searches, ranks, optimises or selects."
        ),
        no_args_is_help=True,
    )
    register(app)
    return app


def register(app: typer.Typer) -> None:
    """Attach the robustness commands to an application.

    Args:
        app: The Typer application to extend.
    """
    app.command(name="list")(list_checks)
    app.command()(show)
    app.command()(analyze)
    app.command()(policy)


def list_checks(
    ctx: typer.Context,
    family: Annotated[
        str, typer.Option("--family", "-f", help="Show only one robustness family.")
    ] = "",
) -> None:
    """List the robustness checks that can be run, with what each one needs."""
    cli: CliContext = ctx.obj
    registry = default_registry()
    specs = [spec for spec in registry.checks() if not family or spec.family.value == family]
    if cli.as_json:
        cli.emit(
            {
                "fingerprint": registry.fingerprint(),
                "count": len(specs),
                "families": [item.value for item in CheckFamily],
                "perturbations": [kind.value for kind in registry.kinds()],
                "checks": [spec.describe() for spec in specs],
            }
        )
        return

    table = Table(title=f"{len(specs)} of {len(registry)} check(s)", box=None)
    for heading in ("check", "family", "perturbations", "needs"):
        table.add_column(heading, overflow="fold")
    for spec in specs:
        table.add_row(
            spec.check_id,
            spec.family.value,
            ", ".join(kind.value for kind in spec.kinds) or "-",
            ", ".join(spec.requires) or "-",
        )
    cli.console.print(table)
    cli.console.print(
        "\n[dim]Every check evaluates scenarios the caller supplies. "
        "None of them searches, ranks or selects.[/dim]"
    )


def show(
    ctx: typer.Context,
    check_id: Annotated[str, typer.Argument(help="The check's stable identifier.")],
) -> None:
    """Print one check's definition, what it needs, and what it cannot tell you."""
    cli: CliContext = ctx.obj
    registry = default_registry()
    try:
        spec = registry.require(check_id)
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=EXIT_UNTESTABLE) from error
    if cli.as_json:
        cli.emit(spec.describe())
        return
    cli.console.print(f"[bold]{spec.check_id}[/bold] - {spec.name}")
    cli.console.print(f"  family        {spec.family.value}")
    cli.console.print(f"  perturbations {', '.join(kind.value for kind in spec.kinds) or '-'}")
    cli.console.print(f"  requires      {', '.join(spec.requires) or '-'}")
    cli.console.print(f"  version       {spec.version}")
    cli.console.print(f"  definition    {spec.definition}")
    cli.console.print(f"  [yellow]limitations   {spec.limitations}[/yellow]")


def analyze(
    ctx: typer.Context,
    source: Annotated[Path, typer.Argument(help="CSV with 'timestamp' and 'equity' columns.")],
    window: Annotated[
        list[str] | None,
        typer.Option(
            "--window",
            "-w",
            help="Index window as START:END, e.g. 0:500. Repeat for several.",
        ),
    ] = None,
    slippage: Annotated[
        list[float] | None,
        typer.Option("--slippage", help="Slippage multiplier. Repeat for several."),
    ] = None,
    commission: Annotated[
        list[float] | None,
        typer.Option("--commission", help="Commission multiplier. Repeat for several."),
    ] = None,
    annualise: Annotated[
        str, typer.Option(help="Annualisation convention; 'none' leaves it undeclared.")
    ] = "none",
    min_sharpe: Annotated[
        float | None, typer.Option(help="Explicit threshold: minimum risk.sharpe.")
    ] = None,
    max_drawdown: Annotated[
        float | None, typer.Option(help="Explicit threshold: maximum drawdown.maximum.")
    ] = None,
    provenance: Annotated[
        str,
        typer.Option(
            help=(
                "Where these scenarios came from: predefined, user_specified, "
                "data_dependent, undeclared."
            )
        ),
    ] = "user_specified",
    limit: Annotated[int, typer.Option(help="How many scenarios to render.")] = 40,
) -> None:
    """Test an equity curve against the scenarios named on the command line."""
    cli: CliContext = ctx.obj
    observations = _load(cli, source)
    config = _config(cli, annualise, min_sharpe, max_drawdown)
    declared = _provenance(cli, provenance)
    experiments = _experiments(cli, window or [], slippage or [], commission or [], declared)
    if not experiments:
        cli.console.print(
            "[red]no scenario was supplied; name at least one --window, --slippage "
            "or --commission. This command supplies none of its own.[/red]"
        )
        raise typer.Exit(code=EXIT_UNTESTABLE)
    context = RobustnessContext.of(observations, config=config)
    try:
        report = RobustnessAnalyzer(config).analyze(context, experiments)
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=EXIT_UNTESTABLE) from error
    _render(cli, report, limit)


def policy(
    ctx: typer.Context,
    annualise: Annotated[str, typer.Option(help="Annualisation convention.")] = "none",
    min_sharpe: Annotated[float | None, typer.Option(help="Minimum risk.sharpe.")] = None,
    max_drawdown: Annotated[float | None, typer.Option(help="Maximum drawdown.")] = None,
) -> None:
    """Print how a set of options resolves, and the identifier it fingerprints to."""
    cli: CliContext = ctx.obj
    config = _config(cli, annualise, min_sharpe, max_drawdown)
    if cli.as_json:
        cli.emit({"config_id": config.config_id, **config.describe()})
        return
    cli.console.print(f"[bold]{config.config_id}[/bold]")
    for line in config.lines():
        cli.console.print(f"  {line}")
    if not config.has_thresholds:
        cli.console.print(
            "  [yellow]no threshold supplied; this module publishes no universal "
            "pass mark and an analysis under this policy carries no verdict[/yellow]"
        )


def _config(
    cli: CliContext,
    annualise: str,
    min_sharpe: float | None,
    max_drawdown: float | None,
) -> RobustnessConfig:
    """Build a configuration from the command-line options.

    Args:
        cli: The CLI context, for error rendering.
        annualise: The named annualisation convention.
        min_sharpe: An explicit minimum Sharpe ratio, or ``None`` for no rule.
        max_drawdown: An explicit maximum drawdown, or ``None`` for no rule.

    Returns:
        The configuration. With neither threshold named, it holds none - which is
        the default and produces a report with numbers and no verdict.

    Raises:
        typer.Exit: With code 1 when the convention is not one of the named ones.
            Refused rather than defaulted: a convention chosen because a name was
            mistyped is exactly the silent assumption Module 019 exists to prevent,
            and a robustness table inherits every one of its numbers from there.
    """
    convention = _CONVENTIONS.get(annualise)
    if convention is None:
        cli.console.print(
            f"[red]unknown annualisation convention {annualise!r}; "
            f"choose one of {', '.join(sorted(_CONVENTIONS))}[/red]"
        )
        raise typer.Exit(code=EXIT_UNTESTABLE)
    rules: list[ThresholdRule] = []
    if min_sharpe is not None:
        rules.append(ThresholdRule.at_least("risk.sharpe", min_sharpe))
    if max_drawdown is not None:
        rules.append(ThresholdRule.at_most("drawdown.maximum", max_drawdown))
    return RobustnessConfig(
        statistics=StatisticsConfig(annualisation=convention),
        thresholds=tuple(rules),
    )


def _provenance(cli: CliContext, value: str) -> Provenance:
    """Resolve the declared provenance.

    Args:
        cli: The CLI context, for error rendering.
        value: The name typed on the command line.

    Returns:
        The provenance.

    Raises:
        typer.Exit: With code 1 when the name is not one of the four. Refused
            rather than defaulted to ``PREDEFINED``, which would be the flattering
            assumption: a scenario whose origin nobody stated is unknown, and the
            report says so.
    """
    try:
        return Provenance(value)
    except ValueError as error:
        cli.console.print(
            f"[red]unknown provenance {value!r}; choose one of "
            f"{', '.join(item.value for item in Provenance)}[/red]"
        )
        raise typer.Exit(code=EXIT_UNTESTABLE) from error


def _experiments(
    cli: CliContext,
    windows: list[str],
    slippage: list[float],
    commission: list[float],
    provenance: Provenance,
) -> tuple[RobustnessExperiment, ...]:
    """Build the experiments the command line named.

    Args:
        cli: The CLI context, for error rendering.
        windows: Index windows as ``START:END``.
        slippage: Slippage multipliers.
        commission: Commission multipliers.
        provenance: Where the caller says these scenarios came from.

    Returns:
        The experiments, one per family the caller named. Empty when they named
        nothing, which the caller is told about rather than being given a default
        set: a scenario this command invented would be a scenario nobody wrote
        down.

    Raises:
        typer.Exit: With code 1 when a window is malformed or a multiplier is
            invalid.
    """
    found: list[RobustnessExperiment] = []
    try:
        if windows:
            scenarios = []
            for text in windows:
                start, separator, end = text.partition(":")
                if not separator:
                    message = "a window must be written START:END"
                    raise PlatformError(message, context={"window": text})  # noqa: TRY301
                scenarios.append(
                    PerturbationSpec.index_window(
                        int(start), int(end), name=f"window {start}:{end}"
                    )
                )
            found.append(
                RobustnessExperiment.of(
                    name="windows",
                    family=CheckFamily.SAMPLE_STABILITY,
                    scenarios=scenarios,
                    provenance=provenance,
                    check_id="check.sample.index_window",
                )
            )
        if slippage:
            found.append(
                RobustnessExperiment.of(
                    name="slippage",
                    family=CheckFamily.SLIPPAGE_SENSITIVITY,
                    scenarios=[
                        PerturbationSpec.slippage(value, name=f"slippage x{value:g}")
                        for value in slippage
                    ],
                    provenance=provenance,
                    check_id="check.cost.slippage",
                )
            )
        if commission:
            found.append(
                RobustnessExperiment.of(
                    name="commission",
                    family=CheckFamily.COMMISSION_SENSITIVITY,
                    scenarios=[
                        PerturbationSpec.commission(value, name=f"commission x{value:g}")
                        for value in commission
                    ],
                    provenance=provenance,
                    check_id="check.cost.commission",
                )
            )
    except (PlatformError, ValueError) as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=EXIT_UNTESTABLE) from error
    return tuple(found)


def _load(cli: CliContext, source: Path) -> Observations:
    """Read an equity curve from a CSV file.

    Args:
        cli: The CLI context, for error rendering.
        source: The file, with a ``timestamp`` column and an ``equity`` column.

    Returns:
        The normalised observations. Nothing is sorted and nothing is filled: the
        rows are read in the order the file holds them, and a file out of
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
        raise typer.Exit(code=EXIT_UNTESTABLE) from error


def _render(  # noqa: C901 - one branch per thing a reader must not miss
    cli: CliContext,
    report: RobustnessResult,
    limit: int,
) -> None:
    """Print a robustness result as a table or as JSON.

    Args:
        cli: The CLI context.
        report: The result to render.
        limit: How many scenarios to show.
    """
    if cli.as_json:
        cli.emit(report.describe())
        return

    cli.console.print(f"[bold]{report.identity}[/bold]")
    for line in report.baseline.lines():
        cli.console.print(f"  {line}")
    for line in report.config.lines():
        cli.console.print(f"  {line}")
    for line in report.fragility.lines():
        cli.console.print(f"  {line}")

    table = Table(box=None)
    for heading in ("scenario", "status", "path", "provenance", "sharpe", "change"):
        table.add_column(heading, overflow="fold")
    for row in report.scenarios[:limit]:
        movement = row.degradation_of("risk.sharpe")
        change = (
            f"{movement.percentage:+.2%}"
            if movement is not None and movement.percentage is not None
            else "-"
        )
        value = row.value_of("risk.sharpe")
        table.add_row(
            row.name,
            row.status.value,
            row.execution_path.value,
            row.provenance.value,
            "-" if value is None else f"{value:,.4g}",
            change,
        )
    cli.console.print(table)

    for row in report.skipped:
        cli.console.print(f"  [yellow]skipped[/yellow] {row.name}: {row.reason}")
    for row in report.failures:
        cli.console.print(f"  [red]failed[/red] {row.name}: {row.reason}")
    for evaluation in report.threshold_failures():
        cli.console.print(f"  [red]threshold[/red] {evaluation}")
    for evaluation in report.undefined_thresholds():
        cli.console.print(f"  [yellow]threshold undefined[/yellow] {evaluation}")
    for warning in report.warnings:
        cli.console.print(f"  [yellow]warning[/yellow] {warning}")
