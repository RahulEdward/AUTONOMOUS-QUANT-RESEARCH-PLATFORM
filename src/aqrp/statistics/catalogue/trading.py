"""Trade metrics, read from the trade ledger and never from the equity curve.

Twenty-four measurements over completed round trips. Every one of them declares
:attr:`~aqrp.statistics.enums.MetricInput.TRADES`, so over a result with no trade
records the whole family reports ``NOT_APPLICABLE`` in one step rather than
producing a plausible number from bar returns.

**Every figure is net of costs.** A trade's net P&L decides whether it won, which
is what makes a hit rate honest: a trade that is gross-positive and net-negative is
a loss.

**Wins, losses and break-evens are three counts.** The win rate and the loss rate
therefore need not sum to one, and the break-even rate is registered so a reader
can see the difference rather than infer it.

**Durations are in seconds.** Converting to a business-day count needs a calendar,
which belongs to Module 008 and is not derived here.

Complexity. Every metric here is ``O(1)`` over the trade summary the context built
once in ``O(t)``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from aqrp.statistics.catalogue.support import define, ratio_or_policy
from aqrp.statistics.enums import MetricCategory, MetricInput, MetricUnit, TradeSide
from aqrp.statistics.spec import Direction

if TYPE_CHECKING:
    from aqrp.statistics.context import MetricContext
    from aqrp.statistics.registry import Metric
    from aqrp.statistics.trades import TradeSummary

__all__ = ["metrics"]

_TRADES = (MetricInput.TRADES,)


def _all(context: MetricContext) -> TradeSummary:
    """Return the whole-book trade summary.

    Args:
        context: The derived trade partition.

    Returns:
        The summary over every completed trade.
    """
    return context.trades(TradeSide.ALL)


def _profit_factor(context: MetricContext) -> float | None:
    """Return gross profit over gross loss, under the zero-denominator policy.

    Args:
        context: The derived trade partition and the conventions.

    Returns:
        The ratio, or ``None`` when there was no losing trade.
    """
    summary = _all(context)
    return ratio_or_policy(context, summary.gross_profit, summary.gross_loss)


def _payoff(context: MetricContext) -> float | None:
    """Return the average winner over the magnitude of the average loser.

    Args:
        context: The derived trade partition and the conventions.

    Returns:
        The ratio, or ``None`` when either side is empty.
    """
    summary = _all(context)
    winner = summary.average_winner
    loser = summary.average_loser
    if winner is None or loser is None:
        return None
    return ratio_or_policy(context, winner, abs(loser))


def metrics() -> tuple[Metric, ...]:
    """Return every trade metric.

    Returns:
        The metrics, in declaration order.
    """
    return (
        define(
            "trade.count",
            "total trades",
            "how many round trips closed during the run",
            lambda context: float(_all(context).count),
            category=MetricCategory.TRADE,
            unit=MetricUnit.COUNT,
            requires=_TRADES,
            reason="the source holds no trade records",
        ),
        define(
            "trade.winners",
            "winning trades",
            "how many trades had a net P&L strictly above zero",
            lambda context: float(_all(context).winners),
            category=MetricCategory.TRADE,
            unit=MetricUnit.COUNT,
            requires=_TRADES,
            reason="the source holds no trade records",
        ),
        define(
            "trade.losers",
            "losing trades",
            "how many trades had a net P&L strictly below zero",
            lambda context: float(_all(context).losers),
            category=MetricCategory.TRADE,
            unit=MetricUnit.COUNT,
            requires=_TRADES,
            reason="the source holds no trade records",
        ),
        define(
            "trade.breakeven",
            "break-even trades",
            "how many trades netted exactly zero after costs",
            lambda context: float(_all(context).breakeven),
            category=MetricCategory.TRADE,
            unit=MetricUnit.COUNT,
            requires=_TRADES,
            reason="the source holds no trade records",
        ),
        define(
            "trade.win_rate",
            "win rate",
            (
                "winning trades over all trades; break-even trades sit in the denominator "
                "and in neither numerator, so this and the loss rate need not sum to one"
            ),
            lambda context: _all(context).win_rate,
            category=MetricCategory.TRADE,
            unit=MetricUnit.FRACTION,
            requires=_TRADES,
            direction=Direction.HIGHER,
            reason="the source holds no trade records",
        ),
        define(
            "trade.loss_rate",
            "loss rate",
            "losing trades over all trades",
            lambda context: _all(context).loss_rate,
            category=MetricCategory.TRADE,
            unit=MetricUnit.FRACTION,
            requires=_TRADES,
            direction=Direction.LOWER,
            reason="the source holds no trade records",
        ),
        define(
            "trade.breakeven_rate",
            "break-even rate",
            "break-even trades over all trades",
            lambda context: _all(context).breakeven_rate,
            category=MetricCategory.TRADE,
            unit=MetricUnit.FRACTION,
            requires=_TRADES,
            reason="the source holds no trade records",
        ),
        define(
            "trade.average",
            "average trade",
            "the arithmetic mean net P&L across every trade, in the result's currency",
            lambda context: _all(context).average,
            category=MetricCategory.TRADE,
            unit=MetricUnit.CURRENCY,
            requires=_TRADES,
            direction=Direction.HIGHER,
            reason="the source holds no trade records",
        ),
        define(
            "trade.median",
            "median trade",
            "the middle net P&L, averaging the two central trades for an even count",
            lambda context: _all(context).distribution.median,
            category=MetricCategory.TRADE,
            unit=MetricUnit.CURRENCY,
            requires=_TRADES,
            direction=Direction.HIGHER,
            reason="the source holds no trade records",
        ),
        define(
            "trade.average_winner",
            "average winner",
            "the mean net P&L of the trades that were profitable after costs",
            lambda context: _all(context).average_winner,
            category=MetricCategory.TRADE,
            unit=MetricUnit.CURRENCY,
            requires=_TRADES,
            direction=Direction.HIGHER,
            reason="no trade was profitable after costs",
        ),
        define(
            "trade.average_loser",
            "average loser",
            "the mean net P&L of the losing trades, reported as a negative number",
            lambda context: _all(context).average_loser,
            category=MetricCategory.TRADE,
            unit=MetricUnit.CURRENCY,
            requires=_TRADES,
            reason="no trade lost money after costs",
        ),
        define(
            "trade.largest_winner",
            "largest winner",
            "the best single trade's net P&L",
            lambda context: _all(context).largest_winner,
            category=MetricCategory.TRADE,
            unit=MetricUnit.CURRENCY,
            requires=_TRADES,
            reason="no trade was profitable after costs",
        ),
        define(
            "trade.largest_loser",
            "largest loser",
            "the worst single trade's net P&L, as a negative number",
            lambda context: _all(context).largest_loser,
            category=MetricCategory.TRADE,
            unit=MetricUnit.CURRENCY,
            requires=_TRADES,
            reason="no trade lost money after costs",
        ),
        define(
            "trade.gross_profit",
            "gross profit",
            (
                "the winners' net P&L summed; gross of the losses, not gross of costs - "
                "every figure in this family is net of costs"
            ),
            lambda context: _all(context).gross_profit,
            category=MetricCategory.TRADE,
            unit=MetricUnit.CURRENCY,
            requires=_TRADES,
            direction=Direction.HIGHER,
            reason="the source holds no trade records",
        ),
        define(
            "trade.gross_loss",
            "gross loss",
            "the losers' net P&L summed, reported as a positive magnitude",
            lambda context: _all(context).gross_loss,
            category=MetricCategory.TRADE,
            unit=MetricUnit.CURRENCY,
            requires=_TRADES,
            direction=Direction.LOWER,
            reason="the source holds no trade records",
        ),
        define(
            "trade.net_profit",
            "net trade profit",
            (
                "every trade's net P&L summed; differs from the equity curve's net profit "
                "by whatever was still open when the run ended"
            ),
            lambda context: _all(context).net_profit,
            category=MetricCategory.TRADE,
            unit=MetricUnit.CURRENCY,
            requires=_TRADES,
            direction=Direction.HIGHER,
            reason="the source holds no trade records",
        ),
        define(
            "trade.profit_factor",
            "profit factor",
            "gross profit divided by gross loss",
            _profit_factor,
            category=MetricCategory.TRADE,
            unit=MetricUnit.RATIO,
            requires=_TRADES,
            direction=Direction.HIGHER,
            reason="no trade lost money, so the denominator is zero",
        ),
        define(
            "trade.expectancy",
            "expectancy",
            (
                "the mean net P&L per trade in the result's currency; the R-multiple form "
                "is not reported because this package is not told what one unit of risk was"
            ),
            lambda context: _all(context).expectancy,
            category=MetricCategory.TRADE,
            unit=MetricUnit.CURRENCY,
            requires=_TRADES,
            direction=Direction.HIGHER,
            reason="the source holds no trade records",
        ),
        define(
            "trade.payoff_ratio",
            "payoff ratio",
            "the average winner divided by the magnitude of the average loser",
            _payoff,
            category=MetricCategory.TRADE,
            unit=MetricUnit.RATIO,
            requires=_TRADES,
            direction=Direction.HIGHER,
            reason="one side of the book was empty, so there is no payoff ratio",
        ),
        define(
            "trade.consecutive_wins",
            "longest winning streak",
            "the greatest run of consecutive winners in closing order; a break-even ends a run",
            lambda context: float(_all(context).consecutive_wins),
            category=MetricCategory.TRADE,
            unit=MetricUnit.COUNT,
            requires=_TRADES,
            reason="the source holds no trade records",
        ),
        define(
            "trade.consecutive_losses",
            "longest losing streak",
            "the greatest run of consecutive losers in closing order; a break-even ends a run",
            lambda context: float(_all(context).consecutive_losses),
            category=MetricCategory.TRADE,
            unit=MetricUnit.COUNT,
            requires=_TRADES,
            direction=Direction.LOWER,
            reason="the source holds no trade records",
        ),
        define(
            "trade.forced_exits",
            "forced exits",
            (
                "how many trades closed for a reason the strategy did not choose - end of "
                "sample or margin call; these distort every other figure here"
            ),
            lambda context: float(_all(context).forced_exits),
            category=MetricCategory.TRADE,
            unit=MetricUnit.COUNT,
            requires=_TRADES,
            direction=Direction.LOWER,
            reason="the source holds no trade records",
        ),
        define(
            "trade.average_duration",
            "average holding period",
            "the mean time from entry to exit, in seconds",
            lambda context: _all(context).durations.mean,
            category=MetricCategory.TRADE,
            unit=MetricUnit.SECONDS,
            requires=_TRADES,
            reason="the source holds no trade records",
        ),
        define(
            "trade.median_duration",
            "median holding period",
            "the middle time from entry to exit, in seconds",
            lambda context: _all(context).durations.median,
            category=MetricCategory.TRADE,
            unit=MetricUnit.SECONDS,
            requires=_TRADES,
            reason="the source holds no trade records",
        ),
        define(
            "trade.max_decline",
            "trade-sequence decline",
            (
                "the deepest peak-to-trough fall of the cumulative net P&L across trades "
                "in closing order, in the result's currency; a trade-sequence measure that "
                "ignores open marks and the time between closes, and is not the equity "
                "curve's drawdown. In currency rather than as a fraction because the path "
                "starts at zero and has no denominator"
            ),
            lambda context: _all(context).max_decline,
            category=MetricCategory.TRADE,
            unit=MetricUnit.CURRENCY,
            requires=_TRADES,
            direction=Direction.LOWER,
            reason="the source holds no trade records",
        ),
    )
