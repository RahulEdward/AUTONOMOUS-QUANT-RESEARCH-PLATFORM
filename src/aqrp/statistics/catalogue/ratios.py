"""Risk-adjusted metrics, with every denominator named and every zero handled.

Seven ratios, and the whole family exists to answer one question - return per unit
of *what?* - so every definition here names the denominator explicitly and every
one of them handles a zero the same way.

**The denominators.** Sharpe divides by the volatility of the excess return.
Sortino divides by the downside deviation about the configured threshold - not by
the volatility, and not by the downside deviation of the *excess* return, which is
a third convention in circulation. Calmar divides by the maximum drawdown. The
return-over-drawdown and return-over-volatility ratios are registered separately
because they are the same shapes computed on the *un-annualised* horizon return,
and a report that showed only the annualised forms would leave a reader unable to
check them against a period they can see.

**Every numerator is an excess return where the ratio is defined on one.** Sharpe
and Sortino read the return net of the declared risk-free rate; when that rate
cannot be resolved - an annual quote with no convention to de-annualise it - the
ratio is undefined rather than computed against zero.

**A zero denominator is a status, not an infinity.** A flat equity curve has no
Sharpe ratio; a strategy that never drew down has no Calmar ratio. Both report
``UNDEFINED`` with the reason, unless the configuration explicitly asks for an
infinity - which exists for external formats that require it and is never the
platform's own choice, because an infinite ratio sorts above every finite one in
every table ever built from it.

**Omega is the ratio of the two partial moments about a threshold.** The integral
form and the ratio-of-means form agree exactly for a discrete sample, and this is
the discrete one: the mean excess above the threshold over the mean shortfall
below it.

Complexity. Every metric here is ``O(n)`` over the already-derived return series.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from aqrp.statistics.catalogue.support import define, ratio_or_policy
from aqrp.statistics.enums import MetricCategory, MetricInput, MetricUnit
from aqrp.statistics.numerics import (
    compound,
    downside_deviation,
    mean,
    stable_sum,
    standard_deviation,
)
from aqrp.statistics.spec import Direction

if TYPE_CHECKING:
    from aqrp.statistics.context import MetricContext
    from aqrp.statistics.registry import Metric

__all__ = ["metrics"]

_ANNUAL_EXCESS = (MetricInput.RETURNS, MetricInput.RISK_FREE, MetricInput.ANNUALISATION)
_RETURNS = (MetricInput.RETURNS,)


def _sharpe(context: MetricContext) -> float | None:
    """Return the annualised Sharpe ratio.

    Args:
        context: The derived series and the conventions.

    Returns:
        The mean excess return over its standard deviation, scaled by the square
        root of the declared periods per year; ``None`` when the rate cannot be
        resolved, the sample is too small, or the excess return has no dispersion.
    """
    excess = context.excess_returns()
    periods = context.periods_per_year()
    if excess is None or periods is None or periods <= 0:
        return None
    average = mean(excess)
    dispersion = standard_deviation(excess, sample=context.config.sample_variance)
    if average is None or dispersion is None:
        return None
    per_period = ratio_or_policy(context, average, dispersion)
    return None if per_period is None else per_period * float(np.sqrt(periods))


def _sortino(context: MetricContext) -> float | None:
    """Return the annualised Sortino ratio.

    Args:
        context: The derived series and the conventions.

    Returns:
        The mean excess return over the downside deviation of the *raw* returns
        about the configured threshold, scaled by the square root of the declared
        periods per year; ``None`` when the rate cannot be resolved or nothing fell
        below the threshold.
    """
    excess = context.excess_returns()
    periods = context.periods_per_year()
    if excess is None or periods is None or periods <= 0:
        return None
    average = mean(excess)
    dispersion = downside_deviation(context.returns(), context.config.downside_threshold)
    if average is None or dispersion is None:
        return None
    per_period = ratio_or_policy(context, average, dispersion)
    return None if per_period is None else per_period * float(np.sqrt(periods))


def _annualised_return(context: MetricContext) -> float | None:
    """Return the annualised return, for the ratios that divide it.

    Args:
        context: The derived series and the conventions.

    Returns:
        The geometric annualised return, or ``None`` when no convention was
        declared or the account reached zero. Computed here rather than read from
        the return metric, because a metric never reads another metric's value.
    """
    returns = context.returns()
    periods = context.periods_per_year()
    if returns.size == 0 or periods is None or periods <= 0:
        return None
    total = compound(returns)
    if total <= -1.0:
        return None
    return float(np.expm1(np.log1p(total) * periods / returns.size))


def _calmar(context: MetricContext) -> float | None:
    """Return the annualised return over the maximum drawdown.

    Args:
        context: The derived series and the drawdown path.

    Returns:
        The ratio, or ``None`` when either side is absent or the drawdown is zero.
    """
    return ratio_or_policy(context, _annualised_return(context), context.drawdown().maximum)


def _omega(context: MetricContext) -> float | None:
    """Return the Omega ratio about the configured threshold.

    Args:
        context: The derived series and the conventions.

    Returns:
        The summed excess above the threshold over the summed shortfall below it,
        or ``None`` when nothing fell below - a sample with no shortfall has an
        undefined Omega, and the infinite value it is often quoted as says only
        that the sample was short.
    """
    returns = context.returns()
    if returns.size == 0:
        return None
    threshold = context.config.omega_threshold
    gains = stable_sum(np.maximum(returns - threshold, 0.0))
    losses = stable_sum(np.maximum(threshold - returns, 0.0))
    return ratio_or_policy(context, gains, losses)


def _return_over_drawdown(context: MetricContext) -> float | None:
    """Return the horizon return over the maximum drawdown.

    Args:
        context: The derived series and the drawdown path.

    Returns:
        The ratio, or ``None`` when the drawdown is zero. The un-annualised form,
        so a reader can check it against a period they can see.
    """
    returns = context.returns()
    if returns.size == 0:
        return None
    return ratio_or_policy(context, compound(returns), context.drawdown().maximum)


def _return_over_volatility(context: MetricContext) -> float | None:
    """Return the mean return over its standard deviation.

    Args:
        context: The derived series and the conventions.

    Returns:
        The per-observation ratio, or ``None`` when the dispersion is zero. This is
        the Sharpe ratio with a zero risk-free rate and no annualisation, and it is
        registered separately so that a caller can have it without declaring
        either convention.
    """
    returns = context.returns()
    average = mean(returns)
    dispersion = standard_deviation(returns, sample=context.config.sample_variance)
    if average is None or dispersion is None:
        return None
    return ratio_or_policy(context, average, dispersion)


def _martin(context: MetricContext) -> float | None:
    """Return the annualised return over the Ulcer index.

    Args:
        context: The derived series and the drawdown path.

    Returns:
        The ratio, or ``None`` when the index is zero or the annualised return is
        absent.
    """
    return ratio_or_policy(context, _annualised_return(context), context.drawdown().ulcer_index)


def metrics() -> tuple[Metric, ...]:
    """Return every risk-adjusted metric.

    Returns:
        The metrics, in declaration order.
    """
    return (
        define(
            "risk.sharpe",
            "Sharpe ratio",
            (
                "mean excess return over the standard deviation of the excess return, "
                "times the square root of the declared periods per year; excess is over "
                "the declared risk-free rate and the divisor is the sample one"
            ),
            _sharpe,
            category=MetricCategory.RISK_ADJUSTED,
            unit=MetricUnit.RATIO,
            requires=_ANNUAL_EXCESS,
            annualised=True,
            direction=Direction.HIGHER,
            reason="the excess return has no dispersion, or a convention was not declared",
        ),
        define(
            "risk.sortino",
            "Sortino ratio",
            (
                "mean excess return over the downside deviation of the raw returns about "
                "the configured threshold, times the square root of the declared periods "
                "per year; the downside divisor is the whole sample size"
            ),
            _sortino,
            category=MetricCategory.RISK_ADJUSTED,
            unit=MetricUnit.RATIO,
            requires=_ANNUAL_EXCESS,
            annualised=True,
            direction=Direction.HIGHER,
            reason="nothing fell below the threshold, so the downside deviation is zero",
        ),
        define(
            "risk.calmar",
            "Calmar ratio",
            "annualised geometric return divided by the maximum fractional drawdown",
            _calmar,
            category=MetricCategory.RISK_ADJUSTED,
            unit=MetricUnit.RATIO,
            requires=(MetricInput.RETURNS, MetricInput.EQUITY, MetricInput.ANNUALISATION),
            annualised=True,
            direction=Direction.HIGHER,
            reason="the curve never drew down, so the denominator is zero",
        ),
        define(
            "risk.omega",
            "Omega ratio",
            (
                "summed excess above the configured threshold over summed shortfall below "
                "it; the discrete form, which equals the integral form for a sample"
            ),
            _omega,
            category=MetricCategory.RISK_ADJUSTED,
            unit=MetricUnit.RATIO,
            requires=_RETURNS,
            direction=Direction.HIGHER,
            reason="no return fell below the threshold, so the denominator is zero",
        ),
        define(
            "risk.martin",
            "Martin ratio",
            "annualised geometric return divided by the Ulcer index",
            _martin,
            category=MetricCategory.RISK_ADJUSTED,
            unit=MetricUnit.RATIO,
            requires=(MetricInput.RETURNS, MetricInput.EQUITY, MetricInput.ANNUALISATION),
            annualised=True,
            direction=Direction.HIGHER,
            reason="the Ulcer index is zero, so the denominator is zero",
        ),
        define(
            "risk.return_over_drawdown",
            "return over drawdown",
            (
                "the compounded horizon return divided by the maximum fractional drawdown; "
                "un-annualised, so it can be checked against a visible period"
            ),
            _return_over_drawdown,
            category=MetricCategory.RISK_ADJUSTED,
            unit=MetricUnit.RATIO,
            requires=(MetricInput.RETURNS, MetricInput.EQUITY),
            direction=Direction.HIGHER,
            reason="the curve never drew down, so the denominator is zero",
        ),
        define(
            "risk.return_over_volatility",
            "return over volatility",
            (
                "mean per-observation return over its standard deviation; the Sharpe ratio "
                "with a zero rate and no annualisation, registered so that neither "
                "convention has to be declared to obtain it"
            ),
            _return_over_volatility,
            category=MetricCategory.RISK_ADJUSTED,
            unit=MetricUnit.RATIO,
            requires=_RETURNS,
            direction=Direction.HIGHER,
            reason="the returns have no dispersion, so the denominator is zero",
        ),
    )
