"""Core performance figures, computed from the equity curve and the trades.

Deliberately a small set. Module 017 owns performance statistics as a subject -
the full ratio zoo, distributional tests, benchmark-relative measures, rolling
windows, confidence intervals on every one of them. What is here is the handful
a backtest is useless without, computed into the domain models Module 002
already defines, so a result stores and travels without a translation step.

Three conventions are stated rather than assumed, because every one of them is
somewhere a published backtest quietly flatters itself:

**Costs are already in.** Every figure derives from the equity curve or from
``Trade.net_pnl``, both of which are net of commission, spread and slippage. The
platform has no gross-of-costs headline number and will not grow one.

**Annualisation needs a convention, and the convention is recorded.**
``periods_per_year`` is carried on the result rather than assumed, because a
Sharpe ratio computed on hourly bars annualised as if daily is off by a factor
of five and looks entirely plausible.

**An undefined figure is zero and says so.** A profit factor with no losing
trades is not infinity, it is undefined - there is no denominator. Returning a
large number would let a rule with two winning trades top a ranking. Every such
case returns ``0.0``, and the docstring says which case it was.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Final

import numpy as np

from aqrp.domain.metrics import PerformanceMetrics, TradeStatistics

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from numpy.typing import NDArray

    from aqrp.domain.positions import Trade
    from aqrp.engine.ledger import EquitySeries

__all__ = [
    "annualised_return",
    "compute_metrics",
    "compute_trade_statistics",
    "drawdown_duration",
    "sharpe_ratio",
    "sortino_ratio",
]

#: Trading days in a year, the platform's default annualisation convention.
TRADING_DAYS_PER_YEAR: Final[int] = 252

#: Two points are needed before a standard deviation means anything.
_MINIMUM_SAMPLE: Final[int] = 2

#: Relative floor below which a dispersion is treated as zero. A constant
#: return series has a standard deviation of about 1e-18 rather than exactly
#: zero, and dividing by that produces a Sharpe ratio of 1e16 - which is not a
#: rounding artefact to a reader, it is a spectacular strategy. Every ratio here
#: therefore compares its denominator against the scale of its numerator before
#: dividing.
_DISPERSION_FLOOR: Final[float] = 1e-12


def _is_negligible(dispersion: float, scale: float) -> bool:
    """Return whether a dispersion is indistinguishable from zero.

    Args:
        dispersion: The standard deviation or downside deviation.
        scale: The magnitude of the value it would divide.

    Returns:
        Whether dividing by it would produce a number that describes float
        error rather than performance.
    """
    if not math.isfinite(dispersion) or dispersion <= 0:
        return True
    return dispersion <= max(abs(scale), _DISPERSION_FLOOR) * _DISPERSION_FLOOR


def sharpe_ratio(
    returns: NDArray[np.float64],
    *,
    periods_per_year: int = TRADING_DAYS_PER_YEAR,
    risk_free_rate: float = 0.0,
) -> float:
    """Return the annualised Sharpe ratio of a return series.

    Args:
        returns: Per-period simple returns.
        periods_per_year: Annualisation convention.
        risk_free_rate: Annual risk-free rate, as a fraction. Converted to a
            per-period rate by simple division, which is the convention the
            platform uses throughout; the compounding difference is far below
            the noise in any realistic estimate.

    Returns:
        The ratio, or ``0.0`` when fewer than two returns exist or the sample
        has no dispersion worth dividing by. A zero-volatility series has an
        undefined Sharpe ratio, not an infinite one - and "zero" here means
        negligible against the mean, because a constant series' standard
        deviation is 1e-18 rather than 0.0 and dividing by that reports 1e16.

    Example:
        >>> import numpy as np
        >>> round(sharpe_ratio(np.array([0.01, -0.005, 0.02, 0.0]), periods_per_year=252), 3)
        8.949
    """
    if returns.size < _MINIMUM_SAMPLE:
        return 0.0
    excess = returns - risk_free_rate / periods_per_year
    mean = float(np.mean(excess))
    deviation = float(np.std(excess, ddof=1))
    if _is_negligible(deviation, mean):
        return 0.0
    return mean / deviation * math.sqrt(periods_per_year)


def sortino_ratio(
    returns: NDArray[np.float64],
    *,
    periods_per_year: int = TRADING_DAYS_PER_YEAR,
    risk_free_rate: float = 0.0,
) -> float:
    """Return the annualised Sortino ratio of a return series.

    Args:
        returns: Per-period simple returns.
        periods_per_year: Annualisation convention.
        risk_free_rate: Annual risk-free rate, as a fraction.

    Returns:
        The ratio, or ``0.0`` when there is no downside dispersion to divide by.
        A series with no losing period has an undefined Sortino ratio; reporting
        one would rank a four-trade sample above a hundred-trade one.

    The downside deviation is computed over the *whole* sample with upside
    deviations set to zero, not over the negative subset alone. Dividing by the
    count of negative periods only would make a rule with one bad period in a
    thousand look identical to one with a hundred.
    """
    if returns.size < _MINIMUM_SAMPLE:
        return 0.0
    excess = returns - risk_free_rate / periods_per_year
    mean = float(np.mean(excess))
    downside = np.minimum(excess, 0.0)
    deviation = float(math.sqrt(float(np.mean(np.square(downside)))))
    if _is_negligible(deviation, mean):
        return 0.0
    return mean / deviation * math.sqrt(periods_per_year)


def annualised_return(
    total_return: float,
    *,
    periods: int,
    periods_per_year: int = TRADING_DAYS_PER_YEAR,
) -> float:
    """Return the geometric annualised return.

    Args:
        total_return: Cumulative return over the period, as a fraction.
        periods: How many periods the return was earned over.
        periods_per_year: Annualisation convention.

    Returns:
        The annualised fraction, or ``0.0`` when the period is empty or the
        account was wiped out. A total return of ``-1.0`` cannot be annualised:
        the account reached zero, and no rate describes that.

    Example:
        >>> round(annualised_return(0.10, periods=252, periods_per_year=252), 4)
        0.1
    """
    if periods <= 0 or total_return <= -1.0:
        return 0.0
    years = periods / periods_per_year
    if years <= 0:
        return 0.0
    return float((1.0 + total_return) ** (1.0 / years) - 1.0)


def drawdown_duration(drawdown: NDArray[np.float64]) -> int:
    """Return the longest run of consecutive periods spent below a peak.

    Args:
        drawdown: Per-period drawdown fractions.

    Returns:
        The length of the longest underwater stretch, in periods. Often more
        informative than the depth: a rule that recovers a 30% drawdown in a
        month and one that spends four years underwater have very different
        prospects of being held long enough to work.

    Example:
        >>> import numpy as np
        >>> drawdown_duration(np.array([0.0, 0.1, 0.2, 0.0, 0.05]))
        2
    """
    longest = 0
    current = 0
    for value in drawdown:
        if value > 0:
            current += 1
            longest = max(longest, current)
        else:
            current = 0
    return longest


def compute_trade_statistics(
    trades: Sequence[Trade],
    *,
    currency: str = "USD",
) -> TradeStatistics:
    """Summarise a sequence of completed round trips.

    Args:
        trades: The trades, in closing order.
        currency: Currency the monetary figures are in.

    Returns:
        The statistics. Every profit figure is net of costs, because a trade
        that is gross-positive and net-negative is a loss and counting it as a
        win inflates every hit rate derived from it.

    Example:
        >>> compute_trade_statistics([]).total_trades
        0
    """
    if not trades:
        return TradeStatistics(currency=currency)

    profits = [trade.net_pnl for trade in trades]
    wins = [value for value in profits if value > 0]
    losses = [value for value in profits if value <= 0]

    return TradeStatistics(
        total_trades=len(trades),
        winning_trades=len(wins),
        losing_trades=len(losses),
        gross_profit=sum(wins, 0.0),
        gross_loss=abs(sum(losses, 0.0)),
        largest_win=max(wins, default=0.0),
        largest_loss=abs(min(losses, default=0.0)),
        average_win=sum(wins, 0.0) / len(wins) if wins else 0.0,
        average_loss=abs(sum(losses, 0.0) / len(losses)) if losses else 0.0,
        max_consecutive_wins=_longest_run(profits, winning=True),
        max_consecutive_losses=_longest_run(profits, winning=False),
        average_duration_seconds=sum((trade.duration.total_seconds() for trade in trades), 0.0)
        / len(trades),
        forced_exits=sum(1 for trade in trades if trade.is_forced_exit),
        currency=currency,
    )


def compute_metrics(
    equity: EquitySeries,
    trades: Sequence[Trade],
    *,
    periods_per_year: int = TRADING_DAYS_PER_YEAR,
    risk_free_rate: float = 0.0,
    exposure_periods: int = 0,
    currency: str = "USD",
    start: datetime | None = None,
    end: datetime | None = None,
) -> PerformanceMetrics:
    """Compute the headline performance figures for a run.

    Args:
        equity: The run's equity curve.
        trades: The completed round trips.
        periods_per_year: Annualisation convention, recorded on the result.
        risk_free_rate: Annual risk-free rate, as a fraction.
        exposure_periods: How many instants had a position open.
        currency: Currency the monetary figures are in.
        start: First instant of the period, UTC.
        end: Last instant, UTC.

    Returns:
        The metrics, as the domain model, so a result stores and travels
        without translation.

    Example:
        >>> import numpy as np
        >>> from aqrp.engine.ledger import EquitySeries
        >>> series = EquitySeries(
        ...     timestamps=np.array(["2026-01-01", "2026-01-02"], dtype="datetime64[ns]"),
        ...     equity=np.array([100.0, 110.0]),
        ...     balance=np.array([100.0, 110.0]),
        ...     drawdown=np.array([0.0, 0.0]),
        ...     exposure=np.array([0.0, 0.0]),
        ... )
        >>> round(compute_metrics(series, []).total_return, 4)
        0.1
    """
    initial = equity.initial_equity
    final = equity.final_equity
    total_return = (final - initial) / initial if initial > 0 else 0.0
    returns = equity.returns()

    wins = [trade.net_pnl for trade in trades if trade.net_pnl > 0]
    losses = [trade.net_pnl for trade in trades if trade.net_pnl <= 0]
    gross_profit = sum(wins, 0.0)
    gross_loss = abs(sum(losses, 0.0))

    max_drawdown = equity.max_drawdown
    annualised = annualised_return(
        total_return, periods=max(len(equity) - 1, 0), periods_per_year=periods_per_year
    )
    raw_volatility = float(np.std(returns, ddof=1)) if returns.size >= _MINIMUM_SAMPLE else 0.0
    volatility = (
        0.0
        if _is_negligible(raw_volatility, float(np.mean(returns)) if returns.size else 0.0)
        else raw_volatility * math.sqrt(periods_per_year)
    )

    return PerformanceMetrics(
        total_return=total_return,
        annualised_return=annualised,
        volatility=max(volatility, 0.0),
        sharpe_ratio=sharpe_ratio(
            returns, periods_per_year=periods_per_year, risk_free_rate=risk_free_rate
        ),
        sortino_ratio=sortino_ratio(
            returns, periods_per_year=periods_per_year, risk_free_rate=risk_free_rate
        ),
        calmar_ratio=annualised / max_drawdown if max_drawdown > 0 else 0.0,
        max_drawdown=min(max(max_drawdown, 0.0), 1.0),
        win_rate=len(wins) / len(trades) if trades else 0.0,
        profit_factor=gross_profit / gross_loss if gross_loss > 0 else 0.0,
        expectancy=sum((trade.net_pnl for trade in trades), 0.0) / len(trades) if trades else 0.0,
        trade_count=len(trades),
        exposure=min(max(exposure_periods / len(equity), 0.0), 1.0) if len(equity) else 0.0,
        periods_per_year=periods_per_year,
        start=start,
        end=end,
        currency=currency,
    )


def _longest_run(profits: Sequence[float], *, winning: bool) -> int:
    """Return the longest streak of winning or losing trades.

    Args:
        profits: Net profit per trade, in closing order.
        winning: Whether to count winners rather than losers.

    Returns:
        The streak length.
    """
    longest = 0
    current = 0
    for value in profits:
        if (value > 0) == winning:
            current += 1
            longest = max(longest, current)
        else:
            current = 0
    return longest
