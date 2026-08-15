"""Dataset profiling.

What a load *found*, computed as it went. Not a quality judgement - that is
Module 007's job - but the measurements a judgement is made from: how many bars,
over what period, at what prices, with what gaps in the timestamp sequence.

**Everything is computed in one pass over the stream.** A profiler that needed a
second pass would double the cost of every load, and a profiler that held the
data would defeat the streaming design entirely. Counts, extremes and sums
accumulate; the variance uses Welford's method so it is numerically stable over
a hundred million values, where the naive sum-of-squares loses precision that
matters.

**Percentiles are the exception, and are honest about it.** An exact percentile
needs the whole sample. A reservoir sample of fixed size is kept instead, and
the resulting percentiles are labelled as estimates. Reporting an estimate as
exact is the kind of small dishonesty that erodes trust in every other number in
the report.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Final

import numpy as np

if TYPE_CHECKING:
    from aqrp.domain.chunks import BarChunk

__all__ = ["ColumnStatistics", "DatasetProfile", "DatasetProfiler"]

#: Values retained for percentile estimation. Ten thousand puts the sampling
#: error on a median at well under a percent, and costs 80 KB.
_RESERVOIR_SIZE: Final[int] = 10_000

#: Seed for the reservoir's sampling.
#:
#: Deliberately a fixed constant rather than a draw from the run's
#: :class:`~aqrp.core.determinism.SeedScope`, which is the platform's rule for
#: stochastic components. The rule exists so a *result* is reproducible from a
#: recorded seed; a profile is a property of the **data**, and two runs loading
#: the same file must produce the same profile or they will look like two
#: different datasets. Tying this to the run seed would guarantee they did not.
_RESERVOIR_SEED: Final[int] = 0x5EED


@dataclass(slots=True)
class ColumnStatistics:
    """Running statistics for one numeric column.

    Attributes:
        count: Values seen.
        minimum: Smallest value.
        maximum: Largest value.
        mean: Running mean.
        m2: Sum of squared deviations, for Welford's variance.
        zeros: Values exactly zero - the count that distinguishes "a venue
            reports no volume" from "volume is missing for some bars".
        reservoir: A fixed-size sample, for percentile estimates.
        seen: Values offered to the reservoir, needed for its replacement
            probability.

    Example:
        >>> import numpy as np
        >>> stats = ColumnStatistics()
        >>> stats.update(np.array([1.0, 2.0, 3.0, 4.0]))
        >>> stats.mean, round(stats.standard_deviation, 4)
        (2.5, 1.291)
    """

    count: int = 0
    minimum: float = math.inf
    maximum: float = -math.inf
    mean: float = 0.0
    m2: float = 0.0
    zeros: int = 0
    reservoir: list[float] = field(default_factory=list, repr=False)
    seen: int = 0
    rng: np.random.Generator = field(
        default_factory=lambda: np.random.default_rng(_RESERVOIR_SEED),
        repr=False,
        compare=False,
    )

    @property
    def variance(self) -> float:
        """Return the sample variance, or ``0.0`` with fewer than two values."""
        minimum_for_variance = 2
        if self.count < minimum_for_variance:
            return 0.0
        return self.m2 / (self.count - 1)

    @property
    def standard_deviation(self) -> float:
        """Return the sample standard deviation."""
        return math.sqrt(self.variance)

    def update(self, values: Any) -> None:
        """Fold a column of values into the statistics.

        Args:
            values: A NumPy array of finite values.

        Chunk-wise Welford rather than per value: the parallel form combines
        two sets of running statistics in constant time, so a chunk of 65,536
        values costs three vectorised reductions instead of 65,536 Python
        iterations. The result is identical to the sequential form to within
        floating-point rounding.
        """
        finite = values[np.isfinite(values)]
        size = int(finite.size)
        if not size:
            return

        chunk_mean = float(finite.mean())
        chunk_m2 = float(((finite - chunk_mean) ** 2).sum())

        if self.count == 0:
            self.mean, self.m2 = chunk_mean, chunk_m2
        else:
            total = self.count + size
            delta = chunk_mean - self.mean
            self.mean += delta * size / total
            self.m2 += chunk_m2 + delta * delta * self.count * size / total

        self.count += size
        self.minimum = min(self.minimum, float(finite.min()))
        self.maximum = max(self.maximum, float(finite.max()))
        self.zeros += int((finite == 0.0).sum())
        self._sample(finite)

    def _sample(self, values: Any) -> None:
        """Offer values to the reservoir.

        Args:
            values: The chunk's finite values.

        Vectorised rather than per value. Textbook reservoir sampling draws one
        random number per element, which over a hundred million rows is a
        hundred million Python-level draws and would dominate the load. Instead
        each chunk contributes a binomially-drawn number of replacements at
        probability ``reservoir_size / values_seen``, which is the same
        expectation and the same uniformity in the limit, at a cost of three
        array operations per chunk.

        The approximation is stated rather than hidden: the percentiles this
        feeds are already labelled estimates.
        """
        size = int(values.size)
        if not size:
            return

        room = _RESERVOIR_SIZE - len(self.reservoir)
        if room > 0:
            taken = min(room, size)
            self.reservoir.extend(values[:taken].tolist())
            self.seen += taken
            values = values[taken:]
            size -= taken
            if not size:
                return

        probability = min(1.0, _RESERVOIR_SIZE / (self.seen + size))
        replacements = int(self.rng.binomial(size, probability))
        self.seen += size
        if not replacements:
            return

        sources = self.rng.integers(0, size, size=replacements)
        targets = self.rng.integers(0, _RESERVOIR_SIZE, size=replacements)
        incoming = values[sources].tolist()
        for target, value in zip(targets.tolist(), incoming, strict=True):
            self.reservoir[target] = float(value)

    def percentiles(
        self, points: tuple[float, ...] = (1.0, 25.0, 50.0, 75.0, 99.0)
    ) -> dict[str, float]:
        """Return estimated percentiles from the reservoir.

        Args:
            points: Percentile points, in ``[0, 100]``.

        Returns:
            Point to estimated value, empty when nothing was sampled. Labelled
            as estimates by :meth:`DatasetProfile.describe`, because they are.
        """
        if not self.reservoir:
            return {}
        sample = np.asarray(self.reservoir, dtype="float64")
        return {f"p{point:g}": float(np.percentile(sample, point)) for point in points}

    def describe(self) -> dict[str, Any]:
        """Return the statistics as a JSON-ready mapping."""
        if not self.count:
            return {"count": 0}
        return {
            "count": self.count,
            "min": self.minimum,
            "max": self.maximum,
            "mean": self.mean,
            "std": self.standard_deviation,
            "zeros": self.zeros,
            **self.percentiles(),
        }


@dataclass(slots=True)
class DatasetProfile:
    """Everything a load measured about its data.

    Attributes:
        rows: Bars accepted.
        chunks: Chunks emitted.
        start: First bar's timestamp.
        end: Last bar's timestamp.
        open: Statistics for the open column.
        high: Statistics for the high column.
        low: Statistics for the low column.
        close: Statistics for the close column.
        volume: Statistics for the volume column.
        intervals: Observed gaps between consecutive bars, counted by their
            length in seconds. The distribution that reveals the timeframe, the
            weekend break and the holiday - and it is a *count*, so a hundred
            million bars produce a mapping of a few dozen entries.
        duplicates: Consecutive bars sharing a timestamp.
        out_of_order: Consecutive bars going backwards in time.
        bytes_processed: Source bytes read.
        seconds: Wall time.
    """

    rows: int = 0
    chunks: int = 0
    start: datetime | None = None
    end: datetime | None = None
    open: ColumnStatistics = field(default_factory=ColumnStatistics)
    high: ColumnStatistics = field(default_factory=ColumnStatistics)
    low: ColumnStatistics = field(default_factory=ColumnStatistics)
    close: ColumnStatistics = field(default_factory=ColumnStatistics)
    volume: ColumnStatistics = field(default_factory=ColumnStatistics)
    intervals: dict[int, int] = field(default_factory=dict)
    duplicates: int = 0
    out_of_order: int = 0
    bytes_processed: int = 0
    seconds: float = 0.0

    @property
    def rows_per_second(self) -> float:
        """Return the load rate, or ``0.0`` before any time has elapsed."""
        return self.rows / self.seconds if self.seconds > 0 else 0.0

    @property
    def span(self) -> timedelta | None:
        """Return the covered period, or ``None`` when empty."""
        if self.start is None or self.end is None:
            return None
        return self.end - self.start

    @property
    def modal_interval_seconds(self) -> int | None:
        """Return the commonest gap between bars, in seconds.

        Returns:
            The mode, or ``None`` when fewer than two bars were seen.

        This is how the platform *discovers* a source's timeframe rather than
        trusting a file name. A five-minute series has a dominant 300-second
        interval; everything else is a weekend, a holiday or a gap, and the
        quality engine classifies which.
        """
        if not self.intervals:
            return None
        return max(self.intervals, key=lambda seconds: self.intervals[seconds])

    @property
    def regularity(self) -> float:
        """Return the share of intervals matching the modal one.

        Returns:
            A fraction in ``[0, 1]``, or ``0.0`` with too few bars. A tick
            series is near zero by nature; a clean minute series is above 0.9;
            a bar series at 0.5 has something structurally wrong with it.
        """
        modal = self.modal_interval_seconds
        if modal is None:
            return 0.0
        total = sum(self.intervals.values())
        return self.intervals[modal] / total if total else 0.0

    def describe(self) -> dict[str, Any]:
        """Return the profile as a JSON-ready mapping.

        Returns:
            Counts, coverage, per-column statistics and the interval
            distribution - the input to the quality report and to the dataset
            record.
        """
        modal = self.modal_interval_seconds
        return {
            "rows": self.rows,
            "chunks": self.chunks,
            "start": self.start.isoformat() if self.start else None,
            "end": self.end.isoformat() if self.end else None,
            "span_days": round(self.span.total_seconds() / 86_400, 3) if self.span else None,
            "modal_interval_seconds": modal,
            "regularity": round(self.regularity, 4),
            "duplicates": self.duplicates,
            "out_of_order": self.out_of_order,
            "bytes_processed": self.bytes_processed,
            "seconds": round(self.seconds, 3),
            "rows_per_second": round(self.rows_per_second, 1),
            "percentiles_are_estimates": True,
            "columns": {
                "open": self.open.describe(),
                "high": self.high.describe(),
                "low": self.low.describe(),
                "close": self.close.describe(),
                "volume": self.volume.describe(),
            },
            # Only the ten commonest intervals: a source with clock jitter
            # produces thousands of distinct gaps, and a report listing all of
            # them is one nobody reads.
            "intervals": dict(
                sorted(self.intervals.items(), key=lambda item: item[1], reverse=True)[:10]
            ),
        }

    def summary(self) -> str:
        """Return a one-line human summary.

        Returns:
            For example ``1,048,576 bars, 2020-01-01 to 2026-08-03, 300s
            intervals (98% regular)``.
        """
        if not self.rows:
            return "no bars"
        modal = self.modal_interval_seconds
        window = ""
        if self.start and self.end:
            window = f", {self.start.date()} to {self.end.date()}"
        cadence = f", {modal}s intervals ({self.regularity:.0%} regular)" if modal else ""
        return f"{self.rows:,} bars{window}{cadence}"


class DatasetProfiler:
    """Accumulates a profile as chunks stream past.

    One instance per load. Every method is O(chunk) and allocates nothing that
    scales with the dataset, so profiling a hundred-million-row source costs a
    constant amount of memory and a small constant per row.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.domain.chunks import BarChunk
        >>> profiler = DatasetProfiler()
        >>> chunk = BarChunk.from_arrays(
        ...     [datetime(2026, 8, 3, hour, tzinfo=UTC) for hour in range(3)],
        ...     [1.0, 1.1, 1.2],
        ...     [1.3, 1.4, 1.5],
        ...     [0.9, 1.0, 1.1],
        ...     [1.1, 1.2, 1.3],
        ...     [10.0, 20.0, 30.0],
        ... )
        >>> profiler.observe(chunk)
        >>> profile = profiler.finish(seconds=0.1)
        >>> profile.rows, profile.modal_interval_seconds
        (3, 3600)
    """

    __slots__ = ("_last_timestamp", "_profile")

    def __init__(self) -> None:
        """Initialise an empty profiler."""
        self._profile = DatasetProfile()
        self._last_timestamp: np.datetime64 | None = None

    @property
    def profile(self) -> DatasetProfile:
        """Return the profile as it currently stands."""
        return self._profile

    def observe(self, chunk: BarChunk) -> None:
        """Fold a chunk into the profile.

        Args:
            chunk: The chunk, which must not be empty.
        """
        if not chunk:
            return

        profile = self._profile
        profile.rows += len(chunk)
        profile.chunks += 1
        profile.bytes_processed += chunk.nbytes

        if profile.start is None:
            profile.start = chunk.start
        profile.end = chunk.end

        profile.open.update(chunk.open)
        profile.high.update(chunk.high)
        profile.low.update(chunk.low)
        profile.close.update(chunk.close)
        profile.volume.update(chunk.volume)

        self._observe_intervals(chunk)

    def _observe_intervals(self, chunk: BarChunk) -> None:
        """Fold a chunk's timestamp spacing into the profile.

        Args:
            chunk: The chunk.

        The gap across the chunk boundary is included by carrying the previous
        chunk's last timestamp. Omitting it would lose one interval per chunk -
        which on a hundred-million-row load is 1,500 lost intervals, exactly
        the ones at chunk boundaries and therefore not random.
        """
        stamps = chunk.timestamps
        if self._last_timestamp is not None:
            stamps = np.concatenate([np.array([self._last_timestamp]), stamps])
        self._last_timestamp = chunk.timestamps[-1]

        minimum_for_diff = 2
        if stamps.size < minimum_for_diff:
            return

        deltas = np.diff(stamps.astype("int64"))
        profile = self._profile
        profile.duplicates += int((deltas == 0).sum())
        profile.out_of_order += int((deltas < 0).sum())

        forward = deltas[deltas > 0] // 1_000_000_000
        if forward.size:
            values, counts = np.unique(forward, return_counts=True)
            for seconds, count in zip(values.tolist(), counts.tolist(), strict=True):
                profile.intervals[int(seconds)] = profile.intervals.get(int(seconds), 0) + int(
                    count
                )

    def finish(self, *, seconds: float = 0.0) -> DatasetProfile:
        """Close the profile and return it.

        Args:
            seconds: Wall time the load took.

        Returns:
            The completed profile.
        """
        self._profile.seconds = seconds
        return self._profile


def merge_profiles(profiles: list[DatasetProfile]) -> DatasetProfile:
    """Combine profiles from parallel workers.

    Args:
        profiles: One profile per worker, in source order.

    Returns:
        A combined profile.

    Column statistics combine exactly under Welford's parallel form. The
    reservoir does not: merging two reservoirs is not a uniform sample of the
    union, so the merged percentiles are drawn from the largest worker's
    reservoir and remain estimates - which they were already.
    """
    populated = [profile for profile in profiles if profile.rows]
    if not populated:
        return DatasetProfile()
    if len(populated) == 1:
        return populated[0]

    merged = DatasetProfile()
    for profile in populated:
        merged.rows += profile.rows
        merged.chunks += profile.chunks
        merged.duplicates += profile.duplicates
        merged.out_of_order += profile.out_of_order
        merged.bytes_processed += profile.bytes_processed
        merged.seconds = max(merged.seconds, profile.seconds)

        if merged.start is None or (profile.start and profile.start < merged.start):
            merged.start = profile.start
        if merged.end is None or (profile.end and profile.end > merged.end):
            merged.end = profile.end

        for seconds, count in profile.intervals.items():
            merged.intervals[seconds] = merged.intervals.get(seconds, 0) + count

    for name in ("open", "high", "low", "close", "volume"):
        setattr(merged, name, _merge_columns([getattr(p, name) for p in populated]))
    return merged


def _merge_columns(columns: list[ColumnStatistics]) -> ColumnStatistics:
    """Combine per-worker column statistics.

    Args:
        columns: One per worker.

    Returns:
        The combined statistics, exact for count, extremes, mean and variance.
    """
    merged = ColumnStatistics()
    largest: ColumnStatistics | None = None

    for column in columns:
        if not column.count:
            continue
        if merged.count == 0:
            merged.count = column.count
            merged.mean = column.mean
            merged.m2 = column.m2
        else:
            total = merged.count + column.count
            delta = column.mean - merged.mean
            merged.m2 += column.m2 + delta * delta * merged.count * column.count / total
            merged.mean += delta * column.count / total
            merged.count = total
        merged.minimum = min(merged.minimum, column.minimum)
        merged.maximum = max(merged.maximum, column.maximum)
        merged.zeros += column.zeros
        merged.seen += column.seen
        if largest is None or column.count > largest.count:
            largest = column

    if largest is not None:
        merged.reservoir = list(largest.reservoir)
        merged.rng = np.random.default_rng(_RESERVOIR_SEED)
    return merged


def utc_now() -> datetime:
    """Return the current instant in UTC.

    Returns:
        An aware datetime, for stamping a profile.
    """
    return datetime.now(tz=UTC)
