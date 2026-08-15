"""Instrument commands: ``contracts``, ``expirations``, ``roots``, ``adjust``.

The operator's window onto contract identity and price adjustment. Each command
wraps a function from :mod:`aqrp.instruments` and adds nothing but rendering.

``expirations`` is the one to reach for first. A continuous series that rolls on
the wrong date is a series whose returns are wrong on those dates and right
everywhere else, which is invisible in a chart and obvious in a table of
expirations - and the table takes a second to produce.
"""

from __future__ import annotations

from pathlib import Path  # noqa: TC003 - Typer resolves option annotations at runtime
from typing import TYPE_CHECKING, Annotated, Any

import typer
from rich.table import Table

from aqrp.core.errors import PlatformError
from aqrp.data import DataLoader, LoadOptions
from aqrp.domain.chunks import concatenate
from aqrp.instruments import (
    ActionSchedule,
    AdjustmentPolicy,
    PreparationSpec,
    builtin_specifications,
    expiration_calendar,
    get_specification,
    parse_contract_symbol,
    prepare_equity,
    supported_roots,
)

if TYPE_CHECKING:
    from aqrp.interfaces.cli.context import CliContext

__all__ = ["build_app", "register"]


def build_app() -> typer.Typer:
    """Return the ``instruments`` sub-application.

    Returns:
        The Typer application, ready to mount.
    """
    app = typer.Typer(
        help="Inspect futures contracts, expirations and price adjustment.",
        no_args_is_help=True,
    )
    register(app)
    return app


def register(app: typer.Typer) -> None:
    """Attach the instrument commands to an application.

    Args:
        app: The Typer application to extend.
    """
    app.command()(roots)
    app.command()(contract)
    app.command()(expirations)
    app.command()(adjust)


def roots(ctx: typer.Context) -> None:
    """List the futures roots the platform ships specifications for."""
    cli: CliContext = ctx.obj
    specifications = builtin_specifications()

    if cli.as_json:
        cli.emit({"roots": [spec.describe() for spec in specifications]})
        return

    table = Table(title="Contract specifications", box=None)
    for column in ("root", "name", "exchange", "cycle", "settlement", "last trading day"):
        table.add_column(column)
    for spec in specifications:
        table.add_row(
            spec.root,
            spec.name,
            spec.exchange,
            spec.cycle.value,
            "physical" if spec.is_physically_settled else "cash",
            spec.expiry.describe(),
        )
    cli.console.print(table)


def contract(
    ctx: typer.Context,
    symbol: Annotated[str, typer.Argument(help="Contract symbol, e.g. ESZ26.")],
) -> None:
    """Resolve one contract symbol into its dates."""
    cli: CliContext = ctx.obj
    try:
        root, delivery = parse_contract_symbol(symbol)
        resolved = get_specification(root).contract_for(delivery)
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=1) from error

    if cli.as_json:
        cli.emit(resolved.describe())
        return

    table = Table(title=resolved.symbol, show_header=False, box=None)
    for label, value in resolved.describe().items():
        table.add_row(f"[bold]{label}[/bold]", "-" if value is None else str(value))
    cli.console.print(table)


def expirations(
    ctx: typer.Context,
    root: Annotated[str, typer.Argument(help="Root symbol, e.g. ES.")],
    first_year: Annotated[int, typer.Option(help="First delivery year.")] = 2026,
    last_year: Annotated[int, typer.Option(help="Last delivery year.")] = 2026,
) -> None:
    """Print a root's expiration calendar over a range of years."""
    cli: CliContext = ctx.obj
    try:
        series = expiration_calendar(root.upper(), first_year, last_year)
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        cli.console.print(f"Supported roots: {', '.join(supported_roots())}")
        raise typer.Exit(code=1) from error

    if cli.as_json:
        cli.emit(series.describe())
        return

    table = Table(title=f"{series.root} expirations {first_year}-{last_year}", box=None)
    for column in ("symbol", "delivery", "last trade", "first notice", "roll deadline"):
        table.add_column(column)
    for entry in series:
        table.add_row(
            entry.symbol,
            str(entry.delivery),
            entry.last_trade.isoformat(),
            entry.first_notice.isoformat() if entry.first_notice else "-",
            entry.roll_deadline.isoformat(),
        )
    cli.console.print(table)


def adjust(
    ctx: typer.Context,
    source: Annotated[Path, typer.Argument(help="Market-data file to adjust.")],
    actions: Annotated[
        Path | None,
        typer.Option(help="JSON file of corporate actions; none means report only."),
    ] = None,
    symbol: Annotated[str, typer.Option(help="Instrument the actions apply to.")] = "",
    dividends: Annotated[bool, typer.Option(help="Correct cash dividends.")] = True,
    volume: Annotated[bool, typer.Option(help="Scale volumes by share-count changes.")] = True,
) -> None:
    """Adjust an equity series for its corporate actions and report what was done."""
    cli: CliContext = ctx.obj
    try:
        chunks = list(DataLoader(LoadOptions()).stream(source))
        schedule = _load_actions(actions)
        spec = PreparationSpec(
            symbol=symbol or source.stem,
            policy=AdjustmentPolicy(
                adjust_dividends=dividends,
                adjust_special_dividends=dividends,
                adjust_volume=volume,
            ),
        )
        result = prepare_equity(concatenate(chunks), schedule, spec)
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


def _load_actions(path: Path | None) -> ActionSchedule:
    """Read a corporate-action schedule from a JSON file.

    Args:
        path: The file, or ``None`` for an empty schedule.

    Returns:
        The schedule.

    Raises:
        PlatformError: If the file cannot be read or an entry is invalid.

    The file holds a list of objects whose keys are
    :class:`~aqrp.instruments.CorporateAction` field names. A vendor-specific
    reader belongs in an adapter rather than in the CLI, which is why this
    accepts the platform's own shape and nothing else.
    """
    if path is None:
        return ActionSchedule()

    from datetime import date  # noqa: PLC0415 - only needed for this conversion

    from aqrp.core.errors import SerializationError  # noqa: PLC0415 - narrow use
    from aqrp.instruments import CorporateAction, CorporateActionType  # noqa: PLC0415
    from aqrp.utils.serialization import load_json  # noqa: PLC0415

    payload = load_json(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        message = "a corporate-action file holds a list of action objects"
        raise SerializationError(message, context={"path": str(path)})

    parsed: list[CorporateAction] = []
    for entry in payload:
        fields: dict[str, Any] = dict(entry)
        fields["kind"] = CorporateActionType(fields["kind"])
        for key in ("ex_date", "record_date", "pay_date"):
            if fields.get(key):
                fields[key] = date.fromisoformat(str(fields[key]))
        parsed.append(CorporateAction(**fields))
    return ActionSchedule.of(parsed)
