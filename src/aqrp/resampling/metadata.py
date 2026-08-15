"""Metadata for every generated bar, and the report for the whole conversion.

An aggregated bar looks exactly like a bar that was delivered. That is the
problem this module exists to solve: a four-hour bar built from sixteen
one-minute bars and a four-hour bar built from two are the same six numbers, and
the second one is mostly a gap.

:class:`BarMetadata` carries, per output bar, how many source bars went into it,
how many should have, what fraction that is, and whether the bucket before it was
empty. All of it is columnar and produced in the same pass as the bars, so
carrying it costs almost nothing - which matters, because metadata that costs
something is metadata that gets turned off.

**Completeness is measured against the bucket's own duration**, not against the
target timeframe's nominal length. The distinction is the whole point:

* a nine-hour London session bar expects 540 one-minute bars, not the 1,440 a
  nominal day would;
* a New York day on the spring-forward Sunday expects 23 hours, not 24;
* an exchange half day expects the hours the venue was actually open.

Dividing the nominal length instead would mark every one of those partial, which
is the same as marking none of them - a flag that fires on every unusual day is
a flag nobody reads. Where the rule declares no source timeframe there is nothing
to divide by, and the *modal* observed count stands in: the number of source bars
a typical output bar contained, whatever the vendor claimed the cadence was.

A half day is still the case that proves the design. An exchange that closes at
13:00 produces a daily bar with half the usual bars. It is not corrupt, it is not
a gap, and against the nominal day it is not complete - but against the session
that actually ran, it is, and that is what the report should say.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

import numpy as np

from aqrp.domain.chunks import TIMESTAMP_DTYPE
from aqrp.resampling.timeframes import TimeframeClass, classify, fixed_seconds

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from aqrp.domain.chunks import BarChunk
    from aqrp.resampling.boundaries import BoundaryPlan
    from aqrp.resampling.rules import ResampleRule

__all__ = ["BarMetadata", "ResampleReport", "ResampleResult", "build_metadata"]

#: Completeness at or above which a bar is not reported as partial, when the
#: rule sets no threshold of its own. Anything short of every expected source
#: bar is short of complete, so the default is exact.
DEFAULT_COMPLETENESS: Final[float] = 1.0

#: Nanoseconds in a second, for turning a bucket's duration into a bar count.
_NANOSECONDS_PER_SECOND: Final[int] = 1_000_000_000


@dataclass(frozen=True, slots=True)
class BarMetadata:
    """Per-bar provenance for a resampled series.

    Attributes:
        source_bars: How many source bars each output bar aggregates.
        expected_bars: How many it should have contained.
        completeness: ``source_bars / expected_bars``, clipped to ``1.0``.
        is_partial: Whether the bar fell short of the completeness threshold.
        opens: Each bucket's opening instant.
        closes: Each bucket's closing instant, exclusive.
        first_source: The timestamp of each bar's earliest source bar.
        last_source: The timestamp of each bar's latest source bar.
        follows_gap: Whether the bucket immediately before this bar contained no
            source bars at all. Distinct from ``is_partial``: a bar can be
            complete and still follow a hole, and a study that discards partial
            bars would otherwise not notice the hole beside them.

    Example:
        >>> import numpy as np
        >>> from aqrp.domain.timeframe import Timeframe
        >>> from aqrp.resampling.boundaries import fixed_plan
        >>> from aqrp.resampling.rules import ResampleRule
        >>> stamps = np.array(
        ...     ["2026-08-03T00:00", "2026-08-03T00:30", "2026-08-03T01:00"],
        ...     dtype="datetime64[ns]",
        ... )
        >>> plan = fixed_plan(stamps, Timeframe.parse("1h"))
        >>> meta = build_metadata(plan, stamps, ResampleRule.of("1h", "30m"))
        >>> meta.source_bars.tolist(), meta.completeness.round(2).tolist()
        ([2, 1], [1.0, 0.5])
        >>> meta.is_partial.tolist()
        [False, True]
    """

    source_bars: NDArray[np.int64]
    expected_bars: NDArray[np.int64]
    completeness: NDArray[np.float64]
    is_partial: NDArray[np.bool_]
    opens: NDArray[np.datetime64]
    closes: NDArray[np.datetime64]
    first_source: NDArray[np.datetime64]
    last_source: NDArray[np.datetime64]
    follows_gap: NDArray[np.bool_]

    def __len__(self) -> int:
        """Return how many bars are described."""
        return int(self.source_bars.shape[0])

    @property
    def partial_count(self) -> int:
        """Return how many bars fell short of complete."""
        return int(np.count_nonzero(self.is_partial))

    @property
    def gap_count(self) -> int:
        """Return how many bars follow an empty bucket."""
        return int(np.count_nonzero(self.follows_gap))

    @property
    def mean_completeness(self) -> float:
        """Return the mean completeness across every bar, or ``0.0`` if empty."""
        return float(np.mean(self.completeness)) if len(self) else 0.0

    def complete_mask(self) -> NDArray[np.bool_]:
        """Return the bars that met the completeness threshold.

        Returns:
            One boolean per bar. The mask a study applies when every bar must
            represent a full interval.
        """
        return ~self.is_partial

    def select(self, keep: NDArray[np.bool_]) -> BarMetadata:
        """Return the metadata for a subset of the bars.

        Args:
            keep: One boolean per bar.

        Returns:
            The filtered metadata, so that dropping partial bars from a series
            does not leave its metadata describing bars that are gone.
        """
        return BarMetadata(
            source_bars=self.source_bars[keep],
            expected_bars=self.expected_bars[keep],
            completeness=self.completeness[keep],
            is_partial=self.is_partial[keep],
            opens=self.opens[keep],
            closes=self.closes[keep],
            first_source=self.first_source[keep],
            last_source=self.last_source[keep],
            follows_gap=self.follows_gap[keep],
        )

    def describe(self) -> dict[str, Any]:
        """Return a JSON-ready summary."""
        return {
            "bars": len(self),
            "partial": self.partial_count,
            "following_gap": self.gap_count,
            "mean_completeness": round(self.mean_completeness, 4),
            "source_bars": int(self.source_bars.sum()) if len(self) else 0,
        }


@dataclass(frozen=True, slots=True)
class ResampleReport:
    """What one conversion did, in numbers a reviewer can check.

    Attributes:
        rule: The rule that was executed.
        source_bars: How many bars went in.
        output_bars: How many came out, after any partial bars were dropped.
        dropped_source: How many source bars fell outside every bucket - a
            weekend against a session-anchored rule, a print inside an exchange
            halt. Zero for every clock-based target, which tiles the timeline.
        dropped_partial: How many output bars were discarded for being
            incomplete.
        seconds: Wall time the conversion took.
        notes: Anything a reader should know that the counts do not say.

    Example:
        >>> from aqrp.resampling.rules import ResampleRule
        >>> report = ResampleReport(rule=ResampleRule.of("1h", "5m"), source_bars=120)
        >>> report.summary()
        '5m -> 1h (UTC, labelled at open): 120 bars in, 0 out'
    """

    rule: ResampleRule
    source_bars: int = 0
    output_bars: int = 0
    dropped_source: int = 0
    dropped_partial: int = 0
    seconds: float = 0.0
    notes: tuple[str, ...] = ()

    @property
    def compression(self) -> float:
        """Return how many source bars each output bar averages."""
        return self.source_bars / self.output_bars if self.output_bars else 0.0

    @property
    def bars_per_second(self) -> float:
        """Return the throughput, in source bars per second of wall time."""
        return self.source_bars / self.seconds if self.seconds > 0 else 0.0

    def describe(self) -> dict[str, Any]:
        """Return the report as a JSON-ready mapping."""
        return {
            "rule": self.rule.describe(),
            "source_bars": self.source_bars,
            "output_bars": self.output_bars,
            "dropped_source": self.dropped_source,
            "dropped_partial": self.dropped_partial,
            "compression": round(self.compression, 3),
            "seconds": round(self.seconds, 4),
            "bars_per_second": round(self.bars_per_second, 1),
            "notes": list(self.notes),
        }

    def summary(self) -> str:
        """Return a one-line human summary."""
        parts = [f"{self.rule}: {self.source_bars:,} bars in, {self.output_bars:,} out"]
        if self.dropped_source:
            parts.append(f"{self.dropped_source:,} source bars outside every bucket")
        if self.dropped_partial:
            parts.append(f"{self.dropped_partial:,} partial bars dropped")
        return "; ".join(parts)

    def with_notes(self, *notes: str) -> ResampleReport:
        """Return a copy carrying further notes.

        Args:
            *notes: The notes to append.

        Returns:
            A new report.
        """
        return ResampleReport(
            rule=self.rule,
            source_bars=self.source_bars,
            output_bars=self.output_bars,
            dropped_source=self.dropped_source,
            dropped_partial=self.dropped_partial,
            seconds=self.seconds,
            notes=(*self.notes, *notes),
        )


@dataclass(frozen=True, slots=True)
class ResampleResult:
    """The bars a conversion produced, with their provenance and its report.

    Attributes:
        chunk: The output bars.
        columns: Auxiliary columns, aggregated by their declared policy.
        metadata: Per-bar provenance.
        report: What the conversion did.

    Example:
        >>> import numpy as np
        >>> from aqrp.domain.chunks import BarChunk
        >>> from aqrp.resampling.engine import Resampler
        >>> from aqrp.resampling.rules import ResampleRule
        >>> stamps = np.arange(
        ...     np.datetime64("2026-08-03T00:00", "ns"),
        ...     np.datetime64("2026-08-03T04:00", "ns"),
        ...     np.timedelta64(15, "m"),
        ... )
        >>> ones = np.ones(len(stamps))
        >>> chunk = BarChunk.from_arrays(stamps, ones, ones, ones, ones, ones)
        >>> result = Resampler(ResampleRule.of("1h", "15m")).resample(chunk)
        >>> len(result), result.report.output_bars
        (4, 4)
    """

    chunk: BarChunk
    columns: dict[str, NDArray[np.float64]] = field(default_factory=dict)
    metadata: BarMetadata | None = None
    report: ResampleReport | None = None

    def __len__(self) -> int:
        """Return how many bars were produced."""
        return len(self.chunk)

    def describe(self) -> dict[str, Any]:
        """Return a JSON-ready summary of the whole result."""
        return {
            "bars": len(self.chunk),
            "columns": sorted(self.columns),
            "metadata": self.metadata.describe() if self.metadata else None,
            "report": self.report.describe() if self.report else None,
        }


def build_metadata(
    plan: BoundaryPlan,
    timestamps: NDArray[np.datetime64],
    rule: ResampleRule,
) -> BarMetadata:
    """Build per-bar provenance for a plan.

    Args:
        plan: The grouping the bars were aggregated under.
        timestamps: The *source* timestamps, in the same order the plan indexes.
        rule: The rule that was executed, supplying the expected source count
            and the completeness threshold.

    Returns:
        The metadata.

    The expectation comes from the **bucket's own duration** divided by the
    source's, whenever the rule declares a fixed source. That is the only
    definition that is right in every case the engine produces: a nine-hour
    London session bar expects 540 one-minute bars and not the 1,440 a nominal
    day would, a New York day on the spring-forward Sunday expects 23 hours and
    not 24, and an exchange half day expects the hours the venue was actually
    open. Dividing the *target's nominal* length instead would mark every one of
    those partial, which is the same as marking none of them.

    Where the source is not declared, the *modal* observed count stands in - the
    number of source bars a typical output bar contained. The mode rather than
    the mean or the maximum: a series with one long session and two hundred
    normal ones should call the two hundred complete, and the maximum would call
    every one of them partial.
    """
    counts = plan.counts()
    if not len(plan):
        return _empty_metadata()

    kept = timestamps if not plan.keep.size else timestamps[plan.keep]
    starts = plan.starts
    ends = plan.ends()

    expected = _expected_counts(plan, rule, counts)
    completeness = np.clip(counts / np.maximum(expected, 1), 0.0, 1.0)
    threshold = rule.min_completeness or DEFAULT_COMPLETENESS

    # A bucket is "followed by a gap" when the previous *bucket* is not adjacent
    # to it: the plan only emits buckets that contain bars, so a hole shows up as
    # a discontinuity between one bucket's close and the next one's open.
    follows_gap = np.zeros(len(plan), dtype=bool)
    if len(plan) > 1:
        follows_gap[1:] = plan.opens[1:] > plan.closes[:-1]

    return BarMetadata(
        source_bars=counts,
        expected_bars=expected,
        completeness=completeness,
        is_partial=completeness < threshold,
        opens=plan.open_timestamps(),
        closes=plan.close_timestamps(),
        first_source=kept[starts],
        last_source=kept[ends],
        follows_gap=follows_gap,
    )


def _expected_counts(
    plan: BoundaryPlan, rule: ResampleRule, counts: NDArray[np.int64]
) -> NDArray[np.int64]:
    """Return how many source bars each output bar should have contained.

    Args:
        plan: The grouping, which knows each bucket's real duration.
        rule: The rule, which may declare the source timeframe.
        counts: The observed counts, for the fallback.

    Returns:
        One expectation per output bar: the bucket's duration divided by the
        source's when the source is a declared fixed timeframe, and the modal
        observed count otherwise. Never below one, so that no completeness
        fraction divides by zero.
    """
    source = rule.source
    if source is not None and classify(source) is TimeframeClass.FIXED:
        step = fixed_seconds(source) * _NANOSECONDS_PER_SECOND
        durations = (plan.closes - plan.opens).astype(np.int64)
        return np.maximum(durations // step, 1).astype(np.int64)
    return np.full(len(plan), _modal(counts), dtype=np.int64)


def _modal(counts: NDArray[np.int64]) -> int:
    """Return the most frequent source-bar count in a series.

    Args:
        counts: One count per output bar.

    Returns:
        The mode, or ``1`` for an empty input so that no division by zero
        follows.
    """
    if not counts.size:
        return 1
    values, occurrences = np.unique(counts, return_counts=True)
    return int(values[int(np.argmax(occurrences))])


def _empty_metadata() -> BarMetadata:
    """Return metadata describing no bars.

    Returns:
        Empty arrays with the right dtypes, so a caller never special-cases
        ``None``.
    """
    empty_int = np.zeros(0, dtype=np.int64)
    empty_time = np.zeros(0, dtype=TIMESTAMP_DTYPE)
    return BarMetadata(
        source_bars=empty_int,
        expected_bars=empty_int.copy(),
        completeness=np.zeros(0, dtype=np.float64),
        is_partial=np.zeros(0, dtype=bool),
        opens=empty_time,
        closes=empty_time.copy(),
        first_source=empty_time.copy(),
        last_source=empty_time.copy(),
        follows_gap=np.zeros(0, dtype=bool),
    )
