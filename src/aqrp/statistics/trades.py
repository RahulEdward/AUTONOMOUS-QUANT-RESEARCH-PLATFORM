"""Trade statistics, read from trade records and from nothing else.

A win rate inferred from the sign of bar returns is not a win rate. It counts
bars, not decisions; it counts a position held through four losing bars and one
large winning bar as four losses and one win; and it produces a plausible number
for a strategy that never closed a position. So every statistic here reads
:class:`~aqrp.domain.positions.Trade` records, and where a source holds none, the
whole family reports ``NOT_APPLICABLE`` rather than falling back to the curve.

**Net of costs, always.** A trade's :attr:`~aqrp.domain.positions.Trade.net_pnl`
is what decides whether it won. A trade that is gross-positive and net-negative is
a loss, and counting it as a win inflates every hit rate a report carries.

**A break-even trade is its own category.** Wins, losses and break-evens are three
counts, not two. Folding zero into either inflates one rate, and the two published
conventions disagree about which - so this module counts them separately and lets
the reader see the third number.

**Streaks are over closing order.** Consecutive wins and losses are counted in the
order the trades closed, which is the order the ledger holds them in. Nothing here
sorts.

**Ratios are never quietly infinite.** A profit factor with no losing trade, an
expectancy with no trade, a payoff ratio with no loser - each is ``None`` here and
becomes an ``UNDEFINED`` metric with a reason, unless the configuration explicitly
asks for an infinity.

Complexity. :func:`summarise` is one pass to partition the trades and a constant
number of passes over the partitions: ``O(t)`` time, ``O(t)`` space for the P&L
arrays. Grouping is ``O(t log g)`` for ``g`` groups, dominated by sorting the keys
so that the output order does not depend on a dictionary's insertion order.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import numpy as np

from aqrp.domain.enums import Side
from aqrp.statistics.distribution import DistributionSummary, summarise as summarise_sample
from aqrp.statistics.drawdown import DrawdownAnalysis, analyse as analyse_drawdown
from aqrp.statistics.enums import TradeGroupBy, TradeSide
from aqrp.statistics.numerics import as_array, safe_ratio, stable_sum

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from numpy.typing import NDArray

    from aqrp.domain.positions import Trade

__all__ = [
    "TradeSummary",
    "durations_seconds",
    "group_trades",
    "select_side",
    "sides",
    "summarise",
]


@dataclass(frozen=True, slots=True, kw_only=True)
class TradeSummary:
    """Everything a set of completed trades says about itself.

    Attributes:
        label: What set this is - ``all``, ``long``, ``short``, or a group key.
        count: How many trades the set holds.
        winners: How many were net-profitable.
        losers: How many were net-losing.
        breakeven: How many netted exactly zero.
        gross_profit: The winners' net P&L, summed. Called *gross* by the
            long-standing convention that it is gross of the losses, not gross of
            costs: every figure here is net of costs.
        gross_loss: The losers' net P&L, summed and reported as a positive
            magnitude.
        net_profit: Every trade's net P&L, summed.
        largest_winner: The best single trade, or ``None`` when there was none.
        largest_loser: The worst, as a negative number.
        consecutive_wins: The longest winning streak, in closing order.
        consecutive_losses: The longest losing streak.
        forced_exits: How many closed for a reason the strategy did not choose.
        distribution: The shape of the net P&L sample.
        winner_distribution: The shape of the winners' sample.
        loser_distribution: The shape of the losers' sample.
        durations: The shape of the holding-period sample, in seconds.
        equity: The cumulative net P&L path across the trades, in closing order.

    Example:
        >>> summary = TradeSummary(label="all", count=0)
        >>> summary.win_rate is None
        True
        >>> summary.profit_factor is None
        True
    """

    label: str = TradeSide.ALL.value
    count: int = 0
    winners: int = 0
    losers: int = 0
    breakeven: int = 0
    gross_profit: float = 0.0
    gross_loss: float = 0.0
    net_profit: float = 0.0
    largest_winner: float | None = None
    largest_loser: float | None = None
    consecutive_wins: int = 0
    consecutive_losses: int = 0
    forced_exits: int = 0
    distribution: DistributionSummary = field(default_factory=DistributionSummary)
    winner_distribution: DistributionSummary = field(default_factory=DistributionSummary)
    loser_distribution: DistributionSummary = field(default_factory=DistributionSummary)
    durations: DistributionSummary = field(default_factory=DistributionSummary)
    equity: tuple[float, ...] = ()

    @property
    def is_empty(self) -> bool:
        """Return whether the set holds no trade."""
        return self.count == 0

    @property
    def win_rate(self) -> float | None:
        """Return the share of trades that were net-profitable.

        Returns:
            ``winners / count``, or ``None`` for an empty set. Break-even trades
            sit in the denominator and in neither numerator, which is why the win
            rate and the loss rate need not sum to one.
        """
        return safe_ratio(self.winners, self.count)

    @property
    def loss_rate(self) -> float | None:
        """Return the share of trades that were net-losing.

        Returns:
            ``losers / count``, or ``None`` for an empty set.
        """
        return safe_ratio(self.losers, self.count)

    @property
    def breakeven_rate(self) -> float | None:
        """Return the share of trades that netted exactly zero.

        Returns:
            ``breakeven / count``, or ``None`` for an empty set.
        """
        return safe_ratio(self.breakeven, self.count)

    @property
    def average(self) -> float | None:
        """Return the mean net P&L across every trade.

        Returns:
            The mean, or ``None`` for an empty set. Identical to the expectancy;
            both names are in wide use and both are registered, pointing here.
        """
        return self.distribution.mean

    @property
    def average_winner(self) -> float | None:
        """Return the mean net P&L of the winners, or ``None`` when there are none."""
        return self.winner_distribution.mean

    @property
    def average_loser(self) -> float | None:
        """Return the mean net P&L of the losers, or ``None`` when there are none.

        Returns:
            A negative number, so that a reader adding it to the average winner
            gets the right answer rather than the wrong sign.
        """
        return self.loser_distribution.mean

    @property
    def profit_factor(self) -> float | None:
        """Return gross profit divided by gross loss.

        Returns:
            The ratio, or ``None`` when there was no losing trade. ``None`` rather
            than an infinity: a strategy with no loser has an undefined profit
            factor, and the infinite value sorts above every finite one in every
            table ever built from it.
        """
        return safe_ratio(self.gross_profit, self.gross_loss)

    @property
    def expectancy(self) -> float | None:
        """Return the mean net P&L per trade, in the result's currency.

        Returns:
            The mean, or ``None`` for an empty set. The currency form rather than
            the R-multiple form: this package is not told what one unit of risk
            was, and inventing one would be a modelling decision disguised as a
            statistic.
        """
        return self.distribution.mean

    @property
    def payoff_ratio(self) -> float | None:
        """Return the average winner divided by the magnitude of the average loser.

        Returns:
            The ratio, or ``None`` when either side is empty.
        """
        winner = self.average_winner
        loser = self.average_loser
        if winner is None or loser is None:
            return None
        return safe_ratio(winner, abs(loser))

    def trade_drawdown(self) -> DrawdownAnalysis:
        """Return the drawdown path of the cumulative trade P&L.

        Returns:
            The analysis of the cumulative net P&L across the trades in closing
            order, starting from zero. This is a *trade-sequence* drawdown and not
            the equity curve's: it ignores open-position marks and the time
            between closes, so it will not equal the curve's maximum drawdown and
            is not offered as a substitute for it. It is what makes a long-only
            and a short-only breakdown comparable, which the equity curve - a
            single series covering both - cannot be.

            Its *fractional* depths are of limited use, because a cumulative P&L
            path starts at zero and has no natural denominator: a path that reaches
            +10 and then falls to -70 reports a fraction of 8.0. The figure a
            report should quote is :attr:`max_decline`, which is in currency.

        Example:
            >>> TradeSummary(label="all", equity=(10.0, 4.0, 12.0)).trade_drawdown().count
            1
        """
        return analyse_drawdown(np.asarray(self.equity, dtype=np.float64))

    @property
    def max_decline(self) -> float | None:
        """Return the deepest fall of the cumulative trade P&L, in currency.

        Returns:
            The largest peak-to-trough decline of the cumulative net P&L across
            trades in closing order, as a positive amount, or ``None`` for an empty
            set. In currency rather than as a fraction because the path starts at
            zero and a fraction of zero is not a number - which is exactly the
            place a naive implementation reports something enormous and plausible.

        Example:
            >>> TradeSummary(label="all", equity=(10.0, 4.0, 12.0)).max_decline
            6.0
        """
        if not self.equity:
            return None
        path = np.asarray(self.equity, dtype=np.float64)
        return float(np.max(np.maximum.accumulate(path) - path))

    def describe(self) -> dict[str, Any]:
        """Return the summary as a JSON-ready mapping.

        Returns:
            Every count, every total, every ratio and the three distributions. The
            cumulative path is excluded: it grows with the trade count and a report
            header is not where it belongs.
        """
        return {
            "label": self.label,
            "count": self.count,
            "winners": self.winners,
            "losers": self.losers,
            "breakeven": self.breakeven,
            "win_rate": self.win_rate,
            "loss_rate": self.loss_rate,
            "breakeven_rate": self.breakeven_rate,
            "gross_profit": self.gross_profit,
            "gross_loss": self.gross_loss,
            "net_profit": self.net_profit,
            "average": self.average,
            "average_winner": self.average_winner,
            "average_loser": self.average_loser,
            "largest_winner": self.largest_winner,
            "largest_loser": self.largest_loser,
            "profit_factor": self.profit_factor,
            "expectancy": self.expectancy,
            "payoff_ratio": self.payoff_ratio,
            "max_decline": self.max_decline,
            "consecutive_wins": self.consecutive_wins,
            "consecutive_losses": self.consecutive_losses,
            "forced_exits": self.forced_exits,
            "distribution": self.distribution.describe(),
            "winners_distribution": self.winner_distribution.describe(),
            "losers_distribution": self.loser_distribution.describe(),
            "durations": self.durations.describe(),
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        rate = f"{self.win_rate:.1%}" if self.win_rate is not None else "n/a"
        factor = f"{self.profit_factor:.2f}" if self.profit_factor is not None else "n/a"
        return f"{self.label}: {self.count} trades, win rate {rate}, profit factor {factor}"


def summarise(
    trades: Sequence[Trade],
    *,
    label: str = TradeSide.ALL.value,
    levels: tuple[float, ...] = (),
    sample: bool = True,
    excess: bool = True,
) -> TradeSummary:
    """Return every statistic a set of completed trades supports.

    Args:
        trades: The trades, in closing order. Order matters for the streaks and
            for the cumulative path, and nothing here re-orders them.
        label: What set this is.
        levels: Quantile levels for the distribution summaries.
        sample: Use the ``n - 1`` variance divisor.
        excess: Report excess kurtosis.

    Returns:
        The summary. Every ratio whose denominator is zero is ``None``.

    Example:
        >>> summarise(()).count
        0
    """
    pnl = as_array([trade.net_pnl for trade in trades])
    winners = pnl[pnl > 0.0]
    losers = pnl[pnl < 0.0]
    breakeven = int(np.count_nonzero(pnl == 0.0))
    wins, losses = _streaks(pnl)
    return TradeSummary(
        label=label,
        count=len(trades),
        winners=int(winners.shape[0]),
        losers=int(losers.shape[0]),
        breakeven=breakeven,
        gross_profit=stable_sum(winners),
        gross_loss=abs(stable_sum(losers)),
        net_profit=stable_sum(pnl),
        largest_winner=float(winners.max()) if winners.size else None,
        largest_loser=float(losers.min()) if losers.size else None,
        consecutive_wins=wins,
        consecutive_losses=losses,
        forced_exits=sum(1 for trade in trades if trade.is_forced_exit),
        distribution=summarise_sample(pnl, levels=levels, sample=sample, excess=excess),
        winner_distribution=summarise_sample(winners, levels=levels, sample=sample, excess=excess),
        loser_distribution=summarise_sample(losers, levels=levels, sample=sample, excess=excess),
        durations=summarise_sample(
            as_array([trade.duration.total_seconds() for trade in trades]),
            levels=levels,
            sample=sample,
            excess=excess,
        ),
        equity=tuple(float(value) for value in np.cumsum(pnl)) if pnl.size else (),
    )


def select_side(trades: Sequence[Trade], side: TradeSide) -> tuple[Trade, ...]:
    """Return the trades on one side of the book, in closing order.

    Args:
        trades: The trades.
        side: Which side.

    Returns:
        The matching trades. An empty tuple when the strategy never traded that
        side, which the caller reports as ``NOT_APPLICABLE`` rather than as a set
        of zeroes - a long-only rule has no short statistics, it does not have
        short statistics that are all zero.

    Example:
        >>> select_side((), TradeSide.LONG)
        ()
    """
    if side is TradeSide.ALL:
        return tuple(trades)
    wanted = Side.BUY if side is TradeSide.LONG else Side.SELL
    return tuple(trade for trade in trades if trade.side is wanted)


def group_trades(
    trades: Sequence[Trade],
    key: TradeGroupBy,
) -> tuple[tuple[str, tuple[Trade, ...]], ...]:
    """Return the trades partitioned by one recorded attribute.

    Args:
        trades: The trades.
        key: Which attribute to group by. A closed set of recorded attributes
            rather than a callable, so that a grouping is a value which
            fingerprints and reproduces.

    Returns:
        Pairs of group key and trades, in sorted key order and never in any order
        derived from what the groups earned. Ranking groups by performance is
        selection, and selection is not this module's.

        Under :attr:`~aqrp.statistics.enums.TradeGroupBy.TAG` a trade with three
        tags appears in three groups, so the group counts sum to more than the
        trade count. That is the only grouping where they do, and it is what a tag
        means.

    Example:
        >>> group_trades((), TradeGroupBy.SYMBOL)
        ()
    """
    buckets: dict[str, list[Trade]] = {}
    for trade in trades:
        for name in _keys_for(trade, key):
            buckets.setdefault(name, []).append(trade)
    return tuple((name, tuple(buckets[name])) for name in sorted(buckets))


def _keys_for(trade: Trade, key: TradeGroupBy) -> tuple[str, ...]:
    """Return the group keys one trade contributes to.

    Args:
        trade: The trade.
        key: The grouping attribute.

    Returns:
        One key for every grouping except ``TAG``, which yields one per tag and
        none at all for an untagged trade.
    """
    if key is TradeGroupBy.SYMBOL:
        return (trade.symbol,)
    if key is TradeGroupBy.SIDE:
        return (str(trade.side),)
    if key is TradeGroupBy.STRATEGY:
        return (trade.strategy_id or "unattributed",)
    if key is TradeGroupBy.EXIT_REASON:
        return (str(trade.exit_reason),)
    return tuple(trade.tags)


def _streaks(pnl: NDArray[np.float64]) -> tuple[int, int]:
    """Return the longest winning and losing streaks, in closing order.

    Args:
        pnl: Per-trade net P&L, in closing order.

    Returns:
        The two lengths. A break-even trade ends both streaks rather than
        extending either: it is neither a win nor a loss, and treating it as a
        continuation would report a streak that never happened.
    """
    best_wins = 0
    best_losses = 0
    wins = 0
    losses = 0
    for value in pnl:
        if value > 0.0:
            wins += 1
            losses = 0
        elif value < 0.0:
            losses += 1
            wins = 0
        else:
            wins = 0
            losses = 0
        best_wins = max(best_wins, wins)
        best_losses = max(best_losses, losses)
    return best_wins, best_losses


def sides(trades: Sequence[Trade]) -> tuple[TradeSide, ...]:
    """Return which sides of the book a trade set actually used.

    Args:
        trades: The trades.

    Returns:
        ``ALL`` plus each side that occurs, in a fixed order. A long-only result
        yields ``(ALL, LONG)``; the short breakdown is then absent from the report
        rather than present and empty.

    Example:
        >>> sides(())
        (<TradeSide.ALL: 'all'>,)
    """
    if not trades:
        return (TradeSide.ALL,)
    present = {trade.side for trade in trades}
    found: list[TradeSide] = [TradeSide.ALL]
    if Side.BUY in present:
        found.append(TradeSide.LONG)
    if Side.SELL in present:
        found.append(TradeSide.SHORT)
    return tuple(found)


def durations_seconds(trades: Iterable[Trade]) -> NDArray[np.float64]:
    """Return the holding period of every trade, in seconds.

    Args:
        trades: The trades.

    Returns:
        One duration per trade, in the order supplied.

    Example:
        >>> durations_seconds(()).shape
        (0,)
    """
    return as_array([trade.duration.total_seconds() for trade in trades])
