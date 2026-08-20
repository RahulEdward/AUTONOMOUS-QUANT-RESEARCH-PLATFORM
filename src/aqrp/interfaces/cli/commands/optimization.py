"""Optimisation commands: ``list-searchers``, ``show``, ``describe``, ``run``.

The operator's window onto Module 021. Two of the four touch no data at all.
``list-searchers`` and ``show`` answer "what search methods are there, and what does
each one *not* tell you?" from the searcher catalogue - and every searcher's
``limitations`` field is printed by ``show``, beside its definition and at the same
weight, because a grid quoted without its limitations is how "we searched the
parameter space" gets written about sixteen configurations.

``describe`` resolves a specification and prints what *would* be searched: the
parameters, the domains, the cardinality, the first configurations in enumeration
order, the objectives with their declared directions, the constraints, the budget,
the gates and the identifier the whole thing fingerprints to. It runs nothing. It
exists because every one of those must be recorded beside a result, and a reader who
cannot see them cannot reproduce it.

``run`` performs a real search: a strategy from the Module 016 registry, bars from a
CSV file, a space built from the options on the command line, and objectives and
constraints named explicitly. Its arguments are verbose on purpose - there is no
default objective, no default direction, no default constraint and no default
selection policy, so anything the caller wants must be typed and therefore appears in
the shell history beside the result.

There is deliberately no command that widens a domain, no command that tunes a
threshold, no command that picks an objective and no command that selects against a
held-out segment. Those are not omissions to be filled in later; they are the
boundary.
"""

from __future__ import annotations

import csv
from pathlib import Path  # noqa: TC003 - Typer resolves option annotations at runtime
from typing import TYPE_CHECKING, Annotated, Any

import numpy as np
import typer
from rich.table import Table

from aqrp.core.errors import PlatformError
from aqrp.datasets.enums import SplitRole
from aqrp.domain.chunks import BarChunk
from aqrp.optimization import (
    BudgetSpec,
    ConstraintOperator,
    ConstraintSpec,
    EvaluationSegment,
    EvaluationSpec,
    ObjectiveDirection,
    ObjectiveSpec,
    OptimizationContext,
    OptimizationEngine,
    OptimizationRequest,
    OptimizationSpec,
    ParameterSpec,
    SearchSpace,
    SegmentData,
    SelectionKind,
    SelectionPolicy,
    default_registry,
)
from aqrp.statistics import AnnualisationPolicy, StatisticsConfig
from aqrp.strategies.registry import STRATEGIES

if TYPE_CHECKING:
    from aqrp.interfaces.cli.context import CliContext
    from aqrp.optimization import Configuration, OptimizationResult

__all__ = ["build_app", "register"]

#: Exit code used when the command ran and could not produce a search - an unreadable
#: file, a malformed domain, an unknown strategy. Distinct from the code an unusable
#: environment uses.
EXIT_UNSEARCHABLE = 1

#: How many enumerated configurations ``describe`` prints before it stops.
_PREVIEW = 10

#: The annualisation conventions ``--annualise`` accepts, by name. The same list
#: Modules 019 and 020 offer, because a search ranked under one convention and a
#: performance table produced under another cannot be read against each other.
_CONVENTIONS = {
    "none": AnnualisationPolicy(),
    "trading-days": AnnualisationPolicy.trading_days(),
    "calendar-days": AnnualisationPolicy.calendar_days(),
    "weekly": AnnualisationPolicy.per_year(52, label="52 weeks per year"),
    "monthly": AnnualisationPolicy.per_year(12, label="12 months per year"),
    "hourly-24-7": AnnualisationPolicy.hours_24_7(),
    "calendar-time": AnnualisationPolicy.calendar_time(),
}

#: The selection policies ``--select`` accepts, by name. ``all`` is the default and
#: chooses no winner.
_POLICIES = {
    "all": SelectionKind.RETURN_ALL_FEASIBLE,
    "best": SelectionKind.BEST_FEASIBLE,
    "top-k": SelectionKind.TOP_K,
    "pareto": SelectionKind.PARETO_FRONTIER,
    "lexicographic": SelectionKind.LEXICOGRAPHIC,
    "weighted": SelectionKind.WEIGHTED_OBJECTIVE,
}


def build_app() -> typer.Typer:
    """Return the ``optimize`` sub-application.

    Returns:
        The Typer application, ready to mount.
    """
    app = typer.Typer(
        help=(
            "Search an explicitly declared parameter space and record every "
            "candidate. Never widens a domain, invents an objective or selects "
            "against a held-out segment."
        ),
        no_args_is_help=True,
    )
    register(app)
    return app


def register(app: typer.Typer) -> None:
    """Attach the optimisation commands to an application.

    Args:
        app: The Typer application to extend.
    """
    app.command(name="list-searchers")(list_searchers)
    app.command()(show)
    app.command()(describe)
    app.command()(run)


def list_searchers(ctx: typer.Context) -> None:
    """List the search methods available, with the family each belongs to."""
    cli: CliContext = ctx.obj
    registry = default_registry()
    specs = registry.specs()
    if cli.as_json:
        cli.emit(
            {
                "fingerprint": registry.fingerprint(),
                "count": len(specs),
                "searchers": [item.describe() for item in specs],
            }
        )
        return
    table = Table(title=f"{len(specs)} searcher(s)", box=None)
    for heading in ("searcher", "family", "seed", "conditional"):
        table.add_column(heading, overflow="fold")
    for item in specs:
        table.add_row(
            item.searcher_id,
            item.family.value,
            "required" if item.requires_seed else "recorded",
            "yes" if item.supports_conditional else "no",
        )
    cli.console.print(table)
    cli.console.print(
        "\n[dim]Bayesian, evolutionary and multi-fidelity methods are deliberately "
        "absent: a surrogate model is a model, and models belong to Module 024.[/dim]"
    )


def show(
    ctx: typer.Context,
    searcher_id: Annotated[str, typer.Argument(help="The searcher's stable identifier.")],
) -> None:
    """Print one searcher's definition, and what it cannot tell you."""
    cli: CliContext = ctx.obj
    registry = default_registry()
    try:
        spec = registry.require(searcher_id).spec
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=EXIT_UNSEARCHABLE) from error
    if cli.as_json:
        cli.emit(spec.describe())
        return
    cli.console.print(f"[bold]{spec.searcher_id}[/bold] - {spec.name}")
    cli.console.print(f"  family      {spec.family.value}")
    cli.console.print(f"  seed        {'required' if spec.requires_seed else 'recorded only'}")
    cli.console.print(f"  conditional {'supported' if spec.supports_conditional else 'no'}")
    cli.console.print(f"  version     {spec.version}")
    cli.console.print(f"  definition  {spec.definition}")
    cli.console.print(f"  [yellow]limitations {spec.limitations}[/yellow]")


def describe(
    ctx: typer.Context,
    integer: Annotated[
        list[str] | None,
        typer.Option("--integer", "-i", help="Integer domain as NAME=LOW:HIGH:STEP. Repeatable."),
    ] = None,
    real: Annotated[
        list[str] | None,
        typer.Option("--real", "-r", help="Real domain as NAME=LOW:HIGH:STEP. Repeatable."),
    ] = None,
    categorical: Annotated[
        list[str] | None,
        typer.Option("--categorical", "-c", help="Named choices as NAME=A,B,C. Repeatable."),
    ] = None,
    objective: Annotated[
        list[str] | None,
        typer.Option("--objective", "-o", help="METRIC:maximize|minimize. Repeatable."),
    ] = None,
    constraint: Annotated[
        list[str] | None,
        typer.Option("--constraint", help="METRIC:at_least|at_most:VALUE. Repeatable."),
    ] = None,
    searcher: Annotated[str, typer.Option(help="Which searcher would run.")] = "grid",
    seed: Annotated[int, typer.Option(help="The seed a stochastic searcher would use.")] = 0,
    max_candidates: Annotated[
        int | None, typer.Option(help="Candidate budget; unbounded when omitted.")
    ] = None,
) -> None:
    """Resolve a specification and print what would be searched, without running it."""
    cli: CliContext = ctx.obj
    spec = _spec(
        cli,
        integer or [],
        real or [],
        categorical or [],
        objective or [],
        constraint or [],
        searcher=searcher,
        seed=seed,
        max_candidates=max_candidates,
        select="all",
        k=None,
    )
    preview = _preview(cli, spec)
    if cli.as_json:
        cli.emit(
            {
                **spec.describe(),
                "preview": [item.describe() for item in preview],
            }
        )
        return
    cli.console.print(f"[bold]{spec.config_id}[/bold]")
    for line in spec.lines():
        cli.console.print(f"  {line}")
    cardinality = spec.space.cardinality()
    rendered = "unknown (a real domain has no step)" if cardinality is None else str(cardinality)
    cli.console.print(f"  configurations {rendered}")
    for item in preview:
        cli.console.print(f"    {item}")
    if cardinality is not None and cardinality > len(preview):
        cli.console.print(f"    ... {cardinality - len(preview)} more")
    if not spec.objectives:
        cli.console.print(
            "  [yellow]no objective was declared; a run under this specification "
            "would measure every candidate and select nothing[/yellow]"
        )


def run(
    ctx: typer.Context,
    source: Annotated[Path, typer.Argument(help="CSV with timestamp,open,high,low,close,volume.")],
    strategy: Annotated[str, typer.Option("--strategy", "-s", help="A registered strategy id.")],
    symbol: Annotated[str, typer.Option(help="The instrument the bars belong to.")] = "SYMBOL",
    integer: Annotated[
        list[str] | None,
        typer.Option("--integer", "-i", help="Integer domain as NAME=LOW:HIGH:STEP. Repeatable."),
    ] = None,
    categorical: Annotated[
        list[str] | None,
        typer.Option("--categorical", "-c", help="Named choices as NAME=A,B,C. Repeatable."),
    ] = None,
    objective: Annotated[
        list[str] | None,
        typer.Option("--objective", "-o", help="METRIC:maximize|minimize. Repeatable."),
    ] = None,
    constraint: Annotated[
        list[str] | None,
        typer.Option("--constraint", help="METRIC:at_least|at_most:VALUE. Repeatable."),
    ] = None,
    searcher: Annotated[str, typer.Option(help="Which searcher proposes candidates.")] = "grid",
    seed: Annotated[
        int, typer.Option(help="The recorded seed. Required by --searcher random.")
    ] = 0,
    max_candidates: Annotated[
        int | None, typer.Option(help="Candidate budget; required for a random search.")
    ] = None,
    parallel: Annotated[int, typer.Option(help="How many evaluations may run at once.")] = 1,
    annualise: Annotated[
        str, typer.Option(help="Annualisation convention; 'none' leaves it undeclared.")
    ] = "none",
    select: Annotated[
        str, typer.Option(help="Selection policy: all, best, top-k, pareto, lexicographic.")
    ] = "all",
    k: Annotated[
        int | None, typer.Option(help="How many candidates a top-k policy returns.")
    ] = None,
    limit: Annotated[int, typer.Option(help="How many candidates to render.")] = 20,
) -> None:
    """Search a declared space over one strategy and one CSV series."""
    cli: CliContext = ctx.obj
    spec = _spec(
        cli,
        integer or [],
        [],
        categorical or [],
        objective or [],
        constraint or [],
        searcher=searcher,
        seed=seed,
        max_candidates=max_candidates,
        select=select,
        k=k,
        parallel=parallel,
    )
    bars = _load(cli, source)
    context = _context(cli, spec, bars, strategy=strategy, symbol=symbol, annualise=annualise)
    try:
        result = OptimizationEngine().optimize(OptimizationRequest(spec=spec, context=context))
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=EXIT_UNSEARCHABLE) from error
    _render(cli, result, limit)


# ---------------------------------------------------------------- construction


def _spec(
    cli: CliContext,
    integer: list[str],
    real: list[str],
    categorical: list[str],
    objective: list[str],
    constraint: list[str],
    *,
    searcher: str,
    seed: int,
    max_candidates: int | None,
    select: str,
    k: int | None,
    parallel: int = 1,
) -> OptimizationSpec:
    """Build a specification from the command-line options.

    Args:
        cli: The CLI context, for error rendering.
        integer: Integer domains, as ``NAME=LOW:HIGH:STEP``.
        real: Real domains, as ``NAME=LOW:HIGH:STEP``.
        categorical: Named choices, as ``NAME=A,B,C``.
        objective: Objectives, as ``METRIC:DIRECTION``.
        constraint: Constraints, as ``METRIC:OPERATOR:VALUE``.
        searcher: Which searcher.
        seed: The recorded seed.
        max_candidates: The candidate budget.
        select: The selection policy's name.
        k: How many candidates a top-k policy returns.
        parallel: How many evaluations may run at once.

    Returns:
        The specification.

    Raises:
        typer.Exit: With code 1 when any option is malformed. Refused rather than
            defaulted: a domain, a direction or a threshold guessed from a typo is
            exactly the silent assumption this module exists to prevent.
    """
    try:
        parameters = [
            *(_integer(item) for item in integer),
            *(_real(item) for item in real),
            *(_categorical(item) for item in categorical),
        ]
        space = SearchSpace(parameters=tuple(parameters))
        objectives = tuple(_objective(item) for item in objective)
        constraints = tuple(_constraint(item) for item in constraint)
        return OptimizationSpec(
            space=space,
            evaluation=EvaluationSpec(
                segments=(
                    EvaluationSegment(
                        segment_id="sample", role=SplitRole.TRAIN, dataset_id=str(source_id(space))
                    ),
                ),
                selection_segment="sample",
            ),
            searcher_id=searcher,
            seed=seed,
            objectives=objectives,
            constraints=constraints,
            budget=BudgetSpec(max_candidates=max_candidates, max_parallel=parallel),
            selection=_policy(select, k, objectives),
            name="cli",
        )
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=EXIT_UNSEARCHABLE) from error


def source_id(space: SearchSpace) -> str:
    """Return the dataset identity a CLI run records.

    Args:
        space: The declared space, whose identifier makes the record unambiguous.

    Returns:
        A stable identifier naming the CLI as the source of the data. The CLI reads a
        bare CSV, which carries no Module 017 dataset identity - so the record says
        so rather than borrowing one it does not have.
    """
    return f"cli-csv:{space.space_id}"


def _policy(name: str, k: int | None, objectives: tuple[ObjectiveSpec, ...]) -> SelectionPolicy:
    """Resolve the selection policy named on the command line.

    Args:
        name: The policy's name.
        k: How many candidates a top-k policy returns.
        objectives: The declared objectives, used to name the ranking objective when
            there is exactly one.

    Returns:
        The policy.

    Raises:
        PlatformError: If the name is not one of the declared policies.
    """
    kind = _POLICIES.get(name)
    if kind is None:
        message = "unknown selection policy"
        raise PlatformError(message, context={"select": name, "choices": sorted(_POLICIES)})
    objective_id = objectives[0].objective_id if len(objectives) == 1 else ""
    return SelectionPolicy(kind=kind, k=k, objective_id=objective_id)


def _integer(option: str) -> ParameterSpec:
    """Parse ``NAME=LOW:HIGH:STEP`` into an integer domain.

    Args:
        option: The option's text.

    Returns:
        The declaration.

    Raises:
        PlatformError: If the text is malformed.
    """
    name, low, high, step = _split(option, parts=3, kind="integer")
    return ParameterSpec.integer(name, low=int(low), high=int(high), step=int(step))


def _real(option: str) -> ParameterSpec:
    """Parse ``NAME=LOW:HIGH:STEP`` into a real domain.

    Args:
        option: The option's text.

    Returns:
        The declaration.

    Raises:
        PlatformError: If the text is malformed.
    """
    name, low, high, step = _split(option, parts=3, kind="real")
    return ParameterSpec.real(name, low=float(low), high=float(high), step=float(step))


def _categorical(option: str) -> ParameterSpec:
    """Parse ``NAME=A,B,C`` into a named-choice domain.

    Args:
        option: The option's text.

    Returns:
        The declaration.

    Raises:
        PlatformError: If the text is malformed.
    """
    name, _, values = option.partition("=")
    choices = tuple(item.strip() for item in values.split(",") if item.strip())
    if not name.strip() or not choices:
        message = "a categorical domain is written NAME=A,B,C"
        raise PlatformError(message, context={"option": option})
    return ParameterSpec.categorical(name.strip(), choices)


def _split(option: str, *, parts: int, kind: str) -> tuple[str, ...]:
    """Split ``NAME=A:B:C`` into its name and its parts.

    Args:
        option: The option's text.
        parts: How many colon-separated parts are required.
        kind: The domain's kind, for the refusal.

    Returns:
        The name followed by the parts.

    Raises:
        PlatformError: If the text is malformed.
    """
    name, _, tail = option.partition("=")
    pieces = tail.split(":")
    if not name.strip() or len(pieces) != parts:
        message = f"a {kind} domain is written NAME=LOW:HIGH:STEP"
        raise PlatformError(message, context={"option": option})
    return (name.strip(), *pieces)


def _objective(option: str) -> ObjectiveSpec:
    """Parse ``METRIC:DIRECTION`` into an objective.

    Args:
        option: The option's text.

    Returns:
        The declaration.

    Raises:
        PlatformError: If the direction is absent or unknown. There is no default
            direction, deliberately: a metric's better direction depends on the
            question, and the command line is where the caller answers it.
    """
    metric_id, _, direction = option.partition(":")
    if not metric_id.strip() or direction not in set(ObjectiveDirection):
        message = "an objective is written METRIC:maximize or METRIC:minimize"
        raise PlatformError(
            message,
            context={"option": option, "directions": [str(item) for item in ObjectiveDirection]},
        )
    return ObjectiveSpec(
        objective_id=metric_id.strip(),
        metric_id=metric_id.strip(),
        direction=ObjectiveDirection(direction),
        weight=1.0,
        priority=0,
    )


def _constraint(option: str) -> ConstraintSpec:
    """Parse ``METRIC:OPERATOR:VALUE`` into a constraint.

    Args:
        option: The option's text.

    Returns:
        The declaration.

    Raises:
        PlatformError: If the text is malformed or the operator is unknown.
    """
    pieces = option.split(":")
    if len(pieces) != len(("metric", "operator", "value")):
        message = "a constraint is written METRIC:OPERATOR:VALUE"
        raise PlatformError(message, context={"option": option})
    metric_id, operator, value = pieces
    if operator not in set(ConstraintOperator):
        message = "unknown constraint operator"
        raise PlatformError(
            message,
            context={"operator": operator, "choices": [str(item) for item in ConstraintOperator]},
        )
    return ConstraintSpec(
        constraint_id=f"{metric_id}:{operator}",
        metric_id=metric_id,
        operator=ConstraintOperator(operator),
        threshold=float(value),
    )


def _preview(cli: CliContext, spec: OptimizationSpec) -> list[Configuration]:
    """Return the first configurations the space enumerates.

    Args:
        cli: The CLI context, for error rendering.
        spec: The specification.

    Returns:
        Up to :data:`_PREVIEW` configurations, and none at all for a space that
        cannot be enumerated - which ``describe`` then reports as unknown rather than
        sampling one to fill the table.
    """
    found: list[Configuration] = []
    try:
        for index, configuration in enumerate(spec.space.expand()):
            if index >= _PREVIEW:
                break
            found.append(configuration)
    except PlatformError as error:
        cli.console.print(f"[yellow]{error}[/yellow]")
    return found


def _load(cli: CliContext, source: Path) -> BarChunk:
    """Read a bar series from a CSV file.

    Args:
        cli: The CLI context, for error rendering.
        source: The file, with ``timestamp``, ``open``, ``high``, ``low``, ``close``
            and ``volume`` columns.

    Returns:
        The bars, in the order the file holds them. Nothing is sorted and nothing is
        filled: a file out of chronological order is refused rather than repaired.

    Raises:
        typer.Exit: With code 1 when the file cannot be read or lacks a column.
    """
    columns = ("timestamp", "open", "high", "low", "close", "volume")
    try:
        with source.open(newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        if not rows:
            message = "the file holds no rows"
            raise PlatformError(message, context={"source": str(source)})  # noqa: TRY301
        missing = set(columns) - set(rows[0])
        if missing:
            message = "the file must hold timestamp, open, high, low, close and volume columns"
            raise PlatformError(  # noqa: TRY301
                message, context={"source": str(source), "missing": sorted(missing)}
            )
        stamps = np.array([row["timestamp"] for row in rows], dtype="datetime64[ns]")
        values = {
            name: np.array([float(row[name]) for row in rows], dtype=np.float64)
            for name in columns[1:]
        }
        return BarChunk.from_arrays(
            stamps,
            values["open"],
            values["high"],
            values["low"],
            values["close"],
            values["volume"],
        )
    except (OSError, ValueError, PlatformError) as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=EXIT_UNSEARCHABLE) from error


def _context(
    cli: CliContext,
    spec: OptimizationSpec,
    bars: BarChunk,
    *,
    strategy: str,
    symbol: str,
    annualise: str,
) -> OptimizationContext:
    """Build the context a CLI run executes against.

    Args:
        cli: The CLI context, for error rendering.
        spec: The specification, whose parameter names are handed to the strategy.
        bars: The series read from the file.
        strategy: The registered strategy's identifier.
        symbol: The instrument the bars belong to.
        annualise: The named annualisation convention.

    Returns:
        The context. The strategy factory passes the resolved configuration to the
        Module 016 registry unchanged - a parameter the rule does not declare is
        refused by that module, and the candidate is recorded ``INVALID`` rather than
        quietly dropped.

    Raises:
        typer.Exit: With code 1 when the strategy is unknown or the convention is not
            one of the named ones.
    """
    convention = _CONVENTIONS.get(annualise)
    if convention is None:
        cli.console.print(
            f"[red]unknown annualisation convention {annualise!r}; "
            f"choose one of {', '.join(sorted(_CONVENTIONS))}[/red]"
        )
        raise typer.Exit(code=EXIT_UNSEARCHABLE)
    try:
        entry = STRATEGIES.get(strategy)
    except PlatformError as error:
        cli.console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=EXIT_UNSEARCHABLE) from error

    def factory(configuration: Configuration) -> Any:
        """Turn one configuration into the registered strategy.

        Args:
            configuration: The resolved point in the space.

        Returns:
            The strategy, at exactly the parameters the configuration holds.
        """
        return STRATEGIES.create(strategy, universe=(symbol,), **configuration.as_dict())

    segment = spec.evaluation.segments[0].segment_id
    return OptimizationContext(
        strategy_factory=factory,
        segments={segment: SegmentData(segment_id=segment, bars={symbol: bars})},
        statistics=StatisticsConfig(annualisation=convention),
        strategy_id=entry.strategy_id,
        strategy_version=entry.version,
    )


# ------------------------------------------------------------------ rendering


def _render(cli: CliContext, result: OptimizationResult, limit: int) -> None:
    """Print an optimisation result.

    Args:
        cli: The CLI context.
        result: The completed run.
        limit: How many candidates to render.
    """
    if cli.as_json:
        cli.emit(result.describe(candidates=limit))
        return
    cli.console.print(f"[bold]{result.result_id}[/bold]")
    for line in result.statistics.lines():
        cli.console.print(f"  {line}")
    cli.console.print(f"  termination {result.termination.value}")
    table = Table(title=f"{result.candidate_count} candidate(s)", box=None)
    for heading in ("candidate", "status", "configuration", "objectives", "violations"):
        table.add_column(heading, overflow="fold")
    for item in result.candidates[:limit]:
        table.add_row(
            item.candidate_id[:14],
            item.status.value,
            str(item.candidate.configuration),
            ", ".join(str(value) for value in item.objectives) or "-",
            ", ".join(rule.constraint_id for rule in item.violations()) or "-",
        )
    cli.console.print(table)
    if result.selection.selected:
        cli.console.print(f"  selected  {', '.join(result.selection.selected)}")
    for note in result.selection.notes:
        cli.console.print(f"  [dim]{note}[/dim]")
    for warning in result.warnings:
        cli.console.print(f"  [yellow]{warning}[/yellow]")
    for note in result.notes:
        cli.console.print(f"  [dim]{note}[/dim]")
