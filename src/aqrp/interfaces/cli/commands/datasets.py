"""Dataset commands: ``describe``, ``build``, ``manifest``, ``split``.

The operator's window onto Module 017. All four commands build a real dataset
from a real file and then show one facet of it, because the failures this module
exists to prevent are not visible in a specification: a warm-up longer than the
sample produces a frame of ``nan`` rather than an error, an alignment that
discarded two thirds of the panel produces a small dataset rather than a
complaint, and a split whose purge is too narrow produces a perfectly ordinary
set of segments.

``describe`` answers *what is in it* - every column, its role, its warm-up, and
which of them read the future. ``build`` answers *what did it cost and is it
usable*. ``manifest`` emits the research snapshot, which is the artefact an
experiment record stores. ``split`` answers *where do the boundaries fall and
what did the purge remove*.

There is deliberately no command that searches for a feature set, a timeframe or
a split. Module 017 constructs the dataset it was asked for; choosing which
dataset to ask for belongs to the research modules above it.
"""

from __future__ import annotations

from pathlib import Path  # noqa: TC003 - Typer resolves option annotations at runtime
from typing import TYPE_CHECKING, Annotated

import typer
from rich.table import Table

from aqrp.core.errors import PlatformError
from aqrp.data import DataLoader, LoadOptions
from aqrp.datasets import (
    BuildOptions,
    DatasetBuilder,
    DatasetSpec,
    IndicatorRequest,
    InMemorySource,
    LabelSpec,
    MissingDataSpec,
    MissingPolicy,
    SourceIdentity,
    SplitSpec,
    WarmupPolicy,
)
from aqrp.datasets.spec import as_feature_specs
from aqrp.domain.chunks import concatenate

if TYPE_CHECKING:
    from aqrp.datasets import Dataset
    from aqrp.interfaces.cli.context import CliContext

__all__ = ["build_app", "register"]


def build_app() -> typer.Typer:
    """Return the ``dataset`` sub-application.

    Returns:
        The Typer application, ready to mount.
    """
    app = typer.Typer(
        help="Construct and inspect research datasets.",
        no_args_is_help=True,
    )
    register(app)
    return app


def register(app: typer.Typer) -> None:
    """Attach the dataset commands to an application.

    Args:
        app: The Typer application to extend.
    """
    app.command()(describe)
    app.command()(build)
    app.command()(manifest)
    app.command()(split)


def describe(
    ctx: typer.Context,
    source: Annotated[Path, typer.Argument(help="Market-data file to build from.")],
    symbol: Annotated[str, typer.Option(help="Instrument name for the series.")] = "SERIES",
    timeframe: Annotated[str, typer.Option(help="Canonical timeframe of the file.")] = "1d",
    indicator: Annotated[
        list[str] | None,
        typer.Option("--indicator", "-i", help="Module 012 indicator; repeat for several."),
    ] = None,
    feature: Annotated[
        list[str] | None,
        typer.Option("--feature", "-f", help="Module 011 feature factory; repeat for several."),
    ] = None,
    label: Annotated[
        list[str] | None,
        typer.Option("--label", "-l", help="Label factory; repeat for several."),
    ] = None,
    horizon: Annotated[int, typer.Option(help="Forward horizon for every label.")] = 5,
) -> None:
    """Show every column of a dataset, its role and its warm-up."""
    cli: CliContext = ctx.obj
    dataset = _build(cli, source, symbol, timeframe, indicator, feature, label, horizon)

    if cli.as_json:
        cli.emit(dataset.schema.describe())
        return

    table = Table(title=f"{len(dataset.schema)} column(s) over {len(dataset)} row(s)", box=None)
    for heading in ("column", "role", "recipe", "warm-up", "reads ahead"):
        table.add_column(heading, overflow="fold")
    for column in dataset.schema:
        table.add_row(
            column.name,
            column.role.value + (" [red]LABEL[/red]" if column.is_forward_looking else ""),
            column.recipe or "-",
            str(column.warmup),
            str(column.horizon) if column.horizon else "-",
        )
    cli.console.print(table)
    cli.console.print(
        f"features: {len(dataset.features())}, labels: {len(dataset.labels())}, "
        f"usable rows: {dataset.warmup.usable_rows}"
    )


def build(
    ctx: typer.Context,
    source: Annotated[Path, typer.Argument(help="Market-data file to build from.")],
    symbol: Annotated[str, typer.Option(help="Instrument name for the series.")] = "SERIES",
    timeframe: Annotated[str, typer.Option(help="Canonical timeframe of the file.")] = "1d",
    indicator: Annotated[
        list[str] | None,
        typer.Option("--indicator", "-i", help="Module 012 indicator; repeat for several."),
    ] = None,
    feature: Annotated[
        list[str] | None,
        typer.Option("--feature", "-f", help="Module 011 feature factory; repeat for several."),
    ] = None,
    label: Annotated[
        list[str] | None,
        typer.Option("--label", "-l", help="Label factory; repeat for several."),
    ] = None,
    horizon: Annotated[int, typer.Option(help="Forward horizon for every label.")] = 5,
    trim: Annotated[bool, typer.Option(help="Drop the warm-up rows from the dataset.")] = False,
    workers: Annotated[int, typer.Option(help="Threads for independent features.")] = 1,
) -> None:
    """Build a dataset over a file and report its identity, warm-up and alignment."""
    cli: CliContext = ctx.obj
    dataset = _build(
        cli,
        source,
        symbol,
        timeframe,
        indicator,
        feature,
        label,
        horizon,
        trim=trim,
        workers=workers,
    )

    if cli.as_json:
        cli.emit(dataset.describe())
    else:
        for line in dataset.lines():
            cli.console.print(line)
    if not dataset.is_usable:
        cli.console.print(
            "[red]No row survives the warm-up and the label horizon: "
            "the sample is shorter than the declared dependencies.[/red]"
        )
        raise typer.Exit(code=1)


def manifest(
    ctx: typer.Context,
    source: Annotated[Path, typer.Argument(help="Market-data file to build from.")],
    symbol: Annotated[str, typer.Option(help="Instrument name for the series.")] = "SERIES",
    timeframe: Annotated[str, typer.Option(help="Canonical timeframe of the file.")] = "1d",
    indicator: Annotated[
        list[str] | None,
        typer.Option("--indicator", "-i", help="Module 012 indicator; repeat for several."),
    ] = None,
    feature: Annotated[
        list[str] | None,
        typer.Option("--feature", "-f", help="Module 011 feature factory; repeat for several."),
    ] = None,
    label: Annotated[
        list[str] | None,
        typer.Option("--label", "-l", help="Label factory; repeat for several."),
    ] = None,
    horizon: Annotated[int, typer.Option(help="Forward horizon for every label.")] = 5,
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Write the snapshot here instead of printing it."),
    ] = None,
) -> None:
    """Emit the research snapshot: what data and transformations produced the dataset."""
    cli: CliContext = ctx.obj
    dataset = _build(cli, source, symbol, timeframe, indicator, feature, label, horizon)

    if output is not None:
        output.write_text(dataset.snapshot.to_json(), encoding="utf-8")
        cli.console.print(f"Snapshot written to {output}")
        return
    if cli.as_json:
        cli.emit(dataset.snapshot.to_dict())
        return
    for line in dataset.snapshot.lines():
        cli.console.print(line)


def split(
    ctx: typer.Context,
    source: Annotated[Path, typer.Argument(help="Market-data file to build from.")],
    symbol: Annotated[str, typer.Option(help="Instrument name for the series.")] = "SERIES",
    timeframe: Annotated[str, typer.Option(help="Canonical timeframe of the file.")] = "1d",
    train: Annotated[float, typer.Option(help="Share of rows fitted on.")] = 0.6,
    validation: Annotated[float, typer.Option(help="Share of rows selected on.")] = 0.2,
    test: Annotated[float, typer.Option(help="Share of rows reported on.")] = 0.2,
    purge: Annotated[int, typer.Option(help="Rows removed from the end of each segment.")] = 0,
    embargo: Annotated[
        int, typer.Option(help="Rows removed from the start of each later segment.")
    ] = 0,
    label: Annotated[
        list[str] | None,
        typer.Option("--label", "-l", help="Label factory; repeat for several."),
    ] = None,
    horizon: Annotated[int, typer.Option(help="Forward horizon for every label.")] = 5,
) -> None:
    """Resolve a chronological split and report where its boundaries fall."""
    cli: CliContext = ctx.obj
    specification = SplitSpec.fractional(
        train=train,
        validation=validation,
        test=test,
        purge_bars=purge,
        embargo_bars=embargo,
    )
    dataset = _build(
        cli, source, symbol, timeframe, None, None, label, horizon, split=specification
    )
    if dataset.split is None:  # pragma: no cover - _build always attaches the split
        raise typer.Exit(code=1)

    if cli.as_json:
        cli.emit(dataset.split.describe())
        return
    for line in dataset.split.lines():
        cli.console.print(line)


def _build(
    cli: CliContext,
    source: Path,
    symbol: str,
    timeframe: str,
    indicators: list[str] | None,
    features: list[str] | None,
    labels: list[str] | None,
    horizon: int,
    *,
    trim: bool = False,
    workers: int = 1,
    split: SplitSpec | None = None,
) -> Dataset:
    """Load a file and build a dataset over it.

    Args:
        cli: The CLI context, for error rendering.
        source: The market-data file.
        symbol: The instrument name to give the series.
        timeframe: The canonical timeframe.
        indicators: Module 012 indicator names.
        features: Module 011 feature factory names.
        labels: Label factory names.
        horizon: The forward horizon for every label.
        trim: Whether to drop the warm-up rows.
        workers: Threads for independent features.
        split: The chronological split to declare.

    Returns:
        The dataset.

    Raises:
        typer.Exit: With code 1 when the file cannot be loaded or the dataset
            cannot be built, after printing the platform error's message. A
            traceback for a missing column tells an operator nothing they can
            act on.
    """
    try:
        chunk = concatenate(list(DataLoader(LoadOptions()).stream(source)))
        if not len(chunk) or chunk.start is None or chunk.end is None:
            message = "the file holds no bars"
            raise PlatformError(message, context={"source": str(source)})  # noqa: TRY301
        held = InMemorySource(
            bars={(symbol.upper(), timeframe): chunk},
            identity=SourceIdentity(name=source.stem or "file"),
        )
        specification = DatasetSpec(
            name=source.stem or "dataset",
            universe=(symbol,),
            timeframe=timeframe,
            start=chunk.start,
            end=chunk.end + (chunk.end - chunk.start) / max(len(chunk) - 1, 1),
            source=held.identity,
            missing=MissingDataSpec(policy=MissingPolicy.PRESERVE),
            indicators=tuple(IndicatorRequest.of(name) for name in indicators or ()),
            features=as_feature_specs(features or ()),
            labels=tuple(LabelSpec.of(name, horizon=horizon) for name in labels or ()),
            warmup=WarmupPolicy.TRIM if trim else WarmupPolicy.MARK,
            split=split,
        )
        return DatasetBuilder(specification, BuildOptions(workers=workers)).build(held)
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=1) from error
