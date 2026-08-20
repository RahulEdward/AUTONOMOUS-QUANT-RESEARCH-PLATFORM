"""Which plan, which stage, which run - derived from content alone.

Every identifier in this module is a digest of the thing it names. Nothing else
goes in: not the clock, not a random token, not the process, not the machine, not
the number of threads the run happened to use, and not the order in which results
came back. Two people executing the same plan on two continents in two years derive
the same identifiers, and that is the property the whole orchestration layer rests
on - without it, "is this the run we published?" is unanswerable.

**Five registers, each answering a question somebody actually asks.**

``ResearchPlanId`` - "which study?" The objective and the hypothesis alone.
Deliberately coarse: every plan written to answer one question shares it, which is
what makes "show me everything we tried on this" a lookup rather than a search.
Prefix ``rp-``.

``ResearchPlanVersion`` - "which specification of it?" The question, every
configuration section the plan declared, every step in canonical order, the
branches, the budget, the policy, the seeds, the stopping conditions, the artefact
requirements and the schema version. Change any of them and you have a new version,
never an edited one. Prefix ``pv-``.

``ResearchStepId`` - "which node?" The step's declared name, its kind, its
operation, its configuration, its declared inputs and outputs, its dependencies and
its branch. Derived from the step and never from its position in a list, so
reordering a plan's steps without changing the graph changes no step identity.
Prefix ``rs-``.

``ResearchRunId`` - "which execution?" The plan version, the attempt ordinal the
caller declared, the identifiers of the input artefacts the run was given, and the
resolved module versions. Two executions of an identical plan are distinguished by
the attempt and by nothing else - a caller who wants two runs must say so, rather
than getting two because the clock moved. Prefix ``rr-``.

``StageId`` - "which piece of work?" The run, the step, the attempt within the
step, and the identities of the upstream outputs the stage consumed. This is the
identity a checkpoint compares against when deciding whether a completed stage may
be reused: a stage whose upstream outputs changed has a different identity and is
therefore a different stage, which is what stops a resume from stitching together
halves of two different studies. Prefix ``sg-``.

**Time is metadata everywhere and identity nowhere.** Results carry timestamps and
durations because a reader wants to know a study is four months old and took nine
hours. No timestamp and no duration reaches a digest, so every identifier can be
computed before the work exists - which is exactly when a caller needs it, to ask
whether the work is already done.

**Parallelism reaches no digest.** The execution mode and the worker width are
recorded on the result and excluded from every identity in this module, because a
run executed four-wide and the same run executed sequentially are the same study.
The failure policy, by contrast, *is* in the plan version: it changes which stages
run, so two plans that differ in it are two different specifications.

**A digest never covers a tag, a note or a free-form metadata field.** Those are how
a plan is *found*, not what it *is*; folding them in would mean labelling a plan
created a second plan.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from aqrp.core.errors import SerializationError
from aqrp.research.errors import ResearchPlanError
from aqrp.utils.hashing import canonical_json, hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = [
    "ORCHESTRATION_ENGINE_VERSION",
    "PLAN_ID_PREFIX",
    "PLAN_SCHEMA_VERSION",
    "PLAN_VERSION_PREFIX",
    "RUN_ID_PREFIX",
    "STAGE_ID_PREFIX",
    "STEP_ID_PREFIX",
    "SUPPORTED_SCHEMA_VERSIONS",
    "canonical_payload",
    "content_digest",
    "plan_identity",
    "plan_version_identity",
    "run_identity",
    "stage_identity",
    "step_identity",
]

#: The orchestration layer's own version. Bumped when a change to this package
#: could alter the identifier an unchanged plan derives - a change to what a digest
#: covers, or to how a payload is canonicalised. It is inside every identifier, so
#: a run produced by a different orchestrator is never mistaken for one produced by
#: this. A change that alters only rendering does not bump it.
ORCHESTRATION_ENGINE_VERSION: Final[str] = "1.0.0"

#: The schema version stamped on every serialised plan, checkpoint and result. A
#: reader five years from now knows which shape it is holding, and a resume reports
#: a document written under a version this build does not know rather than guessing
#: at it.
PLAN_SCHEMA_VERSION: Final[str] = "1.0.0"

#: Every schema version this build can read. A single entry today; the tuple exists
#: so that adding a version is an edit to data rather than to logic.
SUPPORTED_SCHEMA_VERSIONS: Final[tuple[str, ...]] = (PLAN_SCHEMA_VERSION,)

#: Prefix on every research-question identifier.
PLAN_ID_PREFIX: Final[str] = "rp-"

#: Prefix on every plan-specification identifier.
PLAN_VERSION_PREFIX: Final[str] = "pv-"

#: Prefix on every step identifier.
STEP_ID_PREFIX: Final[str] = "rs-"

#: Prefix on every run identifier.
RUN_ID_PREFIX: Final[str] = "rr-"

#: Prefix on every stage identifier.
STAGE_ID_PREFIX: Final[str] = "sg-"


def canonical_payload(value: Any, *, field: str = "payload") -> Any:
    """Return a value proven to be canonically serialisable.

    Every payload this module fingerprints passes through here first. The check is
    performed by attempting the serialisation and discarding the text: a value that
    JSON cannot represent must be refused where it is supplied, because the
    alternative is a fingerprint over a ``repr`` that embeds a memory address and
    changes every process.

    Args:
        value: The candidate payload.
        field: The field's name, for the error message.

    Returns:
        The value, unchanged.

    Raises:
        ResearchPlanError: If the value is not canonically serialisable.

    Example:
        >>> canonical_payload({"width": 4}) == {"width": 4}
        True
    """
    try:
        canonical_json(value)
    except SerializationError as error:
        message = f"{field} is not canonically serialisable"
        raise ResearchPlanError(
            message,
            context={"field": field, "type": type(value).__name__},
            cause=error,
        ) from error
    return value


def content_digest(value: Any, *, field: str = "payload") -> str:
    """Return the digest of a canonically serialisable value.

    Args:
        value: The payload.
        field: The field's name, for the error message.

    Returns:
        The lowercase hex digest of the value's canonical JSON form.

    Raises:
        ResearchPlanError: If the value is not canonically serialisable.

    Example:
        >>> content_digest({"a": 1, "b": 2}) == content_digest({"b": 2, "a": 1})
        True
    """
    return hash_value(canonical_payload(value, field=field))


def plan_identity(*, objective: str, hypothesis: str = "") -> str:
    """Return the identifier of a research question.

    Args:
        objective: What the study is trying to find out.
        hypothesis: What was expected, ideally written before the work.

    Returns:
        The ``rp-`` identifier. Every version and every run of this question shares
        it.

    Example:
        >>> plan_identity(objective="does the cross survive costs?").startswith("rp-")
        True
    """
    return PLAN_ID_PREFIX + hash_value(
        {
            "engine": ORCHESTRATION_ENGINE_VERSION,
            "hypothesis": hypothesis,
            "kind": "research-plan",
            "objective": objective,
        }
    )


def plan_version_identity(  # noqa: PLR0913 - one argument per identity-bearing
    # section of a plan; grouping them into an object would hide which sections reach
    # the digest, which is the one thing this function exists to make explicit.
    *,
    plan_id: str,
    configuration: Mapping[str, Any],
    steps: Sequence[Mapping[str, Any]],
    branches: Sequence[Mapping[str, Any]] = (),
    budget: Mapping[str, Any] | None = None,
    policy: Mapping[str, Any] | None = None,
    seeds: Mapping[str, Any] | None = None,
    stopping: Sequence[Mapping[str, Any]] = (),
    artifact_requirements: Sequence[str] = (),
    revision: int = 1,
    supersedes: str = "",
    schema_version: str = PLAN_SCHEMA_VERSION,
) -> str:
    """Return the identifier of one exact plan specification.

    Args:
        plan_id: The research question this specifies.
        configuration: Every declared configuration section, by name.
        steps: The steps, as canonical payloads, in the plan's declared order.
        branches: The declared branches, as canonical payloads.
        budget: The declared budget.
        policy: The declared execution policy, excluding the concurrency width and
            the execution mode - both are recorded on the result and neither
            changes what the study is.
        seeds: The declared seeds.
        stopping: The declared stopping conditions.
        artifact_requirements: The artefacts the plan requires to exist at the end.
        revision: The revision ordinal.
        supersedes: The plan version this one replaces, if any.
        schema_version: The document shape.

    Returns:
        The ``pv-`` identifier.

    Raises:
        ResearchPlanError: If any payload is not canonically serialisable.
    """
    return PLAN_VERSION_PREFIX + hash_value(
        {
            "artifact_requirements": list(artifact_requirements),
            "branches": [canonical_payload(item, field="branch") for item in branches],
            "budget": canonical_payload(dict(budget or {}), field="budget"),
            "configuration": canonical_payload(dict(configuration), field="configuration"),
            "engine": ORCHESTRATION_ENGINE_VERSION,
            "kind": "research-plan-version",
            "plan": plan_id,
            "policy": canonical_payload(dict(policy or {}), field="policy"),
            "revision": revision,
            "schema": schema_version,
            "seeds": canonical_payload(dict(seeds or {}), field="seeds"),
            "steps": [canonical_payload(item, field="step") for item in steps],
            "stopping": [canonical_payload(item, field="stopping") for item in stopping],
            "supersedes": supersedes,
        }
    )


def step_identity(
    *,
    name: str,
    kind: str,
    operation: str,
    configuration: Mapping[str, Any] | None = None,
    inputs: Sequence[str] = (),
    outputs: Sequence[str] = (),
    dependencies: Sequence[Mapping[str, Any]] = (),
    branch_id: str = "",
) -> str:
    """Return the identifier of one node of a plan.

    Args:
        name: The step's declared name, unique within its plan.
        kind: The :class:`~aqrp.research.enums.StageKind` value.
        operation: The registered handler the stage dispatches to.
        configuration: The stage's own configuration.
        inputs: The output keys it reads.
        outputs: The output keys it declares.
        dependencies: Its declared dependencies, as canonical payloads.
        branch_id: The branch it belongs to, if any.

    Returns:
        The ``rs-`` identifier. Derived from the declaration and not from the
        step's position, so reordering a list without changing the graph changes
        no identity.

    Raises:
        ResearchPlanError: If the configuration is not canonically serialisable.
    """
    return STEP_ID_PREFIX + hash_value(
        {
            "branch": branch_id,
            "configuration": canonical_payload(dict(configuration or {}), field="configuration"),
            "dependencies": [canonical_payload(item, field="dependency") for item in dependencies],
            "engine": ORCHESTRATION_ENGINE_VERSION,
            "inputs": list(inputs),
            "kind": kind,
            "name": name,
            "operation": operation,
            "outputs": list(outputs),
            "register": "research-step",
        }
    )


def run_identity(
    *,
    plan_version: str,
    attempt: int = 1,
    input_artifact_ids: Sequence[str] = (),
    module_versions: Mapping[str, str] | None = None,
) -> str:
    """Return the identifier of one execution of a plan.

    Args:
        plan_version: The specification being executed.
        attempt: Which attempt this is. Two runs of an identical plan are
            distinguished by this and by nothing else.
        input_artifact_ids: Artefacts supplied to the run from outside it.
        module_versions: The resolved versions of every module the run will call.
            Inside the identity because a plan executed against a different
            backtest engine is a different execution, and nothing else in the
            record would say so.

    Returns:
        The ``rr-`` identifier.

    Raises:
        ResearchPlanError: If the attempt ordinal is not positive.
    """
    if attempt < 1:
        message = "a run attempt starts at 1"
        raise ResearchPlanError(message, context={"field": "attempt", "value": attempt})
    return RUN_ID_PREFIX + hash_value(
        {
            "attempt": attempt,
            "engine": ORCHESTRATION_ENGINE_VERSION,
            "inputs": sorted(input_artifact_ids),
            "kind": "research-run",
            "modules": dict(sorted((module_versions or {}).items())),
            "plan_version": plan_version,
        }
    )


def stage_identity(
    *,
    run_id: str,
    step_id: str,
    attempt: int = 1,
    upstream: Mapping[str, str] | None = None,
) -> str:
    """Return the identifier of one piece of work.

    Args:
        run_id: The run the stage belongs to.
        step_id: The step being executed.
        attempt: Which attempt within the step. A retry is a new attempt with its
            own identity, so a retried stage never overwrites the record of the
            attempt that failed.
        upstream: The identities of the upstream outputs consumed, by output key.
            Inside the identity because a stage fed different inputs is different
            work - which is precisely what a resume must be able to detect before
            it reuses a completed stage.

    Returns:
        The ``sg-`` identifier.

    Raises:
        ResearchPlanError: If the attempt ordinal is not positive.
    """
    if attempt < 1:
        message = "a stage attempt starts at 1"
        raise ResearchPlanError(message, context={"field": "attempt", "value": attempt})
    return STAGE_ID_PREFIX + hash_value(
        {
            "attempt": attempt,
            "engine": ORCHESTRATION_ENGINE_VERSION,
            "kind": "research-stage",
            "run": run_id,
            "step": step_id,
            "upstream": dict(sorted((upstream or {}).items())),
        }
    )
