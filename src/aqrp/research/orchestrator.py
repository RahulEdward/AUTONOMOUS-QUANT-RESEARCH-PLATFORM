"""The scheduler: runs what a plan wrote down, and records what happened.

One class. :meth:`ResearchOrchestrator.run` takes a plan and a context and returns a
:class:`~aqrp.research.result.ResearchResult`. Everything between those two points is
in this file, and everything it does is a consequence of the plan.

**Validation happens first and refuses rather than repairs.** The graph is built, the
declarations are checked, the handlers are resolved and
:func:`~aqrp.research.guard.check_plan` is applied - all before a single stage is
launched. A plan that will fail on its ninth stage fails in the first second.

**Scheduling is wave by wave, in the graph's canonical order.** Each wave is a set of
mutually independent stages; the executor runs them one at a time or up to the
declared width, and the results are written back into the canonical order regardless.
The recorded sequence is a function of the plan alone.

**Nothing here decides what to run next based on what came back.** A stage's outcome
can only do four things: satisfy a dependency, fail one, meet a stopping condition the
plan wrote down, or consume budget. It cannot cause a stage to be added, a parameter
to be changed, a branch to be preferred or a plan to be revised. That is the whole
difference between an orchestrator and a search, and it is why this file has no
"choose" anywhere in it.

**A failure is isolated and never converted.** The plan's
:class:`~aqrp.research.enums.FailurePolicy` decides how far a failure reaches;
whichever is in force, completed stages keep their outputs, a required dependent is
``SKIPPED`` rather than attempted, and the run ends ``FAILED`` or ``PARTIAL`` rather
than ``COMPLETED``.

**Budget exhaustion stops new work and preserves everything already done.** The
ledger is consulted before every launch. When a dimension is reached, the run stops
launching, finishes or abandons what is running according to the plan's policy,
records the exact dimension as the termination reason, and returns a full result
carrying every completed stage.

**Cancellation preserves completed artefacts.** A cancelled run stops launching, may
signal running stages, marks the unlaunched ones ``SKIPPED``, and deletes nothing.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from aqrp.core.clock import SystemClock
from aqrp.core.errors import PlatformError
from aqrp.research.artifacts import ArtifactSet, StageArtifact
from aqrp.research.budget import ResearchBudgetLedger
from aqrp.research.checkpoint import Checkpoint
from aqrp.research.context import CancellationToken, ResearchContext, StageContext
from aqrp.research.enums import (
    BudgetExhaustionPolicy,
    FailurePolicy,
    ResearchRunState,
    StageState,
    TerminationReason,
)
from aqrp.research.errors import ResearchPlanError, StageExecutionError
from aqrp.research.executor import build_stage_executor, close_executor, run_wave
from aqrp.research.graph import StageGraph
from aqrp.research.guard import check_plan, check_selection_is_external
from aqrp.research.handlers import StageRegistry
from aqrp.research.identity import stage_identity
from aqrp.research.lineage import ResearchLineage
from aqrp.research.plan import REQUIRED_SECTIONS
from aqrp.research.reproducibility import assess_reproducibility
from aqrp.research.result import ResearchManifest, ResearchResult
from aqrp.research.run import ResearchRun
from aqrp.research.stage import StageResult
from aqrp.research.versions import module_versions

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from aqrp.core.clock import Clock
    from aqrp.research.checkpoint import CheckpointStore
    from aqrp.research.plan import ResearchPlan
    from aqrp.research.step import ResearchStep

__all__ = ["ResearchOrchestrator"]


class ResearchOrchestrator:
    """Executes a research plan and records what happened.

    Example:
        >>> from aqrp.research.context import ResearchContext, StageOutcome
        >>> from aqrp.research.enums import StageKind
        >>> from aqrp.research.handlers import StageRegistry
        >>> from aqrp.research.objective import ResearchObjective
        >>> from aqrp.research.plan import ResearchPlan
        >>> from aqrp.research.stage import DependencySpec, StageSpec
        >>> from aqrp.research.step import ResearchStep
        >>> registry = StageRegistry()
        >>> registry.register(
        ...     "make",
        ...     lambda ctx: StageOutcome(
        ...         artifacts=(ctx.artifact("value", kind="custom", payload={"n": 1}),)
        ...     ),
        ... )
        >>> registry.register("read", lambda ctx: StageOutcome(metrics={"n": 1.0}))
        >>> plan = ResearchPlan(
        ...     objective=ResearchObjective(question="does it run?"),
        ...     steps=(
        ...         ResearchStep(
        ...             name="make",
        ...             stage=StageSpec(
        ...                 kind=StageKind.CUSTOM, operation="make", outputs=("value",)
        ...             ),
        ...         ),
        ...         ResearchStep(
        ...             name="read",
        ...             stage=StageSpec(kind=StageKind.CUSTOM, operation="read", inputs=("value",)),
        ...             depends_on=(DependencySpec(step="make"),),
        ...         ),
        ...     ),
        ... )
        >>> result = ResearchOrchestrator(registry=registry).run(plan, ResearchContext())
        >>> result.state
        <ResearchRunState.COMPLETED: 'completed'>
        >>> result.order
        ('make', 'read')
    """

    __slots__ = ("_checkpoints", "_clock", "_registry")

    def __init__(
        self,
        *,
        registry: StageRegistry | None = None,
        checkpoints: CheckpointStore | None = None,
        clock: Clock | None = None,
    ) -> None:
        """Build an orchestrator.

        Args:
            registry: Which callable performs which named operation. An empty
                registry when omitted - deliberately empty rather than
                auto-populated, because a caller who wants the adapters onto Modules
                013-022 asks for them by calling
                :func:`~aqrp.research.adapters.default_registry`, and a registry that
                filled itself in would make "which handler ran?" a question about
                import order.
            checkpoints: Where to write checkpoints. ``None`` disables checkpointing,
                which the result reports rather than hides.
            clock: Where timestamps and elapsed time come from. Injected so a caller
                can drive a run against a
                :class:`~aqrp.core.clock.FrozenClock`; no identity in this package
                covers a clock either way.
        """
        self._registry = registry or StageRegistry()
        self._checkpoints = checkpoints
        self._clock: Clock = clock or SystemClock()

    @property
    def registry(self) -> StageRegistry:
        """Return the handler registry this orchestrator dispatches through."""
        return self._registry

    @property
    def checkpoints(self) -> CheckpointStore | None:
        """Return the checkpoint store, or ``None`` when checkpointing is off."""
        return self._checkpoints

    # -- validation -------------------------------------------------------

    def validate(self, plan: ResearchPlan) -> StageGraph:
        """Check a plan completely, and return the graph it will run as.

        Every refusal this module makes about a plan happens here, in one place, so
        that ``aqrp research validate`` and ``aqrp research run`` cannot disagree
        about whether a plan is runnable.

        Args:
            plan: The plan.

        Returns:
            The validated graph.

        Raises:
            ResearchPlanError: If the plan is malformed or a stage's required
                configuration section is missing.
            DependencyError: If the graph is not runnable.
            StageHandlerError: If a step names an operation with no handler.
            HiddenSearchError: If the plan asks this layer to perform research.
        """
        plan.check_declarations()
        check_plan(plan)
        graph = StageGraph.of(plan)
        self._registry.check_plan(plan)
        self._check_seeds(plan)
        return graph

    def _check_seeds(self, plan: ResearchPlan) -> None:
        """Refuse a plan whose random stages have no seed.

        Args:
            plan: The plan.

        Raises:
            ResearchPlanError: If a stage declares that it uses randomness, the plan
                declared no seed for it, and the policy does not permit unseeded work.
        """
        seeds = plan.seeds
        allow = seeds.allow_unseeded or plan.policy.allow_unseeded_randomness
        for step in plan.steps:
            if not step.stage.uses_randomness:
                continue
            if seeds.is_declared or step.name in seeds.overrides or allow:
                continue
            message = (
                "a stage uses randomness and the plan declared no seed; declare one, "
                "or set allow_unseeded_randomness to run non-deterministically on "
                "purpose - a seedless run is marked non-deterministic and can never "
                "be assessed as exactly reproducible"
            )
            raise ResearchPlanError(message, context={"step": step.name})

    # -- execution --------------------------------------------------------

    def run(
        self,
        plan: ResearchPlan,
        context: ResearchContext | None = None,
        *,
        attempt: int = 1,
        input_artifacts: Sequence[StageArtifact] = (),
        cancellation: CancellationToken | None = None,
        resume_from: Checkpoint | None = None,
        pause_after: Sequence[str] = (),
    ) -> ResearchResult:
        """Execute a plan and return the complete account of what happened.

        Args:
            plan: What to run.
            context: The live objects to run it against.
            attempt: Which attempt of this plan this is. Two runs of an identical
                plan are distinguished by this and by nothing else.
            input_artifacts: Artefacts supplied from outside the run, available to
                any stage that declares their keys as inputs.
            cancellation: A token the caller can set to stop the run. One is created
                if none is given, so a caller who wants to cancel must supply theirs.
            resume_from: A checkpoint to continue. Checked against the plan and the
                build before anything is reused.
            pause_after: Step names after which to pause and write a checkpoint. The
                run ends ``PAUSED`` with termination reason ``PAUSED`` and is
                resumable; nothing is discarded.

        Returns:
            The result, complete whether the run finished, failed, exhausted its
            budget, was paused or was cancelled.

        Raises:
            ResearchPlanError: If the plan does not survive validation.
            DependencyError: If the graph is not runnable.
            StageHandlerError: If a step names an operation with no handler.
            HiddenSearchError: If the plan asks this layer to perform research.
            CheckpointIncompatibleError: If a checkpoint cannot be resumed onto this
                plan or this build.
        """
        research = context if context is not None else ResearchContext()
        versions = module_versions()
        externals = ArtifactSet(input_artifacts)
        run = (
            resume_from.run
            if resume_from is not None
            else ResearchRun.create(
                plan,
                attempt=attempt,
                input_artifact_ids=tuple(sorted(externals.identities().values())),
                versions=versions,
            )
        )
        token = cancellation or CancellationToken(scope=plan.policy.cancellation_scope)

        if run.state is ResearchRunState.CREATED:
            run = run.transition_to(
                ResearchRunState.VALIDATING, reason="checking the plan", clock=self._clock
            )
        try:
            graph = self.validate(plan)
        except PlatformError as error:
            failed = run.transition_to(
                ResearchRunState.FAILED,
                reason=str(error),
                termination=TerminationReason.VALIDATION_REFUSED,
                clock=self._clock,
            )
            raise error.with_context(run_id=failed.run_id) from error

        if resume_from is not None:
            resume_from.check_resumable(plan, versions=versions)

        state = _RunState(
            plan=plan,
            graph=graph,
            run=run,
            research=research,
            token=token,
            externals=externals,
            ledger=ResearchBudgetLedger(plan.budget, clock=self._clock),
            registry=self._registry,
            clock=self._clock,
            pause_after=frozenset(pause_after),
        )
        state.seed_from(resume_from)
        state.execute()
        result = state.finish()
        self._write_checkpoint(state, result)
        return result

    def run_stage(
        self,
        plan: ResearchPlan,
        step_name: str,
        context: ResearchContext | None = None,
        *,
        inputs: Sequence[StageArtifact] = (),
    ) -> StageResult:
        """Execute exactly one stage, with its inputs supplied by the caller.

        For a caller debugging a single stage, and for the CLI. It runs no graph,
        consults no budget and writes no checkpoint - it is the one path in this
        module that has nowhere to record a failure, so a handler that raises raises
        here.

        Args:
            plan: The plan the step belongs to.
            step_name: Which step.
            context: The live objects.
            inputs: The artefacts to hand it, by their output keys.

        Returns:
            The stage result.

        Raises:
            ResearchPlanError: If the plan declares no such step.
            StageExecutionError: If the handler raises.
        """
        step = plan.step(step_name)
        research = context if context is not None else ResearchContext()
        supplied = ArtifactSet(inputs)
        resolved = supplied.select(step.stage.inputs)
        identity = stage_identity(
            run_id="",
            step_id=step.step_id,
            attempt=1,
            upstream={key: item.digest for key, item in resolved.items()},
        )
        stage_context = StageContext(
            plan=plan,
            step=step,
            run_id="",
            stage_id=identity,
            attempt=1,
            inputs=resolved,
            unavailable=tuple(key for key in step.stage.inputs if key not in resolved),
            branch=plan.branch(step.branch_id) if step.branch_id else None,
            seed=plan.seeds.seed_for(
                step.step_id,
                name=step.name,
                requires_randomness=step.stage.uses_randomness,
            ),
            configuration=_sections_for(plan, step),
            research=research,
        )
        started = self._clock.now().isoformat()
        try:
            outcome = self._registry.invoke(step.stage.operation, stage_context)
        except PlatformError as error:
            message = "the stage handler raised"
            raise StageExecutionError(
                message,
                context={"step": step.name, "kind": step.stage.kind.value},
                cause=error,
            ) from error
        return _result_from_outcome(
            step=step,
            stage_id=identity,
            attempts=1,
            outcome=outcome,
            unavailable=stage_context.unavailable,
            started_at=started,
            finished_at=self._clock.now().isoformat(),
            duration=0.0,
        )

    def _write_checkpoint(self, state: _RunState, result: ResearchResult) -> None:
        """Store a checkpoint for a finished or paused run, if there is a store.

        Args:
            state: The run's working state.
            result: The result just produced.
        """
        if self._checkpoints is None:
            return
        self._checkpoints.put(
            Checkpoint.of(
                state.plan,
                result.run,
                stages=result.stages,
                budget=result.budget,
                stage_identities=state.stage_identities,
            )
        )


class _RunState:
    """The mutable working state of one execution.

    Separated from :class:`ResearchOrchestrator` so that an orchestrator can be reused
    across runs and holds nothing about any of them. Everything that changes during a
    run lives here and nowhere else.
    """

    __slots__ = (
        "_artifacts",
        "_budget_cancel",
        "_clock",
        "_condition",
        "_exhausted",
        "_externals",
        "_graph",
        "_ledger",
        "_lineage",
        "_pause_after",
        "_paused",
        "_plan",
        "_registry",
        "_research",
        "_results",
        "_reused",
        "_run",
        "_selections",
        "_stage_ids",
        "_termination",
        "_token",
        "_unseeded",
        "_warnings",
    )

    def __init__(  # noqa: PLR0913 - one argument per collaborator, all required
        self,
        *,
        plan: ResearchPlan,
        graph: StageGraph,
        run: ResearchRun,
        research: ResearchContext,
        token: CancellationToken,
        externals: ArtifactSet,
        ledger: ResearchBudgetLedger,
        registry: StageRegistry,
        clock: Clock,
        pause_after: frozenset[str],
    ) -> None:
        """Build the working state."""
        self._plan = plan
        self._graph = graph
        self._run = run
        self._research = research
        self._token = token
        self._externals = externals
        self._ledger = ledger
        self._registry = registry
        self._clock = clock
        self._pause_after = pause_after
        self._results: dict[str, StageResult] = {}
        self._artifacts = ArtifactSet(externals)
        self._lineage = ResearchLineage(external=externals.identities().values())
        self._stage_ids: dict[str, str] = {}
        self._selections: dict[str, Any] = {}
        self._warnings: list[str] = []
        self._termination: TerminationReason | None = None
        self._condition: str = ""
        self._exhausted = False
        self._budget_cancel = False
        self._paused = False
        self._reused: set[str] = set()
        self._unseeded = False

    # -- accessors --------------------------------------------------------

    @property
    def plan(self) -> ResearchPlan:
        """Return the plan being executed."""
        return self._plan

    @property
    def stage_identities(self) -> dict[str, str]:
        """Return each step's stage identity, by name."""
        return dict(self._stage_ids)

    # -- resume -----------------------------------------------------------

    def seed_from(self, checkpoint: Checkpoint | None) -> None:
        """Adopt the completed work a checkpoint holds.

        Args:
            checkpoint: What was stored, or ``None`` for a fresh run.

        Note:
            Reuse is decided per stage by comparing identities, not by trusting the
            checkpoint wholesale: a stored stage whose upstream outputs have changed
            has a different identity and is rerun. Because a stage's identity depends
            on its inputs, the comparison is made as each stage becomes ready rather
            than here - here we only take the results across.
        """
        if checkpoint is None:
            return
        for result in checkpoint.stages:
            if result.state.is_terminal:
                self._results[result.step] = result
                if result.succeeded:
                    self._artifacts = self._artifacts.extend(result.artifacts)
                    self._reused.add(result.step)
                if result.stage_id:
                    self._stage_ids[result.step] = result.stage_id
        self._lineage = ResearchLineage(external=self._externals.identities().values())
        for step in self._graph.order:
            recorded = self._results.get(step)
            if recorded is not None and recorded.succeeded:
                self._lineage = self._lineage.record(recorded, consumed=self._consumed_for(step))

    # -- scheduling -------------------------------------------------------

    def execute(self) -> None:
        """Run every wave of the graph, in canonical order."""
        if self._run.state in {ResearchRunState.VALIDATING, ResearchRunState.PAUSED}:
            self._run = self._run.transition_to(ResearchRunState.RUNNING, clock=self._clock)
        executor = build_stage_executor(self._plan.policy)
        iterations = 0
        ceiling = self._iteration_ceiling()
        try:
            for wave in self._graph.waves():
                iterations += 1
                if ceiling is not None and iterations > ceiling:
                    self._termination = TerminationReason.MAX_ITERATIONS
                    break
                if not self._continue_running():
                    break
                self._run_wave(executor, wave)
                if self._paused or self._token.is_cancelled or self._termination is not None:
                    break
        finally:
            close_executor(executor)
        self._settle_unrun()

    def _iteration_ceiling(self) -> int | None:
        """Return the scheduling-iteration ceiling in force, if any.

        Returns:
            The tighter of the policy's and the stopping specification's, or ``None``
            when neither declared one.
        """
        declared = [
            value
            for value in (self._plan.policy.max_iterations, self._plan.stopping.max_iterations)
            if value is not None
        ]
        return min(declared) if declared else None

    def _continue_running(self) -> bool:
        """Return whether the run may launch more work.

        Returns:
            Whether to proceed. Sets the termination reason as a side effect when the
            answer is no, because the reason and the decision are the same fact and
            splitting them would let them disagree.
        """
        if self._cancelled_by_caller():
            self._termination = TerminationReason.CANCELLED
            return False
        dimension = self._ledger.may_launch()
        if dimension is not None:
            self._exhaust(dimension.value)
            return False
        met = self._plan.stopping.first_met(self._ordered_results())
        if met is not None:
            self._condition = met.name
            self._termination = TerminationReason.PLAN_CONDITION_MET
            return False
        return True

    def _cancelled_by_caller(self) -> bool:
        """Return whether a *caller* stopped this run, as opposed to its budget.

        Returns:
            Whether the token is set for any reason other than budget exhaustion
            under :attr:`~aqrp.research.enums.BudgetExhaustionPolicy.ABANDON`. The
            distinction matters at exactly one point and matters a lot there: a run
            that ran out of allowance must be recorded as ``BUDGET_EXHAUSTED``, not as
            "somebody cancelled it", because the two call for entirely different
            responses from whoever reads the record next.
        """
        return self._token.is_cancelled and not self._budget_cancel

    def _exhaust(self, dimension: str) -> None:
        """Record that a budget dimension stopped the run, and apply the policy.

        Args:
            dimension: Which ceiling was reached.

        Note:
            Under :attr:`~aqrp.research.enums.BudgetExhaustionPolicy.ABANDON` this also
            sets the cancellation token, so that stages already running stop at their
            next checkpoint. The token is *not* treated as an external cancellation:
            the run ended because it ran out of budget, and recording it as "somebody
            cancelled" would lose the reason a scheduler needs.
        """
        self._exhausted = True
        self._termination = TerminationReason.BUDGET_EXHAUSTED
        if self._plan.policy.budget_exhaustion is BudgetExhaustionPolicy.ABANDON:
            self._budget_cancel = not self._token.is_cancelled
            self._token.cancel(f"the {dimension} budget was exhausted")

    def _run_wave(self, executor: Any, wave: Sequence[str]) -> None:
        """Run one wave of independent stages.

        Args:
            executor: What runs them.
            wave: The step names, already in canonical order.
        """
        launchable: list[str] = []
        for name in wave:
            decision = self._prepare(name)
            if decision is not None:
                self._results[name] = decision
                continue
            launchable.append(name)
        if not launchable:
            return
        outcomes = run_wave(executor, self._execute_step, launchable)
        for name, outcome in zip(launchable, outcomes, strict=True):
            self._record(name, outcome)
        for name in launchable:
            if name in self._pause_after and not self._paused:
                self._paused = True
                self._termination = TerminationReason.PAUSED

    def _prepare(self, name: str) -> StageResult | None:
        """Decide a stage without launching it, when the plan already settles it.

        Args:
            name: The step's name.

        Returns:
            A settled :class:`~aqrp.research.stage.StageResult` when the stage must be
            skipped or is being reused from a checkpoint, or ``None`` when it should
            be launched.
        """
        step = self._graph.step(name)
        recorded = self._results.get(name)
        if recorded is not None and recorded.state.is_terminal:
            return recorded
        blocked = self._blocking_dependency(step)
        if blocked is not None:
            return self._skipped(step, reason=blocked)
        if self._token.is_cancelled:
            return self._skipped(step, reason=self._stop_reason())
        dimension = self._ledger.may_launch()
        if dimension is not None:
            self._exhaust(dimension.value)
            return self._skipped(
                step, reason=f"the {dimension.value} budget was exhausted before this stage"
            )
        return None

    def _blocking_dependency(self, step: ResearchStep) -> str | None:
        """Return why a stage cannot run, if a dependency stops it.

        Args:
            step: The step.

        Returns:
            The reason, or ``None`` when nothing blocks it. Under
            ``CONTINUE_OPTIONAL`` an optional dependency that failed does not block;
            under every policy a *required* dependency that did not complete does.
        """
        policy = self._plan.policy.failure_policy
        for dependency in step.depends_on:
            upstream = self._results.get(dependency.step)
            if upstream is not None and upstream.succeeded:
                continue
            if dependency.is_optional and policy is not FailurePolicy.FAIL_FAST:
                continue
            state = upstream.state.value if upstream is not None else "never launched"
            if dependency.is_required:
                return f"required dependency {dependency.step!r} did not complete ({state})"
            return (
                f"dependency {dependency.step!r} did not complete ({state}) and the "
                f"failure policy is {policy.value}"
            )
        if policy is FailurePolicy.FAIL_FAST and self._any_failed():
            return "a stage failed and the plan's failure policy is fail_fast"
        return None

    def _any_failed(self) -> bool:
        """Return whether any stage has failed so far."""
        return any(result.state is StageState.FAILED for result in self._results.values())

    def _skipped(self, step: ResearchStep, *, reason: str) -> StageResult:
        """Return a settled ``SKIPPED`` result for a stage that was never launched.

        Args:
            step: The step.
            reason: Why.

        Returns:
            The result.
        """
        return StageResult(
            step=step.name,
            step_id=step.step_id,
            kind=step.stage.kind,
            state=StageState.SKIPPED,
            attempts=0,
            reason=reason,
        )

    # -- one stage --------------------------------------------------------

    def _execute_step(self, name: str) -> StageResult | BaseException:
        """Run one stage, with its retries, and return its account.

        Args:
            name: The step's name.

        Returns:
            The stage result. Exceptions are turned into ``FAILED`` results here
            rather than propagated, so that one broken stage never cancels a wave.
        """
        step = self._graph.step(name)
        resolved = self._resolve_inputs(step)
        unavailable = tuple(key for key in step.stage.inputs if key not in resolved)
        ceiling = step.retry_ceiling(self._plan.policy.max_retries_per_stage)
        last: StageResult | None = None
        for attempt in range(1, ceiling + 2):
            identity = stage_identity(
                run_id=self._run.run_id,
                step_id=step.step_id,
                attempt=attempt,
                upstream={key: item.digest for key, item in resolved.items()},
            )
            if attempt == 1 and self._may_reuse(step, identity):
                return self._results[name]
            self._ledger.record_launch()
            if attempt > 1:
                self._ledger.record_retry()
            last = self._attempt(step, identity, attempt, resolved, unavailable)
            if last.succeeded or self._token.is_cancelled:
                return last
        return last if last is not None else self._skipped(step, reason="no attempt was made")

    def _may_reuse(self, step: ResearchStep, identity: str) -> bool:
        """Return whether a checkpointed stage may be taken instead of rerun.

        Args:
            step: The step.
            identity: The identity this run derives for its first attempt.

        Returns:
            Whether the recorded result is the same work. A stored stage whose
            upstream outputs have changed derives a different identity and is not
            reusable, which is what stops a resume from stitching together halves of
            two different studies.
        """
        if not self._plan.policy.reuse_completed_stages or step.name not in self._reused:
            return False
        recorded = self._results.get(step.name)
        if recorded is None or not recorded.succeeded:
            return False
        return not recorded.stage_id or recorded.stage_id == identity

    def _attempt(
        self,
        step: ResearchStep,
        identity: str,
        attempt: int,
        resolved: Mapping[str, StageArtifact],
        unavailable: tuple[str, ...],
    ) -> StageResult:
        """Run one attempt at a stage.

        Args:
            step: The step.
            identity: This attempt's stage identity.
            attempt: Which attempt this is.
            resolved: The input artefacts, by output key.
            unavailable: The declared inputs that could not be resolved.

        Returns:
            The result - ``COMPLETED``, ``FAILED`` or ``CANCELLED``.
        """
        context = StageContext(
            plan=self._plan,
            step=step,
            run_id=self._run.run_id,
            stage_id=identity,
            attempt=attempt,
            inputs=dict(resolved),
            unavailable=unavailable,
            branch=self._plan.branch(step.branch_id) if step.branch_id else None,
            seed=self._seed_for(step),
            configuration=_sections_for(self._plan, step),
            research=self._research,
            cancellation=self._token,
            budget=self._ledger.snapshot(),
        )
        started_at = self._clock.now().isoformat()
        started = self._clock.monotonic()
        try:
            outcome = self._registry.invoke(step.stage.operation, context)
        except BaseException as error:  # noqa: BLE001 - a handler may raise anything
            duration = self._clock.monotonic() - started
            cancelled = self._token.is_cancelled
            return StageResult(
                step=step.name,
                step_id=step.step_id,
                stage_id=identity,
                kind=step.stage.kind,
                state=StageState.CANCELLED if cancelled else StageState.FAILED,
                attempts=attempt,
                errors=(f"{type(error).__name__}: {error}",),
                reason=(
                    f"the run was cancelled: {self._token.reason}"
                    if cancelled
                    else f"{type(error).__name__}: {error}"
                ),
                unavailable_inputs=unavailable,
                started_at=started_at,
                finished_at=self._clock.now().isoformat(),
                duration_seconds=duration,
            )
        if outcome.external_selection is not None:
            self.record_selection(
                step.name, outcome.external_selection, source=outcome.selection_source
            )
        return _result_from_outcome(
            step=step,
            stage_id=identity,
            attempts=attempt,
            outcome=outcome,
            unavailable=unavailable,
            started_at=started_at,
            finished_at=self._clock.now().isoformat(),
            duration=self._clock.monotonic() - started,
        )

    def _seed_for(self, step: ResearchStep) -> int | None:
        """Return the seed one stage runs under, recording an unseeded draw.

        Args:
            step: The step.

        Returns:
            The seed, or ``None``.
        """
        seed = self._plan.seeds.seed_for(
            step.step_id,
            name=step.name,
            requires_randomness=step.stage.uses_randomness,
        )
        if seed is None and step.stage.uses_randomness:
            self._unseeded = True
            self._warn(
                f"stage {step.name!r} used randomness with no declared seed; this run "
                "is marked non-deterministic"
            )
        return seed

    def _resolve_inputs(self, step: ResearchStep) -> dict[str, StageArtifact]:
        """Return the artefacts one stage's declared inputs name.

        Args:
            step: The step.

        Returns:
            The artefacts, by output key. Keys whose producer did not complete are
            absent, and the caller reports them as unavailable.
        """
        return self._artifacts.select(step.stage.inputs)

    def _consumed_for(self, name: str) -> tuple[tuple[str, str], ...]:
        """Return what one stage consumed, as ``(output_key, artifact_id)`` pairs.

        Args:
            name: The step's name.

        Returns:
            The pairs, in the step's declared input order.
        """
        step = self._graph.step(name)
        resolved = self._artifacts.select(step.stage.inputs)
        return tuple(
            (key, resolved[key].artifact_id) for key in step.stage.inputs if key in resolved
        )

    def _record(self, name: str, outcome: StageResult | BaseException) -> None:
        """Write one stage's account into the run's state.

        Args:
            name: The step's name.
            outcome: The stage result, or an exception the executor returned.
        """
        step = self._graph.step(name)
        if isinstance(outcome, BaseException):
            outcome = StageResult(
                step=step.name,
                step_id=step.step_id,
                kind=step.stage.kind,
                state=StageState.FAILED,
                attempts=1,
                errors=(f"{type(outcome).__name__}: {outcome}",),
                reason=f"{type(outcome).__name__}: {outcome}",
            )
        consumed = self._consumed_for(name)
        self._results[name] = outcome
        if outcome.succeeded:
            self._artifacts = self._artifacts.extend(outcome.artifacts)
            self._ledger.record_artifacts(len(outcome.artifacts))
        if outcome.stage_id:
            self._stage_ids[name] = outcome.stage_id
        self._ledger.record_work(
            backtests=outcome.backtests,
            candidates=outcome.candidates,
            compute_units=outcome.compute_units,
        )
        self._lineage = self._lineage.record(outcome, consumed=consumed)
        if outcome.state is StageState.FAILED and not step.optional:
            self._termination = self._termination or TerminationReason.STAGE_FAILED
        if self._cancelled_by_caller() and self._termination is None:
            self._termination = TerminationReason.CANCELLED

    def _warn(self, message: str) -> None:
        """Record a run-level warning once.

        Args:
            message: The observation.
        """
        if message not in self._warnings:
            self._warnings.append(message)

    # -- finishing --------------------------------------------------------

    def _settle_unrun(self) -> None:
        """Give every stage that never reached a terminal state one.

        A run that stopped early leaves stages behind. Each is recorded ``SKIPPED``
        with the reason the run stopped, because a stage with no state is a stage a
        reader cannot account for.
        """
        reason = self._stop_reason()
        for name in self._graph.order:
            recorded = self._results.get(name)
            if recorded is not None and recorded.state.is_terminal:
                continue
            step = self._graph.step(name)
            self._results[name] = self._skipped(step, reason=reason)

    def _stop_reason(self) -> str:  # noqa: PLR0911 - one branch per way a run stops
        """Return the sentence explaining why unrun stages were skipped."""
        if self._cancelled_by_caller():
            return f"the run was cancelled: {self._token.reason}"
        if self._exhausted:
            dimension = self._ledger.exhausted_dimension
            name = dimension.value if dimension else "declared"
            return f"the {name} budget was exhausted before this stage"
        if self._condition:
            return f"the plan's stopping condition {self._condition!r} was met"
        if self._termination is TerminationReason.MAX_ITERATIONS:
            return "the plan's scheduling-iteration ceiling was reached"
        if self._paused:
            return "the run was paused before this stage"
        if self._termination is TerminationReason.STAGE_FAILED:
            return "a stage failed and the plan's failure policy stopped the run"
        return "the run ended before this stage was launched"

    def _ordered_results(self) -> tuple[StageResult, ...]:
        """Return every recorded stage result, in the graph's canonical order.

        Returns:
            The results. This is the one place the canonical order is applied, and
            everything downstream reads it - which is why a parallel run and a
            sequential run produce identical sequences.
        """
        return tuple(self._results[name] for name in self._graph.order if name in self._results)

    def _missing_requirements(self) -> tuple[str, ...]:
        """Return the artefact requirements the plan declared and the run did not meet.

        Returns:
            The output keys, sorted.
        """
        return tuple(
            sorted(key for key in self._plan.artifact_requirements if key not in self._artifacts)
        )

    def _final_state(  # noqa: PLR0911 - one branch per ending, and each must be
        # separately visible: collapsing them is how a failure becomes a success.
        self,
        missing: Sequence[str],
    ) -> tuple[ResearchRunState, str]:
        """Return the state the run ends in, and why.

        Args:
            missing: Artefact requirements the run did not satisfy.

        Returns:
            The state and the reason. The rule has no discretion in it: a cancelled
            run is ``CANCELLED``, a paused one is ``PAUSED``, a budget-exhausted one
            is ``PARTIAL``, a run with a non-optional failure and nothing completed is
            ``FAILED``, anything else incomplete is ``PARTIAL``, and only a run whose
            every *non-optional* stage completed and whose every declared artefact
            exists is ``COMPLETED``.

            A step the plan marked ``optional`` is the one thing that does not block
            ``COMPLETED``, and it is still recorded exactly as it ended - a failed
            optional stage appears as ``FAILED`` in the result and in the archive. The
            plan said the study could finish without it; nothing here says it
            succeeded.
        """
        results = self._ordered_results()
        if self._cancelled_by_caller():
            return ResearchRunState.CANCELLED, f"cancelled: {self._token.reason}"
        if self._paused:
            return ResearchRunState.PAUSED, "paused at a step the caller named"
        completed = [item for item in results if item.succeeded]
        failed = [
            item
            for item in results
            if item.state is StageState.FAILED and not self._graph.step(item.step).optional
        ]
        outstanding = [
            item.step
            for item in results
            if not item.succeeded and not self._graph.step(item.step).optional
        ]
        settled = all(item.state.is_terminal for item in results)
        if self._exhausted:
            dimension = self._ledger.exhausted_dimension
            name = dimension.value if dimension else "declared"
            return ResearchRunState.PARTIAL, f"the {name} budget was exhausted"
        if failed and not completed:
            return ResearchRunState.FAILED, f"{len(failed)} stage(s) failed"
        if failed:
            return ResearchRunState.PARTIAL, f"{len(failed)} stage(s) failed"
        if missing:
            return (
                ResearchRunState.PARTIAL,
                f"the plan requires artefact(s) the run did not produce: {', '.join(missing)}",
            )
        if not settled or outstanding:
            return ResearchRunState.PARTIAL, self._stop_reason()
        return ResearchRunState.COMPLETED, ""

    def finish(self) -> ResearchResult:
        """Close the run and return the complete account of it.

        Returns:
            The result.

        Raises:
            DependencyError: If the lineage is not a complete, acyclic account - which
                would be a bug in this package rather than in the plan, and is checked
                for exactly that reason.
        """
        results = self._ordered_results()
        missing = self._missing_requirements()
        state, reason = self._final_state(missing)
        termination = self._termination or (
            TerminationReason.COMPLETED
            if state is ResearchRunState.COMPLETED
            else TerminationReason.STAGE_FAILED
        )
        if state is ResearchRunState.CANCELLED:
            termination = TerminationReason.CANCELLED
        elif state is ResearchRunState.PAUSED:
            termination = TerminationReason.PAUSED
        elif self._exhausted:
            termination = TerminationReason.BUDGET_EXHAUSTED

        for warning in self._research.unfingerprinted():
            self._warn(
                f"resource {warning!r} was supplied without a fingerprint, so this run "
                "cannot prove it has not changed"
            )
        self._lineage.check(results, {step.name: step.stage.inputs for step in self._graph.steps()})
        run = self._run
        for message in self._warnings:
            run = run.with_warning(message)
        detail = self._termination_detail()
        run = run.transition_to(
            state,
            reason=reason or "every declared stage completed",
            termination=termination,
            detail=detail,
            clock=self._clock,
        )
        self._run = run
        return ResearchResult(
            run=run,
            manifest=ResearchManifest.of(self._plan, run, stage_identities=self._stage_ids),
            stages=results,
            lineage=self._lineage,
            budget=self._ledger.snapshot(),
            reproducibility=assess_reproducibility(
                self._plan,
                run,
                context=self._research,
                used_unseeded_randomness=self._unseeded,
            ),
            termination=termination,
            termination_detail=detail,
            warnings=tuple(self._warnings),
            errors=tuple(error for result in results for error in result.errors),
            external_selections=dict(self._selections),
            missing_requirements=missing,
        )

    def _termination_detail(self) -> dict[str, Any]:
        """Return the structured detail behind the termination reason.

        Returns:
            The dimension, the failed steps, the condition or the cancellation
            reason - whichever applies.
        """
        detail: dict[str, Any] = {}
        dimension = self._ledger.exhausted_dimension
        if dimension is not None:
            detail["budget_dimension"] = dimension.value
        if self._condition:
            detail["stopping_condition"] = self._condition
        if self._token.is_cancelled:
            detail["cancellation_reason"] = self._token.reason
        failed = sorted(
            name for name, result in self._results.items() if result.state is StageState.FAILED
        )
        if failed:
            detail["failed_steps"] = failed
        if self._reused:
            detail["reused_steps"] = sorted(self._reused)
        return detail

    def record_selection(self, step: str, selection: Any, *, source: str) -> None:
        """Preserve a selection a child module made.

        Args:
            step: The step whose stage produced it.
            selection: Whatever the module returned. Untouched.
            source: Which module made it.

        Raises:
            HiddenSearchError: If the selection did not come from Module 021.
        """
        self._selections[step] = check_selection_is_external(source, selection)


def _sections_for(plan: ResearchPlan, step: ResearchStep) -> dict[str, Any]:
    """Return the configuration one stage is handed.

    Args:
        plan: The plan.
        step: The step.

    Returns:
        The plan's declared sections that this stage's kind requires, plus the stage's
        own configuration under ``"stage"``. Assembled from the plan and nothing else:
        no default is added, no missing section is filled in, and a section the kind
        does not require is not handed over - a stage that could read every section
        could run under a configuration its declaration never mentioned.
    """
    sections: dict[str, Any] = {
        name: plan.section(name) for name in REQUIRED_SECTIONS[step.stage.kind]
    }
    sections["stage"] = dict(step.stage.configuration)
    return sections


def _result_from_outcome(
    *,
    step: ResearchStep,
    stage_id: str,
    attempts: int,
    outcome: Any,
    unavailable: tuple[str, ...],
    started_at: str,
    finished_at: str,
    duration: float,
) -> StageResult:
    """Turn a handler's outcome into a stage result, checking the declaration.

    Args:
        step: The step.
        stage_id: The stage's identity.
        attempts: How many attempts were made.
        outcome: What the handler returned.
        unavailable: The declared inputs that could not be resolved.
        started_at: When the stage started.
        finished_at: When it ended.
        duration: How long it took.

    Returns:
        A ``COMPLETED`` result when the handler produced exactly the output keys its
        step declared, and a ``FAILED`` one when it did not. The declaration is
        enforced here rather than trusted: a stage that returned an undeclared output
        could influence a later stage without appearing in the lineage, and one that
        omitted a declared output produced an incomplete result that a dependent would
        read as complete.
    """
    produced = set(outcome.artifact_keys)
    declared = set(step.stage.outputs)
    extra = sorted(produced - declared)
    absent = sorted(declared - produced)
    if extra or absent:
        parts = []
        if extra:
            parts.append(f"produced undeclared output(s) {', '.join(extra)}")
        if absent:
            parts.append(f"did not produce declared output(s) {', '.join(absent)}")
        reason = "the stage " + " and ".join(parts)
        return StageResult(
            step=step.name,
            step_id=step.step_id,
            stage_id=stage_id,
            kind=step.stage.kind,
            state=StageState.FAILED,
            attempts=attempts,
            metrics=dict(outcome.metrics),
            warnings=tuple(outcome.warnings),
            errors=(reason,),
            reason=reason,
            unavailable_inputs=unavailable,
            started_at=started_at,
            finished_at=finished_at,
            duration_seconds=duration,
            backtests=outcome.backtests,
            candidates=outcome.candidates,
            compute_units=outcome.compute_units,
        )
    return StageResult(
        step=step.name,
        step_id=step.step_id,
        stage_id=stage_id,
        kind=step.stage.kind,
        state=StageState.COMPLETED,
        attempts=attempts,
        artifacts=ArtifactSet(
            artifact.bound_to(step_id=step.step_id, stage_id=stage_id)
            for artifact in outcome.artifacts
        ),
        metrics=dict(outcome.metrics),
        warnings=tuple(outcome.warnings),
        reason="",
        unavailable_inputs=unavailable,
        started_at=started_at,
        finished_at=finished_at,
        duration_seconds=duration,
        backtests=outcome.backtests,
        candidates=outcome.candidates,
        compute_units=outcome.compute_units,
    )
