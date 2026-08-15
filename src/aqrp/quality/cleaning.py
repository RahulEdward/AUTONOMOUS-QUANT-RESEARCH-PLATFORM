"""Cleaning: repairing what the analysis found.

Deliberately separate from the analysis, and the separation is the whole design.
The analyser says what is wrong; this decides what to do about it. Keeping them
apart means a dataset's *problems* and the *corrections applied to them* are two
lists a reviewer can compare, rather than one list of things that silently
happened.

**Nothing is modified silently.** Every operation records what it changed, how
many rows, and why - into an :class:`AuditLog` that travels with the cleaned
data. A cleaning run that reports "removed 412 duplicates, sorted 1 chunk,
clamped 3 opens" is auditable; one that returns clean data is not, and six
months later nobody can say whether a result came from the vendor's numbers or
from a repair.

**Only the certain repairs are on by default.** Deduplicating and sorting are
mechanical: there is one right answer and applying it cannot make the data
worse. Interpolating a bad tick is a *judgement* - it invents a price that was
never traded - so it is off unless a caller asks, and every invented bar is
flagged in the audit.

**Nothing is repaired that needs a calendar.** A DST discontinuity, a session
mismatch and a holiday gap are all detected and none is corrected: fixing them
needs the exchange calendars :mod:`aqrp.sessions` owns, and a guess would produce a series
that is wrong in a way nothing downstream can detect. That is a limit, and it is
stated rather than papered over with a heuristic.
"""

from __future__ import annotations

import enum
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import numpy as np

from aqrp.core.errors import ValidationError
from aqrp.domain.chunks import BarChunk
from aqrp.observability.logging.adapters import get_logger

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from numpy.typing import NDArray

    from aqrp.quality.rules.base import SeriesStatistics

__all__ = [
    "AuditLog",
    "CleaningOptions",
    "CleaningPipeline",
    "CleaningReport",
    "Correction",
    "CorrectionKind",
    "clean",
]

_LOGGER = get_logger("aqrp.quality.cleaning")


class CorrectionKind(enum.StrEnum):
    """What a cleaning operation did.

    A closed vocabulary, so that "what was done to this dataset?" has a
    countable answer rather than a paragraph.
    """

    #: Rows dropped because they shared a timestamp with an earlier row.
    DEDUPLICATED = "deduplicated"
    #: Rows reordered into ascending time.
    SORTED = "sorted"
    #: Rows dropped because the bar was impossible - an inverted range, a
    #: non-positive price. Dropped rather than repaired: there is no correct
    #: value to substitute.
    DROPPED_IMPOSSIBLE = "dropped_impossible"
    #: An open or close moved into ``[low, high]``. The smallest change that
    #: makes the bar coherent, and only applied when the range itself is sound.
    CLAMPED_TO_RANGE = "clamped_to_range"
    #: A timestamp snapped onto the timeframe's grid.
    ALIGNED_TIMESTAMP = "aligned_timestamp"
    #: A bar's prices replaced by an interpolation of its neighbours. Invents
    #: data; off by default; every instance flagged.
    INTERPOLATED = "interpolated"
    #: A bar flagged as suspicious without being changed.
    FLAGGED = "flagged"


@dataclass(frozen=True, slots=True)
class Correction:
    """One thing a cleaning operation did.

    Attributes:
        kind: What was done.
        rows: How many rows it affected.
        reason: Why, in a sentence.
        detail: Numbers supporting the claim.
        invents_data: Whether the operation produced values that were never in
            the source. Recorded separately from the kind because it is the
            single most important property of a correction: a dataset with
            invented bars must never be presented as vendor data.
    """

    kind: CorrectionKind
    rows: int
    reason: str
    detail: dict[str, Any] = field(default_factory=dict, compare=False)
    invents_data: bool = False

    def describe(self) -> dict[str, Any]:
        """Return the correction as a JSON-ready mapping."""
        return {
            "kind": self.kind.value,
            "rows": self.rows,
            "reason": self.reason,
            "invents_data": self.invents_data,
            **self.detail,
        }

    def summary(self) -> str:
        """Return a one-line human summary."""
        marker = " [invents data]" if self.invents_data else ""
        return f"{self.kind.value}: {self.rows:,} row(s) - {self.reason}{marker}"


@dataclass(slots=True)
class AuditLog:
    """Every correction applied to a dataset.

    Travels with the cleaned data and is stored beside it. The record that
    answers "is this the vendor's number or ours?" - which is the question a
    result six months old always eventually raises.

    Attributes:
        corrections: What was done, in the order it was done.
        started_at: When cleaning began.
        source_rows: Rows in before cleaning.
        output_rows: Rows out after cleaning.

    Example:
        >>> log = AuditLog(source_rows=1000)
        >>> log.record(CorrectionKind.DEDUPLICATED, 12, "duplicate timestamps")
        >>> log.rows_removed, log.invents_data
        (12, False)
    """

    corrections: list[Correction] = field(default_factory=list)
    started_at: datetime = field(default_factory=lambda: datetime.now(tz=UTC))
    source_rows: int = 0
    output_rows: int = 0

    def __len__(self) -> int:
        """Return how many corrections were applied."""
        return len(self.corrections)

    def __bool__(self) -> bool:
        """Return whether anything was changed."""
        return bool(self.corrections)

    @property
    def rows_removed(self) -> int:
        """Return how many rows the cleaning dropped."""
        return sum(
            correction.rows
            for correction in self.corrections
            if correction.kind in (CorrectionKind.DEDUPLICATED, CorrectionKind.DROPPED_IMPOSSIBLE)
        )

    @property
    def rows_modified(self) -> int:
        """Return how many rows had a value changed rather than removed."""
        return sum(
            correction.rows
            for correction in self.corrections
            if correction.kind
            in (
                CorrectionKind.CLAMPED_TO_RANGE,
                CorrectionKind.ALIGNED_TIMESTAMP,
                CorrectionKind.INTERPOLATED,
            )
        )

    @property
    def invents_data(self) -> bool:
        """Return whether any correction produced values not in the source.

        Returns:
            ``True`` when the output contains at least one invented bar. The
            flag a report must carry: a dataset with invented bars is not the
            vendor's data and must not be described as such.
        """
        return any(correction.invents_data for correction in self.corrections)

    def record(
        self,
        kind: CorrectionKind,
        rows: int,
        reason: str,
        *,
        invents_data: bool = False,
        **detail: Any,
    ) -> None:
        """Record a correction, if it changed anything.

        Args:
            kind: What was done.
            rows: How many rows it affected.
            reason: Why.
            invents_data: Whether it produced values not in the source.
            **detail: Supporting numbers.

        A correction affecting zero rows is discarded: an audit listing every
        operation that did nothing is one nobody reads.
        """
        if rows > 0:
            self.corrections.append(
                Correction(
                    kind=kind,
                    rows=rows,
                    reason=reason,
                    detail=detail,
                    invents_data=invents_data,
                )
            )

    def merge(self, other: AuditLog) -> None:
        """Fold another log into this one.

        Args:
            other: The log to absorb - typically one chunk's corrections.

        Corrections of the same kind and reason are combined, so a streamed
        clean's audit reads like a serial one's rather than listing the same
        operation once per chunk.
        """
        self.source_rows += other.source_rows
        self.output_rows += other.output_rows

        for correction in other.corrections:
            existing = next(
                (
                    c
                    for c in self.corrections
                    if c.kind is correction.kind and c.reason == correction.reason
                ),
                None,
            )
            if existing is None:
                self.corrections.append(correction)
                continue
            self.corrections[self.corrections.index(existing)] = Correction(
                kind=existing.kind,
                rows=existing.rows + correction.rows,
                reason=existing.reason,
                detail=existing.detail,
                invents_data=existing.invents_data or correction.invents_data,
            )

    def describe(self) -> dict[str, Any]:
        """Return the log as a JSON-ready mapping."""
        return {
            "started_at": self.started_at.isoformat(),
            "source_rows": self.source_rows,
            "output_rows": self.output_rows,
            "rows_removed": self.rows_removed,
            "rows_modified": self.rows_modified,
            "invents_data": self.invents_data,
            "corrections": [correction.describe() for correction in self.corrections],
        }

    def lines(self) -> list[str]:
        """Return one line per correction, for a terminal."""
        return [correction.summary() for correction in self.corrections]


@dataclass(frozen=True, slots=True)
class CleaningOptions:
    """Which repairs to apply.

    Attributes:
        deduplicate: Drop rows sharing a timestamp, keeping the first.
        sort: Reorder into ascending time.
        drop_impossible: Drop bars that violate the OHLC relationships beyond
            repair - an inverted range, a non-positive price.
        clamp_to_range: Move an open or close into ``[low, high]`` when the
            range itself is sound. The smallest change that makes such a bar
            coherent.
        align_timestamps: Snap timestamps onto the timeframe's grid.
        interpolate_bad_ticks: Replace a bad tick's prices with an
            interpolation of its neighbours. **Invents data**; off by default.
        max_interpolated_share: Ceiling on the fraction of bars that may be
            interpolated. Above it the pipeline refuses rather than producing a
            dataset that is substantially synthetic.

    Example:
        >>> options = CleaningOptions()
        >>> options.deduplicate, options.interpolate_bad_ticks
        (True, False)
        >>> CleaningOptions.conservative().clamp_to_range
        False
    """

    deduplicate: bool = True
    sort: bool = True
    drop_impossible: bool = True
    clamp_to_range: bool = True
    align_timestamps: bool = False
    interpolate_bad_ticks: bool = False
    max_interpolated_share: float = 0.01

    def __post_init__(self) -> None:
        """Validate the options.

        Raises:
            ValidationError: If the interpolation ceiling is outside ``[0, 1]``.
        """
        if not 0.0 <= self.max_interpolated_share <= 1.0:
            message = "interpolation ceiling must be a fraction between 0 and 1"
            raise ValidationError(
                message, context={"max_interpolated_share": self.max_interpolated_share}
            )

    @property
    def invents_data(self) -> bool:
        """Return whether any enabled operation can produce invented values."""
        return self.interpolate_bad_ticks

    @classmethod
    def conservative(cls) -> CleaningOptions:
        """Return options that only reorder and remove, never alter a value.

        Returns:
            Deduplication, sorting and dropping impossible bars. Every enabled
            operation is mechanical - there is one right answer and applying it
            cannot make the data worse - so a dataset cleaned this way is still
            entirely the vendor's numbers.
        """
        return cls(
            deduplicate=True,
            sort=True,
            drop_impossible=True,
            clamp_to_range=False,
            align_timestamps=False,
            interpolate_bad_ticks=False,
        )

    @classmethod
    def none(cls) -> CleaningOptions:
        """Return options that change nothing.

        Returns:
            Every operation disabled - for a caller that wants the pipeline's
            reporting without its repairs.
        """
        return cls(
            deduplicate=False,
            sort=False,
            drop_impossible=False,
            clamp_to_range=False,
            align_timestamps=False,
            interpolate_bad_ticks=False,
        )


@dataclass(slots=True)
class CleaningReport:
    """What a cleaning run did.

    Attributes:
        audit: Every correction applied.
        seconds: Wall time.
        chunks: Chunks processed.
    """

    audit: AuditLog = field(default_factory=AuditLog)
    seconds: float = 0.0
    chunks: int = 0

    @property
    def changed(self) -> bool:
        """Return whether anything was corrected."""
        return bool(self.audit)

    def describe(self) -> dict[str, Any]:
        """Return the report as a JSON-ready mapping."""
        return {
            "seconds": round(self.seconds, 3),
            "chunks": self.chunks,
            "changed": self.changed,
            "audit": self.audit.describe(),
        }

    def summary(self) -> str:
        """Return a one-line human summary."""
        audit = self.audit
        if not audit:
            return f"{audit.source_rows:,} bars: nothing to correct"
        parts = [f"{audit.source_rows:,} -> {audit.output_rows:,} bars"]
        if audit.rows_removed:
            parts.append(f"{audit.rows_removed:,} removed")
        if audit.rows_modified:
            parts.append(f"{audit.rows_modified:,} modified")
        if audit.invents_data:
            parts.append("CONTAINS INVENTED DATA")
        return ", ".join(parts)


class CleaningPipeline:
    """Applies repairs to a stream of chunks, recording every one.

    Args:
        options: Which repairs to apply.
        statistics: The series' statistics, needed to align timestamps and to
            judge which spikes are bad ticks.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.domain.chunks import BarChunk
        >>> stamps = [datetime(2026, 8, 3, h, tzinfo=UTC) for h in (0, 2, 1, 1)]
        >>> chunk = BarChunk.from_arrays(stamps, [1.0] * 4, [1.2] * 4, [0.9] * 4, [1.1] * 4)
        >>> pipeline = CleaningPipeline()
        >>> cleaned = list(pipeline.clean([chunk]))
        >>> len(cleaned[0]), pipeline.report.audit.rows_removed
        (3, 1)
    """

    __slots__ = ("_options", "_report", "_statistics")

    def __init__(
        self,
        options: CleaningOptions | None = None,
        *,
        statistics: SeriesStatistics | None = None,
    ) -> None:
        """Initialise the pipeline."""
        self._options = options or CleaningOptions()
        self._statistics = statistics
        self._report = CleaningReport()

    @property
    def options(self) -> CleaningOptions:
        """Return the repairs this pipeline applies."""
        return self._options

    @property
    def report(self) -> CleaningReport:
        """Return what the pipeline has done so far."""
        return self._report

    def clean(self, chunks: Iterable[BarChunk]) -> Iterator[BarChunk]:
        """Apply the enabled repairs to a stream.

        Args:
            chunks: The series.

        Yields:
            Cleaned chunks. An emptied chunk is skipped rather than yielded, so
            a consumer never has to check for one.

        Raises:
            ValidationError: If interpolation would exceed its ceiling.

        Deduplication is **within a chunk**, not across the whole series: a
        cross-chunk duplicate needs the whole series in memory, which is what
        the streaming design exists to avoid. The pipeline carries the previous
        chunk's last timestamp so a duplicate straddling a boundary is caught -
        which covers the case that actually occurs, a file concatenated from
        overlapping monthly exports.
        """
        started = time.perf_counter()
        previous_timestamp: np.datetime64 | None = None

        for chunk in chunks:
            if not chunk:
                continue

            self._report.chunks += 1
            self._report.audit.source_rows += len(chunk)

            cleaned = self._clean_chunk(chunk, previous_timestamp)
            if not cleaned:
                continue

            previous_timestamp = cleaned.timestamps[-1]
            self._report.audit.output_rows += len(cleaned)
            yield cleaned

        self._report.seconds = time.perf_counter() - started
        _LOGGER.info("cleaning complete", extra={"summary": self._report.summary()})

    def _clean_chunk(self, chunk: BarChunk, previous_timestamp: np.datetime64 | None) -> BarChunk:
        """Apply every enabled repair to one chunk.

        Args:
            chunk: The chunk.
            previous_timestamp: The previous chunk's last timestamp.

        Returns:
            The cleaned chunk, possibly empty.

        The order is load-bearing: sorting before deduplication, because
        "keep the first occurrence" means the first *in time* rather than the
        first in the file; dropping impossible bars before clamping, because a
        bar with an inverted range has no range to clamp into.
        """
        audit = self._report.audit

        if self._options.sort:
            chunk = self._sort(chunk, audit)
        if self._options.deduplicate:
            chunk = self._deduplicate(chunk, previous_timestamp, audit)
        if self._options.drop_impossible:
            chunk = self._drop_impossible(chunk, audit)
        if self._options.clamp_to_range:
            chunk = self._clamp(chunk, audit)
        if self._options.align_timestamps:
            chunk = self._align(chunk, audit)
        if self._options.interpolate_bad_ticks:
            chunk = self._interpolate(chunk, audit)

        return chunk

    # -- operations ------------------------------------------------------------

    @staticmethod
    def _sort(chunk: BarChunk, audit: AuditLog) -> BarChunk:
        """Reorder a chunk into ascending time.

        Args:
            chunk: The chunk.
            audit: The log to record into.

        Returns:
            The sorted chunk, or the original when it already was.
        """
        if chunk.is_sorted:
            return chunk
        ordered = chunk.sorted_by_time()
        audit.record(
            CorrectionKind.SORTED,
            len(chunk),
            "bars were not in ascending time order",
        )
        return ordered

    @staticmethod
    def _deduplicate(
        chunk: BarChunk, previous_timestamp: np.datetime64 | None, audit: AuditLog
    ) -> BarChunk:
        """Drop rows sharing a timestamp, keeping the first.

        Args:
            chunk: The chunk, already sorted.
            previous_timestamp: The previous chunk's last timestamp, so a
                duplicate straddling the boundary is caught.
            audit: The log to record into.

        Returns:
            The deduplicated chunk.

        The *first* occurrence is kept rather than the last. Neither is provably
        correct - a vendor re-emitting a bar might be correcting it or might be
        repeating it - but the first is what a chronological read encounters,
        and a stable sort makes the choice reproducible across runs.
        """
        if len(chunk) == 0:
            return chunk

        stamps = chunk.timestamps
        keep = np.ones(len(chunk), dtype=bool)
        keep[1:] = stamps[1:] != stamps[:-1]
        if previous_timestamp is not None and stamps[0] == previous_timestamp:
            keep[0] = False

        removed = int((~keep).sum())
        if not removed:
            return chunk

        audit.record(
            CorrectionKind.DEDUPLICATED,
            removed,
            "rows shared a timestamp with an earlier row; the first was kept",
        )
        return chunk.mask(keep)

    @staticmethod
    def _drop_impossible(chunk: BarChunk, audit: AuditLog) -> BarChunk:
        """Drop bars that cannot be repaired.

        Args:
            chunk: The chunk.
            audit: The log to record into.

        Returns:
            The chunk without impossible bars.

        An inverted range and a non-positive price have no correct substitute:
        clamping a close into a range whose high is below its low would produce
        a coherent bar carrying a fabricated number. Dropping loses the
        interval, which the gap analysis then reports honestly.
        """
        if len(chunk) == 0:
            return chunk

        impossible = (chunk.high < chunk.low) | (
            (chunk.open <= 0) | (chunk.high <= 0) | (chunk.low <= 0) | (chunk.close <= 0)
        )
        removed = int(impossible.sum())
        if not removed:
            return chunk

        audit.record(
            CorrectionKind.DROPPED_IMPOSSIBLE,
            removed,
            "the bar's range was inverted or a price was at or below zero",
        )
        return chunk.mask(~impossible)

    @staticmethod
    def _clamp(chunk: BarChunk, audit: AuditLog) -> BarChunk:
        """Move an open or close into the bar's range.

        Args:
            chunk: The chunk, with impossible bars already removed.
            audit: The log to record into.

        Returns:
            The chunk with clamped opens and closes.

        The smallest change that makes such a bar coherent, and applied only
        when the range itself is sound. A close a fraction outside its own range
        is a rounding artefact in the vendor's aggregation; clamping it to the
        boundary changes the number by less than the tick size and makes every
        downstream invariant hold.
        """
        if len(chunk) == 0:
            return chunk

        out_of_range = (
            (chunk.open < chunk.low)
            | (chunk.open > chunk.high)
            | (chunk.close < chunk.low)
            | (chunk.close > chunk.high)
        )
        affected = int(out_of_range.sum())
        if not affected:
            return chunk

        audit.record(
            CorrectionKind.CLAMPED_TO_RANGE,
            affected,
            "an open or close lay outside the bar's own high/low range",
        )
        return BarChunk(
            timestamps=chunk.timestamps,
            open=np.clip(chunk.open, chunk.low, chunk.high),
            high=chunk.high,
            low=chunk.low,
            close=np.clip(chunk.close, chunk.low, chunk.high),
            volume=chunk.volume,
        )

    def _align(self, chunk: BarChunk, audit: AuditLog) -> BarChunk:
        """Snap timestamps onto the timeframe's grid.

        Args:
            chunk: The chunk.
            audit: The log to record into.

        Returns:
            The chunk with aligned timestamps.

        Rounds **down**, never to the nearest boundary. A bar covering 09:03 to
        09:08 belongs to the 09:00 slot: rounding to nearest would move it to
        09:05 and place the bar's opening price after prices it already
        contains, which is a look-ahead bias introduced by a cleaning step.
        """
        interval = self._statistics.interval_seconds if self._statistics else None
        if not interval or len(chunk) == 0:
            return chunk

        nanoseconds = chunk.timestamps.astype("int64")
        period = interval * 1_000_000_000
        aligned = (nanoseconds // period) * period

        affected = int((aligned != nanoseconds).sum())
        if not affected:
            return chunk

        audit.record(
            CorrectionKind.ALIGNED_TIMESTAMP,
            affected,
            f"timestamps did not land on the {interval}-second grid; "
            "rounded down to the containing interval",
            interval_seconds=interval,
        )
        return BarChunk(
            timestamps=aligned.astype(chunk.timestamps.dtype),
            open=chunk.open,
            high=chunk.high,
            low=chunk.low,
            close=chunk.close,
            volume=chunk.volume,
        )

    def _interpolate(self, chunk: BarChunk, audit: AuditLog) -> BarChunk:
        """Replace bad ticks with an interpolation of their neighbours.

        Args:
            chunk: The chunk.
            audit: The log to record into.

        Returns:
            The chunk with bad ticks replaced.

        Raises:
            ValidationError: If more bars would be interpolated than the
                ceiling allows. A dataset that is one per cent synthetic is a
                repaired dataset; one that is thirty per cent synthetic is a
                simulation, and returning it as market data would be a lie the
                pipeline is not willing to tell.

        **This invents data.** Every interpolated bar is a price that was never
        traded. It is off by default, capped, and flagged in the audit, and a
        report carrying it says so - because a backtest run over invented bars
        is measuring the interpolation as much as the strategy.
        """
        statistics = self._statistics
        minimum_for_interpolation = 3
        if statistics is None or not statistics.has_distribution:
            return chunk
        if len(chunk) < minimum_for_interpolation:
            return chunk

        suspects = self._bad_tick_positions(chunk, statistics)
        if suspects.size == 0:
            return chunk

        share = suspects.size / len(chunk)
        if share > self._options.max_interpolated_share:
            message = "too many bars would have to be invented"
            raise ValidationError(
                message,
                context={
                    "share": round(share, 4),
                    "ceiling": self._options.max_interpolated_share,
                    "bars": int(suspects.size),
                    "remedy": "reacquire the period rather than synthesising it",
                },
            )

        open_ = chunk.open.copy()
        high = chunk.high.copy()
        low = chunk.low.copy()
        close = chunk.close.copy()

        for position in suspects.tolist():
            index = int(position)
            before, after = index - 1, index + 1
            midpoint = (float(close[before]) + float(close[after])) / 2.0
            open_[index] = high[index] = low[index] = close[index] = midpoint

        audit.record(
            CorrectionKind.INTERPOLATED,
            int(suspects.size),
            "spikes that immediately reversed were replaced by the midpoint of "
            "their neighbours' closes",
            invents_data=True,
            share=round(share, 6),
        )
        return BarChunk(
            timestamps=chunk.timestamps,
            open=open_,
            high=high,
            low=low,
            close=close,
            volume=chunk.volume,
        )

    @staticmethod
    def _bad_tick_positions(chunk: BarChunk, statistics: SeriesStatistics) -> NDArray[np.intp]:
        """Return the positions of bars that spike and immediately reverse.

        Args:
            chunk: The chunk.
            statistics: The series' statistics.

        Returns:
            Interior positions only. The first and last bars of a chunk have no
            pair of neighbours to interpolate from, and inventing a value from
            one side would extrapolate rather than interpolate.
        """
        closes = chunk.close
        minimum_for_neighbours = 3
        if closes.size < minimum_for_neighbours or statistics.return_std <= 0:
            return np.array([], dtype=np.intp)

        with np.errstate(divide="ignore", invalid="ignore"):
            returns = np.diff(np.log(closes))
        returns = np.nan_to_num(returns, nan=0.0, posinf=0.0, neginf=0.0)

        # `returns[i]` is the move into bar `i + 1`. A bad tick at bar `i` has a
        # large move in and a large opposite move out.
        incoming = returns[:-1]
        outgoing = returns[1:]
        sigma = np.abs(incoming) / statistics.return_std

        spike_sigma = 8.0
        reversion = 0.8
        suspicious = (
            (sigma > spike_sigma)
            & (np.sign(outgoing) != np.sign(incoming))
            & (np.abs(outgoing) >= reversion * np.abs(incoming))
        )
        return (np.flatnonzero(suspicious) + 1).astype(np.intp)


def clean(
    chunks: Iterable[BarChunk],
    *,
    options: CleaningOptions | None = None,
    statistics: SeriesStatistics | None = None,
) -> tuple[list[BarChunk], CleaningReport]:
    """Clean a series with the default pipeline.

    Args:
        chunks: The series.
        options: Which repairs to apply.
        statistics: The series' statistics, needed for alignment and
            interpolation.

    Returns:
        The cleaned chunks and the report.

    Raises:
        ValidationError: If interpolation would exceed its ceiling.

    Materialises the result. A caller cleaning a hundred-million-bar source
    should use :meth:`CleaningPipeline.clean` and consume the stream.
    """
    pipeline = CleaningPipeline(options, statistics=statistics)
    cleaned = list(pipeline.clean(chunks))
    return cleaned, pipeline.report
