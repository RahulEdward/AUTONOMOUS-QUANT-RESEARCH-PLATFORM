"""Tick aggregation: turning trades and quotes into bars.

Ticks are the one source that is not already bars, so they need their own
entry point. Everything after the first step is shared: ticks become a
degenerate series in which every "bar" is one print with ``open == high == low
== close``, and that series goes through the ordinary plan-and-reduce path. One
kernel, one set of invariants, one thing to get right.

**Which price becomes the bar.** A tick feed carries a trade price, a bid and an
ask, and which one a bar is built from changes the result materially - a bar
series built from the bid and a strategy that buys at the close is a strategy
that never pays a spread. :class:`TickPrice` makes the choice explicit and has
no default that quietly picks one.

**Volume is a count when there is nothing to sum.** A quote feed has no traded
size. Counting prints gives a tick volume, which is the standard proxy and is
what MetaTrader's ``<TICKVOL>`` column already is; the alternative - reporting
zero - makes every volume-conditioned rule silently inert.

**Duplicate timestamps are normal here.** Several prints in one nanosecond is
ordinary in a fast market and is not a data fault, unlike in a bar series. They
aggregate into the same bucket in arrival order, which is why the sort is
stable: two prints at one instant must keep the order the exchange sent them, or
the bar's open and close are decided by a sort's tie-breaking.
"""

from __future__ import annotations

import enum
from typing import TYPE_CHECKING

import numpy as np

from aqrp.core.errors import ValidationError
from aqrp.domain.chunks import PRICE_DTYPE, TIMESTAMP_DTYPE, BarChunk
from aqrp.resampling.engine import Resampler

if TYPE_CHECKING:
    from collections.abc import Sequence

    from numpy.typing import NDArray

    from aqrp.resampling.metadata import ResampleResult
    from aqrp.resampling.rules import ResampleRule
    from aqrp.sessions.engine import SessionEngine

__all__ = ["TickPrice", "resample_ticks", "ticks_to_chunk"]


class TickPrice(enum.StrEnum):
    """Which price of a tick becomes the bar's price."""

    TRADE = "trade"
    """The printed trade price. What a bar series should normally be built
    from: it is a price at which something actually changed hands."""

    BID = "bid"
    """The bid. A bar series built from it understates what a buyer pays by the
    whole spread, which is exactly the error a cost model exists to prevent."""

    ASK = "ask"
    """The ask. The mirror error for a seller."""

    MID = "mid"
    """The midpoint of bid and ask. The right choice for measuring a market
    rather than for simulating trading in it: it is a price no one traded at,
    and a backtest that fills at the mid has assumed away the spread."""


def ticks_to_chunk(
    timestamps: Sequence[object] | NDArray[np.datetime64],
    price: Sequence[float] | NDArray[np.float64] | None = None,
    volume: Sequence[float] | NDArray[np.float64] | None = None,
    *,
    bid: Sequence[float] | NDArray[np.float64] | None = None,
    ask: Sequence[float] | NDArray[np.float64] | None = None,
    use: TickPrice = TickPrice.TRADE,
) -> BarChunk:
    """Turn a tick feed into a degenerate bar series.

    Each tick becomes a one-print bar with ``open == high == low == close``,
    which is the exact truth about a single trade and is what lets the ordinary
    aggregation kernel produce correct OHLC bars from it.

    Args:
        timestamps: Print times, in anything
            :meth:`~aqrp.domain.chunks.BarChunk.from_arrays` accepts.
        price: Trade prices. Required for :attr:`TickPrice.TRADE`.
        volume: Traded sizes. Ones when omitted, so that summing produces a tick
            count - the standard proxy, and what a quote feed can actually
            report.
        bid: Bid prices. Required for :attr:`TickPrice.BID` and
            :attr:`TickPrice.MID`.
        ask: Ask prices. Required for :attr:`TickPrice.ASK` and
            :attr:`TickPrice.MID`.
        use: Which price becomes the bar's price.

    Returns:
        The degenerate series, sorted stably by timestamp.

    Raises:
        ValidationError: If the columns needed for the chosen price are missing,
            or the columns disagree in length.

    Example:
        >>> chunk = ticks_to_chunk(
        ...     ["2026-08-03T00:00:00", "2026-08-03T00:00:01"], [1.5, 1.6], [2.0, 3.0]
        ... )
        >>> chunk.open.tolist(), chunk.high.tolist()
        ([1.5, 1.6], [1.5, 1.6])
        >>> chunk.volume.tolist()
        [2.0, 3.0]
    """
    chosen = _chosen_price(price, bid, ask, use)
    stamps = np.asarray(timestamps)
    sizes = (
        np.ones(len(chosen), dtype=PRICE_DTYPE)
        if volume is None
        else np.asarray(volume, dtype=PRICE_DTYPE)
    )
    if len(sizes) != len(chosen):
        message = "tick volume column does not match the price column"
        raise ValidationError(message, context={"prices": len(chosen), "volumes": len(sizes)})
    chunk = BarChunk.from_arrays(stamps, chosen, chosen, chosen, chosen, sizes)
    return chunk.sorted_by_time()


def resample_ticks(
    timestamps: Sequence[object] | NDArray[np.datetime64],
    rule: ResampleRule,
    price: Sequence[float] | NDArray[np.float64] | None = None,
    volume: Sequence[float] | NDArray[np.float64] | None = None,
    *,
    bid: Sequence[float] | NDArray[np.float64] | None = None,
    ask: Sequence[float] | NDArray[np.float64] | None = None,
    use: TickPrice = TickPrice.TRADE,
    sessions: SessionEngine | None = None,
) -> ResampleResult:
    """Aggregate a tick feed straight into bars.

    Args:
        timestamps: Print times.
        rule: What bars to produce. Its ``source`` is ignored - ticks nest
            inside every timeframe, having no interval of their own to straddle.
        price: Trade prices.
        volume: Traded sizes; ones when omitted, so volume becomes a tick count.
        bid: Bid prices.
        ask: Ask prices.
        use: Which price becomes the bar's price.
        sessions: The session engine, for a session-anchored rule.

    Returns:
        The bars, with the per-bar provenance saying how many prints each
        aggregates - which for tick data is the most useful column in the
        metadata, because it is the bar's activity.

    Raises:
        ValidationError: If the columns needed for the chosen price are missing,
            or the rule cannot be executed.

    Example:
        >>> import numpy as np
        >>> from aqrp.resampling.rules import ResampleRule
        >>> stamps = np.arange(
        ...     np.datetime64("2026-08-03T00:00:00", "ns"),
        ...     np.datetime64("2026-08-03T00:10:00", "ns"),
        ...     np.timedelta64(10, "s"),
        ... )
        >>> prices = np.linspace(1.0, 1.06, len(stamps))
        >>> result = resample_ticks(stamps, ResampleRule.of("5m"), prices)
        >>> len(result), result.metadata.source_bars.tolist()
        (2, [30, 30])
        >>> round(float(result.chunk.open[0]), 3), round(float(result.chunk.close[-1]), 3)
        (1.0, 1.06)
    """
    chunk = ticks_to_chunk(timestamps, price, volume, bid=bid, ask=ask, use=use)
    return Resampler(rule, sessions).resample(chunk)


def _chosen_price(
    price: Sequence[float] | NDArray[np.float64] | None,
    bid: Sequence[float] | NDArray[np.float64] | None,
    ask: Sequence[float] | NDArray[np.float64] | None,
    use: TickPrice,
) -> NDArray[np.float64]:
    """Return the price column the chosen convention needs.

    Args:
        price: Trade prices, or ``None``.
        bid: Bid prices, or ``None``.
        ask: Ask prices, or ``None``.
        use: Which price to build bars from.

    Returns:
        The column, as ``float64``.

    Raises:
        ValidationError: If a required column is absent, or bid and ask disagree
            in length. Refused rather than falling back to whatever *is*
            present: a caller who asked for mid prices and silently received
            trade prices has a series that is systematically different from the
            one they asked for.
    """
    if use is TickPrice.TRADE:
        return _required(price, "price", use)
    if use is TickPrice.BID:
        return _required(bid, "bid", use)
    if use is TickPrice.ASK:
        return _required(ask, "ask", use)
    bids = _required(bid, "bid", use)
    asks = _required(ask, "ask", use)
    if len(bids) != len(asks):
        message = "bid and ask columns have different lengths"
        raise ValidationError(message, context={"bid": len(bids), "ask": len(asks)})
    return (bids + asks) / 2.0


def _required(
    values: Sequence[float] | NDArray[np.float64] | None, name: str, use: TickPrice
) -> NDArray[np.float64]:
    """Return a required price column, coerced to ``float64``.

    Args:
        values: The column, or ``None``.
        name: What it is called, for the error message.
        use: The convention that requires it.

    Returns:
        The column.

    Raises:
        ValidationError: If it is absent.
    """
    if values is None:
        message = "this tick price convention needs a column that was not supplied"
        raise ValidationError(message, context={"required": name, "use": use.value})
    return np.asarray(values, dtype=PRICE_DTYPE)


def tick_timestamps(values: Sequence[object]) -> NDArray[np.datetime64]:
    """Coerce a sequence of print times to the platform's timestamp dtype.

    Exposed because a tick file's timestamps are frequently the only column a
    caller needs to convert before planning buckets over them.

    Args:
        values: Datetimes, ``datetime64`` values, ISO strings or epoch
            nanoseconds.

    Returns:
        The array, as ``datetime64[ns]``.

    Raises:
        ValidationError: If the values cannot be interpreted as timestamps.

    Example:
        >>> tick_timestamps(["2026-08-03T00:00:00"]).dtype
        dtype('<M8[ns]')
    """
    ones = np.ones(len(values), dtype=PRICE_DTYPE)
    return BarChunk.from_arrays(values, ones, ones, ones, ones, ones).timestamps.astype(
        TIMESTAMP_DTYPE
    )
