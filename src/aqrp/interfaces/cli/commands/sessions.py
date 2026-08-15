"""Session commands: ``at``, ``day``, ``calendars``, ``holidays``, ``resample``.

The operator's window onto market time. Each command wraps a function from
:mod:`aqrp.sessions` or :mod:`aqrp.resampling` and adds nothing but rendering.

``at`` is the one to reach for first. Given an instant, it says which sessions
contain it, which one a bar there would be labelled with, how long until the
next open and close, and what the calendar says about the day. A study whose
session filter is producing nothing is diagnosed there in a second, before
anything has spent four minutes labelling seven million bars against a catalogue
that does not match the data.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path  # noqa: TC003 - Typer resolves option annotations at runtime
from typing import TYPE_CHECKING, Annotated, Any

import typer
from rich.table import Table

from aqrp.core.errors import PlatformError, ValidationError
from aqrp.data import DataLoader, LoadOptions
from aqrp.domain.chunks import BarChunk, concatenate
from aqrp.resampling import Resampler, ResampleRule, validate_resample
from aqrp.sessions import (
    CalendarRegistry,
    SessionEngine,
    catalogue_for_exchange,
    crypto_catalogue,
    forex_catalogue,
    measure_sessions,
    supported_exchanges,
)

if TYPE_CHECKING:
    from aqrp.interfaces.cli.context import CliContext

__all__ = ["build_app", "build_engine", "register"]


def build_app() -> typer.Typer:
    """Return the ``sessions`` sub-application.

    Returns:
        The Typer application, ready to mount.
    """
    app = typer.Typer(
        help="Inspect market sessions, calendars and timeframe conversion.",
        no_args_is_help=True,
    )
    register(app)
    return app


def register(app: typer.Typer) -> None:
    """Attach the session commands to an application.

    Args:
        app: The Typer application to extend.
    """
    app.command()(at)
    app.command()(day)
    app.command()(calendars)
    app.command()(holidays)
    app.command()(profile)
    app.command()(resample)


def build_engine(catalogue: str, exchange: str) -> SessionEngine:
    """Return the engine a command's options describe.

    Args:
        catalogue: ``forex``, ``crypto`` or ``exchange``.
        exchange: The venue code, for the exchange catalogue.

    Returns:
        The engine.

    Raises:
        PlatformError: If the catalogue name is unknown, or an exchange
            catalogue was asked for without a venue.
    """
    registry = CalendarRegistry()
    if catalogue == "forex":
        return SessionEngine(forex_catalogue(registry))
    if catalogue == "crypto":
        return SessionEngine(crypto_catalogue(registry))
    if catalogue != "exchange":
        message = "unknown session catalogue"
        raise ValidationError(
            message, context={"catalogue": catalogue, "known": ["forex", "crypto", "exchange"]}
        )
    return SessionEngine(catalogue_for_exchange(exchange, calendars=registry))


def at(
    ctx: typer.Context,
    moment: Annotated[
        str, typer.Argument(help="ISO instant, e.g. 2026-08-03T14:00Z. 'now' for the clock.")
    ] = "now",
    catalogue: Annotated[
        str, typer.Option(help="Session catalogue: forex, crypto or exchange.")
    ] = "forex",
    exchange: Annotated[str, typer.Option(help="Venue code, for the exchange catalogue.")] = "",
) -> None:
    """Report which sessions contain an instant."""
    cli: CliContext = ctx.obj
    try:
        engine = build_engine(catalogue, exchange)
        instant = _parse_instant(moment)
        state = engine.state(instant)
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=1) from error

    payload: dict[str, Any] = state.describe()
    payload["until"] = {
        window.name: {
            "closes_in_minutes": round(engine.minutes_until_close(window.name, instant), 1),
            "closes_at": window.closes_at.isoformat(),
        }
        for window in state.active
    }
    if cli.as_json:
        cli.emit(payload)
        return

    summary = Table(title=f"Sessions at {instant.isoformat()}", show_header=False, box=None)
    summary.add_row("[bold]label[/bold]", state.label)
    summary.add_row("[bold]open[/bold]", "[green]yes[/green]" if state.is_open else "no")
    summary.add_row(
        "[bold]day[/bold]",
        ", ".join(
            name
            for name, flag in (
                ("weekend", state.is_weekend),
                ("holiday", state.is_holiday),
                ("half day", state.is_half_day),
            )
            if flag
        )
        or "trading",
    )
    cli.console.print(summary)

    if not state.active:
        cli.console.print("[yellow]No session contains this instant.[/yellow]")
        return

    active = Table(title="Active", box=None)
    for column in ("session", "kind", "opened", "closes", "progress"):
        active.add_column(column)
    for window in state.active:
        active.add_row(
            window.name,
            window.kind.value,
            window.opens_at.strftime("%H:%M"),
            window.closes_at.strftime("%H:%M"),
            f"{window.progress(instant):.0%}",
        )
    cli.console.print(active)


def day(
    ctx: typer.Context,
    date_text: Annotated[str, typer.Argument(help="ISO date, e.g. 2026-08-03.")],
    catalogue: Annotated[
        str, typer.Option(help="Session catalogue: forex, crypto or exchange.")
    ] = "forex",
    exchange: Annotated[str, typer.Option(help="Venue code, for the exchange catalogue.")] = "",
) -> None:
    """List every session opening on a date."""
    cli: CliContext = ctx.obj
    try:
        engine = build_engine(catalogue, exchange)
        windows = engine.sessions_on(datetime.fromisoformat(date_text).date())
    except (PlatformError, ValueError) as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=1) from error

    if cli.as_json:
        cli.emit({"date": date_text, "sessions": [window.describe() for window in windows]})
        return

    table = Table(title=f"Sessions opening on {date_text}", box=None)
    for column in ("session", "kind", "opens (UTC)", "closes (UTC)", "minutes"):
        table.add_column(column)
    for window in windows:
        table.add_row(
            window.name,
            window.kind.value,
            window.opens_at.strftime("%Y-%m-%d %H:%M"),
            window.closes_at.strftime("%Y-%m-%d %H:%M"),
            str(window.duration_minutes) + (" (half day)" if window.half_day else ""),
        )
    cli.console.print(table)
    if not windows:
        cli.console.print("[yellow]Nothing opens on this date.[/yellow]")


def calendars(ctx: typer.Context) -> None:
    """List the trading calendars and exchange hours the platform ships."""
    cli: CliContext = ctx.obj
    registry = CalendarRegistry()
    if cli.as_json:
        cli.emit(
            {
                "calendars": [calendar.describe() for calendar in registry.all()],
                "exchanges": list(supported_exchanges()),
            }
        )
        return

    table = Table(title="Trading calendars", box=None)
    for column in ("code", "name", "timezone", "holidays", "half days"):
        table.add_column(column)
    for calendar in registry.all():
        table.add_row(
            calendar.code,
            calendar.name,
            calendar.timezone,
            "continuous" if calendar.continuous else str(len(calendar.holidays)),
            str(len(calendar.half_days)),
        )
    cli.console.print(table)
    cli.console.print(f"\nExchange hours shipped for: {', '.join(supported_exchanges())}")


def holidays(
    ctx: typer.Context,
    code: Annotated[str, typer.Argument(help="Venue code, e.g. XNYS.")],
    year: Annotated[int, typer.Option(help="Calendar year.")] = 0,
) -> None:
    """List one venue's closures and early closes for a year."""
    cli: CliContext = ctx.obj
    try:
        calendar = CalendarRegistry().get(code)
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=1) from error

    chosen = year or datetime.now(tz=UTC).year
    closures = sorted(calendar.holidays_in(chosen))
    early = dict(sorted(calendar.half_days_in(chosen).items()))

    if cli.as_json:
        cli.emit(
            {
                "calendar": calendar.code,
                "year": chosen,
                "holidays": [item.isoformat() for item in closures],
                "half_days": {
                    item.isoformat(): moment.isoformat() for item, moment in early.items()
                },
                "notes": list(calendar.notes),
            }
        )
        return

    table = Table(title=f"{calendar.code} {chosen}", box=None)
    for column in ("date", "weekday", "kind"):
        table.add_column(column)
    for item in closures:
        table.add_row(item.isoformat(), item.strftime("%a"), "closed")
    for item, moment in early.items():
        table.add_row(item.isoformat(), item.strftime("%a"), f"closes {moment.isoformat()}")
    cli.console.print(table)
    for note in calendar.notes:
        cli.console.print(f"[yellow]note:[/yellow] {note}")


def profile(
    ctx: typer.Context,
    source: Annotated[Path, typer.Argument(help="The market data file to profile.")],
    catalogue: Annotated[
        str, typer.Option(help="Session catalogue: forex, crypto or exchange.")
    ] = "forex",
    exchange: Annotated[str, typer.Option(help="Venue code, for the exchange catalogue.")] = "",
    limit: Annotated[int, typer.Option(help="Stop after this many bars; 0 for all.")] = 0,
) -> None:
    """Measure what each session actually did over a series."""
    cli: CliContext = ctx.obj
    try:
        engine = build_engine(catalogue, exchange)
        chunk = _load(source, limit)
        table = measure_sessions(chunk, engine)
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=1) from error

    if cli.as_json:
        cli.emit(table.describe())
        return

    rendered = Table(title=f"Session profile: {source.name}", box=None)
    for column in ("session", "bars", "range share", "volume share", "mean range"):
        rendered.add_column(column)
    for row in table.ranked():
        rendered.add_row(
            row.name,
            f"{row.bars:,}",
            f"{row.range_share:.1%}",
            f"{row.volume_share:.1%}",
            f"{row.mean_range:.6g}",
        )
    cli.console.print(rendered)
    cli.console.print(
        f"\ncoverage {table.coverage:.1%} of {table.bars:,} bars; "
        f"{table.unlabelled:,} in no session"
    )


def resample(
    ctx: typer.Context,
    source: Annotated[Path, typer.Argument(help="The market data file to convert.")],
    target: Annotated[str, typer.Argument(help="Target timeframe, e.g. 4h, 1d, 1w.")],
    timezone: Annotated[str, typer.Option(help="Zone for calendar boundaries.")] = "UTC",
    session: Annotated[str, typer.Option(help="Session name to anchor daily bars on.")] = "",
    catalogue: Annotated[str, typer.Option(help="Session catalogue, when anchoring.")] = "forex",
    exchange: Annotated[str, typer.Option(help="Venue code, for the exchange catalogue.")] = "",
    check: Annotated[bool, typer.Option(help="Validate the output against the input.")] = False,
    limit: Annotated[int, typer.Option(help="Stop after this many source bars; 0 for all.")] = 0,
) -> None:
    """Convert a file's bars to a coarser timeframe and report what happened."""
    cli: CliContext = ctx.obj
    try:
        chunk = _load(source, limit)
        engine = build_engine(catalogue, exchange) if session else None
        rule = ResampleRule.of(target, timezone=timezone, session=session)
        resampler = Resampler(rule, engine)
        result = resampler.resample(chunk)
        verdict = (
            validate_resample(chunk, result, resampler.plan(chunk.timestamps)) if check else None
        )
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=1) from error

    if cli.as_json:
        payload = result.describe()
        payload["validation"] = verdict.describe() if verdict else None
        cli.emit(payload)
        return

    assert result.report is not None  # noqa: S101 - every resample builds one
    assert result.metadata is not None  # noqa: S101 - every resample builds one
    cli.console.print(result.report.summary())
    cli.console.print(
        f"mean completeness {result.metadata.mean_completeness:.1%}; "
        f"{result.metadata.partial_count:,} partial; "
        f"{result.metadata.gap_count:,} following a gap"
    )
    for note in result.report.notes:
        cli.console.print(f"[yellow]note:[/yellow] {note}")
    if verdict is not None:
        colour = "green" if verdict.ok else "red"
        cli.console.print(f"[{colour}]{verdict.summary()}[/{colour}]")
        if not verdict.ok:
            raise typer.Exit(code=1)


def _parse_instant(text: str) -> datetime:
    """Parse an ISO instant, defaulting to UTC.

    Args:
        text: The instant, or ``now``.

    Returns:
        An aware UTC datetime.

    Raises:
        ValidationError: If the text is not an ISO instant.
    """
    if text.strip().lower() == "now":
        return datetime.now(tz=UTC)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as error:
        message = "not an ISO instant"
        raise ValidationError(
            message, context={"value": text, "example": "2026-08-03T14:00Z"}
        ) from error
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _load(source: Path, limit: int) -> BarChunk:
    """Read a market data file into one chunk.

    Args:
        source: The file.
        limit: Stop after this many bars; ``0`` for all of them.

    Returns:
        The bars.

    Raises:
        PlatformError: If the file cannot be read.
    """
    loader = DataLoader(LoadOptions(max_rows=limit))
    return concatenate(list(loader.stream(source)))
