"""Return metrics: what the equity curve did, under a stated compounding rule.

Fifteen measurements, and the two that decide the rest are the compounding
convention and the annualisation convention. Both are on the configuration, both
reach the result identity, and neither has a silent default.

**Cumulative return compounds.** ``prod(1 + r) - 1`` over the return series, which
is what the account experienced. The arithmetic total is available under the
arithmetic compounding convention and is never substituted for the geometric one:
over a series with any dispersion they differ, and the arithmetic total is always
the larger.

**Annualised return and CAGR are the same quantity from two horizons.** The
annualised return uses the period count the annualisation convention declares; the
CAGR uses the elapsed wall-clock span. For a regularly sampled series they agree
by construction, and for an irregular one they do not - which is exactly why both
are registered and why each names its horizon in its definition.

**The equity multiple is not a return.** ``final / initial`` is reported as a ratio
under its own identifier, because a reader who sees ``2.0`` next to "return" reads
100% and a reader who sees it next to "growth" reads a doubling.

Complexity. Every metric here is ``O(1)`` over the context's already-derived return
series, except the two that scan it for an extremum, which are ``O(n)``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from aqrp.statistics.catalogue.support import define
from aqrp.statistics.enums import Compounding, MetricCategory, MetricInput, MetricUnit
from aqrp.statistics.numerics import compound, mean, safe_ratio, stable_sum
from aqrp.statistics.spec import Direction

if TYPE_CHECKING:
    from aqrp.statistics.context import MetricContext
    from aqrp.statistics.registry import Metric

__all__ = ["metrics"]

_RETURNS = (MetricInput.RETURNS,)
_ANNUAL = (MetricInput.RETURNS, MetricInput.ANNUALISATION)


def _cumulative(context: MetricContext) -> float | None:
    """Return the horizon return under the declared compounding convention.

    Args:
        context: The derived series and the conventions.

    Returns:
        The compounded total for geometric compounding and the arithmetic sum for
        arithmetic compounding, or ``None`` for an empty series.
    """
    returns = context.returns()
    if returns.size == 0:
        return None
    if context.config.annualisation.compounding is Compounding.ARITHMETIC:
        return stable_sum(returns)
    return compound(returns)


def _log_cumulative(context: MetricContext) -> float | None:
    """Return the summed log return over the horizon.

    Args:
        context: The derived series.

    Returns:
        The sum of the log returns, or ``None`` when the curve supports none.
    """
    logs = context.log_returns()
    if logs.size == 0:
        return None
    return stable_sum(logs)


def _annualised(context: MetricContext) -> float | None:
    """Return the annualised return under the declared period count.

    Args:
        context: The derived series and the conventions.

    Returns:
        ``(1 + total)^(periods_per_year / n) - 1`` for geometric compounding and
        ``mean * periods_per_year`` for arithmetic, or ``None`` when the convention
        is undeclared, the series is empty, or the account was wiped out - a total
        return of ``-1`` has no geometric annual rate.
    """
    returns = context.returns()
    periods = context.periods_per_year()
    if returns.size == 0 or periods is None or periods <= 0:
        return None
    if context.config.annualisation.compounding is Compounding.ARITHMETIC:
        average = mean(returns)
        return None if average is None else average * periods
    total = compound(returns)
    if total <= -1.0:
        return None
    return float(np.expm1(np.log1p(total) * periods / returns.size))


def _cagr(context: MetricContext) -> float | None:
    """Return the compound annual growth rate over the elapsed wall-clock span.

    Args:
        context: The derived series and the conventions.

    Returns:
        ``(final / initial)^(1 / years) - 1``, or ``None`` when the span is not
        positive, either endpoint is not positive, or no day count was declared.
    """
    observations = context.observations
    years = context.config.annualisation.years_from_seconds(observations.elapsed_seconds())
    if years is None or years <= 0:
        return None
    initial = observations.initial_equity
    final = observations.final_equity
    if initial <= 0 or final <= 0:
        return None
    return float(np.expm1(np.log(final / initial) / years))


def _geometric_mean(context: MetricContext) -> float | None:
    """Return the geometric mean return per observation.

    Args:
        context: The derived series.

    Returns:
        ``(1 + total)^(1/n) - 1``, or ``None`` for an empty series or an account
        that reached zero.
    """
    returns = context.returns()
    if returns.size == 0:
        return None
    total = compound(returns)
    if total <= -1.0:
        return None
    return float(np.expm1(np.log1p(total) / returns.size))


def _positive_share(context: MetricContext) -> float | None:
    """Return the share of observations whose return was above zero.

    Args:
        context: The derived series.

    Returns:
        The share, or ``None`` for an empty series.
    """
    returns = context.returns()
    if returns.size == 0:
        return None
    return float(np.count_nonzero(returns > 0.0)) / returns.size


def metrics() -> tuple[Metric, ...]:
    """Return every return metric.

    Returns:
        The metrics, in declaration order. The registry sorts them.
    """
    return (
        define(
            "return.initial_equity",
            "initial equity",
            "equity at the first observation, in the result's currency",
            lambda context: context.observations.initial_equity,
            category=MetricCategory.RETURN,
            unit=MetricUnit.CURRENCY,
            requires=(MetricInput.EQUITY,),
            reason="the source holds no equity curve",
        ),
        define(
            "return.final_equity",
            "final equity",
            "equity at the last observation, in the result's currency",
            lambda context: context.observations.final_equity,
            category=MetricCategory.RETURN,
            unit=MetricUnit.CURRENCY,
            requires=(MetricInput.EQUITY,),
            direction=Direction.HIGHER,
            reason="the source holds no equity curve",
        ),
        define(
            "return.net_pnl",
            "net profit",
            "final equity minus initial equity, after every recorded cost",
            lambda context: context.observations.net_pnl,
            category=MetricCategory.RETURN,
            unit=MetricUnit.CURRENCY,
            requires=(MetricInput.EQUITY,),
            direction=Direction.HIGHER,
            reason="the source holds no equity curve",
        ),
        define(
            "return.equity_growth",
            "equity growth multiple",
            "final equity divided by initial equity; 2.0 is a doubling, not 200%",
            lambda context: safe_ratio(
                context.observations.final_equity, context.observations.initial_equity
            ),
            category=MetricCategory.RETURN,
            unit=MetricUnit.RATIO,
            requires=(MetricInput.EQUITY,),
            direction=Direction.HIGHER,
            reason="initial equity was zero, so there is no growth multiple",
        ),
        define(
            "return.total",
            "total return",
            "final equity over initial equity, minus one; the whole-horizon return",
            lambda context: (
                found - 1.0
                if (
                    found := safe_ratio(
                        context.observations.final_equity, context.observations.initial_equity
                    )
                )
                is not None
                else None
            ),
            category=MetricCategory.RETURN,
            unit=MetricUnit.FRACTION,
            requires=(MetricInput.EQUITY,),
            direction=Direction.HIGHER,
            reason="initial equity was zero, so there is no total return",
        ),
        define(
            "return.cumulative",
            "cumulative return",
            (
                "the return series compounded - prod(1 + r) - 1 under the geometric "
                "convention, sum(r) under the arithmetic one"
            ),
            _cumulative,
            category=MetricCategory.RETURN,
            unit=MetricUnit.FRACTION,
            requires=_RETURNS,
            direction=Direction.HIGHER,
            reason="the equity curve supports no return series",
        ),
        define(
            "return.log_cumulative",
            "cumulative log return",
            "the log returns summed; equals log(1 + cumulative return) exactly",
            _log_cumulative,
            category=MetricCategory.RETURN,
            unit=MetricUnit.DIMENSIONLESS,
            requires=_RETURNS,
            direction=Direction.HIGHER,
            reason="an observation was not positive, so no log return exists",
        ),
        define(
            "return.annualised",
            "annualised return",
            (
                "the cumulative return raised to periods-per-year over observations, "
                "minus one, under the declared annualisation convention"
            ),
            _annualised,
            category=MetricCategory.RETURN,
            unit=MetricUnit.FRACTION,
            requires=_ANNUAL,
            annualised=True,
            direction=Direction.HIGHER,
            reason="no annualisation convention was declared, or the account reached zero",
        ),
        define(
            "return.cagr",
            "compound annual growth rate",
            (
                "final over initial equity raised to one over the elapsed span in years, "
                "minus one; the wall-clock horizon rather than the period count"
            ),
            _cagr,
            category=MetricCategory.RETURN,
            unit=MetricUnit.FRACTION,
            requires=(MetricInput.EQUITY, MetricInput.TIMESTAMPS),
            annualised=True,
            direction=Direction.HIGHER,
            reason="the run covered no time, or an endpoint equity was not positive",
        ),
        define(
            "return.arithmetic_mean",
            "mean period return",
            "the arithmetic mean of the per-observation simple returns",
            lambda context: mean(context.returns()),
            category=MetricCategory.RETURN,
            unit=MetricUnit.FRACTION,
            requires=_RETURNS,
            direction=Direction.HIGHER,
            reason="the equity curve supports no return series",
        ),
        define(
            "return.geometric_mean",
            "geometric mean period return",
            "the per-observation rate which, compounded n times, gives the horizon return",
            _geometric_mean,
            category=MetricCategory.RETURN,
            unit=MetricUnit.FRACTION,
            requires=_RETURNS,
            direction=Direction.HIGHER,
            reason="the equity curve supports no return series, or the account reached zero",
        ),
        define(
            "return.log_mean",
            "mean period log return",
            "the arithmetic mean of the per-observation log returns",
            lambda context: mean(context.log_returns()),
            category=MetricCategory.RETURN,
            unit=MetricUnit.DIMENSIONLESS,
            requires=_RETURNS,
            direction=Direction.HIGHER,
            reason="an observation was not positive, so no log return exists",
        ),
        define(
            "return.best_period",
            "best period return",
            "the largest single-observation simple return",
            lambda context: float(context.returns().max()) if context.returns().size else None,
            category=MetricCategory.RETURN,
            unit=MetricUnit.FRACTION,
            requires=_RETURNS,
            reason="the equity curve supports no return series",
        ),
        define(
            "return.worst_period",
            "worst period return",
            "the smallest single-observation simple return",
            lambda context: float(context.returns().min()) if context.returns().size else None,
            category=MetricCategory.RETURN,
            unit=MetricUnit.FRACTION,
            requires=_RETURNS,
            reason="the equity curve supports no return series",
        ),
        define(
            "return.positive_period_share",
            "positive period share",
            "the share of observations whose simple return was strictly above zero",
            _positive_share,
            category=MetricCategory.RETURN,
            unit=MetricUnit.FRACTION,
            requires=_RETURNS,
            reason="the equity curve supports no return series",
        ),
    )
