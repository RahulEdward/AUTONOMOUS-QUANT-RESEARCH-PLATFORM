"""What a run produced, counted but never ordered.

Three frozen values. :class:`ResearchResult` is the whole account of one execution.
:class:`ResearchSummary` is the counts a person reads first.
:class:`ResearchManifest` is everything a person would need to run the study again.

**Aggregation does not rank and does not select.** There is no ``best``, no
``top_stage``, no ``sort_by_metric`` and no ``winner`` anywhere in this file, and the
absence is not an oversight to be filled in later. Stage results appear in the
graph's canonical order - the same order under sequential and parallel execution -
and metrics are carried exactly as the handlers reported them. Two stages' numbers
are never compared with each other by anything here.

The reason is the one that shapes the whole package. A ranking produced by the layer
that also chose what to run is a search whose trial count nobody recorded. Module 021
is allowed to rank because Module 021 records every candidate it proposed, including
the duplicates, the infeasible ones and the failures, and that count is the input to
every multiple-testing correction applied above it. A leaderboard assembled here
would have no such count behind it.

**A selection from Module 021 is preserved exactly and attributed.** When an
optimisation stage returns one, it travels in :attr:`ResearchResult.external_selections`
with the module that made it. Nothing re-orders it, re-scores it, filters it or picks
between two of them.

**A failure is never a success.** :meth:`ResearchResult.state` is derived from the
stage states by a rule with no discretion in it: any failed stage that the plan did
not mark optional means the run is ``FAILED`` or ``PARTIAL``, never ``COMPLETED``, and
a run missing a required artefact is ``PARTIAL`` however many stages completed.

**The result is complete whether the run finished or not.** A cancelled run, a
budget-exhausted run and a run whose third stage failed all produce a full
:class:`ResearchResult` carrying everything that did complete. Preserving partial work
is the point: the eight stages before the failure cost the same as they would have in
a run that finished.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.research.artifacts import ArtifactSet
from aqrp.research.budget import BudgetConsumption
from aqrp.research.enums import ResearchRunState, StageState, TerminationReason
from aqrp.research.errors import ResearchPlanError
from aqrp.research.lineage import ResearchLineage
from aqrp.research.reproducibility import (  # noqa: TC001 - resolved at runtime
    ResearchReproducibility,
)
from aqrp.research.stage import StageResult  # noqa: TC001 - resolved at runtime
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from aqrp.research.plan import ResearchPlan
    from aqrp.research.run import ResearchRun

__all__ = ["ResearchManifest", "ResearchResult", "ResearchSummary"]

#: The standing note carried on every result and summary. Present in the JSON so that
#: a consumer who never reads this docstring still knows what the document does not
#: claim.
AGGREGATION_NOTE = (
    "stages appear in the plan's canonical order; nothing here ranks, scores or "
    "selects a result, and any selection shown was made by Module 021 and is "
    "preserved exactly as that module returned it"
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ResearchSummary:
    """The counts a person reads first.

    Attributes:
        total: How many stages the plan declared.
        completed: How many completed.
        failed: How many failed.
        skipped: How many were never launched.
        cancelled: How many were stopped after starting.
        pending: How many never reached a terminal state, which happens when a run
            was cancelled or paused mid-graph.
        artifacts: How many artefacts the run produced.
        warnings: How many warnings were raised, across stages and the run.
        errors: How many errors were recorded.

    Example:
        >>> summary = ResearchSummary(total=4, completed=3, failed=1)
        >>> summary.all_completed
        False
        >>> summary.describe()["completed"]
        3
    """

    total: int = 0
    completed: int = 0
    failed: int = 0
    skipped: int = 0
    cancelled: int = 0
    pending: int = 0
    artifacts: int = 0
    warnings: int = 0
    errors: int = 0

    @classmethod
    def of(cls, results: Sequence[StageResult], *, run_warnings: int = 0) -> ResearchSummary:
        """Count a run's stage results.

        Args:
            results: The stage results.
            run_warnings: Warnings raised about the run itself rather than a stage.

        Returns:
            The counts.
        """
        by_state: dict[StageState, int] = dict.fromkeys(StageState, 0)
        for result in results:
            by_state[result.state] += 1
        return cls(
            total=len(results),
            completed=by_state[StageState.COMPLETED],
            failed=by_state[StageState.FAILED],
            skipped=by_state[StageState.SKIPPED],
            cancelled=by_state[StageState.CANCELLED],
            pending=by_state[StageState.PENDING]
            + by_state[StageState.READY]
            + by_state[StageState.RUNNING],
            artifacts=sum(len(result.artifacts) for result in results),
            warnings=sum(len(result.warnings) for result in results) + run_warnings,
            errors=sum(len(result.errors) for result in results),
        )

    @property
    def all_completed(self) -> bool:
        """Return whether every declared stage completed."""
        return self.total > 0 and self.completed == self.total

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view."""
        return {
            "artifacts": self.artifacts,
            "cancelled": self.cancelled,
            "completed": self.completed,
            "errors": self.errors,
            "failed": self.failed,
            "note": AGGREGATION_NOTE,
            "pending": self.pending,
            "skipped": self.skipped,
            "total": self.total,
            "warnings": self.warnings,
        }

    def __str__(self) -> str:
        """Render the counts as one operator-readable line."""
        return (
            f"{self.completed}/{self.total} completed, {self.failed} failed, "
            f"{self.skipped} skipped, {self.cancelled} cancelled, "
            f"{self.artifacts} artefact(s)"
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ResearchManifest:
    """Everything somebody would need to run this study again.

    Attributes:
        plan_id: The research question.
        plan_version: The specification.
        plan_fingerprint: The specification's fingerprint.
        run_id: The execution.
        attempt: Which attempt it was.
        dataset_id: The dataset the study rests on.
        dataset_version: Which build of it.
        module_versions: The version of every module the run could call.
        configuration_fingerprints: A digest per declared configuration section, so a
            reader can tell which section of two plans differs without diffing them.
        seeds: The declared seed policy.
        execution_policy: The declared policy, width and mode included.
        stage_identities: Each step's stage identity, by step name.
        input_artifact_ids: What the run was handed from outside.
        schema_version: The document shape.

    Example:
        >>> manifest = ResearchManifest(
        ...     plan_id="rp-1", plan_version="pv-1", plan_fingerprint="pv-1", run_id="rr-1"
        ... )
        >>> manifest.fingerprint() == manifest.fingerprint()
        True
    """

    plan_id: str
    plan_version: str
    plan_fingerprint: str
    run_id: str
    attempt: int = 1
    dataset_id: str = ""
    dataset_version: str = ""
    module_versions: Mapping[str, str] = field(default_factory=dict)
    configuration_fingerprints: Mapping[str, str] = field(default_factory=dict)
    seeds: Mapping[str, Any] = field(default_factory=dict)
    execution_policy: Mapping[str, Any] = field(default_factory=dict)
    stage_identities: Mapping[str, str] = field(default_factory=dict)
    input_artifact_ids: tuple[str, ...] = ()
    schema_version: str = ""

    @classmethod
    def of(
        cls,
        plan: ResearchPlan,
        run: ResearchRun,
        *,
        stage_identities: Mapping[str, str] | None = None,
    ) -> ResearchManifest:
        """Build a manifest from a plan and a run.

        Args:
            plan: The plan.
            run: The run.
            stage_identities: Each step's stage identity, by step name.

        Returns:
            The manifest.
        """
        return cls(
            plan_id=plan.plan_id,
            plan_version=plan.plan_version,
            plan_fingerprint=plan.fingerprint(),
            run_id=run.run_id,
            attempt=run.attempt,
            dataset_id=plan.dataset_id,
            dataset_version=plan.dataset_version,
            module_versions=dict(run.module_versions),
            configuration_fingerprints={
                name: hash_value(payload) for name, payload in sorted(plan.configuration.items())
            },
            seeds=plan.seeds.describe(),
            execution_policy=plan.policy.describe(),
            stage_identities=dict(sorted((stage_identities or {}).items())),
            input_artifact_ids=run.input_artifact_ids,
            schema_version=plan.schema_version,
        )

    def fingerprint(self) -> str:
        """Return the digest of the manifest.

        Returns:
            The digest. **The execution policy's width and mode are excluded**,
            because a study run four-wide is the same study - the identity-bearing
            half of the policy is already inside the plan version.
        """
        policy = dict(self.execution_policy)
        for volatile in ("effective_width", "execution_mode", "max_workers"):
            policy.pop(volatile, None)
        return hash_value(
            {
                "attempt": self.attempt,
                "configuration": dict(sorted(self.configuration_fingerprints.items())),
                "dataset": [self.dataset_id, self.dataset_version],
                "inputs": sorted(self.input_artifact_ids),
                "kind": "research-manifest",
                "modules": dict(sorted(self.module_versions.items())),
                "plan_version": self.plan_version,
                "policy": dict(sorted(policy.items())),
                "run": self.run_id,
                "schema": self.schema_version,
                "seeds": dict(sorted(self.seeds.items())),
                "stages": dict(sorted(self.stage_identities.items())),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view."""
        return {
            "attempt": self.attempt,
            "configuration_fingerprints": dict(sorted(self.configuration_fingerprints.items())),
            "dataset_id": self.dataset_id,
            "dataset_version": self.dataset_version,
            "execution_policy": dict(self.execution_policy),
            "fingerprint": self.fingerprint(),
            "input_artifact_ids": list(self.input_artifact_ids),
            "module_versions": dict(sorted(self.module_versions.items())),
            "plan_fingerprint": self.plan_fingerprint,
            "plan_id": self.plan_id,
            "plan_version": self.plan_version,
            "run_id": self.run_id,
            "schema_version": self.schema_version,
            "seeds": dict(self.seeds),
            "stage_identities": dict(sorted(self.stage_identities.items())),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ResearchManifest:
        """Rebuild a manifest from its document.

        Args:
            payload: A document produced by :meth:`describe`.

        Returns:
            The manifest.

        Raises:
            ResearchPlanError: If the document is missing a required field.
        """
        try:
            return cls(
                plan_id=str(payload["plan_id"]),
                plan_version=str(payload["plan_version"]),
                plan_fingerprint=str(payload.get("plan_fingerprint", "")),
                run_id=str(payload["run_id"]),
                attempt=int(payload.get("attempt", 1)),
                dataset_id=str(payload.get("dataset_id", "")),
                dataset_version=str(payload.get("dataset_version", "")),
                module_versions=dict(payload.get("module_versions", {})),
                configuration_fingerprints=dict(payload.get("configuration_fingerprints", {})),
                seeds=dict(payload.get("seeds", {})),
                execution_policy=dict(payload.get("execution_policy", {})),
                stage_identities=dict(payload.get("stage_identities", {})),
                input_artifact_ids=tuple(
                    str(item) for item in payload.get("input_artifact_ids", ())
                ),
                schema_version=str(payload.get("schema_version", "")),
            )
        except KeyError as error:
            message = "manifest document is missing a required field"
            raise ResearchPlanError(
                message, context={"field": str(error.args[0])}, cause=error
            ) from error

    def __str__(self) -> str:
        """Render the manifest as its two identifiers."""
        return f"{self.plan_version} / {self.run_id}"


@dataclass(frozen=True, slots=True, kw_only=True)
class ResearchResult:
    """The complete account of one execution of a plan.

    Attributes:
        run: The run record, with its full transition history.
        manifest: Everything needed to run the study again.
        stages: The stage results, **in the graph's canonical order**. The same order
            under sequential and parallel execution, and never sorted by anything
            else.
        lineage: Parent artefact → stage → child artefact, for every stage that ran.
        budget: What the run spent.
        reproducibility: Whether the study could be run again.
        termination: The single recorded answer to "why did this run end?".
        termination_detail: Structured detail for it - the exhausted dimension, the
            step that failed, the condition that fired.
        warnings: Observations about the run itself.
        errors: What broke.
        external_selections: Selections child modules made, by step name. Preserved
            exactly and attributed; this module makes none.
        missing_requirements: Artefact requirements the plan declared and the run did
            not satisfy. A non-empty list caps the run at ``PARTIAL``.
        record_id: The Module 022 record this run produced, when it produced one.

    Example:
        >>> from aqrp.research.enums import StageKind
        >>> from aqrp.research.objective import ResearchObjective
        >>> from aqrp.research.plan import ResearchPlan
        >>> from aqrp.research.run import ResearchRun
        >>> from aqrp.research.stage import StageSpec
        >>> from aqrp.research.step import ResearchStep
        >>> plan = ResearchPlan(
        ...     objective=ResearchObjective(question="q"),
        ...     steps=(
        ...         ResearchStep(
        ...             name="a", stage=StageSpec(kind=StageKind.CUSTOM, operation="noop")
        ...         ),
        ...     ),
        ... )
        >>> run = ResearchRun.create(plan)
        >>> result = ResearchResult(
        ...     run=run,
        ...     manifest=ResearchManifest.of(plan, run),
        ...     stages=(
        ...         StageResult(step="a", step_id="rs-a", state=StageState.COMPLETED, attempts=1),
        ...     ),
        ... )
        >>> result.state
        <ResearchRunState.CREATED: 'created'>
        >>> result.summary.completed
        1
        >>> result.order
        ('a',)
    """

    run: ResearchRun
    manifest: ResearchManifest
    stages: tuple[StageResult, ...] = ()
    lineage: ResearchLineage = field(default_factory=ResearchLineage)
    budget: BudgetConsumption = field(default_factory=BudgetConsumption)
    reproducibility: ResearchReproducibility | None = None
    termination: TerminationReason | None = None
    termination_detail: Mapping[str, Any] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    external_selections: Mapping[str, Any] = field(default_factory=dict)
    missing_requirements: tuple[str, ...] = ()
    record_id: str = ""

    # -- reading ----------------------------------------------------------

    @property
    def state(self) -> ResearchRunState:
        """Return the run's state, as recorded on the run.

        Returns:
            Whatever the run itself reached. Read from the run rather than re-derived
            here, because the run's state was reached through a checked transition
            and a second derivation could disagree with it.
        """
        return self.run.state

    @property
    def summary(self) -> ResearchSummary:
        """Return the counts.

        Returns:
            The summary, computed from the stage results and the run's own warnings.
        """
        return ResearchSummary.of(self.stages, run_warnings=len(self.warnings))

    @property
    def order(self) -> tuple[str, ...]:
        """Return the step names, in the order the stages appear.

        Returns:
            The canonical order. Compare it with
            :attr:`~aqrp.research.graph.StageGraph.order` to prove a parallel run did
            not reorder anything.
        """
        return tuple(result.step for result in self.stages)

    @property
    def artifacts(self) -> ArtifactSet:
        """Return every artefact the run produced, indexed by output key.

        Returns:
            The set. Assembled in canonical stage order, so two runs of one plan
            build it identically.
        """
        collected = ArtifactSet()
        for result in self.stages:
            collected = collected.extend(result.artifacts)
        return collected

    def stage(self, step: str) -> StageResult:
        """Return one stage result by step name.

        Args:
            step: The step's declared name.

        Returns:
            The result.

        Raises:
            ResearchPlanError: If the run has no such stage.
        """
        for result in self.stages:
            if result.step == step:
                return result
        message = "the run has no stage with that step name"
        raise ResearchPlanError(message, context={"step": step, "steps": list(self.order)})

    def stages_in_state(self, state: StageState) -> tuple[StageResult, ...]:
        """Return every stage in one state, in canonical order.

        Args:
            state: The state.

        Returns:
            The results.
        """
        return tuple(result for result in self.stages if result.state is state)

    @property
    def failed_steps(self) -> tuple[str, ...]:
        """Return the names of the stages that failed, in canonical order."""
        return tuple(result.step for result in self.stages_in_state(StageState.FAILED))

    @property
    def metrics(self) -> dict[str, dict[str, float]]:
        """Return every reported metric, by step then by name.

        Returns:
            The metrics, exactly as the handlers reported them. Never flattened into
            one namespace and never compared across steps: two stages' numbers are
            frequently measured under different conventions, and a flat mapping
            invites exactly the comparison that would be wrong.
        """
        return {
            result.step: dict(sorted(result.metrics.items()))
            for result in self.stages
            if result.metrics
        }

    def fingerprint(self) -> str:
        """Return the digest of the whole outcome.

        Returns:
            The digest over the run's fingerprint, every stage's fingerprint **in
            canonical order**, the lineage, the budget's work counters, the
            termination reason and the missing requirements. Timestamps, durations
            and the elapsed wall clock are all excluded, so two identical runs - on
            two machines, at two widths, on two days - produce the same value. That
            equality is the property the smoke test checks and the one a reader
            depends on when they ask whether a result was reproduced.
        """
        return hash_value(
            {
                "budget": self.budget.fingerprint(),
                "errors": list(self.errors),
                "kind": "research-result",
                "lineage": self.lineage.fingerprint(),
                "manifest": self.manifest.fingerprint(),
                "missing_requirements": list(self.missing_requirements),
                "run": self.run.fingerprint(),
                "stages": [result.fingerprint() for result in self.stages],
                "termination": self.termination.value if self.termination else "",
            }
        )

    # -- serialisation ----------------------------------------------------

    def describe(self, *, payload: bool = False) -> dict[str, Any]:
        """Return the JSON-serialisable view.

        Args:
            payload: Whether to include each artefact's content. Excluded by default:
                a result with forty artefacts should stay readable.

        Returns:
            The whole account.
        """
        return {
            "budget": self.budget.describe(),
            "errors": list(self.errors),
            "external_selections": {
                step: {"source": "aqrp.optimization", "selection": value}
                for step, value in sorted(self.external_selections.items())
            },
            "fingerprint": self.fingerprint(),
            "lineage": self.lineage.describe(),
            "manifest": self.manifest.describe(),
            "missing_requirements": list(self.missing_requirements),
            "note": AGGREGATION_NOTE,
            "order": list(self.order),
            "record_id": self.record_id,
            "reproducibility": (self.reproducibility.describe() if self.reproducibility else None),
            "run": self.run.describe(),
            "stages": [result.describe(payload=payload) for result in self.stages],
            "state": self.state.value,
            "summary": self.summary.describe(),
            "termination": self.termination.value if self.termination else None,
            "termination_detail": dict(self.termination_detail),
            "warnings": list(self.warnings),
        }

    def to_dict(self) -> dict[str, Any]:
        """Return the full serialisable document, artefact payloads included."""
        return self.describe(payload=True)

    def to_json(self, *, indent: int | None = 2) -> str:
        """Render the result as JSON.

        Args:
            indent: Indentation, or ``None`` for the compact form.

        Returns:
            The document.
        """
        import json  # noqa: PLC0415 - keeps the import off the hot path

        return json.dumps(self.to_dict(), indent=indent, sort_keys=True, ensure_ascii=False)

    def lines(self) -> tuple[str, ...]:
        """Return the operator-readable rendering, one item per line."""
        rendered = [
            f"run          {self.run.run_id}",
            f"plan         {self.manifest.plan_version}",
            f"state        {self.state.value}",
            f"ended        {self.termination.value if self.termination else '-'}",
            f"summary      {self.summary}",
            str(self.budget),
        ]
        if self.reproducibility is not None:
            rendered.append(f"reproducible {self.reproducibility.level.value}")
        rendered.append("stages")
        rendered.extend(f"  {result}" for result in self.stages)
        if self.missing_requirements:
            rendered.append(f"missing      {', '.join(self.missing_requirements)}")
        rendered.extend(f"warning      {item}" for item in self.warnings)
        rendered.extend(f"error        {item}" for item in self.errors)
        if self.external_selections:
            rendered.append(
                "selections   "
                + ", ".join(sorted(self.external_selections))
                + "  (made by Module 021, preserved exactly)"
            )
        return tuple(rendered)

    def __str__(self) -> str:
        """Render the result as its run identity and state."""
        return f"{self.run.run_id} [{self.state.value}] {self.summary}"

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return (
            f"ResearchResult(run={self.run.run_id!r}, state={self.state.value!r}, "
            f"stages={len(self.stages)})"
        )
