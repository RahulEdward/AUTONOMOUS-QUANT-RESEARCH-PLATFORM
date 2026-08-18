"""Validation commands: ``dataset``, ``schema``, ``report``, ``rules``, ``profiles``.

The operator's window onto Module 018. Three of the five build a real dataset
from a real file and then validate it, because the failures this module exists to
catch are not visible in a specification: an inverted bar is a perfectly ordinary
row, a purge one bar narrower than the label horizon is a perfectly ordinary
split, and a label that reached the feature set is a perfectly ordinary column.

``dataset`` runs the whole rule set under a named profile and exits non-zero when
the dataset does not pass the profile's gate - which is what makes it usable in a
pipeline as a step rather than as a thing somebody reads. ``schema`` runs only the
rules that read no array, so a specification can be checked before a hundred
million bars are loaded. ``report`` emits the full record, findings and all, which
is the artefact an experiment stores. ``rules`` and ``profiles`` answer "what
would be checked?" without touching any data at all.

There is deliberately no command that repairs anything, and none that chooses a
threshold. Correction is Module 007's, and a threshold chosen by measuring
anything would make the validator part of the search it exists to keep honest.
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
from aqrp.domain.chunks import concatenate
from aqrp.validation import (
    DatasetValidator,
    ValidationStatus,
    default_registry,
    get_profile,
    profile_names,
    resolve_config,
    validate_schema,
)

if TYPE_CHECKING:
    from aqrp.datasets import Dataset
    from aqrp.interfaces.cli.context import CliContext
    from aqrp.validation import ValidationReport

__all__ = ["build_app", "register"]

#: Exit code used when a dataset does not pass the profile's gate. Distinct from
#: the code a failed command uses, so that a pipeline can tell "the validator
#: could not run" from "the validator ran and refused the data".
EXIT_INVALID = 1


def build_app() -> typer.Typer:
    """Return the ``validate`` sub-application.

    Returns:
        The Typer application, ready to mount.
    """
    app = typer.Typer(
        help="Check whether a dataset can be trusted for a research purpose.",
        no_args_is_help=True,
    )
    register(app)
    return app


def register(app: typer.Typer) -> None:
    """Attach the validation commands to an application.

    Args:
        app: The Typer application to extend.
    """
    app.command()(dataset)
    app.command()(schema)
    app.command()(report)
    app.command()(rules)
    app.command()(profiles)


def dataset(
    ctx: typer.Context,
    source: Annotated[Path, typer.Argument(help="Market-data file to build from.")],
    profile: Annotated[str, typer.Option(help="Validation profile.")] = "standard",
    symbol: Annotated[str, typer.Option(help="Instrument name for the series.")] = "SERIES",
    timeframe: Annotated[str, typer.Option(help="Canonical timeframe of the file.")] = "1d",
    indicator: Annotated[
        list[str] | None,
        typer.Option("--indicator", "-i", help="Module 012 indicator; repeat for several."),
    ] = None,
    label: Annotated[
        list[str] | None,
        typer.Option("--label", "-l", help="Label factory; repeat for several."),
    ] = None,
    horizon: Annotated[int, typer.Option(help="Forward horizon for every label.")] = 5,
    purge: Annotated[int, typer.Option(help="Rows removed from the end of each segment.")] = 0,
) -> None:
    """Validate a dataset and exit non-zero when it does not pass the gate."""
    cli: CliContext = ctx.obj
    built = _build(cli, source, symbol, timeframe, indicator, label, horizon, purge)
    result = _validate(cli, built, profile)
    _render(cli, result)
    if not result.is_valid:
        raise typer.Exit(code=EXIT_INVALID)


def schema(
    ctx: typer.Context,
    source: Annotated[Path, typer.Argument(help="Market-data file to build from.")],
    profile: Annotated[str, typer.Option(help="Validation profile.")] = "standard",
    symbol: Annotated[str, typer.Option(help="Instrument name for the series.")] = "SERIES",
    timeframe: Annotated[str, typer.Option(help="Canonical timeframe of the file.")] = "1d",
    indicator: Annotated[
        list[str] | None,
        typer.Option("--indicator", "-i", help="Module 012 indicator; repeat for several."),
    ] = None,
) -> None:
    """Validate only what can be checked without reading a value."""
    cli: CliContext = ctx.obj
    built = _build(cli, source, symbol, timeframe, indicator, None, 0, 0)
    try:
        result = validate_schema(built, profile)
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=EXIT_INVALID) from error
    _render(cli, result)
    if not result.is_valid:
        raise typer.Exit(code=EXIT_INVALID)


def report(
    ctx: typer.Context,
    source: Annotated[Path, typer.Argument(help="Market-data file to build from.")],
    profile: Annotated[str, typer.Option(help="Validation profile.")] = "research",
    symbol: Annotated[str, typer.Option(help="Instrument name for the series.")] = "SERIES",
    timeframe: Annotated[str, typer.Option(help="Canonical timeframe of the file.")] = "1d",
    indicator: Annotated[
        list[str] | None,
        typer.Option("--indicator", "-i", help="Module 012 indicator; repeat for several."),
    ] = None,
    label: Annotated[
        list[str] | None,
        typer.Option("--label", "-l", help="Label factory; repeat for several."),
    ] = None,
    horizon: Annotated[int, typer.Option(help="Forward horizon for every label.")] = 5,
    purge: Annotated[int, typer.Option(help="Rows removed from the end of each segment.")] = 0,
) -> None:
    """Emit the full validation record, every finding included."""
    cli: CliContext = ctx.obj
    built = _build(cli, source, symbol, timeframe, indicator, label, horizon, purge)
    result = _validate(cli, built, profile)
    if cli.as_json:
        cli.emit(result.describe())
        return
    for line in result.lines(limit=len(result.findings) or 1):
        cli.console.print(line)


def rules(
    ctx: typer.Context,
    profile: Annotated[str, typer.Option(help="Show only the rules this profile runs.")] = "",
) -> None:
    """List the validation rules, and which of them a profile runs."""
    cli: CliContext = ctx.obj
    registry = default_registry()
    selected = (
        {rule.rule_id for rule in registry.selected(resolve_config(profile))}
        if profile
        else set(registry.ids())
    )
    if cli.as_json:
        cli.emit(
            {
                **registry.describe(),
                "profile": profile,
                "selected": sorted(selected),
            }
        )
        return

    table = Table(title=f"{len(registry)} rule(s), {len(selected)} active", box=None)
    for heading in ("rule", "category", "severity", "scope", "active"):
        table.add_column(heading, overflow="fold")
    for spec in registry.specs():
        table.add_row(
            spec.rule_id,
            spec.category.value,
            spec.severity.value,
            spec.scope.value,
            "yes" if spec.rule_id in selected else "-",
        )
    cli.console.print(table)


def profiles(ctx: typer.Context) -> None:
    """List the named validation profiles and what each one checks."""
    cli: CliContext = ctx.obj
    resolved = [get_profile(name) for name in profile_names()]
    if cli.as_json:
        cli.emit([item.describe() for item in resolved])
        return

    table = Table(title=f"{len(resolved)} profile(s)", box=None)
    for heading in ("profile", "blocks at", "categories", "description"):
        table.add_column(heading, overflow="fold")
    for item in resolved:
        table.add_row(
            item.name,
            item.blocking_severity.value,
            str(len(item.categories)),
            item.description,
        )
    cli.console.print(table)


def _render(cli: CliContext, result: ValidationReport) -> None:
    """Print a report as a table or as JSON.

    Args:
        cli: The CLI context.
        result: The report to render.
    """
    if cli.as_json:
        cli.emit(result.describe())
        return

    colour = {
        ValidationStatus.VALID: "green",
        ValidationStatus.VALID_WITH_WARNINGS: "yellow",
        ValidationStatus.INVALID: "red",
    }[result.status]
    cli.console.print(f"{result.identity}")
    cli.console.print(f"  [{colour}]{result.status.value.upper()}[/{colour}]")
    cli.console.print(
        f"  {len(result.executed_rules)} rule(s) run, "
        f"{len(result.passed_rules)} passed, {len(result.skipped_rules)} skipped"
    )
    if not result.findings:
        cli.console.print("  no findings")
        return

    table = Table(box=None)
    for heading in ("severity", "rule", "where", "count", "message"):
        table.add_column(heading, overflow="fold")
    for finding in result.findings:
        table.add_row(
            finding.severity.value,
            finding.rule_id,
            finding.column or finding.instrument or "-",
            str(finding.occurrences),
            finding.message,
        )
    cli.console.print(table)


def _validate(cli: CliContext, built: Dataset, profile: str) -> ValidationReport:
    """Run the validator, rendering a configuration failure rather than raising.

    Args:
        cli: The CLI context, for error rendering.
        built: The dataset to check.
        profile: The profile name.

    Returns:
        The report.

    Raises:
        typer.Exit: With code 1 when the profile is unknown or a rule failed
            under a configuration that asked for failures to be raised.
    """
    try:
        return DatasetValidator(profile).validate(built)
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=EXIT_INVALID) from error


def _build(
    cli: CliContext,
    source: Path,
    symbol: str,
    timeframe: str,
    indicators: list[str] | None,
    labels: list[str] | None,
    horizon: int,
    purge: int,
) -> Dataset:
    """Load a file and build a dataset over it.

    Args:
        cli: The CLI context, for error rendering.
        source: The market-data file.
        symbol: The instrument name to give the series.
        timeframe: The canonical timeframe.
        indicators: Module 012 indicator names.
        labels: Label factory names.
        horizon: The forward horizon for every label.
        purge: Rows removed from the end of each split segment; a split is
            declared only when labels were asked for, because a split rule has
            nothing to check on a dataset with no horizon.

    Returns:
        The dataset.

    Raises:
        typer.Exit: With code 1 when the file cannot be loaded or the dataset
            cannot be built, after printing the platform error's message. Note
            that Module 017 refuses at build time the one leak it can see - a
            purge narrower than the label horizon - so that failure is reported
            here rather than as a finding.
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
            labels=tuple(LabelSpec.of(name, horizon=horizon) for name in labels or ()),
            warmup=WarmupPolicy.MARK,
            split=(
                SplitSpec.fractional(
                    train=0.6,
                    validation=0.2,
                    test=0.2,
                    purge_bars=purge or horizon,
                )
                if labels
                else None
            ),
        )
        return DatasetBuilder(specification, BuildOptions()).build(held)
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=EXIT_INVALID) from error
