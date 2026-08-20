"""How a run behaves - declared by the plan, never chosen by the orchestrator.

One frozen value, :class:`ResearchPolicy`, holding every decision about *how* a
plan executes that is not a decision about *what* it executes: what happens when a
stage fails, how many stages run at once, whether a resume may reuse completed
work, how far a cancellation reaches, and whether randomness without a seed is
permitted at all.

**The split between the policy and the plan's steps is the split between when and
what.** Two fields of this object reach the plan's identity - the failure policy
and the retry ceiling - because both change *which stages run*. The rest do not:
the execution mode, the worker width and the cancellation scope change when work
happens and how a run is stopped, and a study executed four-wide is the same study
executed one at a time. :meth:`ResearchPolicy.identity_payload` is where that line
is drawn, and it is drawn once so that nothing else has to remember it.

**Unseeded randomness is refused by default, and never made invisible.** A plan
that permits it must say so, and a run that used it is marked non-deterministic on
the result and in the reproducibility assessment. The alternative - accepting a
seedless run quietly - produces an artefact indistinguishable from a reproducible
one, which is the failure the whole identity register exists to prevent.

**A bounded parallel policy must state its width.** There is no "as many as you
have cores": a plan with a forty-way branch would create forty threads on one
machine and eight on another, and while that changes no result it does change what
the run costs, which is a decision the plan should be making.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from aqrp.research.enums import (
    BudgetExhaustionPolicy,
    CancellationScope,
    ExecutionMode,
    FailurePolicy,
)
from aqrp.research.errors import ResearchPlanError
from aqrp.utils.hashing import hash_value

__all__ = ["MAX_WORKER_WIDTH", "MIN_WORKER_WIDTH", "ResearchPolicy"]

#: The largest worker width a plan may declare. A ceiling rather than a tuning
#: parameter: the point is that the number is finite and written down, so that a
#: plan cannot ask for one thread per branch and discover the limit at runtime.
MAX_WORKER_WIDTH = 64

#: The narrowest width a bounded-parallel policy may declare. A width of one is not
#: refused for being wrong but for being a lie: it is sequential execution wearing
#: the parallel label, and a result that says `bounded_parallel(1)` invites a reader
#: to believe the two modes were compared when they were not.
MIN_WORKER_WIDTH = 2


@dataclass(frozen=True, slots=True, kw_only=True)
class ResearchPolicy:
    """Every declared decision about how a plan runs.

    Attributes:
        failure_policy: What the run does with the stages that did not fail.
            Reaches the plan identity: it changes which stages run.
        execution_mode: Sequential or bounded-parallel. Recorded on the result and
            excluded from every identity.
        max_workers: How many stages may be in flight at once. Required and
            greater than one under ``BOUNDED_PARALLEL``; ignored under
            ``SEQUENTIAL``, where it is recorded as 1.
        max_retries_per_stage: The default retry ceiling for a step that does not
            declare its own. Zero means a stage is attempted once. Reaches the plan
            identity: a plan that retries runs different work.
        budget_exhaustion: What happens to running stages when a budget is reached.
        cancellation_scope: How far a cancellation reaches.
        reuse_completed_stages: Whether a resume may reuse a completed stage from a
            checkpoint instead of rerunning it. ``True`` is the useful default and
            is safe *because* a stage identity covers its upstream outputs - a
            stage whose inputs changed has a different identity and is not the
            stage in the checkpoint.
        allow_unseeded_randomness: Whether a stage may use randomness the plan did
            not seed. ``False`` refuses the run. ``True`` permits it and marks the
            run non-deterministic, which is recorded on the result and reduces the
            reproducibility assessment to ``PARTIAL`` at best.
        max_iterations: A ceiling on scheduling passes, as a guard against a
            pathologically large graph. ``None`` means the graph itself is the
            bound.

    Raises:
        ResearchPlanError: If a bounded-parallel policy declares a width outside
            ``2..MAX_WORKER_WIDTH``, if the retry ceiling is negative, or if
            ``max_iterations`` is declared and not positive.

    Example:
        >>> policy = ResearchPolicy()
        >>> policy.failure_policy
        <FailurePolicy.FAIL_FAST: 'fail_fast'>
        >>> policy.effective_width
        1
        >>> wide = ResearchPolicy(execution_mode=ExecutionMode.BOUNDED_PARALLEL, max_workers=4)
        >>> wide.effective_width
        4
        >>> wide.identity_payload() == policy.identity_payload()
        True
    """

    failure_policy: FailurePolicy = FailurePolicy.FAIL_FAST
    execution_mode: ExecutionMode = ExecutionMode.SEQUENTIAL
    max_workers: int = 1
    max_retries_per_stage: int = 0
    budget_exhaustion: BudgetExhaustionPolicy = BudgetExhaustionPolicy.DRAIN
    cancellation_scope: CancellationScope = CancellationScope.PENDING_ONLY
    reuse_completed_stages: bool = True
    allow_unseeded_randomness: bool = False
    max_iterations: int | None = None

    def __post_init__(self) -> None:
        """Validate the declaration where it is written.

        Raises:
            ResearchPlanError: If the width, the retry ceiling or the iteration
                ceiling is unusable.
        """
        if self.execution_mode is ExecutionMode.BOUNDED_PARALLEL and not (
            MIN_WORKER_WIDTH <= self.max_workers <= MAX_WORKER_WIDTH
        ):
            message = (
                f"a bounded-parallel policy must declare a width between 2 and {MAX_WORKER_WIDTH}"
            )
            raise ResearchPlanError(
                message,
                context={"field": "max_workers", "value": self.max_workers},
            )
        if self.max_retries_per_stage < 0:
            message = "a retry ceiling cannot be negative"
            raise ResearchPlanError(
                message,
                context={"field": "max_retries_per_stage", "value": self.max_retries_per_stage},
            )
        if self.max_iterations is not None and self.max_iterations < 1:
            message = "a declared iteration ceiling must be positive"
            raise ResearchPlanError(
                message, context={"field": "max_iterations", "value": self.max_iterations}
            )

    @property
    def effective_width(self) -> int:
        """Return how many stages may actually be in flight.

        Returns:
            ``1`` under ``SEQUENTIAL``, whatever was declared under
            ``BOUNDED_PARALLEL``. A sequential policy that declared a width of
            eight still runs one at a time; the mode is the authority.
        """
        return self.max_workers if self.execution_mode is ExecutionMode.BOUNDED_PARALLEL else 1

    @property
    def is_parallel(self) -> bool:
        """Return whether more than one stage may run at once."""
        return self.effective_width > 1

    @property
    def stops_on_first_failure(self) -> bool:
        """Return whether a single stage failure ends the run."""
        return self.failure_policy is FailurePolicy.FAIL_FAST

    def identity_payload(self) -> dict[str, Any]:
        """Return the part of this policy that reaches the plan's identity.

        Two fields, and the docstring at the top of this module says why: the
        failure policy and the retry ceiling change which stages run, so they are
        part of the specification. The execution mode, the width, the cancellation
        scope, the resume behaviour and the iteration ceiling change only when and
        how work happens, so they are not.

        Returns:
            The canonical payload.
        """
        return {
            "failure_policy": self.failure_policy.value,
            "max_retries_per_stage": self.max_retries_per_stage,
        }

    def fingerprint(self) -> str:
        """Return the digest of the whole policy, identity-bearing or not.

        Returns:
            The digest. Recorded on a checkpoint so that a resume can report a
            changed execution policy even when the plan identity is unchanged.
        """
        return hash_value({"kind": "research-policy", **self.describe()})

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view.

        Returns:
            Every field, with the effective width resolved so a reader does not
            have to apply the mode themselves.
        """
        return {
            "allow_unseeded_randomness": self.allow_unseeded_randomness,
            "budget_exhaustion": self.budget_exhaustion.value,
            "cancellation_scope": self.cancellation_scope.value,
            "effective_width": self.effective_width,
            "execution_mode": self.execution_mode.value,
            "failure_policy": self.failure_policy.value,
            "max_iterations": self.max_iterations,
            "max_retries_per_stage": self.max_retries_per_stage,
            "max_workers": self.max_workers,
            "reuse_completed_stages": self.reuse_completed_stages,
        }

    def __str__(self) -> str:
        """Render the policy as a short operator-readable line."""
        return (
            f"policy: {self.failure_policy.value}, {self.execution_mode.value}"
            f"(width {self.effective_width}), retries {self.max_retries_per_stage}"
        )
