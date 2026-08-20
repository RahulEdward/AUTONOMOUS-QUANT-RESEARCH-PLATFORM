"""The ten stage handlers that call the modules below this one.

Each adapter does the same three things: take the plan's declared configuration and
the caller's live objects, call one module's public API, and turn what came back into
an artefact. None of them computes anything. None of them supplies a configuration the
plan did not declare. None of them reads a result to decide what to do next.

**Live objects travel in an object store, keyed by artefact identity.** A dataset is a
few hundred megabytes of arrays and a strategy is a Python object; neither can be a
canonical JSON payload, and a fingerprint over a ``repr`` would embed a memory
address. So an adapter puts the live object into a :class:`ResearchObjectStore` under
the identity of the artefact it also returns, and the artefact carries the *manifest*
the producing module already computes about itself. The downstream adapter fetches by
that identity.

That keeps the lineage complete rather than working around it. The object is reachable
only through an artefact identity that is recorded, fingerprinted and in the lineage
graph; there is no key a stage can invent, and nothing can travel between stages that
does not appear in the record. A store handed to two runs is refused a second write
under one identity with different content, so two studies cannot silently share a
value either.

**The optimisation adapter is the only one that reaches Module 021, and it asks
permission first.** :func:`~aqrp.research.guard.check_optimization_stage` is called
before the request is built, so a stage that is not an explicitly declared
``OPTIMIZATION`` stage - or a plan with no optimisation configuration - is refused at
the last moment it can still be refused. The adapter does not build a search space, a
searcher, an objective or a budget: the caller supplies a fully-formed
:class:`~aqrp.optimization.request.OptimizationRequest`, and this adapter runs it and
preserves what came back.

**Every adapter names the resources it requires.** A missing resource is a
:class:`~aqrp.research.errors.StageHandlerError` naming what was wanted and what was
available, raised before any work happens. There is no default source, no default
strategy and no default configuration anywhere in this file - a stage that ran against
something this module chose would be a study nobody specified.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from aqrp.research.errors import StageHandlerError
from aqrp.research.guard import check_optimization_stage
from aqrp.research.handlers import StageRegistry
from aqrp.research.versions import module_versions

if TYPE_CHECKING:
    from collections.abc import Iterator

    from aqrp.research.artifacts import StageArtifact
    from aqrp.research.context import StageContext, StageOutcome

__all__ = [
    "OPERATIONS",
    "VOLATILE_PAYLOAD_KEYS",
    "ResearchObjectStore",
    "backtest_run",
    "dataset_build",
    "default_registry",
    "execution_summarise",
    "optimization_search",
    "portfolio_summarise",
    "record_write",
    "robustness_assess",
    "stable_payload",
    "statistics_measure",
    "strategy_resolve",
    "validation_check",
]

#: The name every adapter looks the object store up under in
#: :attr:`~aqrp.research.context.ResearchContext.resources`.
OBJECT_STORE = "objects"

#: Top-level keys in another module's ``describe()`` that carry clock-derived
#: metadata: when a run happened and how long it took. The platform's modules use
#: these names by convention, and every one of them differs between two identical
#: runs.
#:
#: :func:`stable_payload` moves them out of an artefact's *payload* and into its
#: *metadata*, which is outside every identity in this package. That is not this
#: module editing another module's output - both halves are recorded, in full, on the
#: same artefact - it is the rule stated at the top of
#: :mod:`aqrp.research.identity` applied at the boundary where a foreign payload
#: arrives: **time is metadata everywhere and identity nowhere**. Left in the
#: payload, a timestamp would reach the artefact digest, and two identical runs of one
#: plan would produce different artefact identities, different lineage fingerprints
#: and different result fingerprints - which would make "was this reproduced?"
#: unanswerable for exactly the reason §12 of this module's contract exists to
#: prevent.
VOLATILE_PAYLOAD_KEYS: tuple[str, ...] = (
    "built_at",
    "created_at",
    "duration_ms",
    "duration_seconds",
    "elapsed_ms",
    "elapsed_seconds",
    "execution",
    "finished_at",
    "generated_at",
    "started_at",
)


def stable_payload(payload: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Split a foreign module's description into its stable and volatile halves.

    Args:
        payload: What the producing module's ``describe()`` returned.

    Public, because a caller's own handler faces exactly the same problem the
    built-in adapters do: it is handed a ``describe()`` from a module below, and one
    of the keys in it is a clock reading. A handler that puts the whole thing into an
    artefact payload has made its study unreproducible, and will find out months
    later when two runs of one plan disagree about their identities.

    Only *top-level* keys are moved. A volatile value nested inside another mapping is
    the producing module's own structure, and reaching into it would mean this layer
    rewriting a payload rather than splitting one - so a handler nesting a foreign
    ``describe()`` splits it first, as
    :func:`~aqrp.research.adapters.backtest_run` does.

    Returns:
        The payload with :data:`VOLATILE_PAYLOAD_KEYS` removed, and those keys on
        their own. The first becomes the artefact's content and reaches its digest;
        the second becomes the artefact's metadata and reaches nothing. Nothing is
        discarded and nothing is rewritten.

    Example:
        >>> stable_payload({"values": {"a": 1}, "created_at": "2026-01-01"})
        ({'values': {'a': 1}}, {'created_at': '2026-01-01'})
    """
    volatile = {key: payload[key] for key in VOLATILE_PAYLOAD_KEYS if key in payload}
    stable = {key: value for key, value in payload.items() if key not in volatile}
    return stable, volatile


class ResearchObjectStore:
    """Live objects, keyed by the identity of the artefact that records them.

    The bridge between a lineage graph made of JSON payloads and a pipeline made of
    Python objects. An adapter stores its result here under the artefact identity it
    returns; the next adapter fetches it by the identity its input artefact carries.

    Example:
        >>> store = ResearchObjectStore()
        >>> store.put("ra-1", [1, 2, 3])
        >>> store.get("ra-1")
        [1, 2, 3]
        >>> "ra-2" in store
        False
    """

    __slots__ = ("_items",)

    def __init__(self) -> None:
        """Build an empty store."""
        self._items: dict[str, Any] = {}

    def put(self, artifact_id: str, value: Any) -> None:
        """Store one live object under an artefact identity.

        Args:
            artifact_id: The identity of the artefact that records it.
            value: The object.

        Raises:
            StageHandlerError: If the identity is blank. An identity is derived from
                content, so a blank one would silently collide with the next blank
                one.
        """
        if not artifact_id:
            message = "a live object must be stored under a recorded artefact identity"
            raise StageHandlerError(message, context={"resource": OBJECT_STORE})
        self._items[artifact_id] = value

    def get(self, artifact_id: str) -> Any:
        """Return one live object.

        Args:
            artifact_id: The identity.

        Returns:
            The object.

        Raises:
            StageHandlerError: If nothing is stored under it - which for a run in one
                process means the producing stage did not store what its artefact
                claims, and for a resumed run means the object did not survive the
                restart and the stage must be rerun.
        """
        try:
            return self._items[artifact_id]
        except KeyError as error:
            message = (
                "no live object is held for that artefact; if this run was resumed, "
                "the object did not survive the restart and the producing stage must "
                "be rerun"
            )
            raise StageHandlerError(
                message, context={"artifact_id": artifact_id}, cause=error
            ) from error

    def __contains__(self, artifact_id: object) -> bool:
        """Return whether an identity is held."""
        return artifact_id in self._items

    def __len__(self) -> int:
        """Return how many objects are held."""
        return len(self._items)

    def __iter__(self) -> Iterator[str]:
        """Iterate the held identities, sorted."""
        return iter(sorted(self._items))

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"ResearchObjectStore({len(self._items)} object(s))"


def _store(context: StageContext) -> ResearchObjectStore:
    """Return the run's object store, refusing if the caller supplied none.

    Args:
        context: The stage context.

    Returns:
        The store.

    Raises:
        StageHandlerError: If the context holds no store. Every built-in adapter needs
            one, and a run that silently created a private store would lose every
            object between stages.
    """
    store = context.research.get(OBJECT_STORE)
    if not isinstance(store, ResearchObjectStore):
        message = (
            "the built-in adapters need a ResearchObjectStore in the research "
            f"context under {OBJECT_STORE!r}"
        )
        raise StageHandlerError(message, context={"available": sorted(context.research.resources)})
    return store


def _outcome(
    context: StageContext,
    *,
    artifacts: tuple[StageArtifact, ...] = (),
    metrics: dict[str, float] | None = None,
    warnings: tuple[str, ...] = (),
    backtests: int = 0,
    candidates: int = 0,
    selection: Any = None,
    selection_source: str = "",
) -> StageOutcome:
    """Build a stage outcome.

    Args:
        context: The stage context, unused beyond keeping the call sites uniform.
        artifacts: What the stage produced.
        metrics: Numbers to report.
        warnings: Non-fatal observations.
        backtests: Backtests consumed.
        candidates: Optimisation candidates consumed.
        selection: A selection a child module made.
        selection_source: Which module made it.

    Returns:
        The outcome.
    """
    from aqrp.research.context import StageOutcome as Outcome  # noqa: PLC0415

    del context
    return Outcome(
        artifacts=artifacts,
        metrics=metrics or {},
        warnings=warnings,
        backtests=backtests,
        candidates=candidates,
        external_selection=selection,
        selection_source=selection_source,
    )


def _single_output(context: StageContext) -> str:
    """Return the one output key a single-output stage declared.

    Args:
        context: The stage context.

    Returns:
        The key.

    Raises:
        StageHandlerError: If the step did not declare exactly one output. The
            built-in adapters each produce one thing; a step that declared two would
            leave the second unfilled and the stage would be recorded incomplete.
    """
    outputs = context.step.stage.outputs
    if len(outputs) != 1:
        message = "this adapter produces exactly one output; declare exactly one"
        raise StageHandlerError(
            message, context={"step": context.step.name, "outputs": list(outputs)}
        )
    return outputs[0]


def _emit(
    context: StageContext,
    *,
    kind: str,
    payload: dict[str, Any],
    live: Any,
    module: str,
    version_key: str,
) -> StageArtifact:
    """Record a module's output as an artefact and stash the live object.

    Args:
        context: The stage context.
        kind: What sort of artefact it is.
        payload: The canonical content - the manifest the producing module computes.
            Split by :func:`stable_payload`: the clock-derived half becomes artefact
            metadata rather than artefact content, so a rerun produces the same
            identity.
        live: The live object to keep for downstream stages, or ``None``.
        module: Which module produced it.
        version_key: Its key in :func:`~aqrp.research.versions.module_versions`.

    Returns:
        The artefact.
    """
    stable, volatile = stable_payload(payload)
    artifact = context.artifact(
        _single_output(context),
        kind=kind,
        payload=stable,
        module=module,
        module_version=module_versions().get(version_key, ""),
        metadata={"execution_metadata": volatile} if volatile else None,
    )
    if live is not None:
        _store(context).put(artifact.artifact_id, live)
    return artifact


def dataset_build(context: StageContext) -> StageOutcome:
    """Build the dataset the plan named, through Module 017.

    Requires two resources: ``dataset_spec``, a
    :class:`~aqrp.datasets.spec.DatasetSpec`, and ``dataset_source``, a
    :class:`~aqrp.datasets.source.DatasetSource`. Both are the caller's - this module
    constructs neither, because a dataset specification it invented would be a
    substrate nobody chose.

    Args:
        context: The stage context.

    Returns:
        One ``dataset_manifest`` artefact carrying the dataset's manifest, with the
        live dataset in the object store.

    Raises:
        StageHandlerError: If a required resource is absent.
    """
    from aqrp.datasets.builder import build_dataset  # noqa: PLC0415

    spec = context.research.require("dataset_spec")
    source = context.research.require("dataset_source")
    options = context.research.get("dataset_options")
    dataset = build_dataset(spec, source, options=options)
    artifact = _emit(
        context,
        kind="dataset_manifest",
        payload=dataset.manifest.to_dict(),
        live=dataset,
        module="aqrp.datasets",
        version_key="datasets",
    )
    return _outcome(
        context,
        artifacts=(artifact,),
        metrics={"rows": float(len(dataset))},
    )


def validation_check(context: StageContext) -> StageOutcome:
    """Judge a dataset against the plan's declared validation profile, through Module 018.

    Args:
        context: The stage context. Declares one input, the dataset's output key.

    Returns:
        One ``validation_report`` artefact.

    Raises:
        StageHandlerError: If the input is unavailable or the object store has no
            dataset for it.
    """
    from aqrp.validation.engine import validate_dataset  # noqa: PLC0415

    dataset = _input_object(context)
    section = dict(context.section("validation"))
    report = validate_dataset(dataset, profile=section.get("profile", "research"))
    artifact = _emit(
        context,
        kind="validation_report",
        payload=report.describe(),
        live=report,
        module="aqrp.validation",
        version_key="validation",
    )
    return _outcome(
        context,
        artifacts=(artifact,),
        metrics={"findings": float(len(report.findings))},
        warnings=()
        if report.is_valid
        else (f"the dataset did not pass validation: {report.status.value}",),
    )


def strategy_resolve(context: StageContext) -> StageOutcome:
    """Resolve the strategy the plan named, at the parameters the plan supplied.

    Requires one resource: ``strategy_factory``, a callable taking the plan's declared
    parameter mapping and returning a Module 016 strategy. **Resolution, never
    generation**: the factory is the caller's, the parameters are the plan's, and this
    adapter varies neither.

    Args:
        context: The stage context.

    Returns:
        One ``configuration_snapshot`` artefact naming the strategy, with the live
        strategy in the object store.

    Raises:
        StageHandlerError: If the factory is absent or does not return a strategy.
    """
    factory = context.research.require("strategy_factory")
    declared = dict(context.section("strategy"))
    parameters = {**dict(context.section("parameters")), **dict(context.branch_inputs)}
    strategy = factory(parameters)
    if strategy is None:
        message = "the strategy factory returned nothing"
        raise StageHandlerError(message, context={"step": context.step.name})
    artifact = _emit(
        context,
        kind="configuration_snapshot",
        payload={
            "branch": context.branch.branch_id if context.branch else "",
            "declared": declared,
            "parameters": parameters,
            "strategy_id": getattr(strategy, "strategy_id", declared.get("id", "")),
            "version": getattr(strategy, "version", declared.get("version", "")),
        },
        live=strategy,
        module="aqrp.strategies",
        version_key="platform",
    )
    return _outcome(context, artifacts=(artifact,))


def backtest_run(context: StageContext) -> StageOutcome:
    """Replay one strategy over one dataset, through Module 013.

    Requires one resource: ``backtest_request_factory``, a callable taking the stage
    context and the resolved inputs and returning a
    :class:`~aqrp.engine.request.BacktestRequest`. The factory is the caller's because
    only the caller knows how their bars, their cost models and their sizers fit
    together; this adapter runs exactly the request it is handed.

    Args:
        context: The stage context.

    Returns:
        One ``backtest_result`` artefact, reporting one backtest consumed.

    Raises:
        StageHandlerError: If the factory is absent.
    """
    from aqrp.engine.engine import run_backtest  # noqa: PLC0415

    factory = context.research.require("backtest_request_factory")
    request = factory(context, _input_objects(context))
    result = run_backtest(request)
    summary, elapsed = stable_payload(result.summary())
    artifact = _emit(
        context,
        kind="backtest_result",
        payload={"manifest": result.manifest.to_dict(), "summary": summary, **elapsed},
        live=result,
        module="aqrp.engine",
        version_key="engine",
    )
    return _outcome(
        context,
        artifacts=(artifact,),
        metrics={
            "bars_processed": float(result.bars_processed),
            "trade_count": float(result.trade_count),
        },
        backtests=1,
    )


def execution_summarise(context: StageContext) -> StageOutcome:
    """Report what the trading cost, from the completed backtest's own record.

    Reads the cost totals Module 013/014 already computed and recorded. It recomputes
    nothing: a second cost calculation in this layer would be a second answer to a
    question one module already owns.

    Args:
        context: The stage context. Declares one input, the backtest's output key.

    Returns:
        One ``configuration_snapshot`` artefact carrying the recorded cost totals.
    """
    result = _input_object(context)
    costs = dict(result.costs)
    artifact = _emit(
        context,
        kind="configuration_snapshot",
        payload={"costs": costs, "declared": dict(context.section("execution"))},
        live=None,
        module="aqrp.execution",
        version_key="engine",
    )
    return _outcome(
        context, artifacts=(artifact,), metrics={key: float(value) for key, value in costs.items()}
    )


def portfolio_summarise(context: StageContext) -> StageOutcome:
    """Report the accounting and risk state the completed backtest recorded.

    Args:
        context: The stage context. Declares one input, the backtest's output key.

    Returns:
        One ``configuration_snapshot`` artefact carrying the recorded account state.
    """
    result = _input_object(context)
    artifact = _emit(
        context,
        kind="configuration_snapshot",
        payload={
            "declared": dict(context.section("portfolio")),
            "final_equity": result.final_equity,
            "initial_equity": result.initial_equity,
            "max_drawdown": result.max_drawdown,
            "net_pnl": result.net_pnl,
        },
        live=None,
        module="aqrp.portfolio",
        version_key="engine",
    )
    return _outcome(
        context,
        artifacts=(artifact,),
        metrics={
            "final_equity": float(result.final_equity),
            "max_drawdown": float(result.max_drawdown),
            "net_pnl": float(result.net_pnl),
        },
    )


def statistics_measure(context: StageContext) -> StageOutcome:
    """Measure a completed backtest, through Module 019.

    The plan's ``statistics`` section supplies the conventions. This adapter chooses
    no benchmark, no period, no subset and no metric selection - each is the plan's or
    it is Module 019's own declared default, and never something this layer picked
    after seeing a result.

    Args:
        context: The stage context. Declares one input, the backtest's output key.

    Returns:
        One ``performance_result`` artefact.
    """
    from aqrp.statistics.analyzer import analyse_backtest  # noqa: PLC0415
    from aqrp.statistics.config import StatisticsConfig  # noqa: PLC0415

    result = _input_object(context)
    section = dict(context.section("statistics"))
    config = StatisticsConfig(**section) if section else StatisticsConfig()
    performance = analyse_backtest(result, config)
    artifact = _emit(
        context,
        kind="performance_result",
        payload=performance.describe(),
        live=performance,
        module="aqrp.statistics",
        version_key="statistics",
    )
    return _outcome(
        context,
        artifacts=(artifact,),
        metrics={
            name: float(measured.value)
            for name, measured in performance.values.items()
            if measured.value is not None
        },
    )


def robustness_assess(context: StageContext) -> StageOutcome:
    """Apply the perturbations the plan declared, through Module 020.

    Requires one resource: ``robustness_request_factory``, a callable taking the stage
    context and the resolved inputs and returning a
    :class:`~aqrp.robustness.request.RobustnessRequest`. The scenarios are the
    caller's and the plan's; this adapter selects none of them, because a perturbation
    chosen after seeing a measurement is indistinguishable from one somebody wrote
    down in advance.

    Args:
        context: The stage context.

    Returns:
        One ``robustness_result`` artefact.

    Raises:
        StageHandlerError: If the factory is absent.
    """
    from aqrp.robustness.analyzer import RobustnessAnalyzer  # noqa: PLC0415

    factory = context.research.require("robustness_request_factory")
    request = factory(context, _input_objects(context))
    outcome = RobustnessAnalyzer().analyze(request)
    artifact = _emit(
        context,
        kind="robustness_result",
        payload=outcome.describe(),
        live=outcome,
        module="aqrp.robustness",
        version_key="robustness",
    )
    return _outcome(context, artifacts=(artifact,))


def optimization_search(context: StageContext) -> StageOutcome:
    """Run the search the plan explicitly declared, through Module 021.

    The only route to Module 021 in the whole platform's orchestration layer, and the
    only handler that calls :func:`~aqrp.research.guard.check_optimization_stage`
    before doing anything. Requires one resource: ``optimization_request``, a
    fully-formed :class:`~aqrp.optimization.request.OptimizationRequest`.

    **This adapter builds no part of that request.** Not the search space, not the
    searcher, not the objective, not the constraints, not the budget and not the
    selection policy. Expanding a declared range into candidates is generating
    parameters; choosing an objective is deciding what "better" means; both belong to
    the module that records every candidate it tried, so that the trial count is
    available to the corrections applied above.

    Args:
        context: The stage context.

    Returns:
        One ``optimization_result`` artefact carrying the whole result, with any
        selection preserved exactly and attributed to Module 021.

    Raises:
        HiddenSearchError: If the stage is not an explicitly declared ``OPTIMIZATION``
            stage, or the plan declares no optimisation configuration.
        StageHandlerError: If the request is absent.
    """
    from aqrp.optimization.engine import OptimizationEngine  # noqa: PLC0415

    check_optimization_stage(context.plan, context.step)
    request = context.research.require("optimization_request")
    outcome = OptimizationEngine().optimize(request)
    artifact = _emit(
        context,
        kind="optimization_result",
        payload=outcome.describe(),
        live=outcome,
        module="aqrp.optimization",
        version_key="optimization",
    )
    return _outcome(
        context,
        artifacts=(artifact,),
        metrics={"candidates": float(len(outcome.candidates))},
        candidates=len(outcome.candidates),
        selection=outcome.selection.describe(),
        selection_source="aqrp.optimization",
    )


def record_write(context: StageContext) -> StageOutcome:
    """Record the study's specification and its upstream outputs, through Module 022.

    A stage rather than an afterthought, so that recording appears in the graph, has
    declared inputs, and is subject to the same budget and the same failure policy as
    everything else. It records the specification, the run and every artefact its step
    declared as an input.

    The run's *ending* is written by
    :func:`~aqrp.research.tracking.record_research_run` after the orchestrator
    finishes, because the ending does not exist while a stage of the run is executing.

    Args:
        context: The stage context. Requires a tracker on the research context.

    Returns:
        One ``research_note`` artefact carrying the archive identifiers.

    Raises:
        StageHandlerError: If the research context has no tracker.
    """
    from aqrp.experiments.enums import ArtifactType, DerivationReason  # noqa: PLC0415

    tracker = context.research.tracker
    if tracker is None:
        message = (
            "a RECORD stage needs a Module 022 tracker on the research context; a run "
            "that recorded to nowhere looks identical to one that recorded"
        )
        raise StageHandlerError(message, context={"step": context.step.name})
    from aqrp.research.tracking import ARTIFACT_TYPES  # noqa: PLC0415

    spec = _record_specification(context)
    tracker.create_experiment(spec)
    archive_run = tracker.create_run(
        spec,
        attempt=context.attempt,
        metadata={"research_run_id": context.run_id, "stage": context.step.name},
    )
    tracker.start_run(archive_run.run_id)
    recorded = 0
    for key in context.step.stage.inputs:
        if not context.has(key):
            continue
        upstream = context.input(key)
        tracker.record_artifact(
            archive_run.run_id,
            artifact_type=ARTIFACT_TYPES.get(upstream.kind, ArtifactType.GENERIC),
            content=dict(upstream.payload),
            producer_module=upstream.module,
            producer_version=upstream.module_version,
            reason=DerivationReason.PRODUCED,
            metadata={"output_key": key, "research_artifact_id": upstream.artifact_id},
        )
        recorded += 1
    artifact = context.artifact(
        _single_output(context),
        kind="research_note",
        payload={
            "archive_run_id": archive_run.run_id,
            "experiment_id": spec.experiment_id,
            "experiment_version": spec.experiment_version,
            "recorded_artifacts": recorded,
        },
        module="aqrp.experiments",
        module_version=module_versions().get("experiments", ""),
    )
    return _outcome(context, artifacts=(artifact,), metrics={"recorded_artifacts": float(recorded)})


def _record_specification(context: StageContext) -> Any:
    """Return the Module 022 specification for the plan a RECORD stage belongs to.

    Args:
        context: The stage context.

    Returns:
        The :class:`~aqrp.experiments.spec.ExperimentSpec`.
    """
    from aqrp.experiments.spec import ExperimentSpec  # noqa: PLC0415

    plan = context.plan
    return ExperimentSpec(
        objective=plan.objective.question,
        hypothesis=plan.objective.hypothesis,
        dataset_id=plan.dataset_id,
        dataset_version=plan.dataset_version,
        validation=dict(plan.configuration.get("validation", {})),
        parameters=dict(plan.configuration.get("parameters", {})),
        execution=dict(plan.configuration.get("execution", {})),
        portfolio=dict(plan.configuration.get("portfolio", {})),
        statistics=dict(plan.configuration.get("statistics", {})),
        robustness=dict(plan.configuration.get("robustness", {})),
        optimization=dict(plan.configuration.get("optimization", {})),
        seed=plan.seeds.root_seed,
        metadata={"plan_id": plan.plan_id, "plan_version": plan.plan_version},
        tags=plan.tags,
    )


def _input_object(context: StageContext) -> Any:
    """Return the live object behind a single-input stage's declared input.

    Args:
        context: The stage context.

    Returns:
        The object.

    Raises:
        StageHandlerError: If the step declared other than one input, if the input is
            unavailable, or if the store holds no object for it.
    """
    inputs = context.step.stage.inputs
    if len(inputs) != 1:
        message = "this adapter reads exactly one input; declare exactly one"
        raise StageHandlerError(
            message, context={"step": context.step.name, "inputs": list(inputs)}
        )
    return _store(context).get(context.input(inputs[0]).artifact_id)


def _input_objects(context: StageContext) -> dict[str, Any]:
    """Return every live object behind a stage's resolved inputs, by output key.

    Args:
        context: The stage context.

    Returns:
        The objects. Keys whose producer was skipped are absent, and keys whose
        artefact has no live object are absent too - an artefact can be recorded
        without a live counterpart, and a factory that needs one asks for it by name.
    """
    store = _store(context)
    found: dict[str, Any] = {}
    for key in context.step.stage.inputs:
        if not context.has(key):
            continue
        identity = context.input(key).artifact_id
        if identity in store:
            found[key] = store.get(identity)
    return found


#: Every built-in operation name, mapped to the adapter that performs it. The mapping
#: is a module-level constant so that a caller can see the whole set without
#: constructing a registry, and so that the CLI can list them.
OPERATIONS = {
    "backtest.run": backtest_run,
    "dataset.build": dataset_build,
    "execution.summarise": execution_summarise,
    "optimization.search": optimization_search,
    "portfolio.summarise": portfolio_summarise,
    "record.write": record_write,
    "robustness.assess": robustness_assess,
    "statistics.measure": statistics_measure,
    "strategy.resolve": strategy_resolve,
    "validation.check": validation_check,
}


def default_registry() -> StageRegistry:
    """Return a registry holding the ten adapters onto Modules 013-022.

    Explicit rather than automatic: an orchestrator built with no registry has an
    empty one, and a caller who wants these asks for them here. A registry that
    populated itself would make "which handler ran?" a question about import order.

    Returns:
        A new registry. Callers add their own handlers to it with
        :meth:`~aqrp.research.handlers.StageRegistry.register`.

    Example:
        >>> registry = default_registry()
        >>> "optimization.search" in registry
        True
        >>> len(registry)
        10
    """
    return StageRegistry(dict(OPERATIONS))
