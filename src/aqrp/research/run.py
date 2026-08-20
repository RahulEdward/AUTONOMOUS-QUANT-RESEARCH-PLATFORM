"""One execution of a plan, and the history of everywhere it has been.

A :class:`ResearchRun` is a frozen record, not a live object. Every state change
returns a new run carrying the transition that produced it, so the history is a list
that only ever grows and a caller holding an earlier value still sees what was true
when they took it. The mutable part of an execution - the stage results accumulating,
the budget being spent, the cancellation flag - lives in the orchestrator, and the
run is the account of it.

**The identity is fixed at creation and never moves.** It covers the plan version,
the attempt ordinal, the input artefacts the run was handed and the resolved module
versions. It does not cover the state, the history, the results or the clock, so the
identifier of a run can be computed before the run starts - which is exactly when a
caller wants it, to ask whether this exact execution has already been done.

**Two runs of one plan are distinguished by the attempt, and by nothing else.** A
caller who wants a second execution says ``attempt=2``. A caller who runs the same
plan twice by accident gets one identifier twice and finds out, which is the useful
behaviour: an archive in which repeated work silently becomes new work cannot answer
"how many times did we try this?", and that number is the input to every multiple-
testing correction the layers above will apply.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.research.enums import ResearchRunState, TerminationReason
from aqrp.research.errors import ResearchPlanError
from aqrp.research.identity import run_identity
from aqrp.research.state import StateTransition, check_transition, permitted_run_transitions
from aqrp.research.versions import module_versions
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from aqrp.core.clock import Clock
    from aqrp.research.plan import ResearchPlan

__all__ = ["ResearchRun"]


@dataclass(frozen=True, slots=True, kw_only=True)
class ResearchRun:
    """The record of one execution of a plan.

    Attributes:
        run_id: The execution's identity.
        plan_id: The research question.
        plan_version: The specification being executed.
        plan_fingerprint: The plan's fingerprint, carried separately so that a
            checkpoint can be compared against a plan without holding the plan.
        attempt: Which attempt this is.
        state: Where the run is now.
        input_artifact_ids: Artefacts supplied to the run from outside it.
        module_versions: The resolved version of every module the run may call.
        history: Every transition, in order.
        termination: Why the run ended, once it has.
        warnings: Non-fatal observations about the run itself, as distinct from a
            stage's own warnings.
        started_at: When the run started. Metadata: never fingerprinted.
        finished_at: When it ended. Metadata.
        metadata: Free-form structured detail. Outside the identity.

    Raises:
        ResearchPlanError: If the attempt ordinal is not positive.

    Example:
        >>> from aqrp.research.objective import ResearchObjective
        >>> from aqrp.research.enums import StageKind
        >>> from aqrp.research.plan import ResearchPlan
        >>> from aqrp.research.stage import StageSpec
        >>> from aqrp.research.step import ResearchStep
        >>> plan = ResearchPlan(
        ...     objective=ResearchObjective(question="q"),
        ...     steps=(
        ...         ResearchStep(
        ...             name="a",
        ...             stage=StageSpec(kind=StageKind.CUSTOM, operation="noop"),
        ...         ),
        ...     ),
        ... )
        >>> run = ResearchRun.create(plan)
        >>> run.run_id.startswith("rr-")
        True
        >>> run.state
        <ResearchRunState.CREATED: 'created'>
        >>> run.transition_to(ResearchRunState.VALIDATING).state
        <ResearchRunState.VALIDATING: 'validating'>
    """

    run_id: str
    plan_id: str
    plan_version: str
    plan_fingerprint: str
    attempt: int = 1
    state: ResearchRunState = ResearchRunState.CREATED
    input_artifact_ids: tuple[str, ...] = ()
    module_versions: Mapping[str, str] = field(default_factory=dict)
    history: tuple[StateTransition, ...] = ()
    termination: TerminationReason | None = None
    warnings: tuple[str, ...] = ()
    started_at: str = ""
    finished_at: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Validate the record where it is built.

        Raises:
            ResearchPlanError: If the attempt ordinal is not positive.
        """
        if self.attempt < 1:
            message = "a run attempt starts at 1"
            raise ResearchPlanError(message, context={"field": "attempt", "value": self.attempt})

    @classmethod
    def create(
        cls,
        plan: ResearchPlan,
        *,
        attempt: int = 1,
        input_artifact_ids: Sequence[str] = (),
        versions: Mapping[str, str] | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> ResearchRun:
        """Build a run in ``CREATED``, before anything is checked.

        Args:
            plan: The plan to execute.
            attempt: Which attempt this is.
            input_artifact_ids: Artefacts supplied from outside the run.
            versions: The module versions to record. Read from the running build
                when omitted, which is what a real run wants; supplied explicitly by
                a caller reconstructing a historical run.
            metadata: Free-form structured detail.

        Returns:
            The run.

        Raises:
            ResearchPlanError: If the attempt ordinal is not positive.
        """
        resolved = dict(versions) if versions is not None else module_versions()
        inputs = tuple(input_artifact_ids)
        return cls(
            run_id=run_identity(
                plan_version=plan.plan_version,
                attempt=attempt,
                input_artifact_ids=inputs,
                module_versions=resolved,
            ),
            plan_id=plan.plan_id,
            plan_version=plan.plan_version,
            plan_fingerprint=plan.fingerprint(),
            attempt=attempt,
            input_artifact_ids=inputs,
            module_versions=resolved,
            metadata=dict(metadata or {}),
        )

    # -- lifecycle --------------------------------------------------------

    @property
    def is_terminal(self) -> bool:
        """Return whether the run will not progress further."""
        return self.state.is_terminal

    @property
    def permitted(self) -> tuple[ResearchRunState, ...]:
        """Return the states this run may move to next."""
        return permitted_run_transitions(self.state)

    def transition_to(
        self,
        state: ResearchRunState,
        *,
        reason: str = "",
        termination: TerminationReason | None = None,
        detail: Mapping[str, Any] | None = None,
        clock: Clock | None = None,
    ) -> ResearchRun:
        """Return a new run in another state, carrying the transition.

        Args:
            state: Where to go.
            reason: Why. Required for every destination but ``COMPLETED``.
            termination: The single recorded answer to "why did this run end?",
                set when entering a terminal state or a pause.
            detail: Structured detail for the transition record.
            clock: Where the timestamp comes from. Injected so a caller can drive a
                run against a frozen clock; the timestamp is metadata and reaches no
                identity either way.

        Returns:
            The new run. This one is unchanged.

        Raises:
            StateTransitionError: If the table does not permit the move, or a
                destination requiring an explanation carries none.
        """
        check_transition(self.state, state, reason=reason, subject=self.run_id)
        stamp = _instant(clock)
        move = StateTransition(
            from_state=self.state.value,
            to_state=state.value,
            reason=reason,
            at=stamp,
            detail=dict(detail or {}),
        )
        started = self.started_at or (stamp if state is ResearchRunState.RUNNING else "")
        finished = stamp if state.is_terminal else self.finished_at
        return self._replace(
            state=state,
            history=(*self.history, move),
            termination=termination if termination is not None else self.termination,
            started_at=started,
            finished_at=finished,
        )

    def with_warning(self, *warnings: str) -> ResearchRun:
        """Return a copy carrying more run-level warnings.

        Args:
            *warnings: The observations.

        Returns:
            A new run. Duplicates are dropped: a warning raised once per stage in a
            forty-stage run says the same thing forty times.
        """
        merged = list(self.warnings)
        merged.extend(item for item in warnings if item not in merged)
        return self._replace(warnings=tuple(merged))

    def _replace(self, **changes: Any) -> ResearchRun:
        """Return a copy with some fields changed.

        Args:
            **changes: The fields to change.

        Returns:
            The new run.
        """
        current: dict[str, Any] = {
            "attempt": self.attempt,
            "finished_at": self.finished_at,
            "history": self.history,
            "input_artifact_ids": self.input_artifact_ids,
            "metadata": self.metadata,
            "module_versions": self.module_versions,
            "plan_fingerprint": self.plan_fingerprint,
            "plan_id": self.plan_id,
            "plan_version": self.plan_version,
            "run_id": self.run_id,
            "started_at": self.started_at,
            "state": self.state,
            "termination": self.termination,
            "warnings": self.warnings,
        }
        current.update(changes)
        return ResearchRun(**current)

    # -- identity ---------------------------------------------------------

    def verify_identity(self) -> bool:
        """Return whether the recorded identifier matches the record's content.

        Returns:
            ``True`` when re-deriving the identifier from the plan version, the
            attempt, the inputs and the module versions reproduces what is stored.
            ``False`` means the record was edited after it was written.
        """
        return self.run_id == run_identity(
            plan_version=self.plan_version,
            attempt=self.attempt,
            input_artifact_ids=self.input_artifact_ids,
            module_versions=self.module_versions,
        )

    def fingerprint(self) -> str:
        """Return the digest of the run's outcome, excluding the clock.

        Returns:
            The digest over the identity, the state, the termination reason, the
            warnings and the fingerprints of every transition. The timestamps are
            excluded, so two identical runs on two machines fingerprint identically.
        """
        return hash_value(
            {
                "history": [move.fingerprint() for move in self.history],
                "kind": "research-run",
                "run": self.run_id,
                "state": self.state.value,
                "termination": self.termination.value if self.termination else "",
                "warnings": list(self.warnings),
            }
        )

    # -- serialisation ----------------------------------------------------

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view."""
        return {
            "attempt": self.attempt,
            "fingerprint": self.fingerprint(),
            "history": [move.describe() for move in self.history],
            "input_artifact_ids": list(self.input_artifact_ids),
            "metadata": dict(self.metadata),
            "module_versions": dict(sorted(self.module_versions.items())),
            "plan_fingerprint": self.plan_fingerprint,
            "plan_id": self.plan_id,
            "plan_version": self.plan_version,
            "run_id": self.run_id,
            "state": self.state.value,
            "termination": self.termination.value if self.termination else None,
            "timing": {"finished_at": self.finished_at, "started_at": self.started_at},
            "warnings": list(self.warnings),
        }

    def to_dict(self) -> dict[str, Any]:
        """Return the full serialisable document."""
        return self.describe()

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ResearchRun:
        """Rebuild a run from its document.

        Args:
            payload: A document produced by :meth:`to_dict`.

        Returns:
            The run.

        Raises:
            ResearchPlanError: If the document is malformed or names an unknown
                state.
        """
        try:
            timing = dict(payload.get("timing", {}))
            termination = payload.get("termination")
            return cls(
                run_id=str(payload["run_id"]),
                plan_id=str(payload["plan_id"]),
                plan_version=str(payload["plan_version"]),
                plan_fingerprint=str(payload.get("plan_fingerprint", "")),
                attempt=int(payload.get("attempt", 1)),
                state=ResearchRunState(payload["state"]),
                input_artifact_ids=tuple(
                    str(item) for item in payload.get("input_artifact_ids", ())
                ),
                module_versions={
                    str(key): str(value)
                    for key, value in dict(payload.get("module_versions", {})).items()
                },
                history=tuple(
                    StateTransition.from_dict(item) for item in payload.get("history", ())
                ),
                termination=TerminationReason(termination) if termination else None,
                warnings=tuple(str(item) for item in payload.get("warnings", ())),
                started_at=str(timing.get("started_at", "")),
                finished_at=str(timing.get("finished_at", "")),
                metadata=dict(payload.get("metadata", {})),
            )
        except (KeyError, ValueError) as error:
            message = "run document is malformed"
            raise ResearchPlanError(message, context={"detail": str(error)}, cause=error) from error

    def lines(self) -> tuple[str, ...]:
        """Return the operator-readable rendering, one item per line."""
        rendered = [
            f"run        {self.run_id}",
            f"plan       {self.plan_version}",
            f"attempt    {self.attempt}",
            f"state      {self.state.value}",
            f"ended      {self.termination.value if self.termination else '-'}",
        ]
        rendered.extend(f"  {move}" for move in self.history)
        rendered.extend(f"  warning: {item}" for item in self.warnings)
        return tuple(rendered)

    def __str__(self) -> str:
        """Render the run as its identity and state."""
        return f"{self.run_id} [{self.state.value}]"

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"ResearchRun(run_id={self.run_id!r}, state={self.state.value!r})"


def _instant(clock: Clock | None) -> str:
    """Return the current instant as ISO-8601 text.

    Args:
        clock: The clock to read, or ``None`` for the system clock.

    Returns:
        The instant, in UTC. Metadata everywhere it is used: no identity in this
        package covers a timestamp.
    """
    from aqrp.core.clock import SystemClock  # noqa: PLC0415 - avoids a load-time cycle

    return (clock or SystemClock()).now().isoformat()
