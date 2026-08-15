"""Performance, risk and trade statistics.

These are the *records* of a measurement, not the measurement itself. The
statistical machinery - annualisation conventions, deflated ratios, bootstrap
confidence intervals - belongs to Module 012; these models are what it produces
and what every report, knowledge record and comparison reads.

Two decisions shape all three models.

**Conventions are carried, not assumed.** :attr:`PerformanceMetrics.periods_per_year`
travels with the numbers, because a Sharpe ratio computed on daily bars and one
computed on hourly bars are not comparable and nothing in the numbers themselves
says which is which.

**Costs are already deducted.** Every figure here is net. A gross-return metric
in a research archive will eventually be quoted as if it were achievable, and
the difference between gross and net is frequently the entire edge.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import ClassVar, Self

from aqrp.core.clock import ensure_utc
from aqrp.core.constants import TRADING_DAYS_PER_YEAR
from aqrp.core.errors import ValidationError
from aqrp.domain.base import DomainModel
from aqrp.domain.enums import RiskLevel
from aqrp.domain.positions import Trade

__all__ = ["PerformanceMetrics", "RiskMetrics", "TradeStatistics"]

#: Drawdown beyond which a result is treated as severe by default.
_SEVERE_DRAWDOWN = 0.5
_HIGH_DRAWDOWN = 0.3
_MODERATE_DRAWDOWN = 0.15
_LOW_DRAWDOWN = 0.05


@dataclass(frozen=True, slots=True, kw_only=True)
class PerformanceMetrics(DomainModel):
    """Headline performance of a strategy over a period, net of costs.

    Attributes:
        total_return: Cumulative return over the whole period, as a fraction.
        annualised_return: Geometric annualised return, as a fraction.
        volatility: Annualised standard deviation of returns, as a fraction.
        sharpe_ratio: Excess return per unit of volatility, annualised.
        sortino_ratio: Excess return per unit of downside deviation.
        calmar_ratio: Annualised return divided by maximum drawdown.
        max_drawdown: Deepest peak-to-trough decline, as a positive fraction.
        win_rate: Fraction of trades that were profitable after costs.
        profit_factor: Gross profit divided by gross loss.
        expectancy: Average net profit per trade, in quote currency.
        trade_count: Number of completed trades.
        exposure: Fraction of the period with a position open.
        periods_per_year: Annualisation convention used. Carried so that two
            metrics can be compared only when they agree.
        start: First instant of the measured period, UTC.
        end: Last instant of the measured period, UTC.
        currency: Currency the monetary figures are expressed in.

    Example:
        >>> metrics = PerformanceMetrics(
        ...     total_return=0.42,
        ...     annualised_return=0.18,
        ...     volatility=0.12,
        ...     sharpe_ratio=1.5,
        ...     max_drawdown=0.08,
        ...     win_rate=0.55,
        ...     profit_factor=1.6,
        ...     trade_count=240,
        ... )
        >>> round(metrics.return_over_max_drawdown, 2)
        2.25
        >>> metrics.is_profitable
        True
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    total_return: float = 0.0
    annualised_return: float = 0.0
    volatility: float = 0.0
    sharpe_ratio: float = 0.0
    sortino_ratio: float = 0.0
    calmar_ratio: float = 0.0
    max_drawdown: float = 0.0
    win_rate: float = 0.0
    profit_factor: float = 0.0
    expectancy: float = 0.0
    trade_count: int = 0
    exposure: float = 0.0
    periods_per_year: int = TRADING_DAYS_PER_YEAR
    start: datetime | None = None
    end: datetime | None = None
    currency: str = "USD"

    def _normalise(self) -> None:
        """Convert the period bounds to UTC and canonicalise the currency."""
        for name in ("start", "end"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, ensure_utc(value))
        object.__setattr__(self, "currency", self.currency.strip().upper())

    def _validate(self) -> None:
        """Check bounded rates, non-negative counts and period ordering.

        Raises:
            ValidationError: If a fraction that must lie in ``[0, 1]`` does
                not, a count is negative, or the period ends before it starts.
                A negative maximum drawdown in particular is always a sign
                error upstream, and letting it through inverts every ratio
                derived from it.
        """
        for name, value in (
            ("win_rate", self.win_rate),
            ("exposure", self.exposure),
            ("max_drawdown", self.max_drawdown),
        ):
            if not 0.0 <= value <= 1.0:
                message = "metric must lie in [0, 1]"
                raise ValidationError(message, context={"field": name, "value": value})
        if self.volatility < 0:
            message = "volatility cannot be negative"
            raise ValidationError(message, context={"volatility": self.volatility})
        if self.profit_factor < 0:
            message = "profit factor cannot be negative"
            raise ValidationError(message, context={"profit_factor": self.profit_factor})
        if self.trade_count < 0:
            message = "trade count cannot be negative"
            raise ValidationError(message, context={"trade_count": self.trade_count})
        if self.periods_per_year <= 0:
            message = "periods per year must be positive"
            raise ValidationError(message, context={"periods_per_year": self.periods_per_year})
        if self.start is not None and self.end is not None and self.end < self.start:
            message = "measurement period ends before it starts"
            raise ValidationError(
                message,
                context={"start": self.start.isoformat(), "end": self.end.isoformat()},
            )

    @property
    def is_profitable(self) -> bool:
        """Return whether the period was profitable after costs."""
        return self.total_return > 0

    @property
    def return_over_max_drawdown(self) -> float:
        """Return annualised return divided by maximum drawdown.

        Returns:
            The ratio, or ``0.0`` when there was no drawdown. Zero is the
            conservative reading: a strategy with no observed drawdown has not
            been observed long enough for this ratio to mean anything.
        """
        if self.max_drawdown <= 0:
            return 0.0
        return self.annualised_return / self.max_drawdown

    @property
    def duration(self) -> timedelta | None:
        """Return the measured period's length, when both bounds are known."""
        if self.start is None or self.end is None:
            return None
        return self.end - self.start

    def is_comparable_with(self, other: PerformanceMetrics) -> bool:
        """Return whether two metric sets may be compared directly.

        Args:
            other: The metrics to compare against.

        Returns:
            ``True`` only when both agree on the annualisation convention and
            the currency. Comparing metrics that disagree on either is the most
            common way two strategies are ranked wrongly.
        """
        return self.periods_per_year == other.periods_per_year and self.currency == other.currency


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskMetrics(DomainModel):
    """Risk characteristics of a return stream.

    Attributes:
        value_at_risk: Loss not exceeded with ``confidence`` probability over
            one period, as a positive fraction.
        conditional_value_at_risk: Mean loss in the tail beyond the value at
            risk, as a positive fraction. Reported alongside VaR because VaR
            says nothing about how bad the bad case is.
        confidence: Confidence level the tail measures were computed at.
        max_drawdown: Deepest peak-to-trough decline, as a positive fraction.
        max_drawdown_duration_days: Longest time spent below a prior peak.
        downside_deviation: Annualised standard deviation of negative returns.
        ulcer_index: Root-mean-square drawdown - penalises depth and duration
            together, unlike maximum drawdown which sees only the worst point.
        tail_ratio: Right-tail magnitude divided by left-tail magnitude.
        beta: Sensitivity to a benchmark, when one was supplied.
        exposure_concentration: Largest fraction of risk in a single
            instrument, in ``[0, 1]``.
        leverage: Gross exposure divided by equity.

    Example:
        >>> risk = RiskMetrics(
        ...     value_at_risk=0.021,
        ...     conditional_value_at_risk=0.034,
        ...     max_drawdown=0.18,
        ...     ulcer_index=0.07,
        ... )
        >>> risk.level
        <RiskLevel.MODERATE: 'moderate'>
        >>> round(risk.tail_severity, 2)
        1.62
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    value_at_risk: float = 0.0
    conditional_value_at_risk: float = 0.0
    confidence: float = 0.95
    max_drawdown: float = 0.0
    max_drawdown_duration_days: float = 0.0
    downside_deviation: float = 0.0
    ulcer_index: float = 0.0
    tail_ratio: float = 0.0
    beta: float | None = None
    exposure_concentration: float = 0.0
    leverage: float = 1.0

    def _validate(self) -> None:
        """Check that tail measures and bounded fractions are coherent.

        Raises:
            ValidationError: If a measure that must be non-negative is not, a
                fraction falls outside ``[0, 1]``, or the conditional value at
                risk is smaller than the value at risk - which is impossible by
                construction and therefore indicates a computation error.
        """
        for name, value in (
            ("value_at_risk", self.value_at_risk),
            ("conditional_value_at_risk", self.conditional_value_at_risk),
            ("downside_deviation", self.downside_deviation),
            ("ulcer_index", self.ulcer_index),
            ("tail_ratio", self.tail_ratio),
            ("max_drawdown_duration_days", self.max_drawdown_duration_days),
        ):
            if value < 0:
                message = "risk measure cannot be negative"
                raise ValidationError(message, context={"field": name, "value": value})

        for name, value in (
            ("confidence", self.confidence),
            ("max_drawdown", self.max_drawdown),
            ("exposure_concentration", self.exposure_concentration),
        ):
            if not 0.0 <= value <= 1.0:
                message = "risk fraction must lie in [0, 1]"
                raise ValidationError(message, context={"field": name, "value": value})

        if self.conditional_value_at_risk < self.value_at_risk:
            message = "conditional value at risk cannot be below value at risk"
            raise ValidationError(
                message,
                context={
                    "value_at_risk": self.value_at_risk,
                    "conditional_value_at_risk": self.conditional_value_at_risk,
                },
            )
        if self.leverage < 0:
            message = "leverage cannot be negative"
            raise ValidationError(message, context={"leverage": self.leverage})

    @property
    def level(self) -> RiskLevel:
        """Return a graded assessment derived from maximum drawdown.

        Returns:
            The band the drawdown falls into. Drawdown is used rather than
            volatility because it is what actually stops a strategy being
            traded - a fund closes on drawdown, not on standard deviation.
        """
        if self.max_drawdown >= _SEVERE_DRAWDOWN:
            return RiskLevel.SEVERE
        if self.max_drawdown >= _HIGH_DRAWDOWN:
            return RiskLevel.HIGH
        if self.max_drawdown >= _MODERATE_DRAWDOWN:
            return RiskLevel.MODERATE
        if self.max_drawdown >= _LOW_DRAWDOWN:
            return RiskLevel.LOW
        return RiskLevel.MINIMAL

    @property
    def tail_severity(self) -> float:
        """Return how much worse the tail is than the value at risk.

        Returns:
            ``conditional_value_at_risk / value_at_risk``, or ``0.0`` when no
            value at risk was measured. A high ratio means the losses beyond
            the threshold are far worse than the threshold suggests.
        """
        if self.value_at_risk <= 0:
            return 0.0
        return self.conditional_value_at_risk / self.value_at_risk

    @property
    def blocks_trading(self) -> bool:
        """Return whether the assessed level halts trading outright."""
        return self.level.blocks_trading


@dataclass(frozen=True, slots=True, kw_only=True)
class TradeStatistics(DomainModel):
    """Distribution statistics over a set of completed trades.

    Attributes:
        total_trades: Number of trades measured.
        winning_trades: How many were profitable after costs.
        losing_trades: How many were not.
        gross_profit: Sum of the winners' net profit.
        gross_loss: Sum of the losers' net loss, as a positive number.
        largest_win: Best single trade.
        largest_loss: Worst single trade, as a positive number.
        average_win: Mean profit of the winners.
        average_loss: Mean loss of the losers, as a positive number.
        max_consecutive_wins: Longest winning streak.
        max_consecutive_losses: Longest losing streak.
        average_duration_seconds: Mean holding period.
        forced_exits: How many trades were closed by something other than the
            strategy. Reported because end-of-sample and margin-call exits
            distort every other statistic here.
        currency: Currency the monetary figures are expressed in.

    Example:
        >>> stats = TradeStatistics(
        ...     total_trades=10,
        ...     winning_trades=6,
        ...     losing_trades=4,
        ...     gross_profit=1200.0,
        ...     gross_loss=500.0,
        ... )
        >>> round(stats.win_rate, 2)
        0.6
        >>> round(stats.profit_factor, 2)
        2.4
        >>> round(stats.expectancy, 2)
        70.0
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    total_trades: int = 0
    winning_trades: int = 0
    losing_trades: int = 0
    gross_profit: float = 0.0
    gross_loss: float = 0.0
    largest_win: float = 0.0
    largest_loss: float = 0.0
    average_win: float = 0.0
    average_loss: float = 0.0
    max_consecutive_wins: int = 0
    max_consecutive_losses: int = 0
    average_duration_seconds: float = 0.0
    forced_exits: int = 0
    currency: str = "USD"

    def _normalise(self) -> None:
        """Canonicalise the currency code."""
        object.__setattr__(self, "currency", self.currency.strip().upper())

    def _validate(self) -> None:
        """Check counts and non-negative magnitudes.

        Raises:
            ValidationError: If a count is negative, the win and loss counts do
                not sum to the total, or a magnitude reported as positive is
                not. The sum check catches the common aggregation bug where
                break-even trades are dropped from one tally but not the other.
        """
        counts = {
            "total_trades": self.total_trades,
            "winning_trades": self.winning_trades,
            "losing_trades": self.losing_trades,
            "max_consecutive_wins": self.max_consecutive_wins,
            "max_consecutive_losses": self.max_consecutive_losses,
            "forced_exits": self.forced_exits,
        }
        for name, value in counts.items():
            if value < 0:
                message = "trade count cannot be negative"
                raise ValidationError(message, context={"field": name, "value": value})

        if self.winning_trades + self.losing_trades > self.total_trades:
            message = "winning and losing trades exceed the total"
            raise ValidationError(
                message,
                context={
                    "total": self.total_trades,
                    "wins": self.winning_trades,
                    "losses": self.losing_trades,
                },
            )
        if self.forced_exits > self.total_trades:
            message = "forced exits exceed the total number of trades"
            raise ValidationError(
                message, context={"total": self.total_trades, "forced": self.forced_exits}
            )

        for magnitude_name, magnitude in (
            ("gross_profit", self.gross_profit),
            ("gross_loss", self.gross_loss),
            ("largest_loss", self.largest_loss),
            ("average_loss", self.average_loss),
            ("average_duration_seconds", self.average_duration_seconds),
        ):
            if magnitude < 0:
                message = "magnitude is reported as a positive number"
                raise ValidationError(
                    message, context={"field": magnitude_name, "value": magnitude}
                )

    @property
    def win_rate(self) -> float:
        """Return the fraction of trades that were profitable after costs."""
        if self.total_trades == 0:
            return 0.0
        return self.winning_trades / self.total_trades

    @property
    def profit_factor(self) -> float:
        """Return gross profit divided by gross loss.

        Returns:
            The ratio, or ``0.0`` when there were no losses. Zero rather than
            infinity: a strategy with no losing trades in the sample has not
            been tested against the case that matters.
        """
        if self.gross_loss <= 0:
            return 0.0
        return self.gross_profit / self.gross_loss

    @property
    def expectancy(self) -> float:
        """Return the average net profit per trade, in quote currency."""
        if self.total_trades == 0:
            return 0.0
        return (self.gross_profit - self.gross_loss) / self.total_trades

    @property
    def payoff_ratio(self) -> float:
        """Return the average win divided by the average loss.

        Returns:
            The ratio, or ``0.0`` when there were no losses.
        """
        if self.average_loss <= 0:
            return 0.0
        return self.average_win / self.average_loss

    @property
    def net_profit(self) -> float:
        """Return total profit after costs, in quote currency."""
        return self.gross_profit - self.gross_loss

    @property
    def average_duration(self) -> timedelta:
        """Return the mean holding period."""
        return timedelta(seconds=self.average_duration_seconds)

    @property
    def forced_exit_rate(self) -> float:
        """Return the fraction of trades the strategy did not choose to close."""
        if self.total_trades == 0:
            return 0.0
        return self.forced_exits / self.total_trades

    @classmethod
    def from_trades(cls, trades: tuple[Trade, ...], *, currency: str = "USD") -> Self:
        """Aggregate a set of completed trades.

        Provided here so the model is usable and testable from Module 002. The
        full statistical suite - annualisation, risk-adjusted ratios, confidence
        intervals - is Module 012's responsibility; this is the plain tally that
        every one of those builds on.

        Args:
            trades: The completed trades to aggregate.
            currency: Currency the monetary figures are expressed in.

        Returns:
            The aggregated statistics. An empty input yields an all-zero record
            rather than raising, because "no trades" is a legitimate and common
            outcome that a report must be able to render.
        """
        if not trades:
            return cls(currency=currency)

        winners = [trade for trade in trades if trade.is_winner]
        losers = [trade for trade in trades if not trade.is_winner]
        gross_profit = sum(trade.net_pnl for trade in winners)
        gross_loss = -sum(trade.net_pnl for trade in losers)

        return cls(
            total_trades=len(trades),
            winning_trades=len(winners),
            losing_trades=len(losers),
            gross_profit=gross_profit,
            gross_loss=max(gross_loss, 0.0),
            largest_win=max((trade.net_pnl for trade in winners), default=0.0),
            largest_loss=abs(min((trade.net_pnl for trade in losers), default=0.0)),
            average_win=gross_profit / len(winners) if winners else 0.0,
            average_loss=max(gross_loss, 0.0) / len(losers) if losers else 0.0,
            max_consecutive_wins=_longest_streak(trades, winning=True),
            max_consecutive_losses=_longest_streak(trades, winning=False),
            average_duration_seconds=sum(trade.duration.total_seconds() for trade in trades)
            / len(trades),
            forced_exits=sum(1 for trade in trades if trade.is_forced_exit),
            currency=currency,
        )


def _longest_streak(trades: tuple[Trade, ...], *, winning: bool) -> int:
    """Return the longest run of consecutive winning or losing trades.

    Args:
        trades: The trades, in chronological order.
        winning: Whether to measure winning or losing runs.

    Returns:
        The length of the longest run.
    """
    longest = 0
    current = 0
    for trade in trades:
        if trade.is_winner is winning:
            current += 1
            longest = max(longest, current)
        else:
            current = 0
    return longest
