"""What a stage handler is handed, what it hands back, and how a run says stop.

Four objects. :class:`ResearchContext` holds the live things a plan cannot - a
dataset source, a strategy factory, an experiment tracker, an analyser - because a
plan is a document and none of those can be written to one. :class:`StageContext` is
what one handler sees. :class:`StageOutcome` is what it returns.
:class:`CancellationToken` is the one channel by which a running stage learns that
the run has been asked to stop.

**The split between the plan and the context is the split between a value and an
object.** It is the same split Module 021 makes between an ``OptimizationSpec`` and
an ``OptimizationContext``, and for the same reason: a specification must be
fingerprintable, serialisable and comparable, and a gigabyte of bars is none of
those. The plan says *which* dataset by identity; the context holds the source that
can produce it. A run records the first and never the second, except through the
fingerprints the context reports about itself.

**A handler sees exactly what its step declared, and nothing else.** The inputs it
is handed are the artefacts of the output keys it named, resolved by the scheduler.
There is no shared dictionary it can read from and no back channel it can write to.
An input the step declared but whose producer was skipped appears in
:attr:`StageContext.unavailable`, explicitly, so that a handler which can proceed
without it does so deliberately rather than because a lookup happened to return
nothing.

**A handler reports the work it consumed; the orchestrator does not count it.** A
backtest count is a number the handler knows and this layer would have to open a
result to discover. A layer that opened a result to count something could open it to
read something, and the whole boundary rests on this one never doing that.

**Cancellation is cooperative and it is honest about being cooperative.** A token is
set; a handler that checks it stops; a handler that does not check it runs to
completion and its output is kept. Nothing here kills a thread, because a killed
thread leaves a half-written artefact and no way to tell that is what happened.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.research.artifacts import StageArtifact
from aqrp.research.enums import CancellationScope
from aqrp.research.errors import ResearchPlanError, StageHandlerError
from aqrp.research.identity import canonical_payload
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from aqrp.experiments.tracker import ExperimentTracker
    from aqrp.research.budget import BudgetConsumption
    from aqrp.research.plan import ResearchPlan
    from aqrp.research.step import BranchSpec, ResearchStep

__all__ = ["CancellationToken", "ResearchContext", "StageContext", "StageOutcome"]


class CancellationToken:
    """The channel by which a run tells its stages to stop.

    Thread-safe, one-way and idempotent: a token that has been cancelled stays
    cancelled, and the first reason recorded is the one kept - a run cancelled by an
    operator and then found to have exhausted its budget was cancelled by the
    operator.

    Example:
        >>> token = CancellationToken()
        >>> token.is_cancelled
        False
        >>> token.cancel("operator asked")
        >>> token.is_cancelled, token.reason
        (True, 'operator asked')
        >>> token.cancel("something else")
        >>> token.reason
        'operator asked'
    """

    __slots__ = ("_event", "_lock", "_reason", "_scope")

    def __init__(self, *, scope: CancellationScope = CancellationScope.PENDING_ONLY) -> None:
        """Build a token.

        Args:
            scope: How far a cancellation on this token reaches. Copied from the
                plan's policy when the orchestrator builds one.
        """
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._reason = ""
        self._scope = scope

    @property
    def scope(self) -> CancellationScope:
        """Return how far a cancellation on this token reaches."""
        return self._scope

    @property
    def is_cancelled(self) -> bool:
        """Return whether the run has been asked to stop."""
        return self._event.is_set()

    @property
    def reason(self) -> str:
        """Return why, or the empty string when the token is not set."""
        return self._reason

    def cancel(self, reason: str) -> None:
        """Ask the run to stop.

        Args:
            reason: Why. Required in substance if not in type - a cancellation with
                no recorded reason is indistinguishable from a crash once the
                process has exited - so a blank one is replaced with a stated
                default rather than silently accepted.
        """
        with self._lock:
            if not self._event.is_set():
                self._reason = reason.strip() or "cancelled without a stated reason"
                self._event.set()

    def raise_if_cancelled(self) -> None:
        """Refuse to continue if the run has been cancelled.

        The convenience a handler uses at a natural checkpoint inside a long stage.

        Raises:
            ResearchPlanError: If the token is set. Caught by the orchestrator and
                turned into a ``CANCELLED`` stage with the token's reason.
        """
        if self._event.is_set():
            message = "the run was cancelled"
            raise ResearchPlanError(message, context={"reason": self._reason})

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view."""
        return {
            "cancelled": self.is_cancelled,
            "reason": self._reason,
            "scope": self._scope.value,
        }

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"CancellationToken(cancelled={self.is_cancelled!r}, scope={self._scope.value!r})"


@dataclass(frozen=True, slots=True, kw_only=True)
class ResearchContext:
    """The live objects a run executes against.

    Everything here belongs to the caller. The orchestrator holds it, hands the
    relevant parts to each handler and records fingerprints of it, and constructs
    none of it - a context this layer built for itself would be a research
    configuration nobody wrote down.

    Attributes:
        resources: The live objects, by name. A dataset source, a strategy factory,
            a market-data mapping, an analyser - whatever this plan's handlers need.
            Deliberately untyped: this package cannot enumerate what every handler
            in every future plan will want, and a fixed set of slots would be either
            wrong or a lie by the second plan.
        tracker: The Module 022 tracker to record into, when the plan has a
            ``RECORD`` stage. ``None`` when the caller is running without an
            archive, which is honest rather than convenient: the result says so.
        fingerprints: What the caller asserts about the resources, by name. This is
            the *only* way a live object reaches a research identity, and it is the
            caller's assertion rather than this module's inference - a fingerprint
            derived from a ``repr`` would embed a memory address and change every
            process.
        environment: Free-form structured detail about where the run is happening.
            Metadata: recorded, never fingerprinted into a plan or run identity.

    Raises:
        ResearchPlanError: If the fingerprints or environment are not canonically
            serialisable.

    Example:
        >>> context = ResearchContext(
        ...     resources={"bars": object()}, fingerprints={"bars": "d41d8cd9"}
        ... )
        >>> context.require("bars") is context.resources["bars"]
        True
        >>> context.fingerprint() == context.fingerprint()
        True
    """

    resources: Mapping[str, Any] = field(default_factory=dict)
    tracker: ExperimentTracker | None = None
    fingerprints: Mapping[str, str] = field(default_factory=dict)
    environment: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Validate the recordable parts where the context is built.

        Raises:
            ResearchPlanError: If a recordable payload is not serialisable.
        """
        canonical_payload(dict(self.fingerprints), field="fingerprints")
        canonical_payload(dict(self.environment), field="environment")

    def require(self, name: str) -> Any:
        """Return one resource, refusing if the caller did not supply it.

        Args:
            name: The resource's name.

        Returns:
            The object.

        Raises:
            StageHandlerError: If the context holds no such resource. A wiring
                mistake, reported as one: a handler that silently ran without its
                data source would produce an empty result that looked like a real
                one.
        """
        if name not in self.resources:
            message = "the research context holds no resource with that name"
            raise StageHandlerError(
                message, context={"resource": name, "available": sorted(self.resources)}
            )
        return self.resources[name]

    def get(self, name: str, default: Any = None) -> Any:
        """Return one resource, or a default.

        Args:
            name: The resource's name.
            default: What to return when it is absent.

        Returns:
            The object, or the default.
        """
        return self.resources.get(name, default)

    @property
    def records(self) -> bool:
        """Return whether this run has an archive to record into."""
        return self.tracker is not None

    def fingerprint(self) -> str:
        """Return the digest of what the caller asserted about the resources.

        Returns:
            The digest over :attr:`fingerprints` alone. The resources themselves are
            not hashed and the environment is not included: the first cannot be
            hashed honestly, and the second is metadata.
        """
        return hash_value(
            {
                "kind": "research-context",
                "fingerprints": dict(sorted(self.fingerprints.items())),
            }
        )

    def unfingerprinted(self) -> tuple[str, ...]:
        """Return the resources the caller made no assertion about.

        Returns:
            Their names, sorted. Reported as a run warning and folded into the
            reproducibility assessment: a run whose data source is unfingerprinted
            cannot claim to be exactly reproducible, and saying so is the whole job.
        """
        return tuple(sorted(set(self.resources) - set(self.fingerprints)))

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view.

        Returns:
            The resource names, the caller's fingerprints, the environment and
            whether an archive is attached. The resources themselves are named and
            never rendered.
        """
        return {
            "environment": dict(self.environment),
            "fingerprint": self.fingerprint(),
            "fingerprints": dict(sorted(self.fingerprints.items())),
            "records": self.records,
            "resources": sorted(self.resources),
            "unfingerprinted": list(self.unfingerprinted()),
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class StageContext:
    """Everything one handler is given.

    Attributes:
        plan: The plan being executed. Read-only in practice and immutable in fact:
            a handler cannot alter it, which is what stops a stage from rewriting
            the study it is part of.
        step: The step being executed.
        run_id: The run's identity.
        stage_id: This exact piece of work's identity, attempt included.
        attempt: Which attempt within the step this is. ``1`` for the first.
        inputs: The artefacts of the output keys the step declared, by key.
        unavailable: The declared input keys whose producers did not complete. An
            explicit absence rather than a missing key, so a handler that proceeds
            without one is doing so knowingly.
        branch: The branch this stage belongs to, when the plan declared one.
        seed: The seed this stage runs under, derived from the run's root seed and
            the step's identity. ``None`` when the plan declared none and the stage
            said it draws nothing.
        configuration: The plan's declared configuration sections this stage's kind
            requires, plus the stage's own. Assembled by the orchestrator from the
            plan and nothing else.
        research: The live objects.
        cancellation: The token to check inside a long stage.
        budget: A read-only snapshot of what the run has spent. Present so that a
            handler with an internal loop can bound itself; it cannot alter it.

    Example:
        >>> from aqrp.research.enums import StageKind
        >>> from aqrp.research.objective import ResearchObjective
        >>> from aqrp.research.plan import ResearchPlan
        >>> from aqrp.research.stage import StageSpec
        >>> from aqrp.research.step import ResearchStep
        >>> step = ResearchStep(name="a", stage=StageSpec(kind=StageKind.CUSTOM, operation="noop"))
        >>> plan = ResearchPlan(objective=ResearchObjective(question="q"), steps=(step,))
        >>> context = StageContext(plan=plan, step=step, run_id="rr-1", stage_id="sg-1", attempt=1)
        >>> context.has("missing")
        False
    """

    plan: ResearchPlan
    step: ResearchStep
    run_id: str
    stage_id: str
    attempt: int = 1
    inputs: Mapping[str, StageArtifact] = field(default_factory=dict)
    unavailable: tuple[str, ...] = ()
    branch: BranchSpec | None = None
    seed: int | None = None
    configuration: Mapping[str, Any] = field(default_factory=dict)
    research: ResearchContext = field(default_factory=ResearchContext)
    cancellation: CancellationToken = field(default_factory=CancellationToken)
    budget: BudgetConsumption | None = None

    def has(self, key: str) -> bool:
        """Return whether an input artefact is present.

        Args:
            key: The output key.

        Returns:
            Whether it was resolved. ``False`` for a declared input whose producer
            was skipped, which is the case :attr:`unavailable` names.
        """
        return key in self.inputs

    def input(self, key: str) -> StageArtifact:
        """Return one input artefact.

        Args:
            key: The output key.

        Returns:
            The artefact.

        Raises:
            StageHandlerError: If the key is absent. The message distinguishes the
                two ways that happens - the producer did not complete, or the step
                never declared the input - because the remedies differ entirely.
        """
        if key in self.inputs:
            return self.inputs[key]
        declared = key in self.step.stage.inputs
        message = (
            "a declared input is unavailable because the step that produces it did not complete"
            if declared
            else "this stage did not declare that input, so it was never resolved"
        )
        raise StageHandlerError(
            message,
            context={
                "step": self.step.name,
                "input": key,
                "declared": list(self.step.stage.inputs),
                "available": sorted(self.inputs),
            },
        )

    def payload(self, key: str) -> Mapping[str, Any]:
        """Return one input artefact's content.

        Args:
            key: The output key.

        Returns:
            The payload.

        Raises:
            StageHandlerError: If the key is absent.
        """
        return self.input(key).payload

    def section(self, name: str) -> Mapping[str, Any]:
        """Return one declared configuration section.

        Args:
            name: The section's name.

        Returns:
            The section.

        Raises:
            ResearchPlanError: If the plan did not declare it.
        """
        return self.plan.section(name)

    @property
    def branch_inputs(self) -> Mapping[str, Any]:
        """Return the values that make this branch the alternative it is.

        Returns:
            The branch's declared inputs, or an empty mapping for a stage on no
            branch. Supplied by the caller in full; nothing derives them.
        """
        return dict(self.branch.inputs) if self.branch is not None else {}

    def artifact(
        self,
        key: str,
        *,
        kind: str,
        payload: Mapping[str, Any],
        parents: Sequence[str] | None = None,
        module: str = "",
        module_version: str = "",
        metadata: Mapping[str, Any] | None = None,
    ) -> StageArtifact:
        """Build an output artefact for this stage.

        A convenience so that a handler does not have to remember which parents to
        name: when ``parents`` is omitted they default to every input this stage
        actually received, which is the honest account for a stage that read
        everything it was given.

        Args:
            key: The output key. Must be one the step declared.
            kind: What sort of thing it is.
            payload: The canonical content.
            parents: The input keys it was derived from. Every resolved input when
                omitted.
            module: Which module produced the underlying value.
            module_version: That module's version.
            metadata: Free-form structured detail.

        Returns:
            The artefact, already stamped with the producing step and stage. Stamped
            here rather than on the way back because the identity covers the producing
            step: a handler that needs to remember its own output - to put a live
            object in a store under it, say - must see the same identifier the record
            will carry.

        Raises:
            StageHandlerError: If the key is not one the step declared. Refused here
                rather than at the boundary so that the message names the handler's
                own line.
        """
        if key not in self.step.stage.outputs:
            message = "a stage may only produce the output keys its step declared"
            raise StageHandlerError(
                message,
                context={
                    "step": self.step.name,
                    "key": key,
                    "declared": list(self.step.stage.outputs),
                },
            )
        return StageArtifact(
            key=key,
            kind=kind,
            payload=payload,
            step_id=self.step.step_id,
            stage_id=self.stage_id,
            parents=tuple(parents) if parents is not None else tuple(sorted(self.inputs)),
            module=module,
            module_version=module_version,
            metadata=metadata or {},
        )

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view, without the live objects."""
        return {
            "attempt": self.attempt,
            "branch": self.branch.branch_id if self.branch else "",
            "configuration": dict(sorted(self.configuration.items())),
            "inputs": sorted(self.inputs),
            "run_id": self.run_id,
            "seed": self.seed,
            "stage_id": self.stage_id,
            "step": self.step.name,
            "unavailable": list(self.unavailable),
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class StageOutcome:
    """Everything one handler returns.

    Attributes:
        artifacts: What the stage produced. Exactly the output keys the step
            declared, or the stage is incomplete.
        metrics: Numbers the handler chose to report. Recorded verbatim, read by a
            plan's stopping conditions, and compared with nothing else.
        warnings: Non-fatal observations.
        notes: Free-form prose the handler wants in the record.
        backtests: Backtests this stage consumed. Reported by the handler, which is
            the only thing that knows: the orchestrator would have to open a result
            to count them, and a layer that opened a result to count could open one
            to read.
        candidates: Optimisation candidates consumed. Non-zero only for a stage that
            called Module 021.
        compute_units: Caller-defined compute units consumed.
        external_selection: A selection a *child module* made, preserved exactly.
            The only route by which a "best candidate" reaches a research result,
            and it carries :attr:`selection_source` so the result can attribute it.
        selection_source: Which module made the selection. Checked by
            :func:`~aqrp.research.guard.check_selection_is_external`, which refuses
            anything not from Module 021.

    Raises:
        ResearchPlanError: If the metrics contain a value that is not a number.

    Example:
        >>> outcome = StageOutcome(metrics={"bars": 512.0})
        >>> outcome.metrics["bars"]
        512.0
        >>> outcome.artifact_keys
        ()
    """

    artifacts: tuple[StageArtifact, ...] = ()
    metrics: Mapping[str, float] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    backtests: int = 0
    candidates: int = 0
    compute_units: float = 0.0
    external_selection: Any = None
    selection_source: str = ""

    def __post_init__(self) -> None:
        """Validate the outcome where the handler returns it.

        Raises:
            ResearchPlanError: If a reported metric is not a real number, or a
                reported consumption is negative.
        """
        for name, value in self.metrics.items():
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                message = "a reported metric must be a number"
                raise ResearchPlanError(
                    message, context={"metric": name, "type": type(value).__name__}
                )
        for name, value in (
            ("backtests", self.backtests),
            ("candidates", self.candidates),
            ("compute_units", self.compute_units),
        ):
            if value < 0:
                message = "a stage cannot report negative consumption"
                raise ResearchPlanError(message, context={"field": name, "value": value})

    @property
    def artifact_keys(self) -> tuple[str, ...]:
        """Return the output keys this outcome carries, in the order returned."""
        return tuple(item.key for item in self.artifacts)

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view."""
        return {
            "artifacts": [item.describe() for item in self.artifacts],
            "consumed": {
                "backtests": self.backtests,
                "candidates": self.candidates,
                "compute_units": self.compute_units,
            },
            "has_external_selection": self.external_selection is not None,
            "metrics": dict(sorted(self.metrics.items())),
            "notes": list(self.notes),
            "selection_source": self.selection_source,
            "warnings": list(self.warnings),
        }
