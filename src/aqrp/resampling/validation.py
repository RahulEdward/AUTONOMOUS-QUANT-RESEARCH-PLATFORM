"""Resampling validation: checking the output against the input that made it.

A resample has properties that must hold whatever the timeframes, the calendar
or the execution mode, and every one of them is cheap to check against the
source series. This module checks them.

The point is not that the kernel is suspected. It is that the *inputs* are: a
series with a duplicate timestamp, a bar whose high is below its low, a plan
built against a session catalogue that does not match the data. Each of those
produces output that is wrong in a way that looks entirely normal, and each is
caught here by comparing the output against the input rather than by inspecting
either alone.

Six invariants, in the order a failure is worth knowing about:

``conservation``
    Every source bar landed in exactly one output bar, or was reported dropped.
    A source bar that vanished silently is the worst failure available, because
    the output is still a valid-looking series.
``extremes``
    Each output high is the maximum of its source highs, each low the minimum.
``endpoints``
    Each output open is its first source bar's open, each close its last source
    bar's close.
``volume``
    Volume sums, to floating-point tolerance.
``ordering``
    Output timestamps strictly increase and land on their bucket boundaries.
``containment``
    Every output bar's ``low <= open, close <= high``, which the domain's own
    invariant requires and which a wrong grouping breaks.

**Every expected column is recomputed over the whole plan and then filtered.**
Reducing over the surviving buckets' offsets instead would be wrong in a way
that looks right: :func:`numpy.ufunc.reduceat` reads each segment as running to
the *next* offset, so a bucket dropped from the middle would fold its bars into
its neighbour, and the check would compare the engine's correct answer against
an expectation nothing produces.

Checking is optional and off the hot path by default. It costs roughly what the
resample itself does, which is worth paying once against a new vendor's data and
not worth paying on every conversion of a series already checked.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

import numpy as np

from aqrp.core.constants import FLOAT_TOLERANCE

if TYPE_CHECKING:
    from aqrp.domain.chunks import BarChunk
    from aqrp.resampling.boundaries import BoundaryPlan
    from aqrp.resampling.metadata import ResampleResult

__all__ = ["ResampleValidation", "validate_resample"]

#: Relative tolerance for the volume and price comparisons. Summing a hundred
#: million float64 volumes accumulates rounding, so an exact comparison would
#: report a failure on a correct result; this is loose enough to absorb that and
#: far tighter than any real discrepancy.
_RELATIVE_TOLERANCE: Final[float] = 1e-9

#: The invariants reported when a conversion produced nothing to compare.
_TRIVIAL_CHECKS: Final[tuple[str, ...]] = (
    "extremes",
    "endpoints",
    "volume",
    "ordering",
    "containment",
)


@dataclass(frozen=True, slots=True)
class ResampleValidation:
    """The verdict on one conversion.

    Attributes:
        checks: Invariant name to whether it held.
        failures: One sentence per broken invariant, naming the first bar that
            broke it. A count alone sends the reader to a debugger.
        source_bars: How many bars went in.
        output_bars: How many came out.
        accounted: How many source bars were accounted for - aggregated into an
            output bar, or reported dropped.

    Example:
        >>> verdict = ResampleValidation(checks={"volume": True}, source_bars=10)
        >>> verdict.ok
        True
        >>> verdict.summary()
        'valid: 1 check passed over 10 source bars'
    """

    checks: dict[str, bool] = field(default_factory=dict)
    failures: tuple[str, ...] = ()
    source_bars: int = 0
    output_bars: int = 0
    accounted: int = 0

    @property
    def ok(self) -> bool:
        """Return whether every invariant held."""
        return all(self.checks.values()) and not self.failures

    @property
    def passed(self) -> int:
        """Return how many invariants held."""
        return sum(1 for held in self.checks.values() if held)

    def describe(self) -> dict[str, Any]:
        """Return the verdict as a JSON-ready mapping."""
        return {
            "ok": self.ok,
            "checks": dict(self.checks),
            "failures": list(self.failures),
            "source_bars": self.source_bars,
            "output_bars": self.output_bars,
            "accounted": self.accounted,
        }

    def summary(self) -> str:
        """Return a one-line human summary."""
        if self.ok:
            plural = "s" if self.passed != 1 else ""
            return (
                f"valid: {self.passed} check{plural} passed over {self.source_bars:,} source bars"
            )
        return f"INVALID: {'; '.join(self.failures)}"


@dataclass(frozen=True, slots=True)
class _Expected:
    """What a correct resample would have produced, per surviving bucket.

    Attributes:
        open: First source open of each bucket.
        high: Largest source high.
        low: Smallest source low.
        close: Last source close.
        volume: Summed source volume.
    """

    open: np.ndarray[Any, np.dtype[np.float64]]
    high: np.ndarray[Any, np.dtype[np.float64]]
    low: np.ndarray[Any, np.dtype[np.float64]]
    close: np.ndarray[Any, np.dtype[np.float64]]
    volume: np.ndarray[Any, np.dtype[np.float64]]


def validate_resample(
    source: BarChunk, result: ResampleResult, plan: BoundaryPlan
) -> ResampleValidation:
    """Check a conversion's output against the series that produced it.

    Args:
        source: The bars that went in.
        result: What came out, with its metadata.
        plan: The grouping used, which is what makes the per-bucket comparison
            possible without re-deriving it.

    Returns:
        The verdict. Every check runs even after one fails, because a caller
        looking at a broken conversion wants the whole picture rather than the
        first thing that went wrong.

    Example:
        >>> import numpy as np
        >>> from aqrp.domain.chunks import BarChunk
        >>> from aqrp.resampling.engine import Resampler
        >>> from aqrp.resampling.rules import ResampleRule
        >>> stamps = np.arange(
        ...     np.datetime64("2026-08-03T00:00", "ns"),
        ...     np.datetime64("2026-08-03T06:00", "ns"),
        ...     np.timedelta64(5, "m"),
        ... )
        >>> price = np.linspace(1.0, 2.0, len(stamps))
        >>> chunk = BarChunk.from_arrays(
        ...     stamps, price, price * 1.01, price * 0.99, price, np.ones(len(stamps))
        ... )
        >>> resampler = Resampler(ResampleRule.of("1h", "5m"))
        >>> verdict = validate_resample(
        ...     chunk, resampler.resample(chunk), resampler.plan(chunk.timestamps)
        ... )
        >>> verdict.ok
        True
        >>> sorted(verdict.checks)
        ['conservation', 'containment', 'endpoints', 'extremes', 'ordering', 'volume']
    """
    output = result.chunk
    kept = source if not plan.keep.size else source.mask(plan.keep)
    checks: dict[str, bool] = {}
    failures: list[str] = []

    accounted = plan.kept + plan.dropped
    checks["conservation"] = accounted == len(source)
    if not checks["conservation"]:
        failures.append(f"conservation: {len(source)} source bars in, {accounted} accounted for")

    if not len(plan) or not len(output):
        for name in _TRIVIAL_CHECKS:
            checks.setdefault(name, True)
        return ResampleValidation(
            checks=checks,
            failures=tuple(failures),
            source_bars=len(source),
            output_bars=len(output),
            accounted=accounted,
        )

    dropped_partial = result.report.dropped_partial if result.report else 0
    keep = _surviving(plan, output, dropped_partial)
    expected = _expected(kept, plan, keep)

    _check_extremes(output, expected, checks, failures)
    _check_endpoints(output, expected, checks, failures)
    _check_volume(output, expected, checks, failures)
    _check_ordering(output, plan, keep, checks, failures)
    _check_containment(output, checks, failures)

    return ResampleValidation(
        checks=checks,
        failures=tuple(failures),
        source_bars=len(source),
        output_bars=len(output),
        accounted=accounted,
    )


def _expected(
    source: BarChunk, plan: BoundaryPlan, keep: np.ndarray[Any, np.dtype[np.bool_]]
) -> _Expected:
    """Recompute every output column independently of the engine.

    Args:
        source: The kept source bars.
        plan: The grouping.
        keep: Which buckets survived into the output.

    Returns:
        The expected columns, reduced over every planned bucket and then
        restricted to the surviving ones - never reduced over the survivors'
        offsets, which would fold a dropped bucket's bars into its neighbour.
    """
    starts = plan.starts
    ends = plan.ends()
    return _Expected(
        open=source.open[starts][keep],
        high=np.maximum.reduceat(source.high, starts)[keep],
        low=np.minimum.reduceat(source.low, starts)[keep],
        close=source.close[ends][keep],
        volume=np.add.reduceat(source.volume, starts)[keep],
    )


def _surviving(
    plan: BoundaryPlan, output: BarChunk, dropped_partial: int
) -> np.ndarray[Any, np.dtype[np.bool_]]:
    """Return which of the plan's buckets are present in the output.

    Args:
        plan: The grouping.
        output: The bars that came out.
        dropped_partial: How many bars the partial policy discarded.

    Returns:
        One boolean per planned bucket. Matched by instant rather than by
        position, because the dropped bars are not necessarily contiguous, and
        against both ends because a close-stamped series carries the bucket's
        closing instant rather than its opening one.
    """
    if not dropped_partial:
        return np.ones(len(plan), dtype=bool)
    stamps = output.timestamps.astype("int64")
    return np.isin(plan.opens, stamps) | np.isin(plan.closes, stamps)


def _check_extremes(
    output: BarChunk,
    expected: _Expected,
    checks: dict[str, bool],
    failures: list[str],
) -> None:
    """Check that each output high and low is its bucket's extreme.

    Args:
        output: The output bars.
        expected: The independently recomputed columns.
        checks: Verdict mapping, modified in place.
        failures: Failure sentences, appended to.
    """
    high_ok = bool(np.allclose(output.high, expected.high, rtol=_RELATIVE_TOLERANCE, atol=0.0))
    low_ok = bool(np.allclose(output.low, expected.low, rtol=_RELATIVE_TOLERANCE, atol=0.0))
    checks["extremes"] = high_ok and low_ok
    if not high_ok:
        failures.append(_mismatch("high", output.timestamps, output.high, expected.high))
    if not low_ok:
        failures.append(_mismatch("low", output.timestamps, output.low, expected.low))


def _check_endpoints(
    output: BarChunk,
    expected: _Expected,
    checks: dict[str, bool],
    failures: list[str],
) -> None:
    """Check that each output open and close comes from the right source bar.

    Args:
        output: The output bars.
        expected: The independently recomputed columns.
        checks: Verdict mapping, modified in place.
        failures: Failure sentences, appended to.
    """
    open_ok = bool(np.array_equal(output.open, expected.open))
    close_ok = bool(np.array_equal(output.close, expected.close))
    checks["endpoints"] = open_ok and close_ok
    if not open_ok:
        failures.append(_mismatch("open", output.timestamps, output.open, expected.open))
    if not close_ok:
        failures.append(_mismatch("close", output.timestamps, output.close, expected.close))


def _check_volume(
    output: BarChunk,
    expected: _Expected,
    checks: dict[str, bool],
    failures: list[str],
) -> None:
    """Check that volume is conserved bucket by bucket.

    Args:
        output: The output bars.
        expected: The independently recomputed columns.
        checks: Verdict mapping, modified in place.
        failures: Failure sentences, appended to.
    """
    held = bool(
        np.allclose(output.volume, expected.volume, rtol=_RELATIVE_TOLERANCE, atol=FLOAT_TOLERANCE)
    )
    checks["volume"] = held
    if not held:
        failures.append(_mismatch("volume", output.timestamps, output.volume, expected.volume))


def _check_ordering(
    output: BarChunk,
    plan: BoundaryPlan,
    keep: np.ndarray[Any, np.dtype[np.bool_]],
    checks: dict[str, bool],
    failures: list[str],
) -> None:
    """Check that output timestamps increase and land on bucket boundaries.

    Args:
        output: The output bars.
        plan: The grouping.
        keep: Which buckets survived into the output.
        checks: Verdict mapping, modified in place.
        failures: Failure sentences, appended to.
    """
    strictly_increasing = output.is_strictly_sorted
    stamps = output.timestamps.astype("int64")
    on_boundary = bool(
        np.array_equal(stamps, plan.opens[keep]) or np.array_equal(stamps, plan.closes[keep])
    )
    checks["ordering"] = strictly_increasing and on_boundary
    if not strictly_increasing:
        failures.append("ordering: output timestamps do not strictly increase")
    if not on_boundary:
        failures.append("ordering: output timestamps do not land on bucket boundaries")


def _check_containment(output: BarChunk, checks: dict[str, bool], failures: list[str]) -> None:
    """Check that every output bar's open and close lie inside its range.

    Args:
        output: The output bars.
        checks: Verdict mapping, modified in place.
        failures: Failure sentences, appended to.
    """
    inside = (
        (output.low <= output.open)
        & (output.open <= output.high)
        & (output.low <= output.close)
        & (output.close <= output.high)
        & (output.low <= output.high)
    )
    held = bool(np.all(inside))
    checks["containment"] = held
    if not held:
        first = int(np.argmin(inside))
        failures.append(
            f"containment: bar at {output.timestamps[first]} has open or close outside its range"
        )


def _mismatch(
    column: str,
    stamps: np.ndarray[Any, np.dtype[np.datetime64]],
    actual: np.ndarray[Any, np.dtype[np.float64]],
    expected: np.ndarray[Any, np.dtype[np.float64]],
) -> str:
    """Return a sentence naming the first bar where two columns disagree.

    Args:
        column: Which column.
        stamps: Output timestamps.
        actual: What the resample produced.
        expected: What it should have produced.

    Returns:
        The sentence.
    """
    differing = np.flatnonzero(~np.isclose(actual, expected, rtol=_RELATIVE_TOLERANCE))
    if not differing.size:  # pragma: no cover - only reachable if allclose disagrees
        return f"{column}: values differ"
    first = int(differing[0])
    return (
        f"{column}: bar at {stamps[first]} is {actual[first]!r}, "
        f"expected {expected[first]!r} ({differing.size} bar(s) differ)"
    )
