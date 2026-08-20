"""What a stage is asked to do, and what it reports having done.

Three frozen values and one deliberate split.

:class:`DependencySpec` is an edge: which step, and how badly. :class:`StageSpec`
is the *work* - the kind of module it hands to, the registered operation, the
configuration it runs under, the output keys it reads and the output keys it
promises. :class:`StageResult` is the account of one attempt at it.

**The split between :class:`StageSpec` and
:class:`~aqrp.research.step.ResearchStep` is the split between what and where.**
A stage spec says "measure a backtest result with these statistics conventions";
a step says "this stage, called ``measure``, after ``run``, on branch ``B``,
retried at most twice". Two branches of a plan frequently run the *same* stage spec
at different points in the graph, and keeping the two apart means the shared half
fingerprints once and is visibly shared, rather than being copied and having to be
compared field by field to prove it was not edited.

**A stage declares its inputs and its outputs, and the declaration is enforced.**
An output the handler returns that the step did not declare is refused; a declared
output the handler did not return leaves the stage incomplete. Neither is a
formality: the whole lineage graph, and therefore the whole audit, is assembled
from these declarations, and a stage that could return something undeclared could
influence a later stage without appearing anywhere in it.

**A result never carries a verdict.** :class:`StageResult` holds a state, the
artefacts, the metrics the handler reported, warnings, errors and a reason. It has
no ``score``, no ``rank`` and no ``is_good``, and the metrics it carries are
recorded exactly as reported and never compared with another stage's.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.research.artifacts import ArtifactSet, StageArtifact
from aqrp.research.enums import DependencyKind, StageKind, StageState
from aqrp.research.errors import ResearchPlanError
from aqrp.research.identity import canonical_payload
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = ["DependencySpec", "StageResult", "StageSpec"]


@dataclass(frozen=True, slots=True, kw_only=True)
class DependencySpec:
    """One edge of the plan's graph.

    Attributes:
        step: The declared name of the step depended on.
        kind: Whether the dependent can run without it.
        reason: Why the dependency exists, in the plan author's words. Recorded and
            never interpreted - it is what a reader sees when they ask why a stage
            was skipped.

    Raises:
        ResearchPlanError: If the step name is blank.

    Example:
        >>> DependencySpec(step="build").kind
        <DependencyKind.REQUIRED: 'required'>
        >>> DependencySpec(step="perturb", kind=DependencyKind.OPTIONAL).is_optional
        True
    """

    step: str
    kind: DependencyKind = DependencyKind.REQUIRED
    reason: str = ""

    def __post_init__(self) -> None:
        """Validate the edge where it is declared.

        Raises:
            ResearchPlanError: If the step name is blank.
        """
        if not self.step.strip():
            message = "a dependency must name the step it depends on"
            raise ResearchPlanError(message, context={"field": "step"})

    @property
    def is_required(self) -> bool:
        """Return whether the dependent cannot run without this."""
        return self.kind is DependencyKind.REQUIRED

    @property
    def is_optional(self) -> bool:
        """Return whether the dependent can run without this."""
        return self.kind is DependencyKind.OPTIONAL

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view."""
        return {"kind": self.kind.value, "reason": self.reason, "step": self.step}

    def __str__(self) -> str:
        """Render the edge as one operator-readable fragment."""
        return f"{self.step} ({self.kind.value})"


@dataclass(frozen=True, slots=True, kw_only=True)
class StageSpec:
    """What one stage of a plan is asked to do.

    Attributes:
        kind: Which module the work belongs to. Reaches the identity, and carries
            the plan's declaration requirement: a ``BACKTEST`` stage in a plan with
            no execution configuration is refused before anything runs.
        operation: The registered handler that performs it. A name rather than a
            callable, because a plan is a document: it must survive being written
            to disk, read back in another process and compared with another plan,
            and a function object does none of those.
        configuration: What the stage runs under. Canonical, fingerprinted, and
            handed to the handler unchanged. The orchestrator never adds a key, and
            never fills a missing one in with a default - a configuration this layer
            invented would be a research decision nobody wrote down.
        inputs: The output keys this stage reads. Every one must be produced by a
            step this stage depends on; a stage reading a key it did not depend on
            is refused when the graph is built, because that is precisely how a
            hidden temporary result would influence a later stage without appearing
            in the lineage.
        outputs: The output keys this stage promises. Exactly these come back or
            the stage is incomplete.
        uses_randomness: Whether the stage draws random numbers. Declared rather
            than detected: this layer cannot see inside a handler, and a stage that
            quietly drew from a global generator while claiming not to would produce
            an unreproducible result labelled reproducible. Drives seed refusal.
        description: What the stage is for, in the plan author's words.

    Raises:
        ResearchPlanError: If the operation is blank, if an input or output key is
            blank, if the outputs contain a duplicate, or if the configuration is
            not canonically serialisable.

    Example:
        >>> spec = StageSpec(
        ...     kind=StageKind.STATISTICS,
        ...     operation="statistics.measure",
        ...     inputs=("backtest",),
        ...     outputs=("performance",),
        ... )
        >>> spec.fingerprint() == spec.fingerprint()
        True
        >>> spec.identity_payload()["kind"]
        'statistics'
    """

    kind: StageKind
    operation: str
    configuration: Mapping[str, Any] = field(default_factory=dict)
    inputs: tuple[str, ...] = ()
    outputs: tuple[str, ...] = ()
    uses_randomness: bool = False
    description: str = ""

    def __post_init__(self) -> None:
        """Validate the declaration where it is written.

        Raises:
            ResearchPlanError: If the operation or a key is blank, if an output key
                is repeated, or if the configuration is not serialisable.
        """
        if not self.operation.strip():
            message = "a stage must name the operation that performs it"
            raise ResearchPlanError(message, context={"field": "operation"})
        for group, values in (("inputs", self.inputs), ("outputs", self.outputs)):
            for value in values:
                if not value.strip():
                    message = "a stage input or output key cannot be blank"
                    raise ResearchPlanError(message, context={"field": group})
        if len(set(self.outputs)) != len(self.outputs):
            message = "a stage declares each output key once"
            raise ResearchPlanError(
                message, context={"field": "outputs", "outputs": list(self.outputs)}
            )
        canonical_payload(dict(self.configuration), field="configuration")

    def identity_payload(self) -> dict[str, Any]:
        """Return the canonical payload this stage contributes to identities.

        Returns:
            Every field that says what the work *is*. The description is included:
            it is part of the written plan, and two plans whose stages differ only
            in what they claim to be doing are two different documents.
        """
        return {
            "configuration": dict(self.configuration),
            "description": self.description,
            "inputs": list(self.inputs),
            "kind": self.kind.value,
            "operation": self.operation,
            "outputs": list(self.outputs),
            "uses_randomness": self.uses_randomness,
        }

    def fingerprint(self) -> str:
        """Return the digest of the declaration.

        Returns:
            The digest over :meth:`identity_payload`.
        """
        return hash_value({"kind": "research-stage-spec", **self.identity_payload()})

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view.

        Returns:
            The declaration and its fingerprint.
        """
        return {"fingerprint": self.fingerprint(), **self.identity_payload()}

    def __str__(self) -> str:
        """Render the stage as one operator-readable line."""
        return f"{self.kind.value}:{self.operation} ({len(self.outputs)} output(s))"


@dataclass(frozen=True, slots=True, kw_only=True)
class StageResult:
    """The account of what one stage did.

    Attributes:
        step: The step's declared name.
        step_id: The step's identity.
        stage_id: The identity of the exact piece of work, attempt included. Empty
            for a stage that was never launched, which is the honest rendering of a
            stage that has no work to identify.
        kind: The stage kind, copied here so that a result is readable alone.
        state: Where the stage ended.
        attempts: How many times it was launched. ``0`` for a skipped stage.
        artifacts: What it produced, indexed by output key.
        metrics: Numbers the handler reported, recorded verbatim and compared with
            nothing.
        warnings: Non-fatal observations from the handler.
        errors: What broke, when something did.
        reason: Why the stage is in the state it is in. Required for every state
            but ``COMPLETED``, and enforced by :meth:`__post_init__` rather than by
            convention.
        unavailable_inputs: Optional dependencies whose outputs were not there. The
            handler was told; this records what it was told, so that a stage which
            ran without one input is not mistaken for one that ran with all of them.
        started_at: When it started, as an ISO-8601 instant. Metadata: never
            fingerprinted.
        finished_at: When it ended. Metadata.
        duration_seconds: How long it took. Metadata.
        backtests: Backtests the handler reported consuming.
        candidates: Optimisation candidates the handler reported consuming.
        compute_units: Caller-defined compute units the handler reported.

    Raises:
        ResearchPlanError: If a state that requires a reason carries none.

    Example:
        >>> result = StageResult(
        ...     step="measure",
        ...     step_id="rs-a",
        ...     kind=StageKind.STATISTICS,
        ...     state=StageState.COMPLETED,
        ...     attempts=1,
        ... )
        >>> result.succeeded
        True
        >>> result.fingerprint() == result.fingerprint()
        True
    """

    step: str
    step_id: str
    stage_id: str = ""
    kind: StageKind = StageKind.CUSTOM
    state: StageState = StageState.PENDING
    attempts: int = 0
    artifacts: ArtifactSet = field(default_factory=ArtifactSet)
    metrics: Mapping[str, float] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    reason: str = ""
    unavailable_inputs: tuple[str, ...] = ()
    started_at: str = ""
    finished_at: str = ""
    duration_seconds: float = 0.0
    backtests: int = 0
    candidates: int = 0
    compute_units: float = 0.0

    def __post_init__(self) -> None:
        """Validate the account where it is built.

        Raises:
            ResearchPlanError: If a failed, skipped or cancelled stage carries no
                reason. An unexplained ending is indistinguishable from a lost
                result once the process that made the decision has exited.
        """
        if self.state.requires_reason and not self.reason.strip():
            message = "a stage that did not complete must record why"
            raise ResearchPlanError(message, context={"step": self.step, "state": self.state.value})

    @property
    def succeeded(self) -> bool:
        """Return whether the stage completed.

        Returns:
            ``True`` only for ``COMPLETED``. Not a judgement about what it
            measured.
        """
        return self.state is StageState.COMPLETED

    @property
    def output_keys(self) -> tuple[str, ...]:
        """Return the output keys this stage actually produced."""
        return self.artifacts.keys()

    def with_artifacts(self, artifacts: Sequence[StageArtifact]) -> StageResult:
        """Return a copy carrying more artefacts.

        Args:
            artifacts: The artefacts to add.

        Returns:
            A new result. This one is unchanged.
        """
        return self._replace(artifacts=self.artifacts.extend(artifacts))

    def _replace(self, **changes: Any) -> StageResult:
        """Return a copy with some fields changed.

        Args:
            **changes: The fields to change.

        Returns:
            The new result.
        """
        current = {
            "artifacts": self.artifacts,
            "attempts": self.attempts,
            "backtests": self.backtests,
            "candidates": self.candidates,
            "compute_units": self.compute_units,
            "duration_seconds": self.duration_seconds,
            "errors": self.errors,
            "finished_at": self.finished_at,
            "kind": self.kind,
            "metrics": self.metrics,
            "reason": self.reason,
            "stage_id": self.stage_id,
            "started_at": self.started_at,
            "state": self.state,
            "step": self.step,
            "step_id": self.step_id,
            "unavailable_inputs": self.unavailable_inputs,
            "warnings": self.warnings,
        }
        current.update(changes)
        return StageResult(**current)  # type: ignore[arg-type]

    def fingerprint(self) -> str:
        """Return the digest of the outcome.

        Returns:
            The digest over the step, the state, the artefact identities, the
            metrics, the warnings, the errors and the reason. **The timestamps, the
            duration and the attempt count are excluded**: a stage rerun on a slower
            machine, or retried once after a transient read failure, produced the
            same outcome, and a fingerprint that disagreed would make every rerun
            look like a different study.
        """
        return hash_value(
            {
                "artifacts": dict(sorted(self.artifacts.identities().items())),
                "errors": list(self.errors),
                "kind": "research-stage-result",
                "metrics": dict(sorted(self.metrics.items())),
                "reason": self.reason,
                "stage_kind": self.kind.value,
                "state": self.state.value,
                "step": self.step,
                "step_id": self.step_id,
                "unavailable_inputs": sorted(self.unavailable_inputs),
                "warnings": list(self.warnings),
            }
        )

    def describe(self, *, payload: bool = False) -> dict[str, Any]:
        """Return the JSON-serialisable view.

        Args:
            payload: Whether to include each artefact's content.

        Returns:
            The whole account, with the timing separated into a ``timing`` block so
            that a reader comparing two runs can see at a glance which fields are
            metadata and which are identity.
        """
        return {
            "artifacts": self.artifacts.describe(payload=payload),
            "attempts": self.attempts,
            "consumed": {
                "backtests": self.backtests,
                "candidates": self.candidates,
                "compute_units": self.compute_units,
            },
            "errors": list(self.errors),
            "fingerprint": self.fingerprint(),
            "kind": self.kind.value,
            "metrics": dict(sorted(self.metrics.items())),
            "reason": self.reason,
            "stage_id": self.stage_id,
            "state": self.state.value,
            "step": self.step,
            "step_id": self.step_id,
            "timing": {
                "duration_seconds": round(self.duration_seconds, 6),
                "finished_at": self.finished_at,
                "started_at": self.started_at,
            },
            "unavailable_inputs": list(self.unavailable_inputs),
            "warnings": list(self.warnings),
        }

    def to_dict(self) -> dict[str, Any]:
        """Return the full serialisable document, artefact payloads included."""
        return self.describe(payload=True)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> StageResult:
        """Rebuild a result from its document.

        Args:
            payload: A document produced by :meth:`to_dict`.

        Returns:
            The result.

        Raises:
            ResearchPlanError: If the document is missing a required field or
                carries an unknown state.
        """
        try:
            timing = dict(payload.get("timing", {}))
            consumed = dict(payload.get("consumed", {}))
            return cls(
                step=str(payload["step"]),
                step_id=str(payload["step_id"]),
                stage_id=str(payload.get("stage_id", "")),
                kind=StageKind(payload.get("kind", StageKind.CUSTOM.value)),
                state=StageState(payload["state"]),
                attempts=int(payload.get("attempts", 0)),
                artifacts=ArtifactSet(
                    StageArtifact.from_dict(item) for item in payload.get("artifacts", ())
                ),
                metrics={str(k): float(v) for k, v in dict(payload.get("metrics", {})).items()},
                warnings=tuple(str(item) for item in payload.get("warnings", ())),
                errors=tuple(str(item) for item in payload.get("errors", ())),
                reason=str(payload.get("reason", "")),
                unavailable_inputs=tuple(
                    str(item) for item in payload.get("unavailable_inputs", ())
                ),
                started_at=str(timing.get("started_at", "")),
                finished_at=str(timing.get("finished_at", "")),
                duration_seconds=float(timing.get("duration_seconds", 0.0)),
                backtests=int(consumed.get("backtests", 0)),
                candidates=int(consumed.get("candidates", 0)),
                compute_units=float(consumed.get("compute_units", 0.0)),
            )
        except (KeyError, ValueError) as error:
            message = "stage-result document is malformed"
            raise ResearchPlanError(message, context={"detail": str(error)}, cause=error) from error

    def __str__(self) -> str:
        """Render the result as one operator-readable line."""
        suffix = f" - {self.reason}" if self.reason else ""
        return f"{self.step:<24} {self.state.value:<10} {len(self.artifacts)} artefact(s){suffix}"
