"""Writing an orchestrated run into the Module 022 archive.

One class and one function. :class:`ResearchRecorder` turns a plan and a finished
:class:`~aqrp.research.result.ResearchResult` into a complete research record;
:func:`record_research_run` is the whole job in one call.

**Every research run produces a complete record.** The specification with all ten of
its configuration sections, the run with its lifecycle history, every stage as an
artefact, every artefact a stage produced, the lineage between them, the module
versions, the dataset identity, the seeds, the execution policy and the termination
state. Nothing is summarised away and nothing is left in memory.

**The projection is mechanical, and that is deliberate.** This module maps a research
result onto Module 022's vocabulary and does not decide anything on the way. A
``COMPLETED`` run becomes ``COMPLETED``; a ``PARTIAL`` run becomes ``PARTIAL``; a
``FAILED`` run becomes ``FAILED``; a ``CANCELLED`` run becomes ``CANCELLED``. There is
no path by which a run that did not complete is recorded as one that did, and the
mapping is a dictionary rather than a chain of conditions so that a reader can check
it at a glance.

**Module 022 is a witness and is never asked to do anything.** It records the payload
it is handed. This module hands it payloads and never asks it to compute, evaluate or
judge - which is exactly the boundary ADR-0031 draws, seen from the other side.

**A run with no tracker is recorded as having no tracker.** There is no silent
fallback to an in-memory archive that vanishes with the process, because a record that
was never written is a fact about the study and a record that was written to nowhere
looks identical to one that was written.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from aqrp.experiments.enums import (
    ActorKind,
    ArtifactType,
    DerivationReason,
    NoteType,
    RunState,
)
from aqrp.experiments.provenance import Actor, CodeVersion, EnvironmentFingerprint
from aqrp.experiments.spec import ExperimentSpec
from aqrp.research.enums import ResearchRunState
from aqrp.research.identity import ORCHESTRATION_ENGINE_VERSION

if TYPE_CHECKING:
    from collections.abc import Mapping

    from aqrp.experiments.record import ResearchRecord
    from aqrp.experiments.tracker import ExperimentTracker
    from aqrp.research.plan import ResearchPlan
    from aqrp.research.result import ResearchResult
    from aqrp.research.stage import StageResult

__all__ = ["ARTIFACT_TYPES", "RUN_STATES", "ResearchRecorder", "record_research_run"]

#: How a research run's ending maps onto Module 022's run states. A dictionary rather
#: than a chain of conditions, so the whole mapping is checkable at a glance and so
#: that no ending can quietly fall through to ``COMPLETED``. ``VALIDATING`` is absent
#: because a run that never left validation never reached this module.
RUN_STATES: Final[Mapping[ResearchRunState, RunState]] = {
    ResearchRunState.CREATED: RunState.CREATED,
    ResearchRunState.RUNNING: RunState.RUNNING,
    ResearchRunState.PAUSED: RunState.RUNNING,
    ResearchRunState.COMPLETED: RunState.COMPLETED,
    ResearchRunState.FAILED: RunState.FAILED,
    ResearchRunState.PARTIAL: RunState.PARTIAL,
    ResearchRunState.CANCELLED: RunState.CANCELLED,
}

#: How a stage artefact's ``kind`` maps onto Module 022's closed artefact vocabulary.
#: An unknown kind becomes ``GENERIC`` rather than being refused: this layer records
#: artefacts produced by modules it does not import, and a new output type in one of
#: them must not stop a study from being recorded.
ARTIFACT_TYPES: Final[Mapping[str, ArtifactType]] = {
    "backtest_result": ArtifactType.BACKTEST_RESULT,
    "configuration_snapshot": ArtifactType.CONFIGURATION_SNAPSHOT,
    "dataset_manifest": ArtifactType.DATASET_MANIFEST,
    "log": ArtifactType.LOG,
    "optimization_result": ArtifactType.OPTIMIZATION_RESULT,
    "performance_result": ArtifactType.PERFORMANCE_RESULT,
    "research_note": ArtifactType.RESEARCH_NOTE,
    "robustness_result": ArtifactType.ROBUSTNESS_RESULT,
    "validation_report": ArtifactType.VALIDATION_REPORT,
}


class ResearchRecorder:
    """Writes one orchestrated run into a Module 022 archive.

    Example:
        >>> from aqrp.experiments.tracker import ExperimentTracker
        >>> recorder = ResearchRecorder(ExperimentTracker())
        >>> recorder.tracker is not None
        True
    """

    __slots__ = ("_tracker",)

    def __init__(self, tracker: ExperimentTracker) -> None:
        """Build a recorder over a tracker.

        Args:
            tracker: The Module 022 tracker to record into.
        """
        self._tracker = tracker

    @property
    def tracker(self) -> ExperimentTracker:
        """Return the tracker this recorder writes to."""
        return self._tracker

    def specification(self, plan: ResearchPlan, result: ResearchResult) -> ExperimentSpec:
        """Return the Module 022 specification for a plan.

        Args:
            plan: The plan that was executed.
            result: The result, for the module versions and the manifest it carries.

        Returns:
            The specification, with all ten configuration sections filled from the
            plan's declarations and the orchestration configuration recorded under
            ``metadata`` so that a reader of the archive can see the graph, the
            budget, the policy and the stopping rules without the plan in hand.
        """
        configuration = dict(plan.configuration)
        return ExperimentSpec(
            objective=plan.objective.question,
            hypothesis=plan.objective.hypothesis,
            dataset_id=plan.dataset_id,
            dataset_version=plan.dataset_version,
            validation=dict(configuration.get("validation", {})),
            strategy_id=str(configuration.get("strategy", {}).get("id", ""))
            if isinstance(configuration.get("strategy"), dict)
            else "",
            strategy_fingerprint=str(configuration.get("strategy", {}).get("fingerprint", ""))
            if isinstance(configuration.get("strategy"), dict)
            else "",
            parameters=dict(configuration.get("parameters", {})),
            execution=dict(configuration.get("execution", {})),
            portfolio=dict(configuration.get("portfolio", {})),
            statistics=dict(configuration.get("statistics", {})),
            robustness=dict(configuration.get("robustness", {})),
            optimization=dict(configuration.get("optimization", {})),
            seed=plan.seeds.root_seed,
            code_version=CodeVersion(),
            environment=EnvironmentFingerprint.capture(
                dependencies=dict(result.run.module_versions)
            ),
            metadata={
                "orchestration": {
                    "artifact_requirements": list(plan.artifact_requirements),
                    "branches": [branch.identity_payload() for branch in plan.branches],
                    "budget": plan.budget.describe(),
                    "engine_version": ORCHESTRATION_ENGINE_VERSION,
                    "manifest": result.manifest.describe(),
                    "plan_id": plan.plan_id,
                    "plan_version": plan.plan_version,
                    "policy": plan.policy.describe(),
                    "steps": [step.identity_payload() for step in plan.steps],
                    "stopping": plan.stopping.describe(),
                    "success_criteria": list(plan.objective.success_criteria),
                },
                "note": (
                    "Module 023 orchestrates research; it does not discover research. "
                    "Any selection recorded here was made by Module 021."
                ),
            },
            tags=plan.tags,
        )

    def record(self, plan: ResearchPlan, result: ResearchResult) -> str:
        """Write a finished run into the archive and return the record identifier.

        Args:
            plan: The plan that was executed.
            result: The complete result.

        Returns:
            The ``rc-`` identifier of the ledger entry.

        Raises:
            ExperimentSpecError: If the plan cannot be turned into a specification.
            LifecycleTransitionError: If the archive refuses the ending, which would
                mean the run's own state machine and Module 022's disagree.
        """
        spec = self.specification(plan, result)
        record_run = self._tracker.create_run(
            spec,
            attempt=result.run.attempt,
            input_artifact_ids=result.run.input_artifact_ids,
            metadata={
                "research_run_id": result.run.run_id,
                "research_state": result.state.value,
                "termination": result.termination.value if result.termination else "",
            },
        )
        self._tracker.start_run(
            record_run.run_id,
            actor=Actor(kind=ActorKind.MODULE, name="aqrp.research", detail="Module 023"),
        )
        by_artifact = self._record_stages(record_run.run_id, result)
        self._record_lineage(record_run.run_id, result, by_artifact)
        self._record_notes(record_run.run_id, plan, result)
        self._tracker.record_metrics(record_run.run_id, _run_metrics(result))
        for warning in result.warnings:
            self._tracker.record_warning(record_run.run_id, warning)
        return self._close(record_run.run_id, result).record_id

    def _record_stages(self, run_id: str, result: ResearchResult) -> dict[str, str]:
        """Record every stage and its outputs.

        Args:
            run_id: The archive's run identifier.
            result: The research result.

        Returns:
            A mapping of this module's artefact identity to the archive's, so that
            the lineage edges can be written in the archive's own vocabulary.
        """
        mapping: dict[str, str] = {}
        for stage in result.stages:
            self._tracker.record_artifact(
                run_id,
                artifact_type=ArtifactType.CONFIGURATION_SNAPSHOT,
                content=stage.describe(),
                producer_module="aqrp.research",
                producer_version=ORCHESTRATION_ENGINE_VERSION,
                role="",
                reason=DerivationReason.PRODUCED,
                metadata={"stage": stage.step, "state": stage.state.value},
            )
            for artifact in stage.artifacts:
                recorded = self._tracker.record_artifact(
                    run_id,
                    artifact_type=ARTIFACT_TYPES.get(artifact.kind, ArtifactType.GENERIC),
                    content=dict(artifact.payload),
                    producer_module=artifact.module or "aqrp.research",
                    producer_version=artifact.module_version or ORCHESTRATION_ENGINE_VERSION,
                    reason=_reason_for(stage),
                    metadata={
                        "output_key": artifact.key,
                        "research_artifact_id": artifact.artifact_id,
                        "stage": stage.step,
                    },
                )
                mapping[artifact.artifact_id] = recorded.artifact_id
        return mapping

    def _record_lineage(
        self, run_id: str, result: ResearchResult, mapping: Mapping[str, str]
    ) -> None:
        """Record the derivation edges between recorded artefacts.

        Args:
            run_id: The archive's run identifier.
            result: The research result.
            mapping: This module's artefact identities mapped onto the archive's.

        Note:
            Only artefact-to-artefact edges are projected. This module's lineage runs
            artefact → stage → artefact; the archive's runs record → record, and a
            stage is not a record there. Composing the two hops preserves exactly the
            relation an audit asks about - which output came from which input - and
            invents no edge that was not exercised.
        """
        produced_by_stage: dict[str, list[str]] = {}
        consumed_by_stage: dict[str, list[str]] = {}
        for edge in result.lineage.edges:
            bucket = produced_by_stage if edge.detail == "produced" else consumed_by_stage
            key = edge.source if edge.detail == "produced" else edge.target
            identity = edge.target if edge.detail == "produced" else edge.source
            bucket.setdefault(key, []).append(identity)
        for stage_id, outputs in produced_by_stage.items():
            for parent in consumed_by_stage.get(stage_id, ()):
                for child in outputs:
                    recorded_parent = mapping.get(parent)
                    recorded_child = mapping.get(child)
                    if recorded_parent and recorded_child:
                        self._tracker.record_lineage(
                            recorded_parent,
                            recorded_child,
                            reason=DerivationReason.DERIVED,
                            detail=f"research run {result.run.run_id}",
                        )
        for orphan in result.lineage.orphans():  # pragma: no cover - refused upstream
            self._tracker.record_warning(
                run_id, f"artefact {orphan} was consumed with no recorded origin"
            )

    def _record_notes(self, run_id: str, plan: ResearchPlan, result: ResearchResult) -> None:
        """Record the plan's stated hypothesis, criteria and limitations.

        Args:
            run_id: The archive's run identifier.
            plan: The plan.
            result: The result.
        """
        if plan.objective.hypothesis:
            self._tracker.record_note(
                note_type=NoteType.HYPOTHESIS,
                subject_id=run_id,
                body=plan.objective.hypothesis,
                author="aqrp.research",
                run_id=run_id,
            )
        for ordinal, criterion in enumerate(plan.objective.success_criteria, start=1):
            self._tracker.record_note(
                note_type=NoteType.OBSERVATION,
                subject_id=run_id,
                body=(
                    f"stated success criterion, recorded before the work and evaluated "
                    f"by nothing in Module 023: {criterion}"
                ),
                author="aqrp.research",
                sequence=ordinal,
                run_id=run_id,
            )
        if result.reproducibility is not None and not result.reproducibility.is_exact:
            self._tracker.record_note(
                note_type=NoteType.LIMITATION,
                subject_id=run_id,
                body=(
                    f"reproducibility is {result.reproducibility.level.value}; missing: "
                    f"{', '.join(result.reproducibility.missing) or 'nothing named'}"
                ),
                author="aqrp.research",
                run_id=run_id,
            )
        for ordinal, step in enumerate(sorted(result.external_selections), start=1):
            self._tracker.record_note(
                note_type=NoteType.DECISION,
                subject_id=run_id,
                body=(
                    f"stage {step!r} carried a selection made by Module 021; it is "
                    "preserved exactly and was not produced, re-ordered or re-scored "
                    "by Module 023"
                ),
                author="aqrp.research",
                sequence=ordinal,
                run_id=run_id,
            )

    def _close(self, run_id: str, result: ResearchResult) -> ResearchRecord:
        """End the archive's run in the state this run actually reached.

        Args:
            run_id: The archive's run identifier.
            result: The result.

        Returns:
            The Module 022 research record.

        Raises:
            LifecycleTransitionError: If the archive refuses the ending.
        """
        state = RUN_STATES[result.state]
        reason = _closing_reason(result)
        if state is RunState.COMPLETED:
            return self._tracker.complete_run(run_id)
        if state is RunState.FAILED:
            return self._tracker.fail_run(run_id, reason)
        if state is RunState.CANCELLED:
            return self._tracker.cancel_run(run_id, reason)
        return self._tracker.partial_run(run_id, reason)

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"ResearchRecorder({self._tracker!r})"


def record_research_run(
    tracker: ExperimentTracker, plan: ResearchPlan, result: ResearchResult
) -> str:
    """Write one orchestrated run into an archive.

    Args:
        tracker: The Module 022 tracker.
        plan: The plan that was executed.
        result: The complete result.

    Returns:
        The ``rc-`` identifier of the ledger entry.

    Example:
        >>> from aqrp.experiments.tracker import ExperimentTracker
        >>> from aqrp.research.context import ResearchContext, StageOutcome
        >>> from aqrp.research.enums import StageKind
        >>> from aqrp.research.handlers import StageRegistry
        >>> from aqrp.research.objective import ResearchObjective
        >>> from aqrp.research.orchestrator import ResearchOrchestrator
        >>> from aqrp.research.plan import ResearchPlan
        >>> from aqrp.research.stage import StageSpec
        >>> from aqrp.research.step import ResearchStep
        >>> registry = StageRegistry({"noop": lambda ctx: StageOutcome()})
        >>> plan = ResearchPlan(
        ...     objective=ResearchObjective(question="does it record?"),
        ...     steps=(
        ...         ResearchStep(
        ...             name="a", stage=StageSpec(kind=StageKind.CUSTOM, operation="noop")
        ...         ),
        ...     ),
        ... )
        >>> outcome = ResearchOrchestrator(registry=registry).run(plan, ResearchContext())
        >>> record_research_run(ExperimentTracker(), plan, outcome).startswith("rc-")
        True
    """
    return ResearchRecorder(tracker).record(plan, result)


def _reason_for(stage: StageResult) -> DerivationReason:
    """Return why an artefact descends from the stage that produced it.

    Args:
        stage: The stage result.

    Returns:
        The Module 022 derivation reason matching the stage's kind. A mechanical
        mapping from a closed vocabulary onto a closed vocabulary; nothing is inferred
        from what the stage produced.
    """
    from aqrp.research.enums import StageKind  # noqa: PLC0415 - avoids a load-time cycle

    return {
        StageKind.VALIDATION: DerivationReason.VALIDATED,
        StageKind.STATISTICS: DerivationReason.MEASURED,
        StageKind.ROBUSTNESS: DerivationReason.PERTURBED,
        StageKind.OPTIMIZATION: DerivationReason.SEARCHED,
    }.get(stage.kind, DerivationReason.PRODUCED)


def _run_metrics(result: ResearchResult) -> dict[str, float]:
    """Return the run-level counters recorded on the archive's run.

    Args:
        result: The result.

    Returns:
        Counts of work and of stage outcomes. Deliberately only counts: no metric a
        stage measured is promoted to the run level, because a number lifted out of
        the conventions it was measured under is a number that invites the wrong
        comparison.
    """
    summary = result.summary
    return {
        "stages_cancelled": float(summary.cancelled),
        "stages_completed": float(summary.completed),
        "stages_failed": float(summary.failed),
        "stages_skipped": float(summary.skipped),
        "stages_total": float(summary.total),
        "work_artifacts": float(result.budget.artifacts),
        "work_backtests": float(result.budget.backtests),
        "work_candidates": float(result.budget.candidates),
        "work_retries": float(result.budget.retries),
    }


def _closing_reason(result: ResearchResult) -> str:
    """Return the sentence recorded on the archive's closing transition.

    Args:
        result: The result.

    Returns:
        Why the run ended, in one line, always non-empty - Module 022 requires a
        reason for every ending but ``COMPLETED``, and an unexplained ending in a
        research archive is indistinguishable from a lost result.
    """
    termination = result.termination.value if result.termination else "unstated"
    detail = result.termination_detail
    parts = [f"terminated: {termination}"]
    if "budget_dimension" in detail:
        parts.append(f"budget dimension {detail['budget_dimension']}")
    if "stopping_condition" in detail:
        parts.append(f"plan condition {detail['stopping_condition']}")
    if "cancellation_reason" in detail:
        parts.append(str(detail["cancellation_reason"]))
    if result.failed_steps:
        parts.append(f"failed stage(s): {', '.join(result.failed_steps)}")
    if result.missing_requirements:
        parts.append(f"missing artefact(s): {', '.join(result.missing_requirements)}")
    return "; ".join(parts)
