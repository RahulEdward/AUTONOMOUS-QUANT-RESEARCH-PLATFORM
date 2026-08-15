"""Data commands: ``inspect``, ``load``, ``check``, ``clean``, ``convert``.

The operator's interface to loading and judging market data. Each command wraps
the corresponding function from :mod:`aqrp.data` or :mod:`aqrp.quality` and adds
nothing but rendering.

``inspect`` is the one to reach for first. It reads a few hundred rows and
reports what the platform *thinks* a file is - delimiter, decimal mark, date
order, column roles - together with the evidence behind each decision. A file
that will be misread is visible there in a second, before anything has spent
four minutes reading it wrongly.
"""

from __future__ import annotations

from pathlib import Path  # noqa: TC003 - Typer resolves option annotations at runtime
from typing import TYPE_CHECKING, Annotated, Any

import typer
from rich.table import Table

from aqrp.core.errors import PlatformError
from aqrp.data import (
    CancellationToken,
    DataLoader,
    LoadOptions,
    ProgressSnapshot,
    SourceFormat,
    resolve_spec,
    write_chunks,
)
from aqrp.quality import (
    CleaningOptions,
    CleaningPipeline,
    QualityAnalyzer,
    RuleSettings,
    measure_series,
    score_report,
)

if TYPE_CHECKING:
    from aqrp.config.models import PlatformConfig
    from aqrp.interfaces.cli.context import CliContext

__all__ = ["build_app", "register"]


def build_app() -> typer.Typer:
    """Return the ``data`` sub-application.

    Returns:
        The Typer application, ready to mount.
    """
    app = typer.Typer(help="Load, inspect and check market data.", no_args_is_help=True)
    register(app)
    return app


def register(app: typer.Typer) -> None:
    """Attach the data commands to an application.

    Args:
        app: The Typer application to extend.
    """
    app.command()(inspect)
    app.command()(load)
    app.command()(check)
    app.command()(convert)


def inspect(
    ctx: typer.Context,
    source: Annotated[Path, typer.Argument(help="The file to inspect.")],
    table: Annotated[str, typer.Option(help="Table name, for a database source.")] = "",
    timezone: Annotated[str, typer.Option(help="Source timezone, e.g. UTC+2.")] = "",
) -> None:
    """Report how the platform would read a file, without loading it."""
    cli: CliContext = ctx.obj
    try:
        spec = resolve_spec(source, table=table, source_timezone=timezone)
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=1) from error

    payload = spec.describe()
    if cli.as_json:
        cli.emit(payload)
        return

    summary = Table(title=f"Source: {source.name}", show_header=False, box=None)
    dialect = spec.dialect
    summary.add_row("[bold]format[/bold]", f"{dialect.source_format} ({dialect.compression})")
    if dialect.is_text:
        summary.add_row("[bold]encoding[/bold]", dialect.encoding)
        summary.add_row("[bold]delimiter[/bold]", repr(dialect.delimiter))
        summary.add_row("[bold]decimal[/bold]", repr(dialect.decimal))
        summary.add_row("[bold]header row[/bold]", str(dialect.header_row))
    summary.add_row("[bold]symbol[/bold]", spec.symbol or "-")
    summary.add_row("[bold]timeframe[/bold]", spec.timeframe or "-")
    summary.add_row("[bold]timestamps[/bold]", _timestamp_summary(spec))
    summary.add_row(
        "[bold]confident[/bold]",
        "[green]yes[/green]" if spec.is_confident else "[yellow]no[/yellow]",
    )
    cli.console.print(summary)

    roles = Table(title="Columns", box=None)
    for column in ("role", "index", "source header"):
        roles.add_column(column)
    for name, entry in payload["mapping"]["roles"].items():
        roles.add_row(name, str(entry["index"]), entry["header"] or "(positional)")
    cli.console.print(roles)

    if spec.concerns:
        cli.console.print("\n[yellow]Assumptions worth confirming:[/yellow]")
        for concern in spec.concerns:
            cli.console.print(f"  - {concern}")

    evidence = Table(title="Evidence", box=None)
    evidence.add_column("decision", style="bold")
    evidence.add_column("because")
    for key, reason in dialect.evidence.items():
        evidence.add_row(key, reason)
    for key, reason in spec.timestamp_format.evidence.items():
        evidence.add_row(f"timestamp.{key}", reason)
    cli.console.print(evidence)


def load(
    ctx: typer.Context,
    source: Annotated[Path, typer.Argument(help="The file to load.")],
    table: Annotated[str, typer.Option(help="Table name, for a database source.")] = "",
    timezone: Annotated[str, typer.Option(help="Source timezone, e.g. UTC+2.")] = "",
    limit: Annotated[int, typer.Option(help="Stop after this many bars; 0 for all.")] = 0,
    force: Annotated[
        bool, typer.Option(help="Load even when the dialect could not be determined.")
    ] = False,
) -> None:
    """Load a file and report what was read."""
    cli: CliContext = ctx.obj
    config = _config(cli)
    loader = DataLoader(
        _options(config, max_rows=limit, require_confident=not force),
        progress=_progress(cli),
    )
    try:
        _bars, report = loader.load(source, table=table, source_timezone=timezone)
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=1) from error

    if cli.as_json:
        cli.emit(report.describe())
        return

    cli.console.print(f"[green]{report.summary()}[/green]")
    if report.profile:
        cli.console.print(f"  {report.profile.summary()}")
    for warning in report.warnings:
        cli.console.print(f"  [yellow]{warning}[/yellow]")


def check(
    ctx: typer.Context,
    source: Annotated[Path, typer.Argument(help="The file to check.")],
    table: Annotated[str, typer.Option(help="Table name, for a database source.")] = "",
    timezone: Annotated[str, typer.Option(help="Source timezone, e.g. UTC+2.")] = "",
    limit: Annotated[int, typer.Option(help="Check only this many bars; 0 for all.")] = 0,
    minimum_score: Annotated[
        float, typer.Option(help="Exit non-zero below this quality score.")
    ] = -1.0,
) -> None:
    """Load a file and report its data quality."""
    cli: CliContext = ctx.obj
    config = _config(cli)
    loader = DataLoader(
        _options(config, max_rows=limit, require_confident=False), progress=_progress(cli)
    )
    try:
        bars, load_report = loader.load(source, table=table, source_timezone=timezone)
        analyzer = QualityAnalyzer(
            _rule_settings(config),
            declared_timeframe_seconds=_declared_seconds(load_report),
        )
        report = analyzer.analyse([bars])
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=1) from error

    score = score_report(report)
    threshold = minimum_score if minimum_score >= 0 else config.quality.minimum_score

    if cli.as_json:
        cli.emit(
            {
                "load": load_report.describe(),
                "quality": report.describe(),
                "score": score.describe(),
            }
        )
    else:
        colour = "green" if score.usable else "red"
        cli.console.print(f"[{colour}]{score.summary()}[/{colour}]")
        cli.console.print(f"  {report.summary()}")

        if report.findings:
            grid = Table(title="Findings", box=None)
            for column in ("severity", "kind", "count", "detail"):
                grid.add_column(column)
            styles = {"fatal": "red", "warning": "yellow", "info": "dim"}
            for finding in report.sorted_findings():
                style = styles.get(finding.severity.value, "white")
                grid.add_row(
                    f"[{style}]{finding.severity.value}[/{style}]",
                    finding.kind.value,
                    f"{finding.count:,}",
                    finding.message,
                )
            cli.console.print(grid)

        for rule, reason in sorted(report.skipped.items()):
            cli.console.print(f"  [dim]skipped {rule}: {reason}[/dim]")

    if not score.passes(threshold):
        raise typer.Exit(code=1)


def convert(
    ctx: typer.Context,
    source: Annotated[Path, typer.Argument(help="The file to convert.")],
    destination: Annotated[Path, typer.Argument(help="Where to write it.")],
    table: Annotated[str, typer.Option(help="Table name, for a database source.")] = "",
    timezone: Annotated[str, typer.Option(help="Source timezone, e.g. UTC+2.")] = "",
    target_format: Annotated[
        str, typer.Option("--format", help="parquet or feather.")
    ] = SourceFormat.PARQUET,
    clean_data: Annotated[
        bool, typer.Option("--clean", help="Apply the mechanical repairs while converting.")
    ] = False,
) -> None:
    """Convert a source to Parquet or Feather, streaming.

    Never materialises the source, so a forty-gigabyte CSV converts in bounded
    memory. With ``--clean``, the mechanical repairs are applied on the way
    through and every one is reported.
    """
    cli: CliContext = ctx.obj
    config = _config(cli)
    loader = DataLoader(
        _options(config, max_rows=0, require_confident=False), progress=_progress(cli)
    )
    token = CancellationToken()

    try:
        spec = resolve_spec(source, table=table, source_timezone=timezone)
        report = _new_report()
        stream = loader.stream(spec, token=token, report=report)

        pipeline: CleaningPipeline | None = None
        if clean_data:
            # Statistics need a first look at the data, so a cleaning
            # conversion reads the head twice. Bounded, and the alternative -
            # cleaning each chunk against itself - would judge every chunk by
            # its own contents.
            probe, _ = loader.load(spec)
            pipeline = CleaningPipeline(
                CleaningOptions.conservative(), statistics=measure_series([probe])
            )
            stream = pipeline.clean(loader.stream(spec, report=report))

        rows = write_chunks(destination, stream, source_format=target_format)
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=1) from error

    payload: dict[str, Any] = {
        "source": str(source),
        "destination": str(destination),
        "format": target_format,
        "rows": rows,
        "bytes": destination.stat().st_size if destination.exists() else 0,
        "load": report.describe(),
    }
    if pipeline is not None:
        payload["cleaning"] = pipeline.report.describe()

    if cli.as_json:
        cli.emit(payload)
        return

    size = payload["bytes"]
    cli.console.print(
        f"[green]wrote {rows:,} bars to {destination}[/green] "
        f"({size / (1024 * 1024):.1f} MiB {target_format})"
    )
    if pipeline is not None:
        cli.console.print(f"  {pipeline.report.summary()}")
        for line in pipeline.report.audit.lines():
            cli.console.print(f"  - {line}")


# ------------------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------------------


def _config(cli: CliContext) -> PlatformConfig:
    """Return the resolved configuration.

    Args:
        cli: The invocation context.

    Returns:
        The platform configuration.

    Raises:
        typer.Exit: If configuration cannot be resolved.
    """
    try:
        return cli.application(setup_logging=False).config
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=1) from error


def _options(config: PlatformConfig, *, max_rows: int, require_confident: bool) -> LoadOptions:
    """Build load options from configuration and the invocation.

    Args:
        config: The platform configuration.
        max_rows: Row ceiling for this invocation.
        require_confident: Whether to refuse an unidentifiable source.

    Returns:
        The options.
    """
    return LoadOptions(
        rows_per_chunk=config.data.rows_per_chunk,
        max_rows=max_rows,
        max_rejection_rate=config.data.max_rejection_rate,
        require_confident_spec=require_confident and config.data.require_confident_spec,
        parallel_workers=config.data.parallel_workers,
        use_cache=False,
        checkpoint_every_rows=config.data.checkpoint_every_rows,
    )


def _rule_settings(config: PlatformConfig) -> RuleSettings:
    """Build quality thresholds from configuration.

    Args:
        config: The platform configuration.

    Returns:
        The thresholds.
    """
    quality = config.quality
    return RuleSettings(
        spike_sigma=quality.spike_sigma,
        range_sigma=quality.range_sigma,
        volume_sigma=quality.volume_sigma,
        spread_sigma=quality.spread_sigma,
        bad_tick_reversion=quality.bad_tick_reversion,
        constant_price_run=quality.constant_price_run,
        zero_volume_run=quality.zero_volume_run,
        min_bars_for_statistics=quality.min_bars_for_statistics,
    )


def _progress(cli: CliContext) -> Any:
    """Return a progress reporter appropriate to the invocation.

    Args:
        cli: The invocation context.

    Returns:
        A reporter writing to the console, or a silent one in JSON mode - a
        progress bar interleaved with machine-readable output would corrupt it.
    """
    from aqrp.data.progress import NullProgress, ThrottledProgress  # noqa: PLC0415 - cycle break

    if cli.as_json:
        return NullProgress()
    return ThrottledProgress(_ConsoleProgress(cli), interval_seconds=0.5)


class _ConsoleProgress:
    """Writes progress to the terminal, one line at a time.

    Rich's own progress bar owns the terminal for its lifetime, which conflicts
    with a command that also prints tables. A status line is enough for a load
    and composes with everything else the command does.
    """

    __slots__ = ("_cli", "_stage")

    def __init__(self, cli: CliContext) -> None:
        """Initialise the reporter."""
        self._cli = cli
        self._stage = ""

    def start(self, stage: str, total: int | None = None, unit: str = "rows") -> None:
        """Announce a stage."""
        self._stage = stage
        expected = f" (~{total:,} {unit})" if total else ""
        self._cli.console.print(f"[dim]{stage}{expected}[/dim]")

    def advance(self, snapshot: ProgressSnapshot) -> None:
        """Report progress."""
        self._cli.console.print(f"[dim]  {snapshot.describe()}[/dim]")

    def finish(self, snapshot: ProgressSnapshot) -> None:
        """Announce completion."""
        self._cli.console.print(f"[dim]  {snapshot.completed:,} rows read[/dim]")


def _new_report() -> Any:
    """Return an empty load report.

    Returns:
        A report the streaming API can accumulate into - a generator cannot
        both return a value and be iterated lazily.
    """
    from aqrp.data.loader import LoadReport  # noqa: PLC0415 - cycle break

    return LoadReport()


def _timestamp_summary(spec: Any) -> str:
    """Describe how a source writes its timestamps.

    Args:
        spec: The resolved spec.

    Returns:
        A short phrase for the summary table.
    """
    fmt = spec.timestamp_format
    if fmt.is_epoch:
        return f"epoch ({fmt.epoch_unit}), {fmt.timezone_name}"
    parts = [fmt.pattern]
    if fmt.time_pattern:
        parts.append(f"+ {fmt.time_pattern}")
    parts.append(fmt.timezone_name)
    if fmt.ambiguous:
        parts.append("[yellow]day/month order unconfirmed[/yellow]")
    return " ".join(parts)


def _declared_seconds(report: Any) -> int | None:
    """Return the timeframe a load's source claimed, in seconds.

    Args:
        report: The load report.

    Returns:
        The interval, or ``None`` when the source declared none.
    """
    from aqrp.domain.timeframe import Timeframe  # noqa: PLC0415 - cycle break

    if not report.specs or not report.specs[0].timeframe:
        return None
    try:
        return Timeframe.parse(report.specs[0].timeframe).seconds
    except PlatformError:
        return None
