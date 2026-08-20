"""Experiment-record commands: ``experiment``, ``run``, ``artifact``, ``lineage``, ``record``.

The operator's window onto Module 022, and onto an archive that outlives the
process that wrote it. Every command reads or writes a
:class:`~aqrp.experiments.storage.FilesystemRecordStore` under ``--archive``, so
the same directory can be inspected from a shell, committed to version control and
diffed.

``experiment create`` writes a specification and prints the two identifiers it
derives. It runs nothing. That is the shape of the whole group: there is no command
here that executes a backtest, measures a result, perturbs one, searches a space or
fits a model, and there is no flag that would. Those live under ``aqrp optimize``,
``aqrp statistics`` and ``aqrp robustness``, which is where the work happens; this
group records what they produced.

``experiment compare`` prints differences and never a verdict. There is no
``--rank``, no ``--best`` and no ``--sort-by-metric``. A metric difference is
printed as a difference, in the same weight as a difference in the cost model,
because two studies run under different costs produced numbers that are not
comparable at all.

``artifact verify`` and ``record verify`` report corruption and repair nothing.
A failing verification exits non-zero with the issues listed; the archive is left
exactly as it was found.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any

import typer
from rich.table import Table

from aqrp.config.sources import parse_scalar
from aqrp.core.errors import PlatformError
from aqrp.experiments import (
    ExperimentSpec,
    FilesystemRecordStore,
    RunState,
    compare_experiments,
    verify_archive,
    verify_artifact,
    verify_record,
)

if TYPE_CHECKING:
    from aqrp.interfaces.cli.context import CliContext

__all__ = [
    "build_artifact_app",
    "build_experiment_app",
    "build_lineage_app",
    "build_record_app",
    "build_run_app",
]

#: Exit code used when the command ran and could not do what was asked - an
#: unknown identifier, an unreadable archive, a malformed specification.
EXIT_UNRECORDABLE = 1

#: Exit code used when verification found the archive untrue. Distinct from
#: ``EXIT_UNRECORDABLE`` so a scheduled integrity job can branch on it: a missing
#: record is an operator mistake, and a corrupted one is a research incident.
EXIT_CORRUPTED = 1

#: Where an archive lives when ``--archive`` is not given.
DEFAULT_ARCHIVE = Path("var/experiments")

#: The ``--archive`` option, shared by every command in the group.
ArchiveOption = Annotated[
    Path,
    typer.Option("--archive", help="Archive directory; created if absent."),
]


def build_experiment_app() -> typer.Typer:
    """Return the ``experiment`` sub-application.

    Returns:
        The Typer application, ready to mount.
    """
    app = typer.Typer(
        help=(
            "Record and inspect research specifications. Creates records; never "
            "runs, searches, optimises or ranks anything."
        ),
        no_args_is_help=True,
    )
    app.command(name="create")(experiment_create)
    app.command(name="show")(experiment_show)
    app.command(name="list")(experiment_list)
    app.command(name="compare")(experiment_compare)
    return app


def build_run_app() -> typer.Typer:
    """Return the ``run`` sub-application.

    Returns:
        The Typer application, ready to mount.
    """
    app = typer.Typer(
        help="Inspect recorded executions and their lifecycle history.",
        no_args_is_help=True,
    )
    app.command(name="show")(run_show)
    app.command(name="list")(run_list)
    return app


def build_artifact_app() -> typer.Typer:
    """Return the ``artifact`` sub-application.

    Returns:
        The Typer application, ready to mount.
    """
    app = typer.Typer(
        help="Inspect and verify recorded outputs.",
        no_args_is_help=True,
    )
    app.command(name="show")(artifact_show)
    app.command(name="verify")(artifact_verify)
    return app


def build_lineage_app() -> typer.Typer:
    """Return the ``lineage`` sub-application.

    Returns:
        The Typer application, ready to mount.
    """
    app = typer.Typer(
        help="Traverse what came from what.",
        no_args_is_help=True,
    )
    app.command(name="show")(lineage_show)
    return app


def build_record_app() -> typer.Typer:
    """Return the ``record`` sub-application.

    Returns:
        The Typer application, ready to mount.
    """
    app = typer.Typer(
        help="Inspect and verify ledger entries. Verification never repairs.",
        no_args_is_help=True,
    )
    app.command(name="show")(record_show)
    app.command(name="verify")(record_verify)
    return app


def _store(cli: CliContext, archive: Path) -> FilesystemRecordStore:
    """Open the archive, reporting a failure rather than raising.

    Args:
        cli: The CLI context.
        archive: The archive directory.

    Returns:
        The store.

    Raises:
        typer.Exit: If the directory cannot be opened.
    """
    try:
        return FilesystemRecordStore(archive)
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=EXIT_UNRECORDABLE) from error


def _pairs(values: list[str], *, option: str) -> dict[str, Any]:
    """Parse repeated ``KEY=VALUE`` options.

    Args:
        values: The raw option strings.
        option: The option's name, for the error message.

    Returns:
        The parsed mapping, with values converted by the same rules the
        configuration layer uses - so ``--param fast=20`` records the integer 20
        and not the string "20", and a specification typed at a shell fingerprints
        identically to one built in Python.

    Raises:
        typer.BadParameter: If an entry is not ``KEY=VALUE``.
    """
    parsed: dict[str, Any] = {}
    for item in values:
        key, separator, value = item.partition("=")
        if not separator or not key.strip():
            message = f"expected KEY=VALUE for {option}, got {item!r}"
            raise typer.BadParameter(message)
        parsed[key.strip()] = parse_scalar(value)
    return parsed


def experiment_create(
    ctx: typer.Context,
    objective: Annotated[
        str, typer.Option("--objective", "-o", help="What the study is trying to find out.")
    ],
    hypothesis: Annotated[
        str, typer.Option("--hypothesis", help="What you expect, stated before the work.")
    ] = "",
    dataset: Annotated[str, typer.Option("--dataset", help="Dataset identity.")] = "",
    dataset_version: Annotated[
        str, typer.Option("--dataset-version", help="Which build of the dataset.")
    ] = "",
    strategy: Annotated[str, typer.Option("--strategy", help="Strategy identity.")] = "",
    seed: Annotated[
        int | None, typer.Option("--seed", help="Root seed; omitted means none was declared.")
    ] = None,
    param: Annotated[
        list[str] | None,
        typer.Option("--param", "-p", help="Parameter as NAME=VALUE. Repeatable."),
    ] = None,
    tag: Annotated[list[str] | None, typer.Option("--tag", "-t", help="Label. Repeatable.")] = None,
    archive: ArchiveOption = DEFAULT_ARCHIVE,
) -> None:
    """Record a research specification and print the identifiers it derives."""
    cli: CliContext = ctx.obj
    store = _store(cli, archive)
    try:
        spec = ExperimentSpec(
            objective=objective,
            hypothesis=hypothesis,
            dataset_id=dataset,
            dataset_version=dataset_version,
            strategy_id=strategy,
            seed=seed,
            parameters=_pairs(param or [], option="--param"),
            tags=tuple(tag or ()),
        )
        stored = store.put_experiment(spec)
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=EXIT_UNRECORDABLE) from error
    if cli.as_json:
        cli.emit(stored.describe())
        return
    for line in stored.lines():
        cli.console.print(f"  {line}")
    cli.console.print(
        "\n[dim]Recorded. Nothing has been run: this is a declaration of what a study "
        "would be, and the identifiers above are derived from its content alone.[/dim]"
    )


def experiment_show(
    ctx: typer.Context,
    experiment_version: Annotated[str, typer.Argument(help="The xv- identifier.")],
    archive: ArchiveOption = DEFAULT_ARCHIVE,
) -> None:
    """Print one recorded specification."""
    cli: CliContext = ctx.obj
    store = _store(cli, archive)
    try:
        spec = store.get_experiment(experiment_version)
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=EXIT_UNRECORDABLE) from error
    if cli.as_json:
        cli.emit(spec.describe())
        return
    for line in spec.lines():
        cli.console.print(f"  {line}")


def experiment_list(
    ctx: typer.Context,
    tag: Annotated[str | None, typer.Option("--tag", "-t", help="Restrict to this label.")] = None,
    archive: ArchiveOption = DEFAULT_ARCHIVE,
) -> None:
    """List recorded specifications, in identifier order."""
    cli: CliContext = ctx.obj
    store = _store(cli, archive)
    specs = tuple(item for item in store.list_experiments() if tag is None or tag in item.tags)
    if cli.as_json:
        cli.emit({"count": len(specs), "experiments": [item.describe() for item in specs]})
        return
    table = Table(title=f"{len(specs)} specification(s)", box=None)
    for heading in ("version", "experiment", "revision", "objective"):
        table.add_column(heading, overflow="fold")
    for item in specs:
        table.add_row(
            item.experiment_version, item.experiment_id, str(item.revision), item.objective
        )
    cli.console.print(table)


def experiment_compare(
    ctx: typer.Context,
    left: Annotated[str, typer.Argument(help="The first xv- identifier.")],
    right: Annotated[str, typer.Argument(help="The second xv- identifier.")],
    archive: ArchiveOption = DEFAULT_ARCHIVE,
) -> None:
    """Print the differences between two specifications. Never says which is better."""
    cli: CliContext = ctx.obj
    store = _store(cli, archive)
    try:
        comparison = compare_experiments(store.get_experiment(left), store.get_experiment(right))
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=EXIT_UNRECORDABLE) from error
    if cli.as_json:
        cli.emit(comparison.describe())
        return
    for line in comparison.lines():
        cli.console.print(line)
    cli.console.print(f"\n[dim]{comparison.notes[0]}[/dim]")


def run_show(
    ctx: typer.Context,
    run_id: Annotated[str, typer.Argument(help="The rn- identifier.")],
    archive: ArchiveOption = DEFAULT_ARCHIVE,
) -> None:
    """Print one run, with its full lifecycle history."""
    cli: CliContext = ctx.obj
    store = _store(cli, archive)
    try:
        run = store.get_run(run_id)
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=EXIT_UNRECORDABLE) from error
    if cli.as_json:
        cli.emit(run.describe())
        return
    for line in run.lines():
        cli.console.print(f"  {line}")


def run_list(
    ctx: typer.Context,
    experiment: Annotated[
        str | None, typer.Option("--experiment", "-e", help="Restrict to one xp- identifier.")
    ] = None,
    state: Annotated[
        str | None,
        typer.Option("--state", help="Restrict to one lifecycle state."),
    ] = None,
    archive: ArchiveOption = DEFAULT_ARCHIVE,
) -> None:
    """List recorded runs, in identifier order."""
    cli: CliContext = ctx.obj
    store = _store(cli, archive)
    try:
        wanted = RunState(state) if state else None
    except ValueError as error:
        cli.console.print(
            f"[red]unknown state {state!r}; known: "
            f"{', '.join(item.value for item in RunState)}[/red]"
        )
        raise typer.Exit(code=EXIT_UNRECORDABLE) from error
    runs = tuple(
        item for item in store.list_runs(experiment) if wanted is None or item.state is wanted
    )
    if cli.as_json:
        cli.emit({"count": len(runs), "runs": [item.describe() for item in runs]})
        return
    table = Table(title=f"{len(runs)} run(s)", box=None)
    for heading in ("run", "state", "attempt", "outputs", "metrics"):
        table.add_column(heading, overflow="fold")
    for item in runs:
        table.add_row(
            item.run_id,
            item.state.value,
            str(item.attempt),
            str(len(item.output_artifact_ids)),
            str(len(item.metrics)),
        )
    cli.console.print(table)


def artifact_show(
    ctx: typer.Context,
    artifact_id: Annotated[str, typer.Argument(help="The af- identifier.")],
    content: Annotated[
        bool, typer.Option("--content/--no-content", help="Include the stored payload.")
    ] = False,
    archive: ArchiveOption = DEFAULT_ARCHIVE,
) -> None:
    """Print one artefact, with or without its payload."""
    cli: CliContext = ctx.obj
    store = _store(cli, archive)
    try:
        artifact = store.get_artifact(artifact_id)
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=EXIT_UNRECORDABLE) from error
    if cli.as_json:
        cli.emit(artifact.describe(content=content))
        return
    cli.console.print(f"[bold]{artifact.artifact_id}[/bold]")
    cli.console.print(f"  type       {artifact.artifact_type.value}")
    cli.console.print(f"  schema     {artifact.schema_version}")
    cli.console.print(f"  digest     {artifact.content_digest}")
    cli.console.print(f"  producer   {artifact.producer_module} {artifact.producer_version}")
    cli.console.print(f"  parents    {', '.join(artifact.parent_artifact_ids) or '(none)'}")
    cli.console.print(f"  tags       {', '.join(artifact.tags) or '(none)'}")
    if content:
        cli.console.print(artifact.to_json())


def artifact_verify(
    ctx: typer.Context,
    artifact_id: Annotated[str, typer.Argument(help="The af- identifier.")],
    archive: ArchiveOption = DEFAULT_ARCHIVE,
) -> None:
    """Check one artefact's digest and identity. Reports; never repairs."""
    cli: CliContext = ctx.obj
    store = _store(cli, archive)
    try:
        report = verify_artifact(store.get_artifact(artifact_id))
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=EXIT_UNRECORDABLE) from error
    if cli.as_json:
        cli.emit(report.describe())
    else:
        for line in report.lines():
            cli.console.print(line)
    if not report.is_intact:
        raise typer.Exit(code=EXIT_CORRUPTED)


def lineage_show(
    ctx: typer.Context,
    record_id: Annotated[
        str | None,
        typer.Argument(help="Start here; the whole graph when omitted."),
    ] = None,
    archive: ArchiveOption = DEFAULT_ARCHIVE,
) -> None:
    """Print the derivation graph, or one record's ancestors and descendants."""
    cli: CliContext = ctx.obj
    store = _store(cli, archive)
    graph = store.lineage()
    if record_id is None:
        if cli.as_json:
            cli.emit(graph.describe())
            return
        cli.console.print(f"{len(graph)} edge(s), {len(graph.nodes())} node(s)")
        for line in graph.lines():
            cli.console.print(f"  {line}")
        return
    ancestors = graph.ancestors(record_id)
    descendants = graph.descendants(record_id)
    if cli.as_json:
        cli.emit(
            {
                "record_id": record_id,
                "parents": list(graph.parents(record_id)),
                "children": list(graph.children(record_id)),
                "ancestors": list(ancestors),
                "descendants": list(descendants),
                "edges": [item.describe() for item in graph.edges_into(record_id)]
                + [item.describe() for item in graph.edges_from(record_id)],
            }
        )
        return
    cli.console.print(f"[bold]{record_id}[/bold]")
    cli.console.print(f"  ancestors   {len(ancestors)}")
    for item in ancestors:
        cli.console.print(f"    {item}")
    cli.console.print(f"  descendants {len(descendants)}")
    for item in descendants:
        cli.console.print(f"    {item}")


def record_show(
    ctx: typer.Context,
    record_id: Annotated[str, typer.Argument(help="The rc- identifier.")],
    archive: ArchiveOption = DEFAULT_ARCHIVE,
) -> None:
    """Print one ledger entry."""
    cli: CliContext = ctx.obj
    store = _store(cli, archive)
    try:
        record = store.get_record(record_id)
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=EXIT_UNRECORDABLE) from error
    if cli.as_json:
        cli.emit(record.describe())
        return
    for line in record.lines():
        cli.console.print(f"  {line}")


def record_verify(
    ctx: typer.Context,
    record_id: Annotated[
        str | None,
        typer.Argument(help="Verify this entry; the whole archive when omitted."),
    ] = None,
    archive: ArchiveOption = DEFAULT_ARCHIVE,
) -> None:
    """Verify a ledger entry, or the whole archive. Reports; never repairs."""
    cli: CliContext = ctx.obj
    store = _store(cli, archive)
    try:
        report = (
            verify_archive(store)
            if record_id is None
            else verify_record(store.get_record(record_id), store=store)
        )
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=EXIT_UNRECORDABLE) from error
    if cli.as_json:
        cli.emit(report.describe())
    else:
        for line in report.lines():
            cli.console.print(line)
        if not report.is_intact:
            cli.console.print(
                "\n[yellow]Nothing has been changed. A corrupted research record is "
                "reported and left exactly as it was found.[/yellow]"
            )
    if not report.is_intact:
        raise typer.Exit(code=EXIT_CORRUPTED)


#: Convenience for a caller mounting the whole group at once: the sub-application
#: builders paired with the names they mount under.
GROUP = (
    ("experiment", build_experiment_app),
    ("run", build_run_app),
    ("artifact", build_artifact_app),
    ("lineage", build_lineage_app),
    ("record", build_record_app),
)


def register(app: typer.Typer) -> None:
    """Mount every sub-application of the group.

    Args:
        app: The Typer application to extend.
    """
    for name, builder in GROUP:
        app.add_typer(builder(), name=name)
