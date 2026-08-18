"""Exposure statistics, and a strict account of which of them the source supports.

Exposure is the family where inventing a number is easiest and most damaging. A
result that records a gross-notional column supports gross exposure, average
exposure and leverage directly. It does not, by itself, support a *long* exposure
and a *short* exposure - one column cannot say which side it came from - and a
report that split it by guessing would present a fabrication in the same table as
a measurement.

So this module reports three tiers, and says which tier each figure came from.

**From the exposure column, directly.** Time in market, average and maximum gross
exposure, average and maximum leverage. Present only when the source recorded the
column; ``NOT_APPLICABLE`` otherwise.

**From the trade records, by reconstruction.** Long and short time shares, long
and short notional shares, turnover, and per-symbol concentration. These are
derived by mapping each completed trade's entry and exit instants onto the
observation timeline, which is a reconstruction from data the source *does* hold -
not an invention - and every metric that reports one says so in its definition.
Positions still open when the run ended are not in the trade ledger and are
therefore not in these figures; the shares are of what closed.

**From nothing.** Intraday exposure between observations, exposure of a position
the ledger never closed, and the exposure of a strategy whose result recorded
neither a column nor a trade. Each is ``NOT_APPLICABLE``, and stays that way.

Complexity. :func:`analyse` is ``O(n)`` over the observations for the column
statistics and ``O(t log n)`` over the trades for the reconstruction - one binary
search per trade endpoint - plus ``O(n)`` for the two occupancy counters.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import numpy as np

from aqrp.domain.enums import Side
from aqrp.statistics.numerics import safe_ratio, stable_sum

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from numpy.typing import NDArray

    from aqrp.domain.positions import Trade
    from aqrp.statistics.observations import Observations

__all__ = ["ExposureSummary", "analyse"]


@dataclass(frozen=True, slots=True, kw_only=True)
class ExposureSummary:
    """How much was held, for how long, and how concentrated.

    Attributes:
        observations: How many points the timeline held.
        from_column: Whether the source recorded a gross-exposure column.
        from_trades: Whether the source recorded completed trades.
        time_in_market: Share of observations with non-zero exposure.
        average_gross: Mean gross notional across every observation, including the
            flat ones. The average a reader expects; the average across the
            *invested* observations is a different statistic and is not reported
            under this name.
        maximum_gross: The largest gross notional reached.
        average_leverage: Mean of gross notional over equity, across observations
            where equity was positive.
        maximum_leverage: The largest such ratio.
        long_time_share: Share of observations with at least one long trade open.
        short_time_share: Share with at least one short trade open.
        long_notional_share: Share of traded entry notional that was long.
        short_notional_share: Share that was short.
        traded_notional: Entry notional summed across every completed trade.
        turnover: Traded notional over mean equity.
        concentration: Largest single symbol's share of traded notional.
        herfindahl: Sum of squared symbol shares, a concentration index in
            ``(0, 1]`` where ``1`` is one instrument and ``1/k`` is ``k`` equal
            ones.
        by_symbol: Symbol to its share of traded notional, in symbol order.

    Example:
        >>> summary = ExposureSummary(observations=0)
        >>> summary.time_in_market is None
        True
        >>> summary.from_column
        False
    """

    observations: int = 0
    from_column: bool = False
    from_trades: bool = False
    time_in_market: float | None = None
    average_gross: float | None = None
    maximum_gross: float | None = None
    average_leverage: float | None = None
    maximum_leverage: float | None = None
    long_time_share: float | None = None
    short_time_share: float | None = None
    long_notional_share: float | None = None
    short_notional_share: float | None = None
    traded_notional: float | None = None
    turnover: float | None = None
    concentration: float | None = None
    herfindahl: float | None = None
    by_symbol: dict[str, float] = field(default_factory=dict)

    def describe(self) -> dict[str, Any]:
        """Return the summary as a JSON-ready mapping.

        Returns:
            Every figure, plus the two provenance flags - so a reader can tell a
            measured exposure from a reconstructed one, and both from an absent
            one.
        """
        return {
            "observations": self.observations,
            "from_column": self.from_column,
            "from_trades": self.from_trades,
            "time_in_market": self.time_in_market,
            "average_gross": self.average_gross,
            "maximum_gross": self.maximum_gross,
            "average_leverage": self.average_leverage,
            "maximum_leverage": self.maximum_leverage,
            "long_time_share": self.long_time_share,
            "short_time_share": self.short_time_share,
            "long_notional_share": self.long_notional_share,
            "short_notional_share": self.short_notional_share,
            "traded_notional": self.traded_notional,
            "turnover": self.turnover,
            "concentration": self.concentration,
            "herfindahl": self.herfindahl,
            "by_symbol": dict(sorted(self.by_symbol.items())),
        }


def analyse(observations: Observations) -> ExposureSummary:
    """Return every exposure statistic the source actually supports.

    Args:
        observations: The normalised result.

    Returns:
        The summary. Figures the source cannot support are ``None``, and the two
        provenance flags say which tier each present figure came from.

    Example:
        >>> import numpy as np
        >>> from aqrp.statistics.observations import Observations
        >>> series = Observations.of(
        ...     timestamps=np.array(["2026-01-01", "2026-01-02"], dtype="datetime64[ns]"),
        ...     equity=[100.0, 110.0],
        ... )
        >>> analyse(series).from_column
        False
    """
    count = len(observations)
    if count == 0:
        return ExposureSummary(observations=0)
    column = _from_column(observations)
    trades = _from_trades(observations)
    return ExposureSummary(
        observations=count,
        from_column=observations.has_exposure,
        from_trades=observations.has_trades,
        **column,
        **trades,
    )


def _from_column(observations: Observations) -> dict[str, Any]:
    """Return the statistics the recorded exposure column supports.

    Args:
        observations: The normalised result.

    Returns:
        Time in market, the two gross figures and the two leverage figures - each
        ``None`` when the source recorded no exposure column.
    """
    exposure = observations.exposure
    if exposure is None or exposure.size == 0:
        return {
            "time_in_market": None,
            "average_gross": None,
            "maximum_gross": None,
            "average_leverage": None,
            "maximum_leverage": None,
        }
    equity = observations.equity
    usable = equity > 0.0
    leverage = np.zeros(exposure.shape, dtype=np.float64)
    np.divide(np.abs(exposure), equity, out=leverage, where=usable)
    invested = leverage[usable]
    return {
        "time_in_market": float(np.count_nonzero(exposure != 0.0)) / exposure.size,
        "average_gross": float(np.mean(np.abs(exposure))),
        "maximum_gross": float(np.max(np.abs(exposure))),
        "average_leverage": float(np.mean(invested)) if invested.size else None,
        "maximum_leverage": float(np.max(invested)) if invested.size else None,
    }


def _from_trades(observations: Observations) -> dict[str, Any]:
    """Return the statistics reconstructed from the completed trades.

    Args:
        observations: The normalised result.

    Returns:
        The long and short time and notional shares, the traded notional, the
        turnover and the concentration figures - each ``None`` when the source
        recorded no trades.
    """
    trades = observations.trades
    if not trades:
        return {
            "long_time_share": None,
            "short_time_share": None,
            "long_notional_share": None,
            "short_notional_share": None,
            "traded_notional": None,
            "turnover": None,
            "concentration": None,
            "herfindahl": None,
            "by_symbol": {},
        }
    long_share, short_share = _occupancy(observations.timestamps, trades)
    notional = {
        Side.BUY: stable_sum([trade.entry_notional for trade in trades if trade.side is Side.BUY]),
        Side.SELL: stable_sum(
            [trade.entry_notional for trade in trades if trade.side is Side.SELL]
        ),
    }
    total = notional[Side.BUY] + notional[Side.SELL]
    shares = _symbol_shares(trades, total)
    mean_equity = float(np.mean(observations.equity)) if len(observations) else 0.0
    return {
        "long_time_share": long_share,
        "short_time_share": short_share,
        "long_notional_share": safe_ratio(notional[Side.BUY], total),
        "short_notional_share": safe_ratio(notional[Side.SELL], total),
        "traded_notional": total,
        "turnover": safe_ratio(total, mean_equity),
        "concentration": max(shares.values()) if shares else None,
        "herfindahl": (math.fsum(share * share for share in shares.values()) if shares else None),
        "by_symbol": shares,
    }


def _symbol_shares(trades: Sequence[Trade], total: float) -> dict[str, float]:
    """Return each instrument's share of the traded entry notional.

    Args:
        trades: The completed trades.
        total: The traded notional across all of them.

    Returns:
        Symbol to share, in symbol order. Empty when the total is zero, because a
        share of nothing is not zero - it does not exist.
    """
    if total <= 0:
        return {}
    per_symbol: dict[str, float] = {}
    for trade in trades:
        per_symbol[trade.symbol] = per_symbol.get(trade.symbol, 0.0) + trade.entry_notional
    return {symbol: per_symbol[symbol] / total for symbol in sorted(per_symbol)}


def _occupancy(
    timestamps: NDArray[np.datetime64],
    trades: Sequence[Trade],
) -> tuple[float | None, float | None]:
    """Return the share of observations with a long and a short position open.

    Args:
        timestamps: The observation instants, in chronological order.
        trades: The completed trades.

    Returns:
        The two shares, or ``(None, None)`` for an empty timeline. Each trade's
        entry and exit instants are located on the timeline by binary search and
        the half-open interval between them is marked; observations at or after
        the exit are not counted, because the position was closed there.

        A position the ledger never closed is not here at all. The shares describe
        what closed, which is what a trade ledger records.
    """
    count = int(timestamps.shape[0])
    if count == 0:
        return (None, None)
    ordinals = timestamps.astype("datetime64[ns]").astype("int64")
    long_open = np.zeros(count, dtype=np.int32)
    short_open = np.zeros(count, dtype=np.int32)
    for trade in trades:
        start = int(np.searchsorted(ordinals, _ordinal(trade.entry_time), side="left"))
        stop = int(np.searchsorted(ordinals, _ordinal(trade.exit_time), side="left"))
        if stop <= start:
            stop = min(start + 1, count)
        if start >= count:
            continue
        target = long_open if trade.side is Side.BUY else short_open
        target[start:stop] += 1
    return (
        float(np.count_nonzero(long_open)) / count,
        float(np.count_nonzero(short_open)) / count,
    )


def _ordinal(moment: datetime) -> int:
    """Return an instant as nanoseconds since the epoch.

    Args:
        moment: A timezone-aware UTC instant.

    Returns:
        The ordinal, comparable with a ``datetime64[ns]`` column's own integers.
    """
    return int(np.datetime64(moment.replace(tzinfo=None), "ns").astype("int64"))
