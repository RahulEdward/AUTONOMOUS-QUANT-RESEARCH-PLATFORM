"""What a run is allowed to spend, and the only reasons it may stop early.

Two values and one ledger. :class:`BudgetSpec` says how much the run may spend;
:class:`StoppingSpec` says which explicitly configured conditions end it before the
budget does; :class:`BudgetLedger` is the mutable counter the engine consults, and
it is the only thing in the package that reads a clock.

**The budget is enforced, not suggested.** The engine asks the ledger before every
batch and after every result, and it stops on the first bound that binds. A search
that ran four hundred and six evaluations under a four-hundred budget would make
every multiple-testing figure downstream wrong by six, which is small until it is
the difference that mattered.

**A run never stops because a candidate was unprofitable.** There is no rule in
this module that reads a P&L, a Sharpe ratio or a drawdown by itself. The only
value-sensitive stopping rules are the ones the caller wrote down - a threshold on
a **named objective**, with an operator and a number - and each is recorded in the
result and in the identity. Stopping a search early because the first few
candidates looked poor is a decision about the study, and the module refuses to
make it silently.

**Wall clock is checked between candidates, never inside one.** This module does
not interrupt a running evaluation: an evaluator that must enforce its own limit
raises :class:`~aqrp.optimization.errors.EvaluationTimeoutError` and the candidate
is recorded as a timeout. A budget that claimed to cap a single evaluation without
being able to interrupt it would be a promise the architecture cannot keep, and the
limitation is stated here rather than discovered later.

**Elapsed time is never part of an identity.** The ledger's counters describe what
a run did; the clock reaches the result's execution metadata and no fingerprint,
for the reason Module 020 excludes its own timestamps: an identity that moved on
each regeneration could not be compared with anything.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.optimization.constraints import compare
from aqrp.optimization.enums import CandidateStatus, ConstraintOperator, TerminationReason
from aqrp.optimization.errors import OptimizationConfigError
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

__all__ = ["BudgetLedger", "BudgetSpec", "StoppingSpec", "StoppingThreshold"]


@dataclass(frozen=True, slots=True, kw_only=True)
class BudgetSpec:
    """How much one optimisation run may spend.

    Attributes:
        max_candidates: How many candidates may be generated. ``None`` for as many
            as the searcher offers, which for a grid is its whole domain and for a
            stochastic searcher is unbounded - so a stochastic run with no candidate
            budget is refused rather than run forever.
        max_evaluations: How many candidates may actually be evaluated. Distinct
            from the candidate bound because a duplicate, a cache hit and a
            candidate skipped by a stopping rule are all generated and not
            evaluated.
        max_failures: How many failed candidates the run tolerates before stopping.
            ``None`` for no bound.
        max_seconds: The wall-clock bound, checked between candidates.
        max_parallel: How many candidates may be evaluated concurrently. One by
            default. Raising it never changes which candidates are generated, in
            what order they are recorded, or what is selected - see
            :mod:`aqrp.optimization.parallel`.

    Example:
        >>> budget = BudgetSpec(max_candidates=100, max_evaluations=100)
        >>> budget.is_bounded
        True
        >>> BudgetSpec().is_bounded
        False
    """

    max_candidates: int | None = None
    max_evaluations: int | None = None
    max_failures: int | None = None
    max_seconds: float | None = None
    max_parallel: int = 1

    def __post_init__(self) -> None:
        """Validate the bounds.

        Raises:
            OptimizationConfigError: If any bound is not positive. A budget of zero
                is a run that cannot happen, and it is a specification mistake
                rather than a way of asking for nothing.
        """
        for name in ("max_candidates", "max_evaluations", "max_failures"):
            value = getattr(self, name)
            if value is not None and value <= 0:
                message = "an optimisation budget bound must be positive"
                raise OptimizationConfigError(message, context={"bound": name, "value": value})
        if self.max_seconds is not None and (
            self.max_seconds <= 0 or not math.isfinite(self.max_seconds)
        ):
            message = "a wall-clock budget must be a positive, finite number of seconds"
            raise OptimizationConfigError(message, context={"max_seconds": self.max_seconds})
        if self.max_parallel < 1:
            message = "a run must be allowed at least one evaluation at a time"
            raise OptimizationConfigError(message, context={"max_parallel": self.max_parallel})

    @property
    def is_bounded(self) -> bool:
        """Return whether any bound is declared."""
        return any(
            bound is not None
            for bound in (
                self.max_candidates,
                self.max_evaluations,
                self.max_failures,
                self.max_seconds,
            )
        )

    @property
    def bounds_candidates(self) -> bool:
        """Return whether the number of candidates is bounded.

        Returns:
            Whether a candidate or evaluation bound is declared. A stochastic
            searcher with neither would never terminate, and the engine refuses such
            a run rather than picking a sample size for the caller.
        """
        return self.max_candidates is not None or self.max_evaluations is not None

    def fingerprint(self) -> str:
        """Return the digest identifying this budget."""
        return hash_value(
            {
                "max_candidates": self.max_candidates,
                "max_evaluations": self.max_evaluations,
                "max_failures": self.max_failures,
                "max_seconds": self.max_seconds,
                "max_parallel": self.max_parallel,
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the budget as a JSON-ready mapping."""
        return {
            "max_candidates": self.max_candidates,
            "max_evaluations": self.max_evaluations,
            "max_failures": self.max_failures,
            "max_seconds": self.max_seconds,
            "max_parallel": self.max_parallel,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        parts = [
            f"{name}={value}"
            for name, value in self.describe().items()
            if value is not None and name != "max_parallel"
        ]
        return ", ".join(parts) or "unbounded"


@dataclass(frozen=True, slots=True, kw_only=True)
class StoppingThreshold:
    """One explicitly configured objective threshold that ends a run.

    Attributes:
        objective_id: Which objective is watched.
        operator: How its value is compared with the threshold.
        value: The threshold.

    Example:
        >>> rule = StoppingThreshold(
        ...     objective_id="sharpe", operator=ConstraintOperator.AT_LEAST, value=2.0
        ... )
        >>> rule.met(2.5), rule.met(1.0), rule.met(None)
        (True, False, False)
    """

    objective_id: str
    operator: ConstraintOperator
    value: float

    def __post_init__(self) -> None:
        """Validate the rule.

        Raises:
            OptimizationConfigError: If it names no objective or its threshold is
                not finite.
        """
        if not self.objective_id.strip():
            message = "a stopping threshold must name the objective it watches"
            raise OptimizationConfigError(message, context={"value": self.value})
        if not math.isfinite(self.value):
            message = "a stopping threshold must be finite"
            raise OptimizationConfigError(message, context={"objective_id": self.objective_id})

    def met(self, observed: float | None) -> bool:
        """Return whether an observed objective value meets the rule.

        Args:
            observed: The value, or ``None`` when the objective has none.

        Returns:
            Whether the rule is met. A ``None`` never meets a rule: a run must not
            stop early because a candidate could not be measured.
        """
        if observed is None or not math.isfinite(observed):
            return False
        return compare(self.operator, observed, self.value)

    def describe(self) -> dict[str, Any]:
        """Return the rule as a JSON-ready mapping."""
        return {
            "objective_id": self.objective_id,
            "operator": str(self.operator),
            "value": self.value,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.objective_id} {self.operator.value} {self.value:g}"


@dataclass(frozen=True, slots=True, kw_only=True)
class StoppingSpec:
    """The conditions, other than the budget, under which a run ends early.

    Attributes:
        thresholds: Objective thresholds that end the run when met. Empty by
            default: a run with no threshold spends its budget.
        max_consecutive_infeasible: How many infeasible candidates in a row end the
            run. ``None`` for no rule - which is the default, because a long
            infeasible run is frequently the informative part of a study rather than
            a reason to abandon it.
        max_consecutive_failures: How many failed candidates in a row end the run.
        stop_at_first_feasible: Whether the first feasible candidate ends the run.
            For a caller looking for *any* configuration that satisfies a set of
            constraints, rather than the best one.
        fail_fast: Whether a single failed candidate ends the run. ``False`` by
            default, so one candidate meeting an unexpected shape does not discard
            the other three hundred and ninety-nine.

    Example:
        >>> StoppingSpec().is_declared
        False
        >>> StoppingSpec(max_consecutive_infeasible=25).is_declared
        True
    """

    thresholds: tuple[StoppingThreshold, ...] = ()
    max_consecutive_infeasible: int | None = None
    max_consecutive_failures: int | None = None
    stop_at_first_feasible: bool = False
    fail_fast: bool = False

    def __post_init__(self) -> None:
        """Validate the policy.

        Raises:
            OptimizationConfigError: If a consecutive-run bound is not positive.
        """
        for name in ("max_consecutive_infeasible", "max_consecutive_failures"):
            value = getattr(self, name)
            if value is not None and value <= 0:
                message = "a consecutive-run stopping bound must be positive"
                raise OptimizationConfigError(message, context={"bound": name, "value": value})

    @property
    def is_declared(self) -> bool:
        """Return whether any early-stopping rule was supplied."""
        return bool(
            self.thresholds
            or self.max_consecutive_infeasible is not None
            or self.max_consecutive_failures is not None
            or self.stop_at_first_feasible
            or self.fail_fast
        )

    def objective_ids(self) -> tuple[str, ...]:
        """Return the objectives the thresholds watch, sorted."""
        return tuple(sorted({item.objective_id for item in self.thresholds}))

    def fingerprint(self) -> str:
        """Return the digest identifying this policy."""
        return hash_value(
            {
                "thresholds": [item.describe() for item in self.thresholds],
                "max_consecutive_infeasible": self.max_consecutive_infeasible,
                "max_consecutive_failures": self.max_consecutive_failures,
                "stop_at_first_feasible": self.stop_at_first_feasible,
                "fail_fast": self.fail_fast,
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the policy as a JSON-ready mapping."""
        return {
            "thresholds": [item.describe() for item in self.thresholds],
            "max_consecutive_infeasible": self.max_consecutive_infeasible,
            "max_consecutive_failures": self.max_consecutive_failures,
            "stop_at_first_feasible": self.stop_at_first_feasible,
            "fail_fast": self.fail_fast,
            "declared": self.is_declared,
        }


class BudgetLedger:
    """The counters one run is enforced against.

    The only object in the package that reads a clock, and the only one that
    decides a run is over. Everything it counts appears on the result, because the
    number of candidates a search evaluated is the input to every multiple-testing
    correction a later module will apply.

    Example:
        >>> ledger = BudgetLedger(BudgetSpec(max_candidates=2), StoppingSpec())
        >>> ledger.may_generate() is None
        True
        >>> ledger.record_generated(2)
        >>> ledger.may_generate()
        <TerminationReason.MAX_CANDIDATES: 'max_candidates'>
    """

    __slots__ = (
        "_clock",
        "_evaluated",
        "_failure_streak",
        "_failures",
        "_generated",
        "_infeasible_streak",
        "_started",
        "budget",
        "stopping",
    )

    def __init__(
        self,
        budget: BudgetSpec,
        stopping: StoppingSpec,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Open a ledger.

        Args:
            budget: The bounds to enforce.
            stopping: The early-stopping rules to enforce.
            clock: The monotonic clock to read, injected so that a caller can make
                the wall-clock bound deterministic. Nothing it returns reaches an
                identity or a fingerprint.
        """
        self.budget = budget
        self.stopping = stopping
        self._clock = clock
        self._started = clock()
        self._generated = 0
        self._evaluated = 0
        self._failures = 0
        self._infeasible_streak = 0
        self._failure_streak = 0

    @property
    def generated(self) -> int:
        """Return how many candidates have been generated."""
        return self._generated

    @property
    def evaluated(self) -> int:
        """Return how many candidates have been evaluated."""
        return self._evaluated

    @property
    def failures(self) -> int:
        """Return how many candidates failed."""
        return self._failures

    @property
    def elapsed(self) -> float:
        """Return the seconds since the ledger was opened."""
        return self._clock() - self._started

    def record_generated(self, count: int = 1) -> None:
        """Record that candidates were produced by the searcher.

        Args:
            count: How many.
        """
        self._generated += count

    def record_result(self, status: CandidateStatus) -> None:
        """Record the outcome of one candidate.

        Args:
            status: What became of it. A skipped candidate counts as generated and
                not as evaluated, so a run whose grid held duplicates does not report
                a larger trial count than the number of backtests it ran.
        """
        if status is CandidateStatus.SKIPPED:
            return
        self._evaluated += 1
        if status in {CandidateStatus.ERROR, CandidateStatus.TIMEOUT, CandidateStatus.INVALID}:
            self._failures += 1
            self._failure_streak += 1
        else:
            self._failure_streak = 0
        if status is CandidateStatus.INFEASIBLE:
            self._infeasible_streak += 1
        elif status is CandidateStatus.SUCCESS:
            self._infeasible_streak = 0

    def may_generate(self) -> TerminationReason | None:
        """Return the reason the run must stop, or ``None`` to continue.

        Returns:
            The first bound that binds, checked before asking the searcher for more
            candidates: the candidate bound, the evaluation bound, the failure bound
            and then the wall clock. Order matters only for the reason recorded, and
            it is fixed so that two identical runs record the same one.
        """
        budget = self.budget
        if budget.max_candidates is not None and self._generated >= budget.max_candidates:
            return TerminationReason.MAX_CANDIDATES
        if budget.max_evaluations is not None and self._evaluated >= budget.max_evaluations:
            return TerminationReason.MAX_EVALUATIONS
        if budget.max_failures is not None and self._failures >= budget.max_failures:
            return TerminationReason.MAX_FAILURES
        if budget.max_seconds is not None and self.elapsed >= budget.max_seconds:
            return TerminationReason.WALL_CLOCK
        return None

    def after_result(
        self, status: CandidateStatus, objectives: Mapping[str, float | None]
    ) -> TerminationReason | None:
        """Return the reason the run must stop after one result, or ``None``.

        Args:
            status: What became of the candidate.
            objectives: Objective identifier to measured value, for the candidate
                just evaluated. Only the objectives an explicitly configured
                threshold watches are read.

        Returns:
            The stopping reason, or ``None``. Every rule here was written down by
            the caller: there is no condition under which this method stops a run
            because a candidate was merely unprofitable.
        """
        rules = self.stopping
        if rules.fail_fast and status in {
            CandidateStatus.ERROR,
            CandidateStatus.TIMEOUT,
            CandidateStatus.INVALID,
        }:
            return TerminationReason.FAIL_FAST
        if rules.stop_at_first_feasible and status is CandidateStatus.SUCCESS:
            return TerminationReason.FIRST_FEASIBLE
        if (
            rules.max_consecutive_infeasible is not None
            and self._infeasible_streak >= rules.max_consecutive_infeasible
        ):
            return TerminationReason.CONSECUTIVE_INFEASIBLE
        if (
            rules.max_consecutive_failures is not None
            and self._failure_streak >= rules.max_consecutive_failures
        ):
            return TerminationReason.MAX_FAILURES
        if status in {CandidateStatus.SUCCESS, CandidateStatus.INFEASIBLE}:
            for rule in rules.thresholds:
                if rule.met(objectives.get(rule.objective_id)):
                    return TerminationReason.OBJECTIVE_THRESHOLD
        return self.may_generate()

    def batch_size(self) -> int:
        """Return how many candidates may be asked for next.

        Returns:
            The parallel width, narrowed by whatever the candidate and evaluation
            bounds still allow. Never zero unless the run is already over, and never
            more than the budget permits - so a parallel run cannot overshoot a
            bound that a sequential one would have respected.
        """
        width = self.budget.max_parallel
        for bound, spent in (
            (self.budget.max_candidates, self._generated),
            (self.budget.max_evaluations, self._evaluated),
        ):
            if bound is not None:
                width = min(width, max(bound - spent, 0))
        return max(width, 0)

    def describe(self) -> dict[str, Any]:
        """Return what the run has spent, as a JSON-ready mapping.

        Returns:
            The counters and the elapsed seconds. The elapsed figure is reported and
            is in no identity.
        """
        return {
            "generated": self._generated,
            "evaluated": self._evaluated,
            "failures": self._failures,
            "infeasible_streak": self._infeasible_streak,
            "failure_streak": self._failure_streak,
            "elapsed_seconds": round(self.elapsed, 6),
            "budget": self.budget.describe(),
        }

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return (
            f"BudgetLedger(generated={self._generated}, evaluated={self._evaluated}, "
            f"failures={self._failures})"
        )
