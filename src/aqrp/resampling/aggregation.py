"""The aggregation kernel: source bars in, output bars out.

The second half of a resample, and the only part that touches prices. It knows
nothing about calendars, sessions or timezones - it is handed a
:class:`~aqrp.resampling.boundaries.BoundaryPlan` and reduces over it.

Five reductions, one per column, each a single ``numpy`` call over the whole
series::

    open   = first source open in the bucket
    high   = max of source highs
    low    = min of source lows
    close  = last source close in the bucket
    volume = sum of source volumes

``reduceat`` is what makes that a handful of passes rather than a Python loop.
Given the group start offsets, ``np.maximum.reduceat(high, starts)`` computes
every bucket's high in one call, at C speed, with no intermediate lists.

**Auxiliary columns are aggregated by declared policy, never by guess.**
:class:`~aqrp.domain.chunks.BarChunk` carries OHLCV and nothing else, so spread,
tick volume and real volume - which every MetaTrader export has and every
resample must preserve - travel alongside as named arrays with an
:class:`Aggregation` each. The defaults in :data:`STANDARD_AGGREGATIONS` are the
ones that are arithmetically right: tick and real volume *sum*, because they are
counts; spread *averages*, because it is a rate and summing it would produce a
number that grows with the bar size and means nothing.

**A column with no declared policy is refused.** Choosing one silently is how a
column that should have been summed gets averaged, and the result looks
plausible at every scale.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

import numpy as np

from aqrp.core.errors import ValidationError
from aqrp.domain.chunks import PRICE_DTYPE, BarChunk, empty_chunk

if TYPE_CHECKING:
    from collections.abc import Mapping

    from numpy.typing import NDArray

    from aqrp.resampling.boundaries import BoundaryPlan

__all__ = [
    "STANDARD_AGGREGATIONS",
    "AggregatedBars",
    "Aggregation",
    "aggregate",
    "aggregate_columns",
    "aggregation_for",
]


class Aggregation(enum.StrEnum):
    """How an auxiliary column is reduced over a bucket."""

    SUM = "sum"
    """Add the values. For counts: tick volume, real volume, trade counts."""

    MEAN = "mean"
    """Average them. For rates: spread, an implied volatility, a funding rate."""

    FIRST = "first"
    """Take the bucket's first value. For a state that is set at the open."""

    LAST = "last"
    """Take the bucket's last value. For a state carried to the close: open
    interest, a position, a settlement price."""

    MIN = "min"
    """The smallest. For a best-case bound - the tightest spread seen."""

    MAX = "max"
    """The largest. For a worst-case bound - the widest spread seen, which is
    what a conservative cost model should charge."""


#: The policy for every column the platform ships a name for. Anything else must
#: be declared by the caller: a column whose aggregation the platform guessed is
#: a column whose values are wrong in a way no test would catch.
STANDARD_AGGREGATIONS: Final[dict[str, Aggregation]] = {
    "spread": Aggregation.MEAN,
    "spread_max": Aggregation.MAX,
    "spread_min": Aggregation.MIN,
    "tick_volume": Aggregation.SUM,
    "real_volume": Aggregation.SUM,
    "trades": Aggregation.SUM,
    "open_interest": Aggregation.LAST,
    "bid": Aggregation.LAST,
    "ask": Aggregation.LAST,
    "vwap": Aggregation.MEAN,
}


def aggregation_for(name: str) -> Aggregation:
    """Return the shipped aggregation policy for a named column.

    Args:
        name: The column name.

    Returns:
        The policy.

    Raises:
        ValidationError: If the platform ships no policy for that name. The
            message lists the ones it does, because the fix is either to rename
            the column or to declare the policy - and both are better than the
            engine picking one.

    Example:
        >>> aggregation_for("tick_volume").value
        'sum'
        >>> aggregation_for("spread").value
        'mean'
    """
    policy = STANDARD_AGGREGATIONS.get(name)
    if policy is None:
        message = "no shipped aggregation policy for this column"
        raise ValidationError(
            message,
            context={"column": name, "known": sorted(STANDARD_AGGREGATIONS)},
        )
    return policy


@dataclass(frozen=True, slots=True)
class AggregatedBars:
    """The bars a resample produced, with anything that travelled alongside.

    Attributes:
        chunk: The output OHLCV bars.
        columns: Auxiliary columns, aggregated by their declared policy.
        source_bars: How many source bars each output bar aggregates.

    Example:
        >>> import numpy as np
        >>> from aqrp.domain.chunks import BarChunk
        >>> from aqrp.domain.timeframe import Timeframe
        >>> from aqrp.resampling.boundaries import fixed_plan
        >>> stamps = np.arange(
        ...     np.datetime64("2026-08-03T00:00", "ns"),
        ...     np.datetime64("2026-08-03T02:00", "ns"),
        ...     np.timedelta64(30, "m"),
        ... )
        >>> chunk = BarChunk.from_arrays(
        ...     stamps,
        ...     [1.0, 1.1, 1.2, 1.3],
        ...     [1.5, 1.6, 1.4, 1.9],
        ...     [0.5, 0.9, 1.0, 1.1],
        ...     [1.1, 1.2, 1.3, 1.4],
        ...     [10.0, 20.0, 30.0, 40.0],
        ... )
        >>> bars = aggregate(chunk, fixed_plan(stamps, Timeframe.parse("1h")))
        >>> bars.chunk.open.tolist(), bars.chunk.close.tolist()
        ([1.0, 1.2], [1.2, 1.4])
        >>> bars.chunk.high.tolist(), bars.chunk.low.tolist()
        ([1.6, 1.9], [0.5, 1.0])
        >>> bars.chunk.volume.tolist()
        [30.0, 70.0]
    """

    chunk: BarChunk
    columns: Mapping[str, NDArray[np.float64]] = field(default_factory=dict)
    source_bars: NDArray[np.int64] = field(default_factory=lambda: np.zeros(0, dtype=np.int64))

    def __len__(self) -> int:
        """Return how many output bars were produced."""
        return len(self.chunk)

    def describe(self) -> dict[str, Any]:
        """Return a JSON-ready summary."""
        return {
            "bars": len(self.chunk),
            "columns": sorted(self.columns),
            "source_bars": int(self.source_bars.sum()) if self.source_bars.size else 0,
        }


def aggregate(
    chunk: BarChunk,
    plan: BoundaryPlan,
    columns: Mapping[str, NDArray[np.float64]] | None = None,
    policies: Mapping[str, Aggregation] | None = None,
) -> AggregatedBars:
    """Reduce a series into the bars a plan describes.

    Args:
        chunk: The source bars.
        plan: Which source bars form which output bar.
        columns: Auxiliary columns travelling with the bars, each the same
            length as the chunk.
        policies: How to aggregate each auxiliary column. A name absent from
            this mapping falls back to :data:`STANDARD_AGGREGATIONS`, and a name
            in neither is refused.

    Returns:
        The output bars.

    Raises:
        ValidationError: If an auxiliary column's length does not match the
            chunk, or if a column has no aggregation policy.

    The output timestamps are the *bucket* opens, not the first source bar's
    timestamp. A five-minute bar whose first tick arrived at 09:02 is still the
    09:00 bar, and stamping it 09:02 would make the series irregular and every
    downstream cadence check wrong.
    """
    prepared = _prepare_columns(chunk, columns, policies)
    if not plan:
        return AggregatedBars(
            chunk=empty_chunk(),
            columns={name: np.zeros(0, dtype=PRICE_DTYPE) for name in prepared},
            source_bars=np.zeros(0, dtype=np.int64),
        )

    source = _selected(chunk, plan)
    starts = plan.starts
    ends = plan.ends()

    output = BarChunk(
        timestamps=plan.open_timestamps(),
        open=np.ascontiguousarray(source.open[starts]),
        high=np.maximum.reduceat(source.high, starts),
        low=np.minimum.reduceat(source.low, starts),
        close=np.ascontiguousarray(source.close[ends]),
        volume=np.add.reduceat(source.volume, starts),
    )
    aggregated = {
        name: _reduce(_select(values, plan), starts, ends, policy)
        for name, (values, policy) in prepared.items()
    }
    return AggregatedBars(chunk=output, columns=aggregated, source_bars=plan.counts())


def aggregate_columns(
    columns: Mapping[str, NDArray[np.float64]],
    plan: BoundaryPlan,
    policies: Mapping[str, Aggregation] | None = None,
) -> dict[str, NDArray[np.float64]]:
    """Reduce auxiliary columns alone, without the OHLCV bars.

    The path a caller takes when the bars have already been aggregated and a
    further column arrives - a spread series loaded separately from the prices,
    for instance.

    Args:
        columns: The columns, all the same length.
        plan: The plan the bars were aggregated under.
        policies: How to aggregate each column; the shipped defaults otherwise.

    Returns:
        The aggregated columns.

    Raises:
        ValidationError: If a column has no aggregation policy, or the columns
            disagree in length.

    Example:
        >>> import numpy as np
        >>> from aqrp.domain.timeframe import Timeframe
        >>> from aqrp.resampling.boundaries import fixed_plan
        >>> stamps = np.arange(
        ...     np.datetime64("2026-08-03T00:00", "ns"),
        ...     np.datetime64("2026-08-03T02:00", "ns"),
        ...     np.timedelta64(30, "m"),
        ... )
        >>> plan = fixed_plan(stamps, Timeframe.parse("1h"))
        >>> result = aggregate_columns({"tick_volume": np.array([1.0, 2.0, 3.0, 4.0])}, plan)
        >>> result["tick_volume"].tolist()
        [3.0, 7.0]
    """
    lengths = {len(values) for values in columns.values()}
    if len(lengths) > 1:
        message = "auxiliary columns have different lengths"
        raise ValidationError(
            message, context={name: len(values) for name, values in columns.items()}
        )
    resolved = {
        name: (np.asarray(values, dtype=PRICE_DTYPE), _policy_for(name, policies))
        for name, values in columns.items()
    }
    if not plan:
        return {name: np.zeros(0, dtype=PRICE_DTYPE) for name in resolved}
    starts = plan.starts
    ends = plan.ends()
    return {
        name: _reduce(_select(values, plan), starts, ends, policy)
        for name, (values, policy) in resolved.items()
    }


# ------------------------------------------------------------------------------
# Internals
# ------------------------------------------------------------------------------


def _prepare_columns(
    chunk: BarChunk,
    columns: Mapping[str, NDArray[np.float64]] | None,
    policies: Mapping[str, Aggregation] | None,
) -> dict[str, tuple[NDArray[np.float64], Aggregation]]:
    """Validate auxiliary columns and resolve their policies.

    Args:
        chunk: The source bars, whose length every column must match.
        columns: The columns, or ``None``.
        policies: Declared policies, or ``None``.

    Returns:
        Column name to its coerced values and resolved policy.

    Raises:
        ValidationError: If a column's length does not match the chunk, or has
            no policy.
    """
    if not columns:
        return {}
    prepared: dict[str, tuple[NDArray[np.float64], Aggregation]] = {}
    for name, values in columns.items():
        array = np.asarray(values, dtype=PRICE_DTYPE)
        if len(array) != len(chunk):
            message = "auxiliary column length does not match the series"
            raise ValidationError(
                message, context={"column": name, "column_rows": len(array), "bars": len(chunk)}
            )
        prepared[name] = (array, _policy_for(name, policies))
    return prepared


def _policy_for(name: str, policies: Mapping[str, Aggregation] | None) -> Aggregation:
    """Return the aggregation for one column.

    Args:
        name: The column name.
        policies: Declared policies, or ``None``.

    Returns:
        The declared policy, else the shipped one.

    Raises:
        ValidationError: If neither supplies one.
    """
    if policies and name in policies:
        return policies[name]
    return aggregation_for(name)


def _selected(chunk: BarChunk, plan: BoundaryPlan) -> BarChunk:
    """Return the source bars the plan keeps.

    Args:
        chunk: The source bars.
        plan: The plan.

    Returns:
        The chunk itself when nothing was dropped - the common case, and
        returning it avoids copying five columns per chunk - otherwise the
        masked subset.
    """
    return chunk if not plan.keep.size else chunk.mask(plan.keep)


def _select(values: NDArray[np.float64], plan: BoundaryPlan) -> NDArray[np.float64]:
    """Return the auxiliary values the plan keeps.

    Args:
        values: One value per source bar.
        plan: The plan.

    Returns:
        The kept values.
    """
    return values if not plan.keep.size else values[plan.keep]


def _reduce(
    values: NDArray[np.float64],
    starts: NDArray[np.intp],
    ends: NDArray[np.intp],
    policy: Aggregation,
) -> NDArray[np.float64]:
    """Reduce one column over the plan's groups.

    Args:
        values: One value per kept source bar.
        starts: Group start offsets.
        ends: Group end offsets.
        policy: How to reduce.

    Returns:
        One value per output bar.

    The mean is computed as a sum divided by a count rather than with a
    ``mean`` reduction, because ``reduceat`` has no mean: doing it any other way
    means a Python loop over the buckets.
    """
    if policy is Aggregation.SUM:
        return np.add.reduceat(values, starts)
    if policy is Aggregation.MEAN:
        counts: NDArray[np.float64] = (np.append(starts[1:], len(values)) - starts).astype(
            PRICE_DTYPE
        )
        totals: NDArray[np.float64] = np.add.reduceat(values, starts)
        return totals / counts
    if policy is Aggregation.FIRST:
        return np.ascontiguousarray(values[starts])
    if policy is Aggregation.LAST:
        return np.ascontiguousarray(values[ends])
    if policy is Aggregation.MIN:
        return np.minimum.reduceat(values, starts)
    return np.maximum.reduceat(values, starts)
