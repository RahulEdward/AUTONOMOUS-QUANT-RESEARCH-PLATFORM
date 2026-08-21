"""What a fit is allowed to consume, and the ledger that watches it.

Two objects with one job between them. :class:`ResourceBudget` is a frozen declaration
of up to six ceilings; :class:`ResourceLedger` counts against them and refuses before
the work rather than during it.

**Every dimension counts work, and none reads a result.** Samples, features, cells,
parameters, iterations, wall clock. There is no ceiling here expressed in terms of an
error, an accuracy or a score, because a budget that could read an outcome is a
stopping rule fitted to that outcome — and a fit that stopped because it was doing well
is indistinguishable in the artefact from one that stopped because it ran out of
allowance.

**Refusal happens before the allocation wherever the size is knowable.** A caller who
asked to fit a matrix twice their cell ceiling finds out immediately, not after numpy
has tried to allocate it. That is the whole practical value of the ``CELLS``
dimension: rows and columns are each individually reasonable at ten million and one
thousand, and their product is not.

**This module allocates nothing across models.** A budget applies to *one* fit. There
is no mechanism here for spending a shared allowance across several candidate models,
because deciding which candidate deserves more of a shared budget is a search — and
allocating budget between candidates is exactly what successive halving and Hyperband
are. Those belong to the module that records how many candidates it reached.

**Wall clock is measured and never fingerprinted.** It is the one dimension read from a
clock. It reaches the fit result as metadata and reaches no identity, so two fits of one
specification that took different amounts of time still have one identity.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.core.clock import SystemClock
from aqrp.ml.enums import ResourceDimension
from aqrp.ml.errors import ModelSpecError, ResourceExhaustedError
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from aqrp.core.clock import Clock

__all__ = ["ResourceBudget", "ResourceLedger", "ResourceUsage"]


@dataclass(frozen=True, slots=True, kw_only=True)
class ResourceBudget:
    """The ceilings a caller declared for one fit.

    Every field is ``None`` by default, meaning *undeclared* — which is not the same as
    *unlimited-and-fine*. An undeclared dimension is simply not enforced, and the
    specification says so rather than inheriting a number somebody picked.

    Attributes:
        max_samples: Training rows.
        max_features: Feature columns.
        max_cells: Rows times columns. The dimension that actually bounds memory, and
            the one worth declaring when the other two look individually harmless.
        max_parameters: Fitted parameters, which bounds the stored artefact.
        max_iterations: Solver iterations, for the fits that iterate.
        max_wall_clock_seconds: Elapsed seconds. Metadata everywhere; never
            fingerprinted into an identity.

    Raises:
        ModelSpecError: If a declared ceiling is negative or not finite.

    Example:
        >>> budget = ResourceBudget(max_samples=10_000, max_cells=1_000_000)
        >>> budget.is_declared
        True
        >>> budget.limit_for(ResourceDimension.SAMPLES)
        10000
        >>> budget.limit_for(ResourceDimension.ITERATIONS) is None
        True
    """

    max_samples: int | None = None
    max_features: int | None = None
    max_cells: int | None = None
    max_parameters: int | None = None
    max_iterations: int | None = None
    max_wall_clock_seconds: float | None = None

    def __post_init__(self) -> None:
        """Validate the declaration where it is written.

        Raises:
            ModelSpecError: If a ceiling is negative or not finite.
        """
        for name, value in self._declared().items():
            if not math.isfinite(value):
                message = "a resource ceiling must be a finite number"
                raise ModelSpecError(message, context={"field": name})
            if value < 0:
                message = "a resource ceiling cannot be negative"
                raise ModelSpecError(message, context={"field": name, "value": value})

    def _declared(self) -> dict[str, float]:
        """Return the ceilings this budget actually declared.

        Returns:
            A mapping of field name to value, omitting every undeclared field.
        """
        return {
            name: value
            for name, value in (
                ("max_samples", self.max_samples),
                ("max_features", self.max_features),
                ("max_cells", self.max_cells),
                ("max_parameters", self.max_parameters),
                ("max_iterations", self.max_iterations),
                ("max_wall_clock_seconds", self.max_wall_clock_seconds),
            )
            if value is not None
        }

    @property
    def is_declared(self) -> bool:
        """Return whether the caller bounded anything at all."""
        return bool(self._declared())

    def limit_for(self, dimension: ResourceDimension) -> float | None:
        """Return the ceiling declared for one dimension.

        Args:
            dimension: The dimension.

        Returns:
            The ceiling, or ``None`` when none was declared.
        """
        return {
            ResourceDimension.SAMPLES: self.max_samples,
            ResourceDimension.FEATURES: self.max_features,
            ResourceDimension.CELLS: self.max_cells,
            ResourceDimension.PARAMETERS: self.max_parameters,
            ResourceDimension.ITERATIONS: self.max_iterations,
            ResourceDimension.WALL_CLOCK: self.max_wall_clock_seconds,
        }[dimension]

    def check(self, dimension: ResourceDimension, observed: float) -> None:
        """Refuse if one dimension exceeds its declared ceiling.

        Args:
            dimension: Which ceiling.
            observed: What was measured or is about to be allocated.

        Raises:
            ResourceExhaustedError: If the observation exceeds the ceiling.
        """
        limit = self.limit_for(dimension)
        if limit is not None and observed > limit:
            message = "the fit exceeds a declared resource ceiling"
            raise ResourceExhaustedError(
                message,
                context={
                    "dimension": dimension.value,
                    "limit": limit,
                    "observed": observed,
                },
            )

    def check_shape(self, *, rows: int, columns: int) -> None:
        """Refuse a design matrix that is too large, before it is built.

        Args:
            rows: How many observations.
            columns: How many features.

        Raises:
            ResourceExhaustedError: If the rows, the columns or their product exceeds a
                declared ceiling. Checked in that order, so a caller who breached two at
                once always hears about the same one.
        """
        self.check(ResourceDimension.SAMPLES, rows)
        self.check(ResourceDimension.FEATURES, columns)
        self.check(ResourceDimension.CELLS, rows * columns)

    def fingerprint(self) -> str:
        """Return the digest of the declaration.

        Returns:
            The digest, over every declared ceiling including the wall-clock one. The
            *limit* is part of the specification even though the *elapsed time* is not
            part of any identity: two fits allowed different amounts of work are two
            different specifications.
        """
        return hash_value({"kind": "ml-resource-budget", **self._declared()})

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view.

        Returns:
            The declared ceilings and the fingerprint. Undeclared ceilings are absent
            rather than rendered as ``null``, so a reader can tell "not bounded" from
            "bounded at nothing".
        """
        return {
            "declared": self.is_declared,
            "fingerprint": self.fingerprint(),
            "limits": self._declared(),
        }

    def __str__(self) -> str:
        """Render the budget as one operator-readable line."""
        if not self.is_declared:
            return "budget: none declared"
        rendered = ", ".join(f"{key}={value:g}" for key, value in sorted(self._declared().items()))
        return f"budget: {rendered}"


@dataclass(frozen=True, slots=True, kw_only=True)
class ResourceUsage:
    """What one fit actually consumed.

    Attributes:
        samples: Training rows.
        features: Feature columns.
        cells: Rows times columns.
        parameters: Fitted parameters.
        iterations: Solver iterations.
        wall_clock_seconds: Elapsed seconds. Metadata: never fingerprinted.
        exhausted: The dimension that stopped the fit, when one did.

    Example:
        >>> usage = ResourceUsage(samples=100, features=4)
        >>> usage.cells
        400
    """

    samples: int = 0
    features: int = 0
    parameters: int = 0
    iterations: int = 0
    wall_clock_seconds: float = 0.0
    exhausted: ResourceDimension | None = None

    @property
    def cells(self) -> int:
        """Return rows times columns."""
        return self.samples * self.features

    def fingerprint(self) -> str:
        """Return the digest of the consumption, excluding wall-clock time.

        Returns:
            The digest. Wall-clock seconds are deliberately excluded: two identical fits
            consume identical work and different amounts of time, and a fingerprint that
            included the clock would make every rerun look like a different fit.
        """
        return hash_value(
            {
                "exhausted": self.exhausted.value if self.exhausted else "",
                "features": self.features,
                "iterations": self.iterations,
                "kind": "ml-resource-usage",
                "parameters": self.parameters,
                "samples": self.samples,
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view."""
        return {
            "cells": self.cells,
            "exhausted": self.exhausted.value if self.exhausted else None,
            "features": self.features,
            "fingerprint": self.fingerprint(),
            "iterations": self.iterations,
            "parameters": self.parameters,
            "samples": self.samples,
            "wall_clock_seconds": round(self.wall_clock_seconds, 6),
        }

    def __str__(self) -> str:
        """Render the consumption as one operator-readable line."""
        return (
            f"used: {self.samples} x {self.features} = {self.cells} cell(s), "
            f"{self.parameters} parameter(s), {self.iterations} iteration(s), "
            f"{self.wall_clock_seconds:.3f}s"
        )


class ResourceLedger:
    """Counts what one fit has consumed and answers whether it may consume more.

    One ledger per fit. Every method is a question or a recorded increment; there is no
    way to reduce a counter, because a budget that could be given back is not a budget.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.core.clock import FrozenClock
        >>> clock = FrozenClock(datetime(2026, 1, 1, tzinfo=UTC))
        >>> ledger = ResourceLedger(ResourceBudget(max_iterations=2), clock=clock)
        >>> ledger.record_iterations(2)
        >>> ledger.exceeded() is None
        True
        >>> ledger.record_iterations(3)
        >>> ledger.exceeded()
        <ResourceDimension.ITERATIONS: 'iterations'>
    """

    __slots__ = (
        "_budget",
        "_clock",
        "_exhausted",
        "_features",
        "_iterations",
        "_parameters",
        "_samples",
        "_started",
    )

    def __init__(self, budget: ResourceBudget, *, clock: Clock | None = None) -> None:
        """Build a ledger over a declaration.

        Args:
            budget: What the caller allowed.
            clock: Where elapsed time comes from. Injected rather than read from the
                module, so a caller can drive a fit against a
                :class:`~aqrp.core.clock.FrozenClock` and get a deterministic
                wall-clock reading — which is what makes a wall-clock budget testable.
        """
        self._budget = budget
        self._clock: Clock = clock or SystemClock()
        self._started = self._clock.monotonic()
        self._samples = 0
        self._features = 0
        self._parameters = 0
        self._iterations = 0
        self._exhausted: ResourceDimension | None = None

    @property
    def budget(self) -> ResourceBudget:
        """Return the declaration this ledger enforces."""
        return self._budget

    @property
    def elapsed(self) -> float:
        """Return seconds since the ledger was built."""
        return self._clock.monotonic() - self._started

    def record_shape(self, *, rows: int, columns: int) -> None:
        """Record the design matrix's shape, refusing if it is too large.

        Args:
            rows: How many observations.
            columns: How many features.

        Raises:
            ResourceExhaustedError: If the shape exceeds a declared ceiling.
        """
        self._budget.check_shape(rows=rows, columns=columns)
        self._samples = rows
        self._features = columns

    def record_parameters(self, count: int) -> None:
        """Record how many parameters were fitted, refusing if there are too many.

        Args:
            count: The parameter count.

        Raises:
            ResourceExhaustedError: If it exceeds the declared ceiling.
        """
        self._budget.check(ResourceDimension.PARAMETERS, count)
        self._parameters = count

    def record_iterations(self, count: int) -> None:
        """Record how many solver iterations were taken.

        Args:
            count: The iteration count. Recorded rather than refused: by the time a
                fit reports its iterations it has already done them, and raising would
                discard a completed model over a ceiling that was already breached.
                :meth:`exceeded` is what reports it.
        """
        self._iterations = count

    def exceeded(self) -> ResourceDimension | None:
        """Return the dimension that is over its ceiling, if any.

        Checked in enumeration order, so a fit that breached two at once always reports
        the same one.

        Returns:
            The exhausted dimension, or ``None``. The answer is remembered: once a
            dimension is found exhausted it stays recorded on the ledger, so the reason
            survives on the usage snapshot.
        """
        for dimension in ResourceDimension:
            limit = self._budget.limit_for(dimension)
            if limit is None:
                continue
            if getattr(self.snapshot(), _FIELDS[dimension]) > limit:
                self._exhausted = dimension
                return dimension
        return None

    def snapshot(self) -> ResourceUsage:
        """Return an immutable view of what has been consumed."""
        return ResourceUsage(
            samples=self._samples,
            features=self._features,
            parameters=self._parameters,
            iterations=self._iterations,
            wall_clock_seconds=self.elapsed,
            exhausted=self._exhausted,
        )

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view."""
        return {"budget": self._budget.describe(), "used": self.snapshot().describe()}

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return (
            f"ResourceLedger(samples={self._samples}, features={self._features}, "
            f"parameters={self._parameters}, exhausted={self._exhausted})"
        )


#: Which :class:`ResourceUsage` attribute each dimension reads. A table rather than a
#: chain of conditions, so the mapping is checkable at a glance.
_FIELDS: dict[ResourceDimension, str] = {
    ResourceDimension.SAMPLES: "samples",
    ResourceDimension.FEATURES: "features",
    ResourceDimension.CELLS: "cells",
    ResourceDimension.PARAMETERS: "parameters",
    ResourceDimension.ITERATIONS: "iterations",
    ResourceDimension.WALL_CLOCK: "wall_clock_seconds",
}
