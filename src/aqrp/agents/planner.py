"""Turning a hypothesis into a research plan the charter would allow.

This is the module's only seam into Module 023, and it is deliberately narrow:
:func:`design_plan` takes a hypothesis, a charter and a **caller-supplied
template**, and returns a :class:`~aqrp.research.ResearchPlan`. It runs
:func:`~aqrp.agents.guard.check_plan_honours_charter` before returning, so a plan
that asks for less than the charter declares never reaches the orchestrator.

**The agent invents no research configuration.** Module 023 supplies no default for
any section and refuses a plan missing one - and this module supplies no default
either. A :class:`PlanTemplate` is written by a person and carries the steps, the
dataset, the budget, the seed policy and every configuration section; the agent
fills in only the *conditions* the hypothesis names, into slots the template
declared.

That division is the whole point. An agent that could write its own ``validation``
section could write a weaker one, and an agent that could write its own ``strategy``
section would be generating strategies - which is Module 016's, and forbidden here
by name. What the agent contributes is *which question to ask*; what the template
contributes is *how this shop runs a study*.

**The validation requirements are typed, not parsed.** The template holds
:class:`~aqrp.agents.charter.ValidationRequirement` values and the planner writes
them into the plan's ``validation`` section. The charter check compares typed values
rather than reading them back out of a free-form mapping, because a comparison that
depends on parsing is a comparison that silently passes when the parse fails.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.agents.charter import ValidationRequirement
from aqrp.agents.errors import AgentError
from aqrp.agents.guard import check_plan_honours_charter
from aqrp.research import ResearchObjective, ResearchPlan

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from aqrp.agents.charter import AgentCharter
    from aqrp.agents.hypothesis import Hypothesis
    from aqrp.research import ResearchBudget, ResearchPolicy, ResearchStep, SeedPolicy

__all__ = ["PlanTemplate", "design_plan", "requirements_of"]


@dataclass(frozen=True, slots=True, kw_only=True)
class PlanTemplate:
    """How this shop runs a study, written by a person, reused for every hypothesis.

    Everything Module 023 needs and the agent must not invent: the steps, the
    dataset, every configuration section, the budget, the policy, the seeds and the
    stopping conditions.

    Attributes:
        steps: The stages to run, as Module 023 ``ResearchStep`` values.
        configuration: The configuration sections. **Every section a step needs must
            be here** - Module 023 refuses a plan missing one, and this module adds
            no default.
        validation_requirements: The gates this template asks for, as typed values.
            Written into the plan's ``validation`` section under ``requirements``
            and compared against the charter before the plan is returned.
        dataset_id: The dataset, as an opaque identifier.
        dataset_version: Its version.
        condition_slots: Which hypothesis conditions may be substituted, mapped to
            the ``section.key`` path they fill. A condition the hypothesis names
            that has no slot is **refused** rather than dropped: a study run without
            a condition somebody thought they had set is worse than a study that did
            not run.
        budget: The orchestration budget.
        policy: The research policy.
        seeds: The seed policy.
        stopping: Plan-declared stopping conditions.
        artifact_requirements: What the run must produce.
        tags: Tags for the plan.

    Raises:
        AgentError: If there are no steps, or no validation requirements. A template
            with no validation requirements would satisfy any charter vacuously,
            which is the one way this module's central check could be made to pass
            without meaning anything.

    Example:
        >>> from aqrp.agents.charter import ValidationRequirement
        >>> from aqrp.research import ResearchStep, StageSpec, StageKind
        >>> template = PlanTemplate(
        ...     steps=(
        ...         ResearchStep(
        ...             name="validate",
        ...             stage=StageSpec(
        ...                 kind=StageKind.VALIDATION,
        ...                 operation="validation.run",
        ...                 outputs=("report",),
        ...             ),
        ...         ),
        ...     ),
        ...     configuration={"validation": {"rules": ["no_lookahead"]}},
        ...     validation_requirements=(ValidationRequirement(key="validation.no_lookahead"),),
        ...     dataset_id="ds-1",
        ...     dataset_version="v1",
        ... )
        >>> len(template.steps)
        1
    """

    steps: Sequence[ResearchStep]
    configuration: Mapping[str, Any]
    validation_requirements: tuple[ValidationRequirement, ...]
    dataset_id: str
    dataset_version: str
    condition_slots: Mapping[str, str] = field(default_factory=dict)
    budget: ResearchBudget | None = None
    policy: ResearchPolicy | None = None
    seeds: SeedPolicy | None = None
    stopping: Any = None
    artifact_requirements: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Refuse a template that would satisfy any charter vacuously.

        Raises:
            AgentError: If there are no steps or no validation requirements.
        """
        if not self.steps:
            message = "a plan template needs at least one step"
            raise AgentError(message, context={"dataset_id": self.dataset_id})
        if not self.validation_requirements:
            message = "a plan template must declare its validation requirements"
            raise AgentError(
                message,
                context={
                    "dataset_id": self.dataset_id,
                    "why": (
                        "a template with none would satisfy any charter vacuously, "
                        "which is the one way the charter check passes without meaning "
                        "anything"
                    ),
                },
            )


def requirements_of(plan: ResearchPlan) -> tuple[ValidationRequirement, ...]:
    """Return the validation requirements a plan declares.

    Args:
        plan: The plan to read.

    Returns:
        The requirements from ``configuration["validation"]["requirements"]``, as
        typed values, or an empty tuple when the plan declares none.

        **An empty tuple is a real answer**, not a parse failure, and it is what
        makes :func:`~aqrp.agents.guard.check_plan_honours_charter` refuse a plan
        that declares nothing rather than pass it.

    Example:
        >>> from aqrp.research import ResearchObjective, ResearchPlan, ResearchStep
        >>> from aqrp.research import StageSpec, StageKind
        >>> plan = ResearchPlan(
        ...     objective=ResearchObjective(
        ...         question="q?", hypothesis="h", rationale="r", success_criteria=("c",)
        ...     ),
        ...     steps=(
        ...         ResearchStep(
        ...             name="v",
        ...             stage=StageSpec(
        ...                 kind=StageKind.VALIDATION,
        ...                 operation="validation.run",
        ...                 outputs=("r",),
        ...             ),
        ...         ),
        ...     ),
        ...     configuration={
        ...         "validation": {
        ...             "requirements": [
        ...                 {"key": "validation.no_lookahead", "minimum": None, "must_pass": True}
        ...             ]
        ...         }
        ...     },
        ...     dataset_id="ds-1",
        ...     dataset_version="v1",
        ... )
        >>> requirements_of(plan)[0].key
        'validation.no_lookahead'
    """
    section = plan.configuration.get("validation")
    if not isinstance(section, dict):
        return ()
    declared = section.get("requirements")
    if not isinstance(declared, (list, tuple)):
        return ()
    found: list[ValidationRequirement] = []
    for entry in declared:
        if not isinstance(entry, dict) or "key" not in entry:
            continue
        found.append(
            ValidationRequirement(
                key=str(entry["key"]),
                minimum=entry.get("minimum"),
                must_pass=bool(entry.get("must_pass", True)),
            )
        )
    return tuple(found)


def design_plan(
    *,
    hypothesis: Hypothesis,
    charter: AgentCharter,
    template: PlanTemplate,
) -> ResearchPlan:
    """Build a research plan for one hypothesis, refusing one that lowers the bar.

    Args:
        hypothesis: What is being asked.
        charter: The bar the agent operates under.
        template: How this shop runs a study.

    Returns:
        A :class:`~aqrp.research.ResearchPlan`, with the hypothesis's statement as
        the objective, the charter's success criterion written into
        ``success_criteria``, and the template's validation requirements written
        into the ``validation`` section.

    Raises:
        BarLoweredError: If the resulting plan asks for less validation than the
            charter declares. **Checked on the built plan, not on the template**,
            because the substitution step could in principle alter a section and a
            check that ran earlier would be checking something else.
        AgentError: If the hypothesis names a condition the template declared no
            slot for. Refused rather than dropped: a study that ran without a
            condition somebody thought they had set is worse than one that did not
            run.

    Example:
        >>> from aqrp.agents.charter import (
        ...     AgentCharter,
        ...     SuccessCriterion,
        ...     ValidationRequirement,
        ... )
        >>> from aqrp.agents.enums import HypothesisKind
        >>> from aqrp.agents.hypothesis import Hypothesis
        >>> from aqrp.research import ResearchStep, StageSpec, StageKind
        >>> charter = AgentCharter(
        ...     objective="o",
        ...     objective_key="k",
        ...     validation_requirements=(ValidationRequirement(key="validation.no_lookahead"),),
        ...     success_criterion=SuccessCriterion(
        ...         metric_key="statistics.sharpe", comparison=">=", threshold=0.5
        ...     ),
        ...     max_proposals=5,
        ...     max_attempts_per_hypothesis=1,
        ... )
        >>> template = PlanTemplate(
        ...     steps=(
        ...         ResearchStep(
        ...             name="validate",
        ...             stage=StageSpec(
        ...                 kind=StageKind.VALIDATION,
        ...                 operation="validation.run",
        ...                 outputs=("report",),
        ...             ),
        ...         ),
        ...     ),
        ...     configuration={"validation": {"rules": ["no_lookahead"]}},
        ...     validation_requirements=(ValidationRequirement(key="validation.no_lookahead"),),
        ...     dataset_id="ds-1",
        ...     dataset_version="v1",
        ... )
        >>> plan = design_plan(
        ...     hypothesis=Hypothesis(
        ...         kind=HypothesisKind.EFFECT_EXISTS,
        ...         statement="the gap effect survives costs",
        ...         metric_key="statistics.sharpe",
        ...     ),
        ...     charter=charter,
        ...     template=template,
        ... )
        >>> plan.plan_id.startswith("rp-")
        True
        >>> plan.objective.hypothesis
        'the gap effect survives costs'
    """
    configuration = _substitute(hypothesis=hypothesis, template=template)

    criterion = charter.success_criterion
    objective = ResearchObjective(
        question=charter.objective,
        hypothesis=hypothesis.statement,
        rationale=hypothesis.rationale or charter.objective,
        success_criteria=(f"{criterion.metric_key} {criterion.comparison} {criterion.threshold}",),
    )

    extras: dict[str, Any] = {}
    if template.budget is not None:
        extras["budget"] = template.budget
    if template.policy is not None:
        extras["policy"] = template.policy
    if template.seeds is not None:
        extras["seeds"] = template.seeds
    if template.stopping is not None:
        extras["stopping"] = template.stopping

    plan = ResearchPlan(
        objective=objective,
        steps=tuple(template.steps),
        configuration=configuration,
        dataset_id=template.dataset_id,
        dataset_version=template.dataset_version,
        artifact_requirements=template.artifact_requirements,
        tags=template.tags,
        metadata={
            "agent_hypothesis_id": hypothesis.hypothesis_id,
            "agent_charter_id": charter.charter_id,
            "agent_metric_key": hypothesis.metric_key,
        },
        **extras,
    )

    check_plan_honours_charter(
        plan_requirements=requirements_of(plan),
        charter=charter,
        subject=hypothesis.hypothesis_id,
    )
    return plan


def _substitute(*, hypothesis: Hypothesis, template: PlanTemplate) -> dict[str, Any]:
    """Return the template's configuration with the hypothesis's conditions filled in.

    Args:
        hypothesis: The hypothesis whose conditions are substituted.
        template: The template declaring the slots.

    Returns:
        A new configuration mapping. The template's own mapping is not modified, and
        the validation requirements are written in as typed payloads so
        :func:`requirements_of` reads back exactly what was declared.

    Raises:
        AgentError: If a condition names no declared slot, or a slot names a section
            the template does not carry.
    """
    configuration = {
        section: dict(values) if isinstance(values, dict) else values
        for section, values in template.configuration.items()
    }

    for name, value in hypothesis.conditions.items():
        slot = template.condition_slots.get(name)
        if slot is None:
            message = "the hypothesis names a condition the template declared no slot for"
            raise AgentError(
                message,
                context={
                    "condition": name,
                    "declared_slots": sorted(template.condition_slots),
                    "hypothesis_id": hypothesis.hypothesis_id,
                },
            )
        section, _, key = slot.partition(".")
        target = configuration.get(section)
        if not isinstance(target, dict):
            message = "a condition slot names a configuration section the template lacks"
            raise AgentError(
                message,
                context={"slot": slot, "section": section, "condition": name},
            )
        target[key or name] = value

    validation = configuration.setdefault("validation", {})
    if isinstance(validation, dict):
        validation["requirements"] = [
            requirement.as_payload() for requirement in template.validation_requirements
        ]
    return configuration
