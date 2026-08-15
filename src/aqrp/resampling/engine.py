"""The resampler: four execution modes over one aggregation kernel.

Every mode produces identical bars. That is the property the module is built
around, and it is not free: a chunked or parallel resample that disagreed with
the vectorised one would mean a study's numbers depended on how much memory the
machine had.

**Vectorised** - :meth:`Resampler.resample`. The whole series in memory, one
plan, one set of reductions. The fastest path, and the reference the other three
are checked against.

**Chunked** - :meth:`Resampler.resample_stream`. One chunk in memory at a time,
however large the file. The difficulty is the *boundary*: a chunk almost never
ends on a bucket boundary, so its last bucket is incomplete and must be carried
into the next chunk rather than emitted. The carry is the whole design, and
getting it wrong produces a spurious extra bar at every chunk boundary - which
is invisible at a glance and fatal to a return series.

**Streaming** - :class:`StreamingResampler`. One bar at a time, for a live feed
or an event-driven backtest. A bar is emitted when the bucket it belongs to has
been passed, never before: emitting a bar that can still change is how a live
system acquires look-ahead.

**Parallel** - :meth:`Resampler.resample_many`. Across *series*, never within
one. A single series cannot be split without deciding where its buckets fall,
which is the work; several series are independent, and the reductions release
the interpreter lock, so the threads are genuinely concurrent.

**Memory.** The vectorised path allocates one output column set plus the plan's
index arrays - roughly 24 bytes per source bar, transiently. The chunked path
allocates that per chunk. Neither materialises a Python object per bar anywhere.
"""

from __future__ import annotations

import time as _time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import numpy as np

from aqrp.core.clock import ensure_utc
from aqrp.core.errors import ValidationError
from aqrp.domain.chunks import BarChunk, concatenate, empty_chunk
from aqrp.domain.market_data import Bar
from aqrp.resampling.aggregation import aggregate
from aqrp.resampling.boundaries import calendar_plan, fixed_plan, session_plan
from aqrp.resampling.metadata import ResampleReport, ResampleResult, build_metadata
from aqrp.resampling.rules import BarLabel, PartialPolicy, ResampleRule
from aqrp.resampling.timeframes import TimeframeClass, classify, fixed_seconds

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence

    from numpy.typing import NDArray

    from aqrp.resampling.boundaries import BoundaryPlan
    from aqrp.resampling.metadata import BarMetadata
    from aqrp.sessions.engine import SessionEngine

__all__ = ["Resampler", "StreamingResampler", "resample"]

#: Buckets below which a chunked resample can emit nothing: everything it holds
#: is still in one bucket, and that bucket may still grow.
_MINIMUM_SETTLED_BUCKETS = 2

#: Series below which parallel execution costs more than it saves: one series
#: has nothing to parallelise across.
_MINIMUM_PARALLEL_SERIES = 2

#: The epoch bucket instants are counted from.
_NS_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

#: Nanoseconds in a second, for the alignment check.
_NANOSECONDS_PER_SECOND = 1_000_000_000


class Resampler:
    """Converts a series from one timeframe to another.

    Args:
        rule: What conversion to perform.
        sessions: The session engine, required only when the rule is
            session-anchored. Injected rather than constructed here, so a
            deployment's amended calendars reach the resampler without this
            module knowing they exist.

    Example:
        >>> import numpy as np
        >>> from aqrp.domain.chunks import BarChunk
        >>> from aqrp.resampling.rules import ResampleRule
        >>> stamps = np.arange(
        ...     np.datetime64("2026-08-03T00:00", "ns"),
        ...     np.datetime64("2026-08-03T04:00", "ns"),
        ...     np.timedelta64(15, "m"),
        ... )
        >>> price = np.linspace(1.0, 2.0, len(stamps))
        >>> chunk = BarChunk.from_arrays(
        ...     stamps, price, price * 1.01, price * 0.99, price, np.ones(len(stamps))
        ... )
        >>> result = Resampler(ResampleRule.of("1h", "15m")).resample(chunk)
        >>> len(result)
        4
        >>> result.chunk.volume.tolist()
        [4.0, 4.0, 4.0, 4.0]
        >>> result.metadata.completeness.tolist()
        [1.0, 1.0, 1.0, 1.0]
    """

    __slots__ = ("_rule", "_sessions")

    def __init__(self, rule: ResampleRule, sessions: SessionEngine | None = None) -> None:
        """Initialise the resampler.

        Raises:
            ValidationError: If the rule is session-anchored and no session
                engine was supplied. Refused at construction rather than at
                execution, because the alternative is a conversion that silently
                falls back to a clock boundary and produces plausible daily bars
                for the wrong day.
        """
        if rule.is_session_anchored and sessions is None:
            message = "a session-anchored rule needs a session engine"
            raise ValidationError(
                message, context={"session": rule.session, "target": rule.target.canonical}
            )
        self._rule = rule
        self._sessions = sessions

    @property
    def rule(self) -> ResampleRule:
        """Return the rule this resampler executes."""
        return self._rule

    # -- vectorised ------------------------------------------------------------

    def resample(
        self,
        chunk: BarChunk,
        columns: Mapping[str, NDArray[np.float64]] | None = None,
    ) -> ResampleResult:
        """Convert a whole series in memory.

        Args:
            chunk: The source bars, time-ordered.
            columns: Auxiliary columns travelling with the bars - spread, tick
                volume, real volume - each the same length as the chunk.

        Returns:
            The output bars, their per-bar provenance and the report.

        Raises:
            ValidationError: If the series is not time-ordered, an auxiliary
                column's length disagrees with it, or a column has no
                aggregation policy.
            NotFoundError: If a session-anchored rule names a session the engine
                does not know.
        """
        started = _time.perf_counter()
        plan = self.plan(chunk.timestamps)
        bars = aggregate(chunk, plan, columns, self._rule.columns)
        provenance = build_metadata(plan, chunk.timestamps, self._rule)
        output, extras, provenance, dropped = _apply_partial_policy(
            bars.chunk, dict(bars.columns), provenance, self._rule
        )
        if self._rule.label is BarLabel.CLOSE and len(output):
            output = _relabel(output, provenance.closes)
        report = ResampleReport(
            rule=self._rule,
            source_bars=len(chunk),
            output_bars=len(output),
            dropped_source=plan.dropped,
            dropped_partial=dropped,
            seconds=_time.perf_counter() - started,
            notes=self._alignment_notes(plan),
        )
        return ResampleResult(chunk=output, columns=extras, metadata=provenance, report=report)

    def _alignment_notes(self, plan: BoundaryPlan) -> tuple[str, ...]:
        """Return a note when source bars can straddle a calendar boundary.

        A fixed source aligned to UTC midnight need not align to a *local* one:
        a four-hour bar opening at 04:00 UTC spans the 05:00 UTC instant at
        which a New York day begins. No source bar is ever split - it is
        attributed to the bucket its open falls in - so nothing is lost, but the
        output bar then covers a nominal local day rather than an exact one, and
        that is worth saying in the record rather than leaving to be discovered.

        Args:
            plan: The grouping that was used.

        Returns:
            One note, or nothing when every bucket lands on the source grid.
        """
        source = self._rule.source
        if source is None or not self._rule.is_calendar or not len(plan):
            return ()
        if classify(source) is not TimeframeClass.FIXED:
            return ()
        step = fixed_seconds(source) * _NANOSECONDS_PER_SECOND
        straddling = int(np.count_nonzero(plan.opens % step))
        if not straddling:
            return ()
        note = (
            f"{straddling} of {len(plan)} bucket boundaries do not fall on the "
            f"{source.canonical} grid, so those bars cover a nominal rather than "
            f"an exact {self._rule.target.canonical}; source bars are attributed "
            f"by their open and none is split"
        )
        return (note,)

    def plan(self, timestamps: NDArray[np.datetime64]) -> BoundaryPlan:
        """Return the bucket grouping this rule implies for a series.

        Exposed because the grouping is useful on its own: a caller aggregating
        something the platform has no column for can build the plan once and
        reduce over it itself.

        Args:
            timestamps: Source bar opening times, ``datetime64[ns]``, sorted.

        Returns:
            The plan.

        Raises:
            ValidationError: If the timestamps are malformed.
            NotFoundError: If a session-anchored rule names an unknown session.
        """
        if self._sessions is not None and self._rule.is_session_anchored:
            return session_plan(timestamps, self._sessions, self._rule.session)
        if classify(self._rule.target) is TimeframeClass.CALENDAR:
            return calendar_plan(
                timestamps, self._rule.target, self._rule.timezone, self._rule.week_start
            )
        return fixed_plan(timestamps, self._rule.target, self._rule.anchor)

    # -- chunked ---------------------------------------------------------------

    def resample_stream(
        self, chunks: Iterable[BarChunk], *, carry_last: bool = True
    ) -> Iterator[BarChunk]:
        """Convert a stream of chunks, holding one chunk in memory at a time.

        The output is identical to :meth:`resample` on the concatenation of the
        input, which is the property that makes the mode usable at all.

        Args:
            chunks: Source chunks in time order.
            carry_last: Whether to emit the final, possibly incomplete, bucket.
                ``True`` emits it, matching the vectorised path; ``False`` holds
                it back, which is what a resumable conversion wants so the next
                run recomputes it from complete data.

        Yields:
            Output chunks. A chunk may be empty when an input chunk held only
            the continuation of a bucket already in flight.

        Raises:
            ValidationError: If a chunk is not time-ordered, or a chunk begins
                before the previous one ended - which would make the carried
                bucket wrong in a way nothing downstream could detect.

        Example:
            >>> import numpy as np
            >>> from aqrp.domain.chunks import BarChunk, iter_slices
            >>> from aqrp.resampling.rules import ResampleRule
            >>> stamps = np.arange(
            ...     np.datetime64("2026-08-03T00:00", "ns"),
            ...     np.datetime64("2026-08-03T06:00", "ns"),
            ...     np.timedelta64(5, "m"),
            ... )
            >>> price = np.linspace(1.0, 2.0, len(stamps))
            >>> chunk = BarChunk.from_arrays(
            ...     stamps, price, price, price, price, np.ones(len(stamps))
            ... )
            >>> resampler = Resampler(ResampleRule.of("1h", "5m"))
            >>> streamed = list(resampler.resample_stream(iter_slices(chunk, 17)))
            >>> whole = resampler.resample(chunk).chunk
            >>> sum(len(part) for part in streamed) == len(whole)
            True
            >>> np.array_equal(np.concatenate([p.close for p in streamed]), whole.close)
            True
        """
        carried: BarChunk | None = None
        previous_end: np.datetime64 | None = None

        for incoming in chunks:
            if not len(incoming):
                continue
            if previous_end is not None and incoming.timestamps[0] < previous_end:
                message = "streamed chunks are not in time order"
                raise ValidationError(
                    message,
                    context={
                        "previous_end": str(previous_end),
                        "next_start": str(incoming.timestamps[0]),
                    },
                )
            previous_end = incoming.timestamps[-1]
            merged = incoming if carried is None else concatenate([carried, incoming])
            emitted, carried = self._split(merged)
            yield emitted

        if carried is not None and carry_last:
            yield self.resample(carried).chunk

    def _split(self, chunk: BarChunk) -> tuple[BarChunk, BarChunk]:
        """Aggregate everything but the last, still-open bucket.

        Args:
            chunk: The source bars accumulated so far.

        Returns:
            The bars that can be emitted, and the source bars belonging to the
            bucket still in flight.
        """
        plan = self.plan(chunk.timestamps)
        if len(plan) < _MINIMUM_SETTLED_BUCKETS:
            # Everything so far is in one bucket, which may still grow.
            return empty_chunk(), chunk
        boundary = _boundary_index(plan)
        return self.resample(chunk.slice(0, boundary)).chunk, chunk.slice(boundary)

    # -- parallel --------------------------------------------------------------

    def resample_many(
        self, series: Sequence[BarChunk], workers: int = 1
    ) -> tuple[ResampleResult, ...]:
        """Convert several series, optionally across threads.

        Parallelism is across *series*, never within one. Splitting a single
        series means deciding where its buckets fall, which is the work; several
        series are independent, and the reductions release the interpreter lock,
        so threads are genuinely concurrent here rather than nominally so.

        Args:
            series: The source series.
            workers: How many threads to use. One runs inline, which keeps a
                deterministic profile trivially reproducible.

        Returns:
            One result per input, in input order.

        Raises:
            ValidationError: If the worker count is not positive, or any series
                fails to convert.

        Example:
            >>> import numpy as np
            >>> from aqrp.domain.chunks import BarChunk
            >>> from aqrp.resampling.rules import ResampleRule
            >>> stamps = np.arange(
            ...     np.datetime64("2026-08-03T00:00", "ns"),
            ...     np.datetime64("2026-08-03T02:00", "ns"),
            ...     np.timedelta64(10, "m"),
            ... )
            >>> ones = np.ones(len(stamps))
            >>> chunk = BarChunk.from_arrays(stamps, ones, ones, ones, ones, ones)
            >>> results = Resampler(ResampleRule.of("1h", "10m")).resample_many(
            ...     [chunk, chunk], workers=2
            ... )
            >>> [len(result) for result in results]
            [2, 2]
        """
        if workers < 1:
            message = "worker count must be positive"
            raise ValidationError(message, context={"workers": workers})
        if workers == 1 or len(series) < _MINIMUM_PARALLEL_SERIES:
            return tuple(self.resample(chunk) for chunk in series)
        with ThreadPoolExecutor(max_workers=min(workers, len(series))) as pool:
            return tuple(pool.map(self.resample, series))

    def describe(self) -> dict[str, Any]:
        """Return the resampler's configuration as a JSON-ready mapping."""
        return {
            "rule": self._rule.describe(),
            "sessions": self._sessions.catalogue.name if self._sessions else None,
        }


class StreamingResampler:
    """Aggregates bars one at a time, emitting each when its bucket is passed.

    For a live feed and for an event-driven backtest, where the whole series is
    not available and the current bar is still forming.

    **A bar is emitted only once it cannot change.** The forming bucket is
    readable through :meth:`current` and is never returned by :meth:`push`,
    because a system that acted on a bar that later changed acted on information
    it did not have.

    Args:
        rule: What conversion to perform.
        sessions: The session engine, for a session-anchored rule.

    Example:
        >>> from datetime import UTC, datetime, timedelta
        >>> from aqrp.resampling.rules import ResampleRule
        >>> feed = StreamingResampler(ResampleRule.of("1h", "15m"))
        >>> completed = []
        >>> for minute in range(0, 150, 15):
        ...     bar = feed.push(
        ...         datetime(2026, 8, 3, minute // 60, minute % 60, tzinfo=UTC),
        ...         1.0,
        ...         2.0,
        ...         0.5,
        ...         1.5,
        ...         10.0,
        ...     )
        ...     if bar is not None:
        ...         completed.append(bar)
        >>> [bar.timestamp.hour for bar in completed]
        [0, 1]
        >>> completed[0].high, completed[0].volume
        (2.0, 40.0)
        >>> feed.current().timestamp.hour
        2
    """

    __slots__ = (
        "_bucket",
        "_close",
        "_count",
        "_high",
        "_low",
        "_open",
        "_resampler",
        "_volume",
    )

    def __init__(self, rule: ResampleRule, sessions: SessionEngine | None = None) -> None:
        """Initialise the accumulator.

        Raises:
            ValidationError: If the rule is session-anchored and no session
                engine was supplied.
        """
        self._resampler = Resampler(rule, sessions)
        self._bucket: int | None = None
        self._open = 0.0
        self._high = 0.0
        self._low = 0.0
        self._close = 0.0
        self._volume = 0.0
        self._count = 0

    @property
    def rule(self) -> ResampleRule:
        """Return the rule this accumulator executes."""
        return self._resampler.rule

    @property
    def bars_in_progress(self) -> int:
        """Return how many source bars the forming bucket holds."""
        return self._count

    def push(
        self,
        timestamp: datetime,
        open_: float,
        high: float,
        low: float,
        close: float,
        volume: float = 0.0,
    ) -> Bar | None:
        """Feed one source bar in and receive a completed output bar, or ``None``.

        Args:
            timestamp: The source bar's opening time; must be timezone-aware.
            open_: Opening price.
            high: High price.
            low: Low price.
            close: Closing price.
            volume: Traded volume.

        Returns:
            The output bar that just completed, or ``None`` while the current
            bucket is still forming.

        Raises:
            ValidationError: If the timestamp is naive, falls outside every
                bucket the rule defines, or is earlier than the previous one. A
                feed that goes backwards would reopen a bucket already emitted.
        """
        bucket = self._bucket_of(timestamp)
        if self._bucket is not None and bucket < self._bucket:
            message = "streaming resampler received an out-of-order bar"
            raise ValidationError(
                message, context={"bucket": str(bucket), "current": str(self._bucket)}
            )

        completed = self._emit() if self._bucket is not None and bucket != self._bucket else None
        if self._count == 0:
            self._bucket = bucket
            self._open = open_
            self._high = high
            self._low = low
        else:
            self._high = max(self._high, high)
            self._low = min(self._low, low)
        self._close = close
        self._volume += volume
        self._count += 1
        return completed

    def current(self) -> Bar | None:
        """Return the bar currently forming, without emitting it.

        Returns:
            The bar for the open bucket, or ``None`` when nothing has been
            pushed since the last emission. Readable, never returned by
            :meth:`push`: acting on it is acting on a bar that can still change.
        """
        return self._build() if self._count else None

    def flush(self) -> Bar | None:
        """Emit the forming bar and reset.

        Returns:
            The final bar, or ``None`` when nothing is forming. Called at the
            end of a feed, where a short final bar is correct.
        """
        return self._emit() if self._count else None

    def _emit(self) -> Bar:
        """Close the forming bucket and reset the accumulator.

        Returns:
            The completed bar.
        """
        bar = self._build()
        self._count = 0
        self._volume = 0.0
        self._bucket = None
        return bar

    def _build(self) -> Bar:
        """Construct the domain bar for the forming bucket.

        Returns:
            The bar, stamped at its bucket's open or close per the rule.

        Raises:
            DataIntegrityError: If the accumulated values violate the bar
                invariants, which can only happen if a source bar did.
        """
        stamp = self._bucket if self.rule.label is BarLabel.OPEN else self._closing_instant()
        return Bar(
            timestamp=_as_datetime(stamp),
            open=self._open,
            high=self._high,
            low=self._low,
            close=self._close,
            volume=self._volume,
        )

    def _closing_instant(self) -> int:
        """Return the forming bucket's closing instant.

        Returns:
            Epoch nanoseconds, computed by planning the single bucket the
            accumulator is filling.
        """
        stamps = np.array([self._bucket], dtype="datetime64[ns]")
        return int(self._resampler.plan(stamps).closes[0])

    def _bucket_of(self, timestamp: datetime) -> int:
        """Return which bucket a timestamp falls in.

        Args:
            timestamp: The source bar's opening time.

        Returns:
            The bucket's opening instant, in epoch nanoseconds. An integer
            rather than a ``datetime64`` because it is compared and stored on
            every pushed bar, and an integer comparison is exact and free.

        Raises:
            ValidationError: If the timestamp is naive, or falls outside every
                bucket a session-anchored rule defines.
        """
        instant = ensure_utc(timestamp)
        stamps = np.array(
            [np.datetime64(instant.replace(tzinfo=None), "ns")], dtype="datetime64[ns]"
        )
        plan = self._resampler.plan(stamps)
        if not len(plan):
            message = "bar falls outside every bucket this rule defines"
            raise ValidationError(
                message,
                context={"timestamp": instant.isoformat(), "session": self.rule.session},
            )
        return int(plan.opens[0])


def resample(
    chunk: BarChunk,
    target: str,
    source: str | None = None,
    **options: Any,
) -> ResampleResult:
    """Convert a series in one call.

    The convenience entry point. Anything beyond a timeframe change - a session
    anchor, a non-UTC calendar, auxiliary columns - is expressed with a
    :class:`~aqrp.resampling.rules.ResampleRule` and a :class:`Resampler`.

    Args:
        chunk: The source bars.
        target: The timeframe to produce, in any accepted spelling.
        source: The timeframe the bars arrive at, for the nesting check.
        **options: Any other field of
            :class:`~aqrp.resampling.rules.ResampleRule`.

    Returns:
        The result.

    Raises:
        ValidationError: If the conversion is not exact or the series is
            malformed.

    Example:
        >>> import numpy as np
        >>> from aqrp.domain.chunks import BarChunk
        >>> stamps = np.arange(
        ...     np.datetime64("2026-08-03T00:00", "ns"),
        ...     np.datetime64("2026-08-04T00:00", "ns"),
        ...     np.timedelta64(1, "h"),
        ... )
        >>> ones = np.ones(len(stamps))
        >>> chunk = BarChunk.from_arrays(stamps, ones, ones, ones, ones, ones)
        >>> len(resample(chunk, "4h", "1h"))
        6
    """
    return Resampler(ResampleRule.of(target, source, **options)).resample(chunk)


# ------------------------------------------------------------------------------
# Internals
# ------------------------------------------------------------------------------


def _boundary_index(plan: BoundaryPlan) -> int:
    """Return where the final bucket begins, in the *source* series' positions.

    Args:
        plan: The plan.

    Returns:
        The index of the first source bar of the last bucket. The plan's own
        offsets index the bars it kept, so a plan that dropped anything needs
        the mapping back to original positions - and a chunked resample that
        skipped it would carry the wrong bars across the boundary.
    """
    start = int(plan.starts[-1])
    if not plan.keep.size:
        return start
    return int(np.flatnonzero(plan.keep)[start])


def _apply_partial_policy(
    chunk: BarChunk,
    columns: dict[str, NDArray[np.float64]],
    provenance: BarMetadata,
    rule: ResampleRule,
) -> tuple[BarChunk, dict[str, NDArray[np.float64]], BarMetadata, int]:
    """Drop the output bars the rule's partial policy excludes.

    Args:
        chunk: The aggregated bars.
        columns: The aggregated auxiliary columns.
        provenance: Per-bar metadata.
        rule: The rule, supplying the policy.

    Returns:
        The kept bars, columns and metadata, and how many bars were dropped.
    """
    if rule.partial is PartialPolicy.KEEP or not len(chunk):
        return chunk, columns, provenance, 0
    keep = provenance.complete_mask().copy()
    if rule.partial is PartialPolicy.DROP_LAST:
        keep[:-1] = True
    dropped = int(np.count_nonzero(~keep))
    if not dropped:
        return chunk, columns, provenance, 0
    return (
        chunk.mask(keep),
        {name: values[keep] for name, values in columns.items()},
        provenance.select(keep),
        dropped,
    )


def _relabel(chunk: BarChunk, closes: NDArray[np.datetime64]) -> BarChunk:
    """Restamp bars with their bucket's closing instant.

    Args:
        chunk: The aggregated bars, stamped at their bucket opens.
        closes: One closing instant per bar.

    Returns:
        The restamped bars.
    """
    return BarChunk(
        timestamps=closes,
        open=chunk.open,
        high=chunk.high,
        low=chunk.low,
        close=chunk.close,
        volume=chunk.volume,
    )


def _as_datetime(nanoseconds: int | None) -> datetime:
    """Convert a bucket instant to an aware UTC datetime.

    Args:
        nanoseconds: Epoch nanoseconds. Never ``None`` at any call site - the
            accumulator only builds a bar while a bucket is open.

    Returns:
        The instant, in UTC.

    Raises:
        ValidationError: If no bucket is open, which would mean the accumulator
            was asked to build a bar it has no timestamp for.
    """
    if nanoseconds is None:
        message = "no bucket is open"
        raise ValidationError(message)
    return _NS_EPOCH + timedelta(microseconds=nanoseconds / 1_000)
