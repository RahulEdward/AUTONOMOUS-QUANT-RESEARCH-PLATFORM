"""Research-orchestration commands: ``research``.

The operator's window onto Module 023. Every command takes or produces a plan
document — canonical JSON, sorted keys, an identity derived from the content — so the
same file can be written by hand, committed to version control, diffed against last
month's, and executed by a scheduler.

``research create`` writes a plan and prints the two identifiers it derives. It runs
nothing. ``research validate`` checks one completely — graph, declarations, handlers,
seeds and the search guard — and still runs nothing. That split is deliberate: a plan
is a document that can be reviewed before it costs anything.

There is no ``--rank``, no ``--best`` and no ``--sort-by-metric`` in this group, and
no flag that would make the orchestrator choose what to run. ``research show``
prints stages in the plan's canonical order; ``research status`` prints counts.
Where a result carries a selection, it is labelled with the module that made it.

``research verify`` is the one to run in CI. It checks a plan, and it checks this
build's own orchestration package for a callable claiming a capability Module 023
must not have — so the guarantee is tested rather than asserted.

Every command honours the global ``--json`` flag and exits non-zero when it could not
do what was asked, so a scheduler can branch on the outcome instead of scraping
stdout.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any

import typer
from rich.table import Table

from aqrp.config.sources import parse_scalar
from aqrp.core.errors import PlatformError
from aqrp.research import (
    OPERATIONS,
    CancellationToken,
    Checkpoint,
    FilesystemCheckpointStore,
    ResearchContext,
    ResearchObjective,
    ResearchOrchestrator,
    ResearchPlan,
    ResearchStep,
    StageGraph,
    StageKind,
    StageSpec,
    default_registry,
    verify_no_search_surface,
)

if TYPE_CHECKING:
    from aqrp.interfaces.cli.context import CliContext

__all__ = ["build_app"]

#: Exit code used when the command ran and could not do what was asked - an unreadable
#: plan, an unknown identifier, a graph that will not order.
EXIT_UNRUNNABLE = 1

#: Exit code used when a run ended in anything but ``COMPLETED``. Distinct in meaning
#: from ``EXIT_UNRUNNABLE`` even though the number is the same: a scheduler branches on
#: the JSON ``state`` field, and the non-zero code is what stops a pipeline.
EXIT_NOT_COMPLETED = 1

#: Where checkpoints live when ``--checkpoints`` is not given.
DEFAULT_CHECKPOINTS = Path("var/research")

#: The ``--plan`` option, shared by every command that reads one.
PlanOption = Annotated[
    Path,
    typer.Option("--plan", "-p", help="Path to a plan document written by `research create`."),
]

#: The ``--checkpoints`` option, shared by the commands that read or write one.
CheckpointOption = Annotated[
    Path,
    typer.Option("--checkpoints", help="Checkpoint directory; created if absent."),
]


def build_app() -> typer.Typer:
    """Return the ``research`` sub-application.

    Returns:
        The Typer application, ready to mount.
    """
    app = typer.Typer(
        help=(
            "Declare, validate and execute research plans. Module 023 orchestrates "
            "research; it does not discover research: nothing here generates a "
            "strategy, generates parameters, ranks results or selects a best one."
        ),
        no_args_is_help=True,
    )
    app.command(name="create")(research_create)
    app.command(name="validate")(research_validate)
    app.command(name="run")(research_run)
    app.command(name="status")(research_status)
    app.command(name="pause")(research_pause)
    app.command(name="resume")(research_resume)
    app.command(name="cancel")(research_cancel)
    app.command(name="show")(research_show)
    app.command(name="lineage")(research_lineage)
    app.command(name="verify")(research_verify)
    app.command(name="operations")(research_operations)
    return app


def _load(cli: CliContext, path: Path) -> ResearchPlan:
    """Read a plan document, reporting a failure rather than raising.

    Args:
        cli: The CLI context.
        path: The document.

    Returns:
        The plan.

    Raises:
        typer.Exit: If the document cannot be read or is not a plan.
    """
    try:
        return ResearchPlan.from_json(path.read_text(encoding="utf-8"))
    except OSError as error:
        cli.console.print(f"[red]cannot read {path}: {error}[/red]")
        raise typer.Exit(code=EXIT_UNRUNNABLE) from error
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=EXIT_UNRUNNABLE) from error


def _pairs(values: list[str], *, option: str) -> dict[str, Any]:
    """Parse repeated ``KEY=VALUE`` options.

    Args:
        values: The raw option strings.
        option: The option's name, for the error message.

    Returns:
        The parsed mapping, with values converted by the same rules the configuration
        layer uses - so ``--param fast=20`` records the integer 20 and not the string
        "20", and a plan typed at a shell fingerprints identically to one built in
        Python.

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


def _steps(specifications: list[str]) -> tuple[ResearchStep, ...]:
    """Parse repeated ``--step`` declarations.

    Args:
        specifications: Entries of the form
            ``name:kind:operation[:in=a,b][:out=c,d][:after=e,f]``.

    Returns:
        The steps, in the order declared.

    Raises:
        typer.BadParameter: If an entry is malformed or names an unknown stage kind.
    """
    from aqrp.research import DependencySpec  # noqa: PLC0415 - keeps `--help` fast

    steps: list[ResearchStep] = []
    for entry in specifications:
        parts = entry.split(":")
        minimum = 3
        if len(parts) < minimum:
            message = f"expected name:kind:operation, got {entry!r}"
            raise typer.BadParameter(message)
        name, kind_text, operation = parts[0], parts[1], parts[2]
        try:
            kind = StageKind(kind_text)
        except ValueError as error:
            known = ", ".join(item.value for item in StageKind)
            message = f"unknown stage kind {kind_text!r}; known: {known}"
            raise typer.BadParameter(message) from error
        extras: dict[str, list[str]] = {}
        for fragment in parts[3:]:
            key, separator, value = fragment.partition("=")
            if not separator:
                message = f"expected in=/out=/after= in {fragment!r}"
                raise typer.BadParameter(message)
            extras[key.strip()] = [item for item in value.split(",") if item]
        steps.append(
            ResearchStep(
                name=name,
                stage=StageSpec(
                    kind=kind,
                    operation=operation,
                    inputs=tuple(extras.get("in", ())),
                    outputs=tuple(extras.get("out", ())),
                ),
                depends_on=tuple(DependencySpec(step=item) for item in extras.get("after", ())),
            )
        )
    return tuple(steps)


def research_create(
    ctx: typer.Context,
    objective: Annotated[
        str, typer.Option("--objective", "-o", help="What the study is trying to find out.")
    ],
    step: Annotated[
        list[str],
        typer.Option(
            "--step",
            "-s",
            help=(
                "A step, as name:kind:operation[:in=a,b][:out=c][:after=d]. Repeatable; "
                "at least one required."
            ),
        ),
    ],
    out: Annotated[Path, typer.Option("--out", help="Where to write the plan document.")],
    hypothesis: Annotated[
        str, typer.Option("--hypothesis", help="What you expect, stated before the work.")
    ] = "",
    dataset: Annotated[str, typer.Option("--dataset", help="Dataset identity.")] = "",
    dataset_version: Annotated[
        str, typer.Option("--dataset-version", help="Which build of the dataset.")
    ] = "",
    section: Annotated[
        list[str] | None,
        typer.Option(
            "--section",
            help="A configuration section as NAME=JSON. Repeatable.",
        ),
    ] = None,
    seed: Annotated[
        int | None, typer.Option("--seed", help="Root seed; omitted means none was declared.")
    ] = None,
    max_stages: Annotated[
        int | None, typer.Option("--max-stages", help="Orchestration budget: stages.")
    ] = None,
    max_backtests: Annotated[
        int | None, typer.Option("--max-backtests", help="Orchestration budget: backtests.")
    ] = None,
    require: Annotated[
        list[str] | None,
        typer.Option("--require", help="An output key the plan requires. Repeatable."),
    ] = None,
    tag: Annotated[list[str] | None, typer.Option("--tag", "-t", help="Label. Repeatable.")] = None,
) -> None:
    """Write a research plan and print the identifiers it derives. Runs nothing."""
    from aqrp.research import ResearchBudget, SeedPolicy  # noqa: PLC0415

    cli: CliContext = ctx.obj
    try:
        plan = ResearchPlan(
            objective=ResearchObjective(question=objective, hypothesis=hypothesis),
            steps=_steps(step),
            configuration=_pairs(section or [], option="--section"),
            budget=ResearchBudget(max_stages=max_stages, max_backtests=max_backtests),
            seeds=SeedPolicy(root_seed=seed),
            artifact_requirements=tuple(require or ()),
            dataset_id=dataset,
            dataset_version=dataset_version,
            tags=tuple(tag or ()),
        )
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(plan.to_json(), encoding="utf-8")
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=EXIT_UNRUNNABLE) from error
    except OSError as error:
        cli.console.print(f"[red]cannot write {out}: {error}[/red]")
        raise typer.Exit(code=EXIT_UNRUNNABLE) from error
    if cli.as_json:
        cli.emit({"path": str(out), **plan.describe()})
        return
    for line in plan.lines():
        cli.console.print(f"  {line}")
    cli.console.print(
        f"\n[dim]Written to {out}. Nothing has been run: this is a declaration of what a "
        "study would be, and the identifiers above are derived from its content alone."
        "[/dim]"
    )


def research_validate(ctx: typer.Context, plan_path: PlanOption) -> None:
    """Check a plan completely - graph, declarations, handlers, seeds, search guard."""
    cli: CliContext = ctx.obj
    plan = _load(cli, plan_path)
    orchestrator = ResearchOrchestrator(registry=default_registry())
    try:
        graph = orchestrator.validate(plan)
    except PlatformError as error:
        if cli.as_json:
            cli.emit({"valid": False, "error": error.to_dict()})
        else:
            cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=EXIT_UNRUNNABLE) from error
    if cli.as_json:
        cli.emit({"valid": True, "graph": graph.describe(), "plan": plan.describe()})
        return
    cli.console.print(f"[green]valid[/green]  {plan.plan_version}")
    for line in graph.lines():
        cli.console.print(f"  {line}")
    cli.console.print(
        f"\n[dim]{len(graph)} stage(s), depth {graph.depth}, maximum width "
        f"{graph.max_width}. Execution order is a function of the graph alone and is "
        "the same sequentially and in parallel.[/dim]"
    )


def research_run(
    ctx: typer.Context,
    plan_path: PlanOption,
    attempt: Annotated[int, typer.Option("--attempt", help="Which attempt of this plan.")] = 1,
    checkpoints: CheckpointOption = DEFAULT_CHECKPOINTS,
    no_checkpoint: Annotated[
        bool, typer.Option("--no-checkpoint", help="Do not write a checkpoint.")
    ] = False,
    pause_after: Annotated[
        list[str] | None,
        typer.Option("--pause-after", help="Pause after this step. Repeatable."),
    ] = None,
) -> None:
    """Execute a plan and print the account of what happened.

    Exits non-zero when the run ended in anything but ``COMPLETED``, so a scheduler can
    branch on it. A partial, failed or cancelled run still prints its complete result:
    what completed is real and is recorded.
    """
    cli: CliContext = ctx.obj
    plan = _load(cli, plan_path)
    store = None if no_checkpoint else FilesystemCheckpointStore(checkpoints)
    orchestrator = ResearchOrchestrator(registry=default_registry(), checkpoints=store)
    try:
        result = orchestrator.run(
            plan, ResearchContext(), attempt=attempt, pause_after=tuple(pause_after or ())
        )
    except PlatformError as error:
        if cli.as_json:
            cli.emit({"state": "refused", "error": error.to_dict()})
        else:
            cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=EXIT_UNRUNNABLE) from error
    _emit_result(cli, result)
    if result.state.value != "completed":
        raise typer.Exit(code=EXIT_NOT_COMPLETED)


def _emit_result(cli: CliContext, result: Any) -> None:
    """Render a research result, as JSON or as a table.

    Args:
        cli: The CLI context.
        result: The :class:`~aqrp.research.result.ResearchResult`.
    """
    if cli.as_json:
        cli.emit(result.describe())
        return
    for line in result.lines():
        cli.console.print(f"  {line}")
    cli.console.print(
        "\n[dim]Stages are shown in the plan's canonical order. Nothing here is "
        "ranked, scored or selected; a selection, where one is shown, was made by "
        "Module 021 and is preserved exactly.[/dim]"
    )


def research_status(
    ctx: typer.Context,
    run_id: Annotated[str, typer.Argument(help="The rr- identifier.")],
    checkpoints: CheckpointOption = DEFAULT_CHECKPOINTS,
) -> None:
    """Print where one run stands, from its checkpoint."""
    cli: CliContext = ctx.obj
    checkpoint = _checkpoint(cli, checkpoints, run_id)
    if cli.as_json:
        cli.emit(checkpoint.describe())
        return
    for line in checkpoint.lines():
        cli.console.print(f"  {line}")
    table = Table(title="dependency state", box=None)
    for heading in ("step", "state"):
        table.add_column(heading, overflow="fold")
    for step, state in checkpoint.dependency_state().items():
        table.add_row(step, state)
    cli.console.print(table)


def _checkpoint(cli: CliContext, directory: Path, run_id: str) -> Checkpoint:
    """Read one checkpoint, reporting a failure rather than raising.

    Args:
        cli: The CLI context.
        directory: The checkpoint directory.
        run_id: The run's identity.

    Returns:
        The checkpoint.

    Raises:
        typer.Exit: If it cannot be read, or its digest does not match its content.
    """
    try:
        return FilesystemCheckpointStore(directory).get(run_id)
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=EXIT_UNRUNNABLE) from error


def research_pause(
    ctx: typer.Context,
    plan_path: PlanOption,
    after: Annotated[
        list[str],
        typer.Option("--after", help="Pause after this step. Repeatable; at least one."),
    ],
    checkpoints: CheckpointOption = DEFAULT_CHECKPOINTS,
) -> None:
    """Run a plan up to a named step, then pause and write a checkpoint.

    A paused run is resumable and discards nothing. It is the same operation as
    ``research run --pause-after``, named separately because "pause this study after
    the validation gate" is a thing an operator asks for rather than a flag.
    """
    cli: CliContext = ctx.obj
    plan = _load(cli, plan_path)
    orchestrator = ResearchOrchestrator(
        registry=default_registry(), checkpoints=FilesystemCheckpointStore(checkpoints)
    )
    try:
        result = orchestrator.run(plan, ResearchContext(), pause_after=tuple(after))
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=EXIT_UNRUNNABLE) from error
    _emit_result(cli, result)


def research_resume(
    ctx: typer.Context,
    run_id: Annotated[str, typer.Argument(help="The rr- identifier to continue.")],
    plan_path: PlanOption,
    checkpoints: CheckpointOption = DEFAULT_CHECKPOINTS,
) -> None:
    """Continue a paused run from its checkpoint.

    Refuses if the plan has changed, if the build has moved, or if the checkpoint's
    digest does not match its content. A refused resume changes nothing.
    """
    cli: CliContext = ctx.obj
    plan = _load(cli, plan_path)
    checkpoint = _checkpoint(cli, checkpoints, run_id)
    orchestrator = ResearchOrchestrator(
        registry=default_registry(), checkpoints=FilesystemCheckpointStore(checkpoints)
    )
    try:
        result = orchestrator.run(plan, ResearchContext(), resume_from=checkpoint)
    except PlatformError as error:
        if cli.as_json:
            cli.emit({"state": "refused", "error": error.to_dict()})
        else:
            cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=EXIT_UNRUNNABLE) from error
    _emit_result(cli, result)


def research_cancel(
    ctx: typer.Context,
    plan_path: PlanOption,
    reason: Annotated[str, typer.Option("--reason", help="Why, recorded on the run.")],
    checkpoints: CheckpointOption = DEFAULT_CHECKPOINTS,
) -> None:
    """Execute a plan with cancellation already requested, and record what survived.

    A cancelled run launches nothing, marks every stage ``SKIPPED`` with the reason,
    and deletes nothing. Useful mainly to demonstrate the semantics; a live run is
    cancelled by setting the token the caller supplied.
    """
    cli: CliContext = ctx.obj
    plan = _load(cli, plan_path)
    token = CancellationToken()
    token.cancel(reason)
    orchestrator = ResearchOrchestrator(
        registry=default_registry(), checkpoints=FilesystemCheckpointStore(checkpoints)
    )
    try:
        result = orchestrator.run(plan, ResearchContext(), cancellation=token)
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=EXIT_UNRUNNABLE) from error
    _emit_result(cli, result)


def research_show(ctx: typer.Context, plan_path: PlanOption) -> None:
    """Print one plan, with its graph, in the plan's canonical order."""
    cli: CliContext = ctx.obj
    plan = _load(cli, plan_path)
    try:
        graph = StageGraph.of(plan)
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=EXIT_UNRUNNABLE) from error
    if cli.as_json:
        cli.emit({"graph": graph.describe(), "plan": plan.describe()})
        return
    for line in plan.lines():
        cli.console.print(f"  {line}")
    cli.console.print("\n[bold]execution order[/bold]")
    for line in graph.lines():
        cli.console.print(f"  {line}")


def research_lineage(
    ctx: typer.Context,
    run_id: Annotated[str, typer.Argument(help="The rr- identifier.")],
    checkpoints: CheckpointOption = DEFAULT_CHECKPOINTS,
) -> None:
    """Print what came from what, for one recorded run."""
    cli: CliContext = ctx.obj
    checkpoint = _checkpoint(cli, checkpoints, run_id)
    produced: list[tuple[str, str, str]] = [
        (stage.step, artifact.key, artifact.artifact_id)
        for stage in checkpoint.stages
        for artifact in stage.artifacts
    ]
    if cli.as_json:
        cli.emit(
            {
                "artifacts": [
                    {"artifact_id": identity, "output_key": key, "step": step}
                    for step, key, identity in produced
                ],
                "run_id": run_id,
            }
        )
        return
    table = Table(title=f"{len(produced)} artefact(s)", box=None)
    for heading in ("step", "output", "artefact"):
        table.add_column(heading, overflow="fold")
    for step, key, identity in produced:
        table.add_row(step, key, identity)
    cli.console.print(table)


def research_verify(
    ctx: typer.Context,
    plan_path: Annotated[
        Path | None,
        typer.Option("--plan", "-p", help="Also check this plan against the search guard."),
    ] = None,
) -> None:
    """Check that this build cannot perform research, and optionally check a plan.

    Walks the orchestration package's public surface for a callable claiming a
    capability Module 023 must not have. Exits non-zero if one is found - which is what
    makes the guarantee a test rather than a promise.
    """
    from aqrp.research import FORBIDDEN_CAPABILITIES, SEARCH_MODULE, check_plan  # noqa: PLC0415

    cli: CliContext = ctx.obj
    try:
        inspected = verify_no_search_surface()
        if plan_path is not None:
            check_plan(_load(cli, plan_path))
    except PlatformError as error:
        if cli.as_json:
            cli.emit({"verified": False, "error": error.to_dict()})
        else:
            cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=EXIT_UNRUNNABLE) from error
    if cli.as_json:
        cli.emit(
            {
                "forbidden_capabilities": list(FORBIDDEN_CAPABILITIES),
                "names_inspected": len(inspected),
                "plan_checked": str(plan_path) if plan_path else None,
                "search_module": SEARCH_MODULE,
                "verified": True,
            }
        )
        return
    cli.console.print(f"[green]verified[/green]  {len(inspected)} public name(s) inspected")
    for capability in FORBIDDEN_CAPABILITIES:
        cli.console.print(f"  [dim]refused:[/dim] {capability}")
    cli.console.print(f"\n[dim]Searching belongs to {SEARCH_MODULE}.[/dim]")


def research_operations(ctx: typer.Context) -> None:
    """List the built-in stage operations and the modules they call."""
    cli: CliContext = ctx.obj
    if cli.as_json:
        cli.emit({"count": len(OPERATIONS), "operations": sorted(OPERATIONS)})
        return
    table = Table(title=f"{len(OPERATIONS)} built-in operation(s)", box=None)
    for heading in ("operation", "handler"):
        table.add_column(heading, overflow="fold")
    for name, handler in sorted(OPERATIONS.items()):
        table.add_row(name, handler.__name__)
    cli.console.print(table)
    cli.console.print(
        "\n[dim]A plan may name any registered operation. `optimization.search` is the "
        "only route to Module 021 and is refused unless the plan declares both an "
        "optimisation section and an OPTIMIZATION stage.[/dim]"
    )
