"""The complete, immutable statement of one orchestrated study.

A :class:`ResearchPlan` is a document. It can be written by hand, built in Python,
serialised to canonical JSON, read back in another process a year later and
compared with another plan by comparing two identifiers. Nothing in it is a live
object, nothing in it is a callable, and nothing in it is filled in by this module.

**No implicit research configuration.** That is the rule the whole file exists to
enforce, and :data:`REQUIRED_SECTIONS` is how it is enforced rather than promised: a
stage of kind ``BACKTEST`` requires the plan to have declared an ``execution``
section, a ``STATISTICS`` stage requires a ``statistics`` section, an
``OPTIMIZATION`` stage requires an ``optimization`` section, and a plan that
contains such a stage without the section is refused before a single stage runs.
The orchestrator never supplies a default for any of them. A default it supplied
would be a research decision nobody wrote down, and the artefact it produced would
be indistinguishable from one produced under a configuration somebody chose.

**The optimisation section is the one this module is most careful about.** It is
the only route to Module 021, it is never created here, and it is refused unless the
plan declares it *and* declares at least one ``OPTIMIZATION`` stage to use it. A
plan with an optimisation section and no optimisation stage is refused too, because
a configuration that nothing consumes is either a mistake or a plan someone edited
to switch a search off without deleting its evidence.

**The plan holds no strategies and no parameter sets of its own.** It names them.
A ``strategy`` section says which strategy identifier, at which version, with which
parameter values - all supplied by the caller. There is no field in which a
parameter *range* could be written for this layer to expand, because expanding a
range is generating parameters, which is Module 021's job and is refused here by
:mod:`aqrp.research.guard`.

**Branches are alternatives the caller supplied.** Three declared branches run
three ways. There is no fourth, ever, and no field that could describe how to
derive one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

from aqrp.research.budget import ResearchBudget
from aqrp.research.enums import StageKind
from aqrp.research.errors import ResearchPlanError
from aqrp.research.identity import (
    PLAN_SCHEMA_VERSION,
    SUPPORTED_SCHEMA_VERSIONS,
    canonical_payload,
    plan_version_identity,
)
from aqrp.research.objective import ResearchObjective
from aqrp.research.policy import ResearchPolicy
from aqrp.research.seeds import SeedPolicy
from aqrp.research.step import BranchSpec, ResearchStep
from aqrp.research.stopping import StoppingSpec

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["CONFIGURATION_SECTIONS", "REQUIRED_SECTIONS", "ResearchPlan"]

#: Every configuration section a plan may declare, in the order the reference
#: pipeline consumes them. A closed set: a plan carrying a section this list does
#: not name is refused, because an unrecognised section is either a typo that would
#: silently be ignored or a configuration the orchestrator would never hand to
#: anything.
CONFIGURATION_SECTIONS: Final[tuple[str, ...]] = (
    "dataset",
    "validation",
    "strategy",
    "parameters",
    "execution",
    "portfolio",
    "statistics",
    "robustness",
    "optimization",
    "record",
)

#: Which configuration section each stage kind requires the plan to have declared.
#: This is the machine-readable form of "no implicit research configuration": the
#: mapping is consulted by :meth:`ResearchPlan.check_declarations`, and a stage
#: whose section is missing stops the plan before anything runs.
#:
#: ``STRATEGY`` requires two sections rather than one. A strategy without its
#: parameters is only half a declaration, and the half that is missing is the half
#: a search would otherwise be invited to fill in.
REQUIRED_SECTIONS: Final[Mapping[StageKind, tuple[str, ...]]] = {
    StageKind.DATASET: ("dataset",),
    StageKind.VALIDATION: ("validation",),
    StageKind.STRATEGY: ("strategy", "parameters"),
    StageKind.BACKTEST: ("execution",),
    StageKind.EXECUTION: ("execution",),
    StageKind.PORTFOLIO: ("portfolio",),
    StageKind.STATISTICS: ("statistics",),
    StageKind.ROBUSTNESS: ("robustness",),
    StageKind.OPTIMIZATION: ("optimization",),
    StageKind.RECORD: (),
    StageKind.CUSTOM: (),
}


@dataclass(frozen=True, slots=True, kw_only=True)
class ResearchPlan:
    """One study, stated in full, before any of it runs.

    Attributes:
        objective: What the study is trying to find out.
        steps: The nodes of the graph, in the plan author's declared order. The
            order is a rendering convenience only: execution order comes from
            :class:`~aqrp.research.graph.StageGraph`, which derives it from the
            dependencies.
        configuration: The declared sections, by name. Every key must appear in
            :data:`CONFIGURATION_SECTIONS`.
        branches: The alternatives the caller supplied.
        budget: What the run may spend.
        policy: How the run behaves.
        seeds: Where randomness comes from.
        stopping: The plan's own stopping rules.
        artifact_requirements: The output keys the plan requires to exist when the
            run ends. A run that completed every stage but produced none of these
            is ``PARTIAL``, not ``COMPLETED`` - which is how a plan states "this
            study is not finished until the record exists".
        dataset_id: Which dataset, by its Module 017 identity. Carried at the top
            level as well as inside the ``dataset`` section because every layer
            above this one looks it up, and burying the study's substrate inside a
            free-form payload would make that a search.
        dataset_version: Which build of it. A rebuild that changed one bar changes
            every number downstream and changes nothing a reader would otherwise
            notice.
        revision: The revision ordinal. Bumped by :meth:`revise`.
        supersedes: The plan version this one replaces, if any.
        tags: Free-form labels. Outside every identity.
        metadata: Structured metadata. Outside every identity.
        schema_version: The document shape.

    Raises:
        ResearchPlanError: If the plan declares no steps, repeats a step name,
            names an unknown configuration section, declares an unknown schema
            version, has a negative revision, declares a branch twice, or has a
            step on a branch that does not exist.

    Example:
        >>> from aqrp.research.stage import StageSpec
        >>> plan = ResearchPlan(
        ...     objective=ResearchObjective(question="does the cross survive costs?"),
        ...     configuration={"execution": {"commission": 0.0002}},
        ...     steps=(
        ...         ResearchStep(
        ...             name="run",
        ...             stage=StageSpec(
        ...                 kind=StageKind.BACKTEST,
        ...                 operation="backtest.run",
        ...                 outputs=("backtest",),
        ...             ),
        ...         ),
        ...     ),
        ... )
        >>> plan.plan_id.startswith("rp-")
        True
        >>> plan.plan_version.startswith("pv-")
        True
        >>> plan.plan_version == plan.tagged("reviewed").plan_version
        True
    """

    objective: ResearchObjective
    steps: tuple[ResearchStep, ...] = ()
    configuration: Mapping[str, Any] = field(default_factory=dict)
    branches: tuple[BranchSpec, ...] = ()
    budget: ResearchBudget = field(default_factory=ResearchBudget)
    policy: ResearchPolicy = field(default_factory=ResearchPolicy)
    seeds: SeedPolicy = field(default_factory=SeedPolicy)
    stopping: StoppingSpec = field(default_factory=StoppingSpec)
    artifact_requirements: tuple[str, ...] = ()
    dataset_id: str = ""
    dataset_version: str = ""
    revision: int = 1
    supersedes: str = ""
    tags: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)
    schema_version: str = PLAN_SCHEMA_VERSION

    def __post_init__(self) -> None:
        """Validate the document where it is built.

        The checks here are the ones about the plan *as a document*: names, sections,
        schema, branches. The checks about the plan as a *graph* - cycles, unknown
        dependencies, unproduced inputs - belong to
        :class:`~aqrp.research.graph.StageGraph`, and the checks about what a stage
        kind requires belong to :meth:`check_declarations`, because both need to be
        runnable on their own from the CLI.

        Raises:
            ResearchPlanError: If the document is malformed.
        """
        if not self.steps:
            message = "a research plan must declare at least one step"
            raise ResearchPlanError(message, context={"field": "steps"})
        names = [step.name for step in self.steps]
        duplicates = sorted({name for name in names if names.count(name) > 1})
        if duplicates:
            message = "a research plan names each step once"
            raise ResearchPlanError(message, context={"field": "steps", "duplicates": duplicates})
        unknown = sorted(set(self.configuration) - set(CONFIGURATION_SECTIONS))
        if unknown:
            message = "a research plan declares only known configuration sections"
            raise ResearchPlanError(
                message,
                context={
                    "unknown": unknown,
                    "known": list(CONFIGURATION_SECTIONS),
                },
            )
        if self.schema_version not in SUPPORTED_SCHEMA_VERSIONS:
            message = "this build does not know that plan schema version"
            raise ResearchPlanError(
                message,
                context={
                    "schema_version": self.schema_version,
                    "supported": list(SUPPORTED_SCHEMA_VERSIONS),
                },
            )
        if self.revision < 1:
            message = "a plan revision starts at 1"
            raise ResearchPlanError(message, context={"field": "revision", "value": self.revision})
        self._check_branches()
        for section, payload in self.configuration.items():
            canonical_payload(payload, field=f"configuration[{section}]")
        canonical_payload(dict(self.metadata), field="metadata")

    def _check_branches(self) -> None:
        """Validate the declared alternatives.

        Raises:
            ResearchPlanError: If a branch identifier is repeated, if a step names a
                branch the plan did not declare, or if a branch names a parent step
                that does not exist.
        """
        declared = [branch.branch_id for branch in self.branches]
        repeated = sorted({item for item in declared if declared.count(item) > 1})
        if repeated:
            message = "a research plan declares each branch once"
            raise ResearchPlanError(message, context={"duplicates": repeated})
        known_steps = {step.name for step in self.steps}
        for branch in self.branches:
            if branch.parent_step and branch.parent_step not in known_steps:
                message = "a branch names a parent step the plan does not declare"
                raise ResearchPlanError(
                    message, context={"branch": branch.branch_id, "parent": branch.parent_step}
                )
        for step in self.steps:
            if step.branch_id and step.branch_id not in declared:
                message = "a step names a branch the plan does not declare"
                raise ResearchPlanError(
                    message, context={"step": step.name, "branch": step.branch_id}
                )

    # -- identity ---------------------------------------------------------

    @property
    def plan_id(self) -> str:
        """Return the identifier of the research question.

        Returns:
            The ``rp-`` identifier. Every version and every run of this question
            shares it.
        """
        return self.objective.plan_id

    @property
    def plan_version(self) -> str:
        """Return the identifier of this exact specification.

        Returns:
            The ``pv-`` identifier, over the objective, every configuration section,
            every step, the branches, the budget, the identity-bearing half of the
            policy, the seeds, the stopping conditions, the artefact requirements,
            the revision and the version superseded. Tags and metadata are excluded,
            as are the execution mode and the worker width - a study run four-wide
            is the same study.
        """
        return plan_version_identity(
            plan_id=self.plan_id,
            configuration={
                "dataset_id": self.dataset_id,
                "dataset_version": self.dataset_version,
                "objective": self.objective.identity_payload(),
                "sections": dict(sorted(self.configuration.items())),
            },
            steps=[step.identity_payload() for step in self.steps],
            branches=[branch.identity_payload() for branch in self.branches],
            budget=self.budget.describe()["limits"],
            policy=self.policy.identity_payload(),
            seeds=self.seeds.describe(),
            stopping=self.stopping.identity_payload(),
            artifact_requirements=self.artifact_requirements,
            revision=self.revision,
            supersedes=self.supersedes,
            schema_version=self.schema_version,
        )

    def fingerprint(self) -> str:
        """Return the plan's fingerprint.

        Returns:
            The plan version, which *is* the fingerprint. Present as a method
            because every other fingerprintable value in the platform offers one,
            and a caller writing generic code should not have to know which name
            this type uses.
        """
        return self.plan_version

    # -- lookups ----------------------------------------------------------

    @property
    def step_names(self) -> tuple[str, ...]:
        """Return every declared step name, in declared order."""
        return tuple(step.name for step in self.steps)

    def step(self, name: str) -> ResearchStep:
        """Return one step by name.

        Args:
            name: The declared name.

        Returns:
            The step.

        Raises:
            ResearchPlanError: If the plan declares no such step.
        """
        for candidate in self.steps:
            if candidate.name == name:
                return candidate
        message = "the plan declares no step with that name"
        raise ResearchPlanError(message, context={"step": name, "declared": list(self.step_names)})

    def branch(self, branch_id: str) -> BranchSpec:
        """Return one branch by identifier.

        Args:
            branch_id: The declared identifier.

        Returns:
            The branch.

        Raises:
            ResearchPlanError: If the plan declares no such branch.
        """
        for candidate in self.branches:
            if candidate.branch_id == branch_id:
                return candidate
        message = "the plan declares no branch with that identifier"
        raise ResearchPlanError(message, context={"branch": branch_id})

    def steps_of_kind(self, kind: StageKind) -> tuple[ResearchStep, ...]:
        """Return every step of one kind, in declared order.

        Args:
            kind: The stage kind.

        Returns:
            The steps.
        """
        return tuple(step for step in self.steps if step.stage.kind is kind)

    def section(self, name: str) -> Mapping[str, Any]:
        """Return one declared configuration section.

        Args:
            name: The section's name.

        Returns:
            The section.

        Raises:
            ResearchPlanError: If the plan did not declare it. Refusal rather than
                an empty mapping: a stage handed a silently empty configuration
                would run under whatever its module's own defaults happen to be,
                which is exactly the implicit research configuration this plan
                exists to rule out.
        """
        if name not in self.configuration:
            message = "the plan did not declare that configuration section"
            raise ResearchPlanError(
                message, context={"section": name, "declared": sorted(self.configuration)}
            )
        payload = self.configuration[name]
        return dict(payload) if isinstance(payload, dict) else {"value": payload}

    @property
    def declares_optimization(self) -> bool:
        """Return whether this plan explicitly asks for a Module 021 search.

        Returns:
            ``True`` only when the plan declares both an ``optimization``
            configuration section and at least one ``OPTIMIZATION`` stage. Both
            halves are required: a section with no stage is a search somebody
            switched off without removing, and a stage with no section is a search
            with no declared space, which this module would have to invent.
        """
        return bool(self.configuration.get("optimization")) and bool(
            self.steps_of_kind(StageKind.OPTIMIZATION)
        )

    # -- checks -----------------------------------------------------------

    def check_declarations(self) -> None:
        """Refuse a plan whose stages need configuration it never declared.

        The machine-readable form of "no implicit research configuration". Consults
        :data:`REQUIRED_SECTIONS`, which is data rather than logic so that adding a
        stage kind is an edit to a table.

        Raises:
            ResearchPlanError: If a stage requires a section the plan omitted, if
                the plan declares an optimisation section with no optimisation stage
                to consume it, or if a stopping condition reads a step that does not
                exist.
        """
        missing: dict[str, list[str]] = {}
        for step in self.steps:
            for section in REQUIRED_SECTIONS[step.stage.kind]:
                if section not in self.configuration:
                    missing.setdefault(section, []).append(step.name)
        if missing:
            message = (
                "a stage requires a configuration section the plan never declared; "
                "this module supplies no default for any of them"
            )
            raise ResearchPlanError(
                message,
                context={"missing": {key: sorted(value) for key, value in sorted(missing.items())}},
            )
        if self.configuration.get("optimization") and not self.steps_of_kind(
            StageKind.OPTIMIZATION
        ):
            message = (
                "the plan declares an optimisation configuration but no optimisation "
                "stage to consume it; Module 021 is never invoked implicitly"
            )
            raise ResearchPlanError(message, context={"section": "optimization"})
        unknown = sorted(set(self.stopping.referenced_steps) - set(self.step_names))
        if unknown:
            message = "a stopping condition reads a step the plan does not declare"
            raise ResearchPlanError(message, context={"steps": unknown})

    # -- derivation -------------------------------------------------------

    def revise(self, **changes: Any) -> ResearchPlan:
        """Return a new version of this plan.

        The only way to change a plan. A revision names the version it supersedes
        and leaves the original exactly as it was, so a study that was re-specified
        halfway through has both specifications in the archive rather than one that
        appears to have been right all along.

        Args:
            **changes: Fields to change.

        Returns:
            The new plan, with ``revision`` bumped and ``supersedes`` set to this
            plan's version.

        Raises:
            ResearchPlanError: If the result is not a valid plan.
        """
        current = self.to_values()
        current.update(changes)
        current["revision"] = self.revision + 1
        current["supersedes"] = self.plan_version
        return ResearchPlan(**current)

    def tagged(self, *tags: str) -> ResearchPlan:
        """Return a copy carrying additional labels.

        Args:
            *tags: The labels.

        Returns:
            A new plan with the same identity: tags are outside every digest, so
            labelling a plan does not create a second one.
        """
        current = self.to_values()
        current["tags"] = (*self.tags, *(tag for tag in tags if tag not in self.tags))
        return ResearchPlan(**current)

    def to_values(self) -> dict[str, Any]:
        """Return this plan's fields as a keyword mapping.

        Returns:
            Every constructor argument. Used by :meth:`revise` and :meth:`tagged`,
            and exposed because a caller building a variant of a plan should not
            have to enumerate eighteen fields.
        """
        return {
            "artifact_requirements": self.artifact_requirements,
            "branches": self.branches,
            "budget": self.budget,
            "configuration": self.configuration,
            "dataset_id": self.dataset_id,
            "dataset_version": self.dataset_version,
            "metadata": self.metadata,
            "objective": self.objective,
            "policy": self.policy,
            "revision": self.revision,
            "schema_version": self.schema_version,
            "seeds": self.seeds,
            "steps": self.steps,
            "stopping": self.stopping,
            "supersedes": self.supersedes,
            "tags": self.tags,
        }

    # -- serialisation ----------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        """Return the full serialisable document.

        Returns:
            Everything needed to reconstruct the plan, plus the two identifiers it
            derives so that a stored document can be checked against the code that
            reads it.
        """
        return {
            "artifact_requirements": list(self.artifact_requirements),
            "branches": [branch.identity_payload() for branch in self.branches],
            "budget": self.budget.describe()["limits"],
            "configuration": dict(sorted(self.configuration.items())),
            "dataset_id": self.dataset_id,
            "dataset_version": self.dataset_version,
            "metadata": dict(self.metadata),
            "objective": self.objective.identity_payload(),
            "plan_id": self.plan_id,
            "plan_version": self.plan_version,
            "policy": self.policy.describe(),
            "revision": self.revision,
            "schema_version": self.schema_version,
            "seeds": self.seeds.describe(),
            "steps": [step.to_dict() for step in self.steps],
            "stopping": {
                "conditions": self.stopping.identity_payload(),
                "max_iterations": self.stopping.max_iterations,
            },
            "supersedes": self.supersedes,
            "tags": list(self.tags),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ResearchPlan:
        """Rebuild a plan from its document.

        Args:
            payload: A document produced by :meth:`to_dict`.

        Returns:
            The plan.

        Raises:
            ResearchPlanError: If the document is malformed, or if the identifiers
                it carries do not match the ones the reconstructed plan derives -
                which means the document was edited after it was written.
        """
        from aqrp.research.enums import (  # noqa: PLC0415 - avoids an import cycle at module load
            BudgetExhaustionPolicy,
            CancellationScope,
            ExecutionMode,
            FailurePolicy,
        )
        from aqrp.research.stopping import Comparison, PlanCondition  # noqa: PLC0415

        try:
            policy_payload = dict(payload.get("policy", {}))
            seeds_payload = dict(payload.get("seeds", {}))
            stopping_payload = dict(payload.get("stopping", {}))
            objective_payload = dict(payload["objective"])
            plan = cls(
                objective=ResearchObjective(
                    question=str(objective_payload["question"]),
                    hypothesis=str(objective_payload.get("hypothesis", "")),
                    rationale=str(objective_payload.get("rationale", "")),
                    success_criteria=tuple(
                        str(item) for item in objective_payload.get("success_criteria", ())
                    ),
                ),
                steps=tuple(ResearchStep.from_dict(item) for item in payload["steps"]),
                configuration=dict(payload.get("configuration", {})),
                branches=tuple(
                    BranchSpec(
                        branch_id=str(item["branch_id"]),
                        parent_step=str(item.get("parent_step", "")),
                        inputs=dict(item.get("inputs", {})),
                        description=str(item.get("description", "")),
                    )
                    for item in payload.get("branches", ())
                ),
                budget=ResearchBudget(**dict(payload.get("budget", {}))),
                policy=ResearchPolicy(
                    failure_policy=FailurePolicy(
                        policy_payload.get("failure_policy", FailurePolicy.FAIL_FAST.value)
                    ),
                    execution_mode=ExecutionMode(
                        policy_payload.get("execution_mode", ExecutionMode.SEQUENTIAL.value)
                    ),
                    max_workers=int(policy_payload.get("max_workers", 1)),
                    max_retries_per_stage=int(policy_payload.get("max_retries_per_stage", 0)),
                    budget_exhaustion=BudgetExhaustionPolicy(
                        policy_payload.get("budget_exhaustion", BudgetExhaustionPolicy.DRAIN.value)
                    ),
                    cancellation_scope=CancellationScope(
                        policy_payload.get(
                            "cancellation_scope", CancellationScope.PENDING_ONLY.value
                        )
                    ),
                    reuse_completed_stages=bool(policy_payload.get("reuse_completed_stages", True)),
                    allow_unseeded_randomness=bool(
                        policy_payload.get("allow_unseeded_randomness", False)
                    ),
                    max_iterations=(
                        None
                        if policy_payload.get("max_iterations") is None
                        else int(policy_payload["max_iterations"])
                    ),
                ),
                seeds=SeedPolicy(
                    root_seed=(
                        None
                        if seeds_payload.get("root_seed") is None
                        else int(seeds_payload["root_seed"])
                    ),
                    overrides={
                        str(key): int(value)
                        for key, value in dict(seeds_payload.get("overrides", {})).items()
                    },
                    allow_unseeded=bool(seeds_payload.get("allow_unseeded", False)),
                ),
                stopping=StoppingSpec(
                    conditions=tuple(
                        PlanCondition(
                            name=str(item["name"]),
                            step=str(item["step"]),
                            metric=str(item["metric"]),
                            comparison=Comparison(item["comparison"]),
                            value=float(item["value"]),
                            rationale=str(item.get("rationale", "")),
                        )
                        for item in stopping_payload.get("conditions", ())
                    ),
                    max_iterations=(
                        None
                        if stopping_payload.get("max_iterations") is None
                        else int(stopping_payload["max_iterations"])
                    ),
                ),
                artifact_requirements=tuple(
                    str(item) for item in payload.get("artifact_requirements", ())
                ),
                dataset_id=str(payload.get("dataset_id", "")),
                dataset_version=str(payload.get("dataset_version", "")),
                revision=int(payload.get("revision", 1)),
                supersedes=str(payload.get("supersedes", "")),
                tags=tuple(str(item) for item in payload.get("tags", ())),
                metadata=dict(payload.get("metadata", {})),
                schema_version=str(payload.get("schema_version", PLAN_SCHEMA_VERSION)),
            )
        except (KeyError, TypeError, ValueError) as error:
            message = "plan document is malformed"
            raise ResearchPlanError(message, context={"detail": str(error)}, cause=error) from error
        recorded = str(payload.get("plan_version", ""))
        if recorded and recorded != plan.plan_version:
            message = (
                "the plan document's recorded identity does not match the plan it "
                "describes; the document was edited after it was written"
            )
            raise ResearchPlanError(
                message, context={"recorded": recorded, "derived": plan.plan_version}
            )
        return plan

    def to_json(self, *, indent: int | None = 2) -> str:
        """Render the plan as JSON.

        Args:
            indent: Indentation, or ``None`` for the compact form.

        Returns:
            The document.
        """
        import json  # noqa: PLC0415 - keeps the import off the hot path

        return json.dumps(self.to_dict(), indent=indent, sort_keys=True, ensure_ascii=False)

    @classmethod
    def from_json(cls, text: str) -> ResearchPlan:
        """Rebuild a plan from JSON.

        Args:
            text: A document produced by :meth:`to_json`.

        Returns:
            The plan.

        Raises:
            ResearchPlanError: If the text is not JSON, or is not a valid plan.
        """
        import json  # noqa: PLC0415

        try:
            payload = json.loads(text)
        except ValueError as error:
            message = "plan document is not valid JSON"
            raise ResearchPlanError(message, context={"detail": str(error)}, cause=error) from error
        if not isinstance(payload, dict):
            message = "a plan document is a JSON object"
            raise ResearchPlanError(message, context={"type": type(payload).__name__})
        return cls.from_dict(payload)

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable summary.

        Returns:
            The identifiers, the objective, the counts and the declared policies -
            enough for an operator to see what a plan is without reading every step.
        """
        return {
            "artifact_requirements": list(self.artifact_requirements),
            "branches": [branch.describe() for branch in self.branches],
            "budget": self.budget.describe(),
            "configuration_sections": sorted(self.configuration),
            "dataset_id": self.dataset_id,
            "dataset_version": self.dataset_version,
            "declares_optimization": self.declares_optimization,
            "objective": self.objective.describe(),
            "plan_id": self.plan_id,
            "plan_version": self.plan_version,
            "policy": self.policy.describe(),
            "revision": self.revision,
            "schema_version": self.schema_version,
            "seeds": self.seeds.describe(),
            "step_count": len(self.steps),
            "steps": [step.describe() for step in self.steps],
            "stopping": self.stopping.describe(),
            "supersedes": self.supersedes,
            "tags": list(self.tags),
        }

    def lines(self) -> tuple[str, ...]:
        """Return the operator-readable rendering, one item per line."""
        rendered = [
            f"plan       {self.plan_id}",
            f"version    {self.plan_version}",
            f"revision   {self.revision}",
            *self.objective.lines()[:1],
            f"dataset    {self.dataset_id or '-'} @ {self.dataset_version or '-'}",
            f"sections   {', '.join(sorted(self.configuration)) or '-'}",
            str(self.budget),
            str(self.policy),
            str(self.seeds),
            str(self.stopping),
            f"steps      {len(self.steps)}",
        ]
        rendered.extend(f"  {step}" for step in self.steps)
        if self.branches:
            rendered.append(f"branches   {len(self.branches)}")
            rendered.extend(f"  {branch}" for branch in self.branches)
        return tuple(rendered)

    def __str__(self) -> str:
        """Render the plan as its identifiers and question."""
        return f"{self.plan_version} - {self.objective.question}"

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"ResearchPlan(version={self.plan_version!r}, steps={len(self.steps)})"
