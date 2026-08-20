"""A stage placed in a graph, and the branches a plan may fan out into.

:class:`ResearchStep` is a node: a name, the :class:`~aqrp.research.stage.StageSpec`
it performs, the edges into it, the branch it belongs to, how many times it may be
retried and whether the plan can finish without it.

:class:`BranchSpec` is a declared alternative. A plan that wants to try strategy A,
strategy B and strategy C writes three branches and the steps that belong to them.

**The orchestrator cannot invent a branch.** This is the single most important
sentence in the module. Every alternative a run explores was supplied by the
caller, as a named branch with its own inputs, and the executor's entire
contribution is to run them. It cannot enumerate a fourth alternative, cannot
perturb the three it was given, cannot recombine them, and cannot decide which of
them to run based on how the others turned out. A plan that supplies A, B and C
runs A, B and C.

**A branch is not a search, and the difference is that a branch is written down.**
Three declared branches produce three recorded stage results and a trial count of
three that the layers above can correct for. Three alternatives the orchestrator
generated would produce the same three results and no honest trial count anywhere,
because nothing would have recorded that there was a fourth it decided against.

**``optional`` on a step is about the *run*, not about a dependency.** An optional
step is one the plan can finish without: if it fails, the run may still end
``COMPLETED`` provided nothing required depended on it.
:class:`~aqrp.research.stage.DependencySpec` answers the different question of
whether a *dependent* can proceed without it, and the two are deliberately separate
- a step can be required by the plan and optional to one particular consumer.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.research.errors import ResearchPlanError
from aqrp.research.identity import canonical_payload, step_identity
from aqrp.research.stage import DependencySpec, StageSpec
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping

    from aqrp.research.enums import StageKind

__all__ = ["BranchSpec", "ResearchStep"]


@dataclass(frozen=True, slots=True, kw_only=True)
class BranchSpec:
    """One alternative the plan supplied.

    Attributes:
        branch_id: The branch's name, unique within the plan.
        parent_step: The step the branch fans out from, if any. A branch with no
            parent starts at the root of the graph.
        inputs: The values that make this alternative what it is - the strategy
            identifier, the parameter set, the dataset segment. Handed to every
            stage on the branch as part of its context, canonical and fingerprinted.
            **Supplied by the caller in full**: nothing in this package derives,
            perturbs or completes them.
        description: What the alternative is, in the plan author's words.

    Raises:
        ResearchPlanError: If the identifier is blank or the inputs are not
            canonically serialisable.

    Example:
        >>> branch = BranchSpec(branch_id="strategy-a", inputs={"strategy": "sma_cross"})
        >>> branch.fingerprint() == branch.fingerprint()
        True
    """

    branch_id: str
    parent_step: str = ""
    inputs: Mapping[str, Any] = field(default_factory=dict)
    description: str = ""

    def __post_init__(self) -> None:
        """Validate the declaration where it is written.

        Raises:
            ResearchPlanError: If the identifier is blank or the inputs are not
                serialisable.
        """
        if not self.branch_id.strip():
            message = "a branch must carry an identifier"
            raise ResearchPlanError(message, context={"field": "branch_id"})
        canonical_payload(dict(self.inputs), field=f"branch[{self.branch_id}].inputs")

    def identity_payload(self) -> dict[str, Any]:
        """Return the canonical payload this branch contributes to the plan identity.

        Returns:
            Every declared field.
        """
        return {
            "branch_id": self.branch_id,
            "description": self.description,
            "inputs": dict(self.inputs),
            "parent_step": self.parent_step,
        }

    def fingerprint(self) -> str:
        """Return the digest of the declaration."""
        return hash_value({"kind": "research-branch", **self.identity_payload()})

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view."""
        return {"fingerprint": self.fingerprint(), **self.identity_payload()}

    def __str__(self) -> str:
        """Render the branch as one operator-readable line."""
        parent = self.parent_step or "root"
        return f"{self.branch_id} from {parent} ({len(self.inputs)} input(s))"


@dataclass(frozen=True, slots=True, kw_only=True)
class ResearchStep:
    """One node of a plan's graph.

    Attributes:
        name: The step's declared name, unique within the plan. This is what a
            dependency names and what an operator types, so it is a human string
            and not a digest.
        stage: The work the step performs.
        depends_on: The edges into it, in declared order.
        branch_id: The branch it belongs to, if any.
        retries: How many times it may be relaunched after a failure. ``None``
            means "use the plan policy's default", which is a different statement
            from ``0`` - a step that declared zero retries declared them.
        optional: Whether the plan can finish ``COMPLETED`` without this step. An
            optional step that fails is recorded as failed; it simply does not, on
            its own, make the run a failure.
        metadata: Free-form structured detail. Outside every identity.

    Raises:
        ResearchPlanError: If the name is blank, if a dependency is declared twice,
            if the step depends on itself, if ``retries`` is negative, or if the
            metadata is not canonically serialisable.

    Example:
        >>> from aqrp.research.enums import StageKind
        >>> step = ResearchStep(
        ...     name="measure",
        ...     stage=StageSpec(
        ...         kind=StageKind.STATISTICS,
        ...         operation="statistics.measure",
        ...         inputs=("backtest",),
        ...         outputs=("performance",),
        ...     ),
        ...     depends_on=(DependencySpec(step="run"),),
        ... )
        >>> step.step_id.startswith("rs-")
        True
        >>> step.required_dependencies
        ('run',)
    """

    name: str
    stage: StageSpec
    depends_on: tuple[DependencySpec, ...] = ()
    branch_id: str = ""
    retries: int | None = None
    optional: bool = False
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Validate the node where it is written.

        Raises:
            ResearchPlanError: If the name is blank, a dependency is repeated, the
                step depends on itself, the retry count is negative, or the
                metadata is not serialisable.
        """
        if not self.name.strip():
            message = "a step must carry a name"
            raise ResearchPlanError(message, context={"field": "name"})
        named = [dependency.step for dependency in self.depends_on]
        if len(set(named)) != len(named):
            message = "a step names each dependency once"
            raise ResearchPlanError(message, context={"step": self.name, "dependencies": named})
        if self.name in named:
            message = "a step cannot depend on itself"
            raise ResearchPlanError(message, context={"step": self.name})
        if self.retries is not None and self.retries < 0:
            message = "a retry count cannot be negative"
            raise ResearchPlanError(message, context={"step": self.name, "retries": self.retries})
        canonical_payload(dict(self.metadata), field=f"step[{self.name}].metadata")

    @property
    def kind(self) -> StageKind:
        """Return the kind of the stage this step performs."""
        return self.stage.kind

    @property
    def step_id(self) -> str:
        """Return the step's identity.

        Returns:
            The ``rs-`` identifier, over the name, the stage declaration, the
            dependencies and the branch. **Not over the step's position in the
            plan's list**: reordering a list without changing the graph changes no
            identity, which is what makes "did this plan change?" answerable by
            comparing identifiers rather than diffing documents.
        """
        return step_identity(
            name=self.name,
            kind=self.stage.kind.value,
            operation=self.stage.operation,
            configuration=self.stage.identity_payload(),
            inputs=self.stage.inputs,
            outputs=self.stage.outputs,
            dependencies=[dependency.describe() for dependency in self.depends_on],
            branch_id=self.branch_id,
        )

    @property
    def required_dependencies(self) -> tuple[str, ...]:
        """Return the names of the steps this one cannot run without."""
        return tuple(item.step for item in self.depends_on if item.is_required)

    @property
    def optional_dependencies(self) -> tuple[str, ...]:
        """Return the names of the steps this one can run without."""
        return tuple(item.step for item in self.depends_on if item.is_optional)

    def dependency_on(self, step: str) -> DependencySpec | None:
        """Return the edge into this step from another, if there is one.

        Args:
            step: The upstream step's name.

        Returns:
            The edge, or ``None``.
        """
        for dependency in self.depends_on:
            if dependency.step == step:
                return dependency
        return None

    def retry_ceiling(self, default: int) -> int:
        """Return how many retries this step is allowed.

        Args:
            default: The plan policy's default, used when the step declared none.

        Returns:
            The step's own declaration when it made one, the default otherwise.
        """
        return default if self.retries is None else self.retries

    def identity_payload(self) -> dict[str, Any]:
        """Return the canonical payload this step contributes to the plan identity.

        Returns:
            The declaration, with the step identity included so that the plan's
            fingerprint changes if any step's does. The metadata is excluded:
            annotating a step must not create a second plan.
        """
        return {
            "branch_id": self.branch_id,
            "depends_on": [item.describe() for item in self.depends_on],
            "name": self.name,
            "optional": self.optional,
            "retries": self.retries,
            "stage": self.stage.identity_payload(),
            "step_id": self.step_id,
        }

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view.

        Returns:
            The declaration, its identity and its metadata.
        """
        return {"metadata": dict(self.metadata), **self.identity_payload()}

    def to_dict(self) -> dict[str, Any]:
        """Return the full serialisable document."""
        return {
            "branch_id": self.branch_id,
            "depends_on": [item.describe() for item in self.depends_on],
            "metadata": dict(self.metadata),
            "name": self.name,
            "optional": self.optional,
            "retries": self.retries,
            "stage": self.stage.identity_payload(),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ResearchStep:
        """Rebuild a step from its document.

        Args:
            payload: A document produced by :meth:`to_dict`.

        Returns:
            The step.

        Raises:
            ResearchPlanError: If the document is missing a required field or names
                an unknown stage kind or dependency kind.
        """
        from aqrp.research.enums import DependencyKind, StageKind  # noqa: PLC0415

        try:
            stage = dict(payload["stage"])
            return cls(
                name=str(payload["name"]),
                stage=StageSpec(
                    kind=StageKind(stage["kind"]),
                    operation=str(stage["operation"]),
                    configuration=dict(stage.get("configuration", {})),
                    inputs=tuple(str(item) for item in stage.get("inputs", ())),
                    outputs=tuple(str(item) for item in stage.get("outputs", ())),
                    uses_randomness=bool(stage.get("uses_randomness", False)),
                    description=str(stage.get("description", "")),
                ),
                depends_on=tuple(
                    DependencySpec(
                        step=str(item["step"]),
                        kind=DependencyKind(item.get("kind", DependencyKind.REQUIRED.value)),
                        reason=str(item.get("reason", "")),
                    )
                    for item in payload.get("depends_on", ())
                ),
                branch_id=str(payload.get("branch_id", "")),
                retries=None if payload.get("retries") is None else int(payload["retries"]),
                optional=bool(payload.get("optional", False)),
                metadata=dict(payload.get("metadata", {})),
            )
        except (KeyError, ValueError) as error:
            message = "step document is malformed"
            raise ResearchPlanError(message, context={"detail": str(error)}, cause=error) from error

    def __str__(self) -> str:
        """Render the step as one operator-readable line."""
        after = ", ".join(item.step for item in self.depends_on) or "-"
        return f"{self.name:<24} {self.stage.kind.value:<12} after {after}"
