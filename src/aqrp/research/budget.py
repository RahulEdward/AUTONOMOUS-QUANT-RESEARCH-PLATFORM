"""What a run is allowed to spend, and the ledger that watches it spend it.

Two objects with one job between them. :class:`ResearchBudget` is a frozen
declaration - seven optional ceilings, every one of them written down by the plan -
and :class:`ResearchBudgetLedger` is the mutable counter the scheduler consults
before it launches anything.

**The orchestrator's budget is its own, and a child module's budget is still
authoritative.** Module 021 enforces its own candidate and wall-clock limits inside
a search, and this layer does not reach into them or override them. What this layer
owns is the total across a plan: a plan with four optimisation stages, each
correctly limited to two hundred candidates, can still consume eight hundred, and
Module 021 is not the layer that can see that. Where the two disagree the tighter
one wins, because both are ceilings and neither is a target.

**There is no profitability budget.** Not a Sharpe floor, not a drawdown ceiling,
not "stop when something works". Every dimension here counts *work*, and the reason
is the same one that shapes the rest of this package: a budget that could read a
result is a stopping rule fitted to an outcome, and a run that stopped because it
had found something is indistinguishable in the record from one that stopped
because it had spent its allowance. A plan that wants to stop on a measured value
declares a :class:`~aqrp.research.stopping.PlanCondition`, where it is visible.

**Exhaustion is recorded, not raised.** :meth:`ResearchBudgetLedger.may_launch`
returns the dimension that is exhausted, or ``None``. The scheduler stops launching
new work, finishes what is already running according to
:class:`~aqrp.research.enums.BudgetExhaustionPolicy`, records the exact termination
reason and preserves every partial result. Raising on the last stage of a
nine-hour study would throw away the eight hours in front of it.

**Wall clock is measured and never fingerprinted.** It is the one dimension that
comes from a clock. It reaches the result as metadata and reaches no identity, so
two runs of one plan that took different amounts of time still fingerprint
identically - which is the whole point of §12 of this module's contract.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.core.clock import SystemClock
from aqrp.research.enums import BudgetDimension
from aqrp.research.errors import ResearchPlanError
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from aqrp.core.clock import Clock

__all__ = ["BudgetConsumption", "ResearchBudget", "ResearchBudgetLedger"]


@dataclass(frozen=True, slots=True, kw_only=True)
class ResearchBudget:
    """The ceilings a plan declared for one run.

    Every field is ``None`` by default, meaning *undeclared*, which is not the same
    as *unlimited-and-fine*: an undeclared dimension is simply not enforced by this
    layer, and the plan says so out loud rather than inheriting a number somebody
    picked. A plan that wants a bound writes one down.

    Attributes:
        max_stages: How many stages may be launched. Counts launches, so a retried
            stage counts twice - a plan that retries is doing more work.
        max_backtests: How many backtests the run may consume in total, summed from
            what the handlers report.
        max_candidates: How many optimisation candidates the run may consume in
            total, across every Module 021 stage in the plan.
        max_wall_clock_seconds: How long the run may take. Measured from a clock,
            recorded as metadata, and never fingerprinted.
        max_artifacts: How many artefacts the run may record.
        max_retries: How many stage retries the run may perform in total. Separate
            from a step's own ``retries`` ceiling, which bounds one step; this
            bounds the run.
        max_compute_units: Caller-defined compute units. Optional in the strongest
            sense - a plan that declares none never consults the dimension, and a
            handler that reports none contributes zero.

    Raises:
        ResearchPlanError: If any declared ceiling is negative, or if a declared
            wall-clock budget is not finite.

    Example:
        >>> budget = ResearchBudget(max_stages=8, max_backtests=64)
        >>> budget.is_declared
        True
        >>> budget.limit_for(BudgetDimension.STAGES)
        8
        >>> budget.limit_for(BudgetDimension.ARTIFACTS) is None
        True
    """

    max_stages: int | None = None
    max_backtests: int | None = None
    max_candidates: int | None = None
    max_wall_clock_seconds: float | None = None
    max_artifacts: int | None = None
    max_retries: int | None = None
    max_compute_units: float | None = None

    def __post_init__(self) -> None:
        """Validate the declaration where it is written.

        Raises:
            ResearchPlanError: If a ceiling is negative or non-finite.
        """
        for field_name, value in self._declared().items():
            if not math.isfinite(value):
                message = "a budget ceiling must be a finite number"
                raise ResearchPlanError(message, context={"field": field_name})
            if value < 0:
                message = "a budget ceiling cannot be negative"
                raise ResearchPlanError(message, context={"field": field_name, "value": value})

    def _declared(self) -> dict[str, float]:
        """Return the ceilings this budget actually declared.

        Returns:
            A mapping of field name to value, omitting every undeclared field.
        """
        return {
            name: value
            for name, value in (
                ("max_stages", self.max_stages),
                ("max_backtests", self.max_backtests),
                ("max_candidates", self.max_candidates),
                ("max_wall_clock_seconds", self.max_wall_clock_seconds),
                ("max_artifacts", self.max_artifacts),
                ("max_retries", self.max_retries),
                ("max_compute_units", self.max_compute_units),
            )
            if value is not None
        }

    @property
    def is_declared(self) -> bool:
        """Return whether the plan bounded anything at all.

        Returns:
            ``True`` if at least one ceiling is set. A plan with no budget is
            permitted - it is a declaration that the graph itself is the bound -
            and the result says so rather than implying a limit was enforced.
        """
        return bool(self._declared())

    @property
    def declared_dimensions(self) -> tuple[BudgetDimension, ...]:
        """Return the dimensions this budget bounds, in enumeration order.

        Returns:
            The bounded dimensions.
        """
        return tuple(
            dimension for dimension in BudgetDimension if self.limit_for(dimension) is not None
        )

    def limit_for(self, dimension: BudgetDimension) -> float | None:
        """Return the ceiling declared for one dimension.

        Args:
            dimension: The dimension.

        Returns:
            The ceiling, or ``None`` when the plan declared none.
        """
        return {
            BudgetDimension.STAGES: self.max_stages,
            BudgetDimension.BACKTESTS: self.max_backtests,
            BudgetDimension.CANDIDATES: self.max_candidates,
            BudgetDimension.WALL_CLOCK: self.max_wall_clock_seconds,
            BudgetDimension.ARTIFACTS: self.max_artifacts,
            BudgetDimension.RETRIES: self.max_retries,
            BudgetDimension.COMPUTE: self.max_compute_units,
        }[dimension]

    def fingerprint(self) -> str:
        """Return the digest of this declaration.

        Returns:
            The digest, over every declared ceiling including the wall-clock one.
            The *limit* is part of the specification even though the *elapsed time*
            is not part of any identity: two plans that allow different amounts of
            work are two different plans.
        """
        return hash_value({"kind": "research-budget", **self._declared()})

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view.

        Returns:
            The declared ceilings and the fingerprint. Undeclared ceilings are
            absent rather than rendered as ``null``, so a reader can tell "not
            bounded" from "bounded at nothing".
        """
        return {
            "declared": self.is_declared,
            "fingerprint": self.fingerprint(),
            "limits": self._declared(),
        }

    def __str__(self) -> str:
        """Render the budget as a short operator-readable line."""
        if not self.is_declared:
            return "budget: none declared"
        rendered = ", ".join(f"{key}={value:g}" for key, value in sorted(self._declared().items()))
        return f"budget: {rendered}"


@dataclass(frozen=True, slots=True, kw_only=True)
class BudgetConsumption:
    """What one run actually spent.

    A frozen snapshot taken from the ledger, so that a result carries the numbers
    rather than a live counter somebody could still increment.

    Attributes:
        stages_launched: Stages launched, retries included.
        backtests: Backtests the handlers reported consuming.
        candidates: Optimisation candidates the handlers reported consuming.
        wall_clock_seconds: Elapsed seconds. Metadata: never fingerprinted.
        artifacts: Artefacts recorded.
        retries: Stage retries performed.
        compute_units: Caller-defined compute units reported.
        exhausted: The dimension that stopped the run, when one did.

    Example:
        >>> spend = BudgetConsumption(stages_launched=3, backtests=1)
        >>> spend.describe()["stages_launched"]
        3
    """

    stages_launched: int = 0
    backtests: int = 0
    candidates: int = 0
    wall_clock_seconds: float = 0.0
    artifacts: int = 0
    retries: int = 0
    compute_units: float = 0.0
    exhausted: BudgetDimension | None = None

    def value_for(self, dimension: BudgetDimension) -> float:
        """Return what was spent in one dimension.

        Args:
            dimension: The dimension.

        Returns:
            The amount consumed.
        """
        return {
            BudgetDimension.STAGES: float(self.stages_launched),
            BudgetDimension.BACKTESTS: float(self.backtests),
            BudgetDimension.CANDIDATES: float(self.candidates),
            BudgetDimension.WALL_CLOCK: self.wall_clock_seconds,
            BudgetDimension.ARTIFACTS: float(self.artifacts),
            BudgetDimension.RETRIES: float(self.retries),
            BudgetDimension.COMPUTE: self.compute_units,
        }[dimension]

    def fingerprint(self) -> str:
        """Return the digest of the consumption, excluding wall-clock time.

        Returns:
            The digest. Wall-clock seconds are deliberately excluded: two identical
            runs consume identical work and different amounts of time, and a
            fingerprint that included the clock would make every rerun look like a
            different study.
        """
        return hash_value(
            {
                "artifacts": self.artifacts,
                "backtests": self.backtests,
                "candidates": self.candidates,
                "compute_units": self.compute_units,
                "exhausted": self.exhausted.value if self.exhausted else "",
                "kind": "research-budget-consumption",
                "retries": self.retries,
                "stages_launched": self.stages_launched,
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view.

        Returns:
            Every counter, the exhausted dimension when there was one, and the
            work fingerprint.
        """
        return {
            "artifacts": self.artifacts,
            "backtests": self.backtests,
            "candidates": self.candidates,
            "compute_units": self.compute_units,
            "exhausted": self.exhausted.value if self.exhausted else None,
            "fingerprint": self.fingerprint(),
            "retries": self.retries,
            "stages_launched": self.stages_launched,
            "wall_clock_seconds": round(self.wall_clock_seconds, 6),
        }

    def __str__(self) -> str:
        """Render the consumption as a short operator-readable line."""
        return (
            f"spent: {self.stages_launched} stage(s), {self.backtests} backtest(s), "
            f"{self.candidates} candidate(s), {self.artifacts} artefact(s), "
            f"{self.wall_clock_seconds:.3f}s"
        )


class ResearchBudgetLedger:
    """Counts what a run has spent and answers whether it may spend more.

    One ledger per run. It is the only mutable object in this module, and every
    method on it is either a question or a recorded increment - there is no way to
    reduce a counter, because a budget that could be given back is not a budget.

    Example:
        >>> from aqrp.core.clock import FrozenClock
        >>> from datetime import UTC, datetime
        >>> clock = FrozenClock(datetime(2026, 1, 1, tzinfo=UTC))
        >>> ledger = ResearchBudgetLedger(ResearchBudget(max_stages=2), clock=clock)
        >>> ledger.may_launch() is None
        True
        >>> ledger.record_launch()
        >>> ledger.record_launch()
        >>> ledger.may_launch()
        <BudgetDimension.STAGES: 'stages'>
    """

    __slots__ = (
        "_artifacts",
        "_backtests",
        "_budget",
        "_candidates",
        "_clock",
        "_compute",
        "_exhausted",
        "_retries",
        "_stages",
        "_started",
    )

    def __init__(self, budget: ResearchBudget, *, clock: Clock | None = None) -> None:
        """Build a ledger over a declaration.

        Args:
            budget: What the plan allowed.
            clock: Where elapsed time comes from. Injected rather than read from
                the module, so that a caller can drive a run against a
                :class:`~aqrp.core.clock.FrozenClock` and get a deterministic
                wall-clock reading - which is what makes a wall-clock budget
                testable at all.
        """
        self._budget = budget
        self._clock: Clock = clock or SystemClock()
        self._started: float = self._clock.monotonic()
        self._stages = 0
        self._backtests = 0
        self._candidates = 0
        self._artifacts = 0
        self._retries = 0
        self._compute = 0.0
        self._exhausted: BudgetDimension | None = None

    @property
    def budget(self) -> ResearchBudget:
        """Return the declaration this ledger enforces."""
        return self._budget

    @property
    def elapsed(self) -> float:
        """Return seconds since the ledger was built.

        Returns:
            The elapsed monotonic seconds. Metadata everywhere it is used.
        """
        return self._clock.monotonic() - self._started

    @property
    def exhausted_dimension(self) -> BudgetDimension | None:
        """Return the dimension that has been found exhausted, if any."""
        return self._exhausted

    def record_launch(self, count: int = 1) -> None:
        """Record that stages were launched.

        Args:
            count: How many.
        """
        self._stages += count

    def record_retry(self, count: int = 1) -> None:
        """Record that retries were performed.

        Args:
            count: How many.
        """
        self._retries += count

    def record_artifacts(self, count: int = 1) -> None:
        """Record that artefacts were written.

        Args:
            count: How many.
        """
        self._artifacts += count

    def record_work(
        self,
        *,
        backtests: int = 0,
        candidates: int = 0,
        compute_units: float = 0.0,
    ) -> None:
        """Record the work a stage reported consuming.

        The numbers come from the handler, which is the only thing that knows them:
        this layer never counts a backtest by inspecting a result, because a result
        it had to open is a result it could have read.

        Args:
            backtests: Backtests consumed.
            candidates: Optimisation candidates consumed.
            compute_units: Caller-defined compute units consumed.
        """
        self._backtests += backtests
        self._candidates += candidates
        self._compute += compute_units

    def may_launch(self) -> BudgetDimension | None:
        """Return the dimension that forbids launching more work, if any.

        Checked before every launch, in enumeration order so that a run which
        breaches two ceilings at once always reports the same one.

        Returns:
            The exhausted dimension, or ``None`` when the run may continue. The
            answer is remembered: once a dimension is found exhausted it stays
            recorded on the ledger, so the termination reason is available even
            after the run has drained.
        """
        for dimension in BudgetDimension:
            limit = self._budget.limit_for(dimension)
            if limit is None:
                continue
            if self.snapshot().value_for(dimension) >= limit:
                self._exhausted = dimension
                return dimension
        return None

    def snapshot(self) -> BudgetConsumption:
        """Return an immutable view of what has been spent.

        Returns:
            The consumption, including the current elapsed time and the exhausted
            dimension when one has been found.
        """
        return BudgetConsumption(
            stages_launched=self._stages,
            backtests=self._backtests,
            candidates=self._candidates,
            wall_clock_seconds=self.elapsed,
            artifacts=self._artifacts,
            retries=self._retries,
            compute_units=self._compute,
            exhausted=self._exhausted,
        )

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view.

        Returns:
            The declaration and the consumption side by side.
        """
        return {"budget": self._budget.describe(), "consumed": self.snapshot().describe()}

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return (
            f"ResearchBudgetLedger(stages={self._stages}, backtests={self._backtests}, "
            f"candidates={self._candidates}, exhausted={self._exhausted})"
        )
