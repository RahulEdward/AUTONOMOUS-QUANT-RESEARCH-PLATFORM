"""Risk metrics: dispersion, one-sided dispersion, and the tail.

Twelve measurements over the return series, each declaring the divisor and the
threshold it used, because those two choices move every one of them.

**Volatility is a sample standard deviation unless the configuration says
otherwise.** The population divisor is available and is never the default: a
backtest's returns are a sample of the process that produced them, and the
population form understates the dispersion by a factor that matters at the sample
sizes a walk-forward fold produces.

**Annualisation is the square-root-of-time rule, and it assumes independence.**
That assumption is in the definition of every annualised metric here, and it is
the reason an annualised volatility over autocorrelated returns is understated.
Nothing in this package tests the assumption or corrects for it; a Newey-West or a
variance-ratio correction is a modelling choice, and one applied silently is a
number nobody can reproduce.

**Downside deviation divides by the whole sample.** That is the convention behind
the Sortino ratio as originally defined. The alternative - dividing by the count of
shortfalls - makes a strategy that lost once look riskier than one that lost fifty
times by the same amount each, and the two conventions differ by a factor of
``sqrt(n / k)``.

**Value at risk is a quantile of the observed sample.** Historical, not parametric:
no distribution is fitted, no normality is assumed, and the estimate is the linear
interpolation between the two order statistics either side of the level. Both
tail measures are reported as positive magnitudes, so that a larger number always
means a worse tail.

Complexity. Every metric here is one or two passes over the derived return series:
``O(n)``, with the two quantile metrics ``O(n)`` by introselect.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from aqrp.statistics.catalogue.support import define
from aqrp.statistics.enums import MetricCategory, MetricInput, MetricUnit
from aqrp.statistics.numerics import (
    downside_deviation,
    mean,
    quantile,
    safe_ratio,
    stable_sum,
    standard_deviation,
    upside_deviation,
)
from aqrp.statistics.spec import Direction

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from aqrp.statistics.context import MetricContext
    from aqrp.statistics.registry import Metric

__all__ = ["metrics"]

_RETURNS = (MetricInput.RETURNS,)
_ANNUAL = (MetricInput.RETURNS, MetricInput.ANNUALISATION)


def _volatility(context: MetricContext) -> float | None:
    """Return the per-observation standard deviation of returns.

    Args:
        context: The derived series and the conventions.

    Returns:
        The standard deviation under the configured divisor, or ``None`` for a
        sample the divisor cannot support.
    """
    return standard_deviation(context.returns(), sample=context.config.sample_variance)


def _annualise(context: MetricContext, per_period: float | None) -> float | None:
    """Scale a per-observation dispersion to a year.

    Args:
        context: The conventions.
        per_period: The per-observation figure, or ``None``.

    Returns:
        ``per_period * sqrt(periods_per_year)``, or ``None`` when either the figure
        or the convention is absent.
    """
    periods = context.periods_per_year()
    if per_period is None or periods is None or periods <= 0:
        return None
    return per_period * float(np.sqrt(periods))


def _downside(context: MetricContext) -> float | None:
    """Return the per-observation downside deviation.

    Args:
        context: The derived series and the conventions.

    Returns:
        The root-mean-square shortfall below the configured threshold, over the
        whole sample.
    """
    return downside_deviation(context.returns(), context.config.downside_threshold)


def _value_at_risk(context: MetricContext) -> float | None:
    """Return the historical value at risk as a positive magnitude.

    Args:
        context: The derived series and the conventions.

    Returns:
        The negated lower-tail quantile at ``1 - confidence``, floored at zero, or
        ``None`` for an empty series. Floored because a strategy whose worst 5% of
        observations were still gains has a value at risk of zero, not a negative
        loss.
    """
    level = 1.0 - context.config.tail_confidence
    found = quantile(context.returns(), level)
    return None if found is None else max(-found, 0.0)


def _conditional_value_at_risk(context: MetricContext) -> float | None:
    """Return the mean loss beyond the value at risk, as a positive magnitude.

    Args:
        context: The derived series and the conventions.

    Returns:
        The negated mean of the observations at or below the tail quantile, floored
        at zero, or ``None`` when the tail holds nothing.
    """
    returns = context.returns()
    level = 1.0 - context.config.tail_confidence
    threshold = quantile(returns, level)
    if threshold is None:
        return None
    tail = returns[returns <= threshold]
    average = mean(tail)
    return None if average is None else max(-average, 0.0)


def _tail_ratio(context: MetricContext) -> float | None:
    """Return the right-tail magnitude over the left-tail magnitude.

    Args:
        context: The derived series and the conventions.

    Returns:
        The 95th percentile over the magnitude of the 5th, or ``None`` when the
        left tail is not negative - a series with no losing tail supports no such
        comparison, and reporting a large number would suggest a fat right tail
        that was never measured against anything.
    """
    returns = context.returns()
    upper = quantile(returns, 0.95)
    lower = quantile(returns, 0.05)
    if upper is None or lower is None or lower >= 0.0:
        return None
    return safe_ratio(abs(upper), abs(lower))


def _gain_to_pain(context: MetricContext) -> float | None:
    """Return the summed returns over the summed magnitude of the losses.

    Args:
        context: The derived series.

    Returns:
        The ratio, or ``None`` when there was no losing observation.
    """
    returns = context.returns()
    if returns.size == 0:
        return None
    losses = _magnitude(returns[returns < 0.0])
    return safe_ratio(stable_sum(returns), losses)


def _magnitude(values: NDArray[np.float64]) -> float:
    """Return the summed absolute value of a sample.

    Args:
        values: The observations.

    Returns:
        The sum of magnitudes; ``0.0`` for an empty sample.
    """
    return abs(stable_sum(values)) if values.size else 0.0


def metrics() -> tuple[Metric, ...]:
    """Return every risk metric.

    Returns:
        The metrics, in declaration order.
    """
    return (
        define(
            "risk.volatility",
            "volatility",
            (
                "standard deviation of the per-observation simple returns, sample "
                "divisor n-1 unless the configuration declares the population form"
            ),
            _volatility,
            category=MetricCategory.RISK,
            unit=MetricUnit.FRACTION,
            requires=_RETURNS,
            direction=Direction.LOWER,
            reason="fewer than two returns, so there is no dispersion to measure",
        ),
        define(
            "risk.volatility_annualised",
            "annualised volatility",
            (
                "per-observation volatility times the square root of the declared "
                "periods per year; assumes serially uncorrelated returns"
            ),
            lambda context: _annualise(context, _volatility(context)),
            category=MetricCategory.RISK,
            unit=MetricUnit.FRACTION,
            requires=_ANNUAL,
            annualised=True,
            direction=Direction.LOWER,
            reason="no annualisation convention was declared, or fewer than two returns",
        ),
        define(
            "risk.downside_deviation",
            "downside deviation",
            (
                "root-mean-square shortfall below the configured threshold, divided by "
                "the whole sample size rather than by the number of shortfalls"
            ),
            _downside,
            category=MetricCategory.RISK,
            unit=MetricUnit.FRACTION,
            requires=_RETURNS,
            direction=Direction.LOWER,
            reason="the equity curve supports no return series",
        ),
        define(
            "risk.downside_deviation_annualised",
            "annualised downside deviation",
            "downside deviation times the square root of the declared periods per year",
            lambda context: _annualise(context, _downside(context)),
            category=MetricCategory.RISK,
            unit=MetricUnit.FRACTION,
            requires=_ANNUAL,
            annualised=True,
            direction=Direction.LOWER,
            reason="no annualisation convention was declared",
        ),
        define(
            "risk.upside_deviation",
            "upside deviation",
            (
                "root-mean-square excess above the configured threshold, over the whole "
                "sample; the mirror of the downside deviation"
            ),
            lambda context: upside_deviation(context.returns(), context.config.downside_threshold),
            category=MetricCategory.RISK,
            unit=MetricUnit.FRACTION,
            requires=_RETURNS,
            reason="the equity curve supports no return series",
        ),
        define(
            "risk.value_at_risk",
            "value at risk",
            (
                "historical VaR: the negated return quantile at one minus the configured "
                "confidence, by linear interpolation between order statistics, floored "
                "at zero and reported as a positive loss"
            ),
            _value_at_risk,
            category=MetricCategory.RISK,
            unit=MetricUnit.FRACTION,
            requires=_RETURNS,
            direction=Direction.LOWER,
            reason="the equity curve supports no return series",
        ),
        define(
            "risk.conditional_value_at_risk",
            "conditional value at risk",
            (
                "the negated mean of the returns at or below the VaR quantile, floored at "
                "zero; historical, with no distribution fitted"
            ),
            _conditional_value_at_risk,
            category=MetricCategory.RISK,
            unit=MetricUnit.FRACTION,
            requires=_RETURNS,
            direction=Direction.LOWER,
            reason="the equity curve supports no return series",
        ),
        define(
            "risk.tail_ratio",
            "tail ratio",
            "the 95th return percentile over the magnitude of the 5th",
            _tail_ratio,
            category=MetricCategory.RISK,
            unit=MetricUnit.RATIO,
            requires=_RETURNS,
            direction=Direction.HIGHER,
            reason="the left tail was not negative, so there is nothing to compare against",
        ),
        define(
            "risk.gain_to_pain",
            "gain to pain ratio",
            "the summed returns over the summed magnitude of the negative returns",
            _gain_to_pain,
            category=MetricCategory.RISK,
            unit=MetricUnit.RATIO,
            requires=_RETURNS,
            direction=Direction.HIGHER,
            reason="no observation had a negative return",
        ),
        define(
            "risk.loss_period_share",
            "losing period share",
            "the share of observations whose simple return was strictly below zero",
            lambda context: (
                float(np.count_nonzero(context.returns() < 0.0)) / context.returns().size
                if context.returns().size
                else None
            ),
            category=MetricCategory.RISK,
            unit=MetricUnit.FRACTION,
            requires=_RETURNS,
            direction=Direction.LOWER,
            reason="the equity curve supports no return series",
        ),
        define(
            "risk.worst_loss",
            "worst single-period loss",
            "the magnitude of the smallest simple return, zero when none was negative",
            lambda context: (
                max(-float(context.returns().min()), 0.0) if context.returns().size else None
            ),
            category=MetricCategory.RISK,
            unit=MetricUnit.FRACTION,
            requires=_RETURNS,
            direction=Direction.LOWER,
            reason="the equity curve supports no return series",
        ),
        define(
            "risk.semi_variance",
            "semi-variance",
            (
                "the square of the downside deviation: mean squared shortfall below the "
                "configured threshold, over the whole sample"
            ),
            lambda context: found * found if (found := _downside(context)) is not None else None,
            category=MetricCategory.RISK,
            unit=MetricUnit.DIMENSIONLESS,
            requires=_RETURNS,
            direction=Direction.LOWER,
            reason="the equity curve supports no return series",
        ),
    )
