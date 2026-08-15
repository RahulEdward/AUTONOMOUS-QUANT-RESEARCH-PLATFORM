"""Stitching contracts into one continuous series, with the seams recorded.

A continuous futures series is the only series most research ever sees, and it
is the only series no exchange ever quoted. Every bar in it came from a contract
that expired; the bar next to it usually came from a different one; and the join
between them is a number that somebody chose.

This module makes all three facts inspectable::

    series = build_continuous(quotes, RollRule(trigger=RollTrigger.OPEN_INTEREST))
    series.chunk  # the bars, adjusted and gapless
    series.symbols()  # which contract each bar actually came from
    series.calendar  # when it rolled, why, and by how much
    series.unadjusted()  # and the prices that were really printed

**Every bar knows its contract.** A parallel ``int32`` column indexes into the
contract list - four bytes a bar rather than a Python string per bar, and the
same shape as everything else the platform carries alongside a series. Without
it a continuous series cannot answer "was this signal on the contract that was
about to expire?", which is the question that explains most of the difference
between a backtest and a fill.

**The stitch is recorded on the series, not recomputed.** Whether a series is
back-adjusted by difference, by ratio or not at all changes every return in it,
and the three disagree materially over a multi-year window. So the
:class:`~aqrp.instruments.adjustment.AdjustmentSeries` travels with the bars and
the raw prices are one call away. This is the decision Module 010 was asked to
make and record; the platform's standing answer - a result must state what
produced it - pointed at recording, and the round trip through
:meth:`ContinuousSeries.unadjusted` is what makes recording strictly better than
recomputing.

**Nothing is filled.** Where a contract has no bar for an interval the series
has no bar for it either, exactly as
:mod:`aqrp.resampling` leaves a gap rather than inventing a flat bar. A
continuous series is continuous in *price*, which is what adjustment fixes; it
is not continuous in *time*, which no amount of arithmetic can fix.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC
from typing import TYPE_CHECKING, Any, Final

import numpy as np

from aqrp.core.errors import DataIntegrityError, ValidationError
from aqrp.domain.chunks import BarChunk, empty_chunk
from aqrp.instruments.adjustment import AdjustedSeries, AdjustmentMethod, AdjustmentSeries
from aqrp.instruments.rolls import RollCalendar, RollRule, detect_rolls

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from numpy.typing import NDArray

    from aqrp.instruments.contracts import ContractQuotes, FuturesContract
    from aqrp.sessions.calendars import TradingCalendar

__all__ = [
    "ContinuousSeries",
    "build_continuous",
    "stitch",
]

#: The dtype the per-bar contract index is held in. ``int32`` reaches two
#: billion contracts, which outlasts any history, and costs four bytes a bar
#: against the ~50 a Python string would.
CONTRACT_INDEX_DTYPE: Final[str] = "int32"

#: The index a bar carries when no contract claims it. Cannot occur in a series
#: this module builds and is defined so a consumer slicing one has a value to
#: compare against, for the reason :mod:`aqrp.sessions.metadata` gives about
#: ``-1`` rather than ``nan``: these columns are compared constantly, and
#: ``nan`` compares false with itself.
NO_CONTRACT: Final[int] = -1


@dataclass(frozen=True, slots=True)
class ContinuousSeries:
    """One continuous series and everything that produced it.

    Attributes:
        root: The root symbol.
        adjusted: The bars together with the adjustment applied to them.
        contract_index: One entry per bar, indexing into :attr:`contracts`.
        contracts: The contracts the series is made of, in the order used.
        calendar: The roll calendar the stitch followed.

    Example:
        >>> series = ContinuousSeries.empty("ES", RollRule())
        >>> len(series)
        0
        >>> series.method.value
        'none'
    """

    root: str
    adjusted: AdjustedSeries
    contract_index: NDArray[np.int32]
    contracts: tuple[FuturesContract, ...]
    calendar: RollCalendar

    def __post_init__(self) -> None:
        """Validate the alignment of the provenance column.

        Raises:
            ValidationError: If the contract index does not have one entry per
                bar, or if an entry points outside the contract list. Either
                mislabels which contract a bar came from, and a mislabelled
                series answers "was this near expiry?" wrongly for every bar
                after the error.
        """
        if self.contract_index.shape[0] != len(self.adjusted.chunk):
            message = "the contract index must have one entry per bar"
            raise ValidationError(
                message,
                context={
                    "root": self.root,
                    "bars": len(self.adjusted.chunk),
                    "index": int(self.contract_index.shape[0]),
                },
            )
        if self.contract_index.size and self.contracts:
            highest = int(self.contract_index.max())
            lowest = int(self.contract_index.min())
            if lowest < 0 or highest >= len(self.contracts):
                message = "a contract index points outside the contract list"
                raise ValidationError(
                    message,
                    context={
                        "root": self.root,
                        "contracts": len(self.contracts),
                        "range": [lowest, highest],
                    },
                )

    @classmethod
    def empty(cls, root: str, rule: RollRule) -> ContinuousSeries:
        """Return a series with no bars.

        Args:
            root: The root symbol.
            rule: The rule that would have produced it.

        Returns:
            The empty series, so a caller with no data never has to special-case
            ``None``.
        """
        return cls(
            root=root,
            adjusted=AdjustedSeries.raw(empty_chunk()),
            contract_index=np.zeros(0, dtype=CONTRACT_INDEX_DTYPE),
            contracts=(),
            calendar=RollCalendar(root=root, rule=rule, events=(), contracts=()),
        )

    def __len__(self) -> int:
        """Return how many bars the series holds."""
        return len(self.adjusted.chunk)

    @property
    def chunk(self) -> BarChunk:
        """Return the adjusted bars."""
        return self.adjusted.chunk

    @property
    def rule(self) -> RollRule:
        """Return the roll rule the series was built under."""
        return self.calendar.rule

    @property
    def method(self) -> AdjustmentMethod:
        """Return the adjustment method applied, or ``NONE``."""
        return self.adjustment().method

    def adjustment(self) -> AdjustmentSeries:
        """Return the adjustment series carried on the bars.

        Returns:
            The composed series, empty when the bars are unadjusted.
        """
        if not self.adjusted.applied:
            return AdjustmentSeries()
        return self.adjusted.composed()

    def unadjusted(self) -> BarChunk:
        """Return the prices as they were printed.

        Returns:
            The stitched series with every adjustment inverted - the traded
            prices of the contract each bar came from.
        """
        return self.adjusted.unadjusted()

    def symbols(self) -> tuple[str, ...]:
        """Return the contract symbol of every bar.

        Returns:
            One symbol per bar. Materialised on demand rather than stored: a
            twenty-year minute series is seven million strings, which is the
            cost the integer column exists to avoid paying by default.
        """
        names = [contract.symbol for contract in self.contracts]
        return tuple(names[int(index)] for index in self.contract_index)

    def contract_at_bar(self, position: int) -> FuturesContract:
        """Return the contract one bar came from.

        Args:
            position: The row.

        Returns:
            The contract.

        Raises:
            ValidationError: If the row is outside the series.
        """
        if not 0 <= position < len(self):
            message = "bar position is outside the series"
            raise ValidationError(message, context={"position": position, "bars": len(self)})
        return self.contracts[int(self.contract_index[position])]

    def contract_at(self, moment: datetime) -> FuturesContract | None:
        """Return the contract the series used at an instant.

        Args:
            moment: The instant.

        Returns:
            The contract, or ``None`` when the series holds no bar at or before
            it.
        """
        return self.calendar.contract_at(moment)

    def segments(self) -> tuple[tuple[FuturesContract, int, int], ...]:
        """Return the half-open row range each contract contributed.

        Returns:
            One entry per contiguous run: the contract, the first row and the
            row after the last. The shape a report iterates and the shape a
            consumer needs in order to recompute anything per contract.
        """
        if not len(self):
            return ()
        changes = np.flatnonzero(np.diff(self.contract_index)) + 1
        starts = np.concatenate(([0], changes))
        ends = np.concatenate((changes, [len(self)]))
        return tuple(
            (self.contracts[int(self.contract_index[start])], int(start), int(end))
            for start, end in zip(starts, ends, strict=True)
        )

    def describe(self) -> dict[str, Any]:
        """Return the series as a JSON-ready mapping.

        Returns:
            The root, the span, the rule, the adjustment and the roll calendar.
        """
        chunk = self.adjusted.chunk
        return {
            "root": self.root,
            "bars": len(self),
            "start": chunk.start.isoformat() if chunk.start else None,
            "end": chunk.end.isoformat() if chunk.end else None,
            "contracts": [contract.symbol for contract in self.contracts],
            "segments": [
                {"contract": contract.symbol, "start": start, "end": end}
                for contract, start, end in self.segments()
            ],
            "adjustment": self.adjustment().describe(),
            "rolls": self.calendar.describe(),
        }


def build_continuous(
    quotes: Sequence[ContractQuotes],
    rule: RollRule | None = None,
    *,
    calendar: TradingCalendar | None = None,
) -> ContinuousSeries:
    """Detect the rolls and stitch a continuous series in one call.

    Args:
        quotes: One entry per contract, in any order.
        rule: The roll policy; the automatic trigger with the shipped defaults
            when ``None``.
        calendar: The trading calendar the roll arithmetic resolves against.

    Returns:
        The continuous series, adjusted by the rule's method.

    Raises:
        ValidationError: If the input is inconsistent; see
            :func:`~aqrp.instruments.rolls.detect_rolls`.

    Example:
        >>> import numpy as np
        >>> from aqrp.domain.chunks import BarChunk
        >>> from aqrp.instruments.contracts import ContractMonth, ContractQuotes, get_specification
        >>> from aqrp.instruments.rolls import RollRule, RollTrigger
        >>> spec = get_specification("ES")
        >>> days = np.arange(
        ...     np.datetime64("2026-02-20", "ns"),
        ...     np.datetime64("2026-03-20", "ns"),
        ...     np.timedelta64(1, "D"),
        ... )
        >>> def series(level, volume):
        ...     flat = np.full(len(days), float(level))
        ...     return BarChunk.from_arrays(days, flat, flat, flat, flat, volume)
        >>> front = np.where(np.arange(len(days)) < 15, 900.0, 100.0)
        >>> back = np.where(np.arange(len(days)) < 15, 100.0, 900.0)
        >>> continuous = build_continuous(
        ...     [
        ...         ContractQuotes(spec.contract_for(ContractMonth(2026, 3)), series(4000, front)),
        ...         ContractQuotes(spec.contract_for(ContractMonth(2026, 6)), series(4020, back)),
        ...     ],
        ...     RollRule(trigger=RollTrigger.VOLUME),
        ... )
        >>> len(continuous)
        28
        >>> sorted(set(continuous.symbols()))
        ['ESH26', 'ESM26']
        >>> sorted(set(continuous.chunk.close.tolist()))
        [4020.0]
        >>> sorted(set(continuous.unadjusted().close.tolist()))
        [4000.0, 4020.0]
    """
    policy = RollRule() if rule is None else rule
    rolls = detect_rolls(quotes, policy, calendar=calendar)
    return stitch(quotes, rolls)


def stitch(quotes: Sequence[ContractQuotes], calendar: RollCalendar) -> ContinuousSeries:
    """Join contracts into one series along a roll calendar.

    Args:
        quotes: One entry per contract, in any order.
        calendar: The roll calendar to follow.

    Returns:
        The continuous series.

    Raises:
        DataIntegrityError: If the calendar names a contract the quotes do not
            hold, or if the stitched result is not time-ordered. The second is
            the one worth guarding: two contracts whose bars overlap in a way
            the roll dates do not account for produce a series that goes
            backwards in time, and every window function computed on it is
            quietly wrong rather than loudly broken.

    Separate from :func:`build_continuous` because a roll calendar is a *record*.
    A calendar detected once, reviewed, and stored can be replayed against a
    corrected or extended set of quotes without re-deriving the roll dates -
    which is the difference between reproducing a study and running a new one.
    """
    by_symbol = {entry.contract.symbol: entry for entry in quotes}
    used = calendar.contracts
    if not used:
        return ContinuousSeries.empty(calendar.root, calendar.rule)

    boundaries = [event.first_new for event in calendar.events]
    pieces: list[BarChunk] = []
    indices: list[NDArray[np.int32]] = []

    for position, contract in enumerate(used):
        entry = by_symbol.get(contract.symbol)
        if entry is None:
            message = "the roll calendar names a contract the quotes do not hold"
            raise DataIntegrityError(
                message, context={"root": calendar.root, "contract": contract.symbol}
            )
        start = boundaries[position - 1] if position > 0 else None
        stop = boundaries[position] if position < len(boundaries) else None
        piece = _slice_between(entry.chunk, start, stop)
        if not len(piece):
            continue
        pieces.append(piece)
        indices.append(np.full(len(piece), position, dtype=CONTRACT_INDEX_DTYPE))

    if not pieces:
        return ContinuousSeries.empty(calendar.root, calendar.rule)

    joined = BarChunk(
        timestamps=np.concatenate([piece.timestamps for piece in pieces]),
        open=np.concatenate([piece.open for piece in pieces]),
        high=np.concatenate([piece.high for piece in pieces]),
        low=np.concatenate([piece.low for piece in pieces]),
        close=np.concatenate([piece.close for piece in pieces]),
        volume=np.concatenate([piece.volume for piece in pieces]),
    )
    if not joined.is_strictly_sorted:
        message = "the stitched series is not strictly ordered in time"
        raise DataIntegrityError(
            message,
            context={
                "root": calendar.root,
                "bars": len(joined),
                "contracts": [contract.symbol for contract in used],
            },
        )

    adjustment = calendar.adjustment()
    adjusted = AdjustedSeries.raw(joined)
    if adjustment:
        adjusted = adjusted.apply(adjustment)

    return ContinuousSeries(
        root=calendar.root,
        adjusted=adjusted,
        contract_index=np.concatenate(indices),
        contracts=used,
        calendar=calendar,
    )


def _slice_between(chunk: BarChunk, start: datetime | None, stop: datetime | None) -> BarChunk:
    """Return the bars in a half-open instant range.

    Args:
        chunk: The contract's bars.
        start: Inclusive lower bound, or ``None`` for the beginning.
        stop: Exclusive upper bound, or ``None`` for the end.

    Returns:
        The slice, as a view rather than a copy.

    Half-open in the same direction as everything else in the platform: a bar
    stamped exactly at a roll belongs to the *incoming* contract, which is what
    makes the adjustment factor effective at that instant correct for every
    earlier bar and for none of the later ones.
    """
    first = 0 if start is None else int(np.searchsorted(chunk.timestamps, _stamp(start), "left"))
    last = (
        len(chunk) if stop is None else int(np.searchsorted(chunk.timestamps, _stamp(stop), "left"))
    )
    return chunk.slice(first, max(first, last))


def _stamp(moment: datetime) -> np.datetime64:
    """Convert an aware datetime to a NumPy nanosecond timestamp.

    Args:
        moment: The instant.

    Returns:
        The ``datetime64[ns]`` scalar, converted to UTC first.
    """
    return np.datetime64(moment.astimezone(UTC).replace(tzinfo=None), "ns")
