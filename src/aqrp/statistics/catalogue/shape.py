"""Distribution metrics: the shape of the return series and of the trade sample.

Two families of the same eleven measurements, one over the per-observation
returns and one over the per-trade net P&L, because the two answer different
questions and a report that carried only one leaves the other unanswerable.

**Skewness and kurtosis are the bias-corrected sample estimators.** The adjusted
Fisher-Pearson skewness and the bias-corrected fourth moment, with three subtracted
unless the configuration says otherwise. Which is used is in each definition,
because "kurtosis 3" and "excess kurtosis 0" describe the same sample and a reader
must not have to guess.

**The quantile rule is linear interpolation between order statistics.** There are
nine standard quantile definitions and the estimate moves between them. This is
NumPy's ``linear`` method, and the levels reported are the configuration's - which
means the metric identifiers here cover the fixed five and a caller who wants a
different set reads the distribution summary on the result rather than expecting a
metric identifier to appear for it.

**A constant sample has no shape.** Its skewness and kurtosis are ``UNDEFINED``
rather than zero: a series that never moved is not symmetric, it is shapeless.

Complexity. Every metric here is ``O(1)`` over a distribution summary the context
built once in ``O(n)`` plus ``O(n)`` per quantile level.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from aqrp.statistics.catalogue.support import define
from aqrp.statistics.enums import MetricCategory, MetricInput, MetricUnit, TradeSide
from aqrp.statistics.spec import Direction

if TYPE_CHECKING:
    from collections.abc import Callable

    from aqrp.statistics.context import MetricContext
    from aqrp.statistics.distribution import DistributionSummary
    from aqrp.statistics.registry import Metric

__all__ = ["metrics"]

_RETURNS = (MetricInput.RETURNS,)
_TRADES = (MetricInput.TRADES,)

#: The quantile levels that have their own metric identifier. A caller wanting
#: others sets them on the configuration and reads the distribution summary on the
#: result: an identifier that appeared or vanished with a configuration setting
#: would make the metric set's fingerprint depend on it, which is exactly the kind
#: of hidden coupling a stable identifier exists to prevent.
_LEVELS: tuple[tuple[str, float], ...] = (
    ("p05", 0.05),
    ("p25", 0.25),
    ("p50", 0.50),
    ("p75", 0.75),
    ("p95", 0.95),
)


def _returns_shape(context: MetricContext) -> DistributionSummary:
    """Return the shape of the return series.

    Args:
        context: The derived series.

    Returns:
        The summary.
    """
    return context.distribution()


def _trades_shape(context: MetricContext) -> DistributionSummary:
    """Return the shape of the per-trade net P&L sample.

    Args:
        context: The derived trade partition.

    Returns:
        The summary.
    """
    return context.trades(TradeSide.ALL).distribution


def _quantile_metrics() -> tuple[Metric, ...]:
    """Return the five per-level quantile metrics for each sample.

    Returns:
        Ten metrics: five levels over the return series and five over the trade
        sample.
    """
    found: list[Metric] = []
    for label, level in _LEVELS:
        found.append(
            define(
                f"distribution.return_{label}",
                f"return {label}",
                (
                    f"the {level:.0%} quantile of the per-observation simple returns, by "
                    "linear interpolation between order statistics"
                ),
                _at_level(_returns_shape, level),
                category=MetricCategory.DISTRIBUTION,
                unit=MetricUnit.FRACTION,
                requires=_RETURNS,
                reason="the level was not among the configured quantiles",
            )
        )
        found.append(
            define(
                f"distribution.trade_{label}",
                f"trade {label}",
                (
                    f"the {level:.0%} quantile of the per-trade net P&L, by linear "
                    "interpolation between order statistics"
                ),
                _at_level(_trades_shape, level),
                category=MetricCategory.DISTRIBUTION,
                unit=MetricUnit.CURRENCY,
                requires=_TRADES,
                reason="the level was not among the configured quantiles",
            )
        )
    return tuple(found)


def _at_level(
    sample: Callable[[MetricContext], DistributionSummary],
    level: float,
) -> Callable[[MetricContext], float | None]:
    """Return an estimator reading one quantile of one sample.

    Args:
        sample: Which distribution summary to read.
        level: The quantile level.

    Returns:
        The estimator. A closure over the level rather than a default argument on a
        lambda, so that the ten quantile metrics are ten distinct functions and each
        one's type is what it says it is.
    """

    def estimator(context: MetricContext) -> float | None:
        """Return the quantile.

        Args:
            context: The derived series.

        Returns:
            The estimate, or ``None`` when the level was not requested.
        """
        return sample(context).quantile(level)

    return estimator


def metrics() -> tuple[Metric, ...]:
    """Return every distribution metric.

    Returns:
        The metrics, in declaration order.
    """
    return (
        define(
            "distribution.return_mean",
            "return mean",
            "the arithmetic mean of the per-observation simple returns",
            lambda context: _returns_shape(context).mean,
            category=MetricCategory.DISTRIBUTION,
            unit=MetricUnit.FRACTION,
            requires=_RETURNS,
            reason="the equity curve supports no return series",
        ),
        define(
            "distribution.return_median",
            "return median",
            "the middle per-observation simple return",
            lambda context: _returns_shape(context).median,
            category=MetricCategory.DISTRIBUTION,
            unit=MetricUnit.FRACTION,
            requires=_RETURNS,
            reason="the equity curve supports no return series",
        ),
        define(
            "distribution.return_variance",
            "return variance",
            "the variance of the returns, sample divisor n-1 unless configured otherwise",
            lambda context: _returns_shape(context).variance,
            category=MetricCategory.DISTRIBUTION,
            unit=MetricUnit.DIMENSIONLESS,
            requires=_RETURNS,
            reason="fewer than two returns, so there is no variance",
        ),
        define(
            "distribution.return_stdev",
            "return standard deviation",
            "the square root of the return variance, under the same divisor",
            lambda context: _returns_shape(context).standard_deviation,
            category=MetricCategory.DISTRIBUTION,
            unit=MetricUnit.FRACTION,
            requires=_RETURNS,
            direction=Direction.LOWER,
            reason="fewer than two returns, so there is no dispersion",
        ),
        define(
            "distribution.return_skewness",
            "return skewness",
            "the adjusted Fisher-Pearson standardised third moment of the returns",
            lambda context: _returns_shape(context).skewness,
            category=MetricCategory.DISTRIBUTION,
            unit=MetricUnit.DIMENSIONLESS,
            requires=_RETURNS,
            reason="fewer than three returns, or the sample has no spread",
        ),
        define(
            "distribution.return_kurtosis",
            "return kurtosis",
            (
                "the bias-corrected standardised fourth moment of the returns, excess "
                "unless the configuration reports the raw form"
            ),
            lambda context: _returns_shape(context).kurtosis,
            category=MetricCategory.DISTRIBUTION,
            unit=MetricUnit.DIMENSIONLESS,
            requires=_RETURNS,
            reason="fewer than four returns, or the sample has no spread",
        ),
        define(
            "distribution.return_minimum",
            "return minimum",
            "the smallest per-observation simple return",
            lambda context: _returns_shape(context).minimum,
            category=MetricCategory.DISTRIBUTION,
            unit=MetricUnit.FRACTION,
            requires=_RETURNS,
            reason="the equity curve supports no return series",
        ),
        define(
            "distribution.return_maximum",
            "return maximum",
            "the largest per-observation simple return",
            lambda context: _returns_shape(context).maximum,
            category=MetricCategory.DISTRIBUTION,
            unit=MetricUnit.FRACTION,
            requires=_RETURNS,
            reason="the equity curve supports no return series",
        ),
        define(
            "distribution.trade_mean",
            "trade mean",
            "the arithmetic mean of the per-trade net P&L",
            lambda context: _trades_shape(context).mean,
            category=MetricCategory.DISTRIBUTION,
            unit=MetricUnit.CURRENCY,
            requires=_TRADES,
            reason="the source holds no trade records",
        ),
        define(
            "distribution.trade_median",
            "trade median",
            "the middle per-trade net P&L",
            lambda context: _trades_shape(context).median,
            category=MetricCategory.DISTRIBUTION,
            unit=MetricUnit.CURRENCY,
            requires=_TRADES,
            reason="the source holds no trade records",
        ),
        define(
            "distribution.trade_variance",
            "trade variance",
            "the variance of the per-trade net P&L, under the configured divisor",
            lambda context: _trades_shape(context).variance,
            category=MetricCategory.DISTRIBUTION,
            unit=MetricUnit.DIMENSIONLESS,
            requires=_TRADES,
            reason="fewer than two trades, so there is no variance",
        ),
        define(
            "distribution.trade_stdev",
            "trade standard deviation",
            "the square root of the trade variance, under the same divisor",
            lambda context: _trades_shape(context).standard_deviation,
            category=MetricCategory.DISTRIBUTION,
            unit=MetricUnit.CURRENCY,
            requires=_TRADES,
            direction=Direction.LOWER,
            reason="fewer than two trades, so there is no dispersion",
        ),
        define(
            "distribution.trade_skewness",
            "trade skewness",
            "the adjusted Fisher-Pearson standardised third moment of the trade P&L",
            lambda context: _trades_shape(context).skewness,
            category=MetricCategory.DISTRIBUTION,
            unit=MetricUnit.DIMENSIONLESS,
            requires=_TRADES,
            reason="fewer than three trades, or the sample has no spread",
        ),
        define(
            "distribution.trade_kurtosis",
            "trade kurtosis",
            "the bias-corrected standardised fourth moment of the trade P&L, excess by default",
            lambda context: _trades_shape(context).kurtosis,
            category=MetricCategory.DISTRIBUTION,
            unit=MetricUnit.DIMENSIONLESS,
            requires=_TRADES,
            reason="fewer than four trades, or the sample has no spread",
        ),
        define(
            "distribution.trade_minimum",
            "trade minimum",
            "the smallest per-trade net P&L",
            lambda context: _trades_shape(context).minimum,
            category=MetricCategory.DISTRIBUTION,
            unit=MetricUnit.CURRENCY,
            requires=_TRADES,
            reason="the source holds no trade records",
        ),
        define(
            "distribution.trade_maximum",
            "trade maximum",
            "the largest per-trade net P&L",
            lambda context: _trades_shape(context).maximum,
            category=MetricCategory.DISTRIBUTION,
            unit=MetricUnit.CURRENCY,
            requires=_TRADES,
            reason="the source holds no trade records",
        ),
        *_quantile_metrics(),
    )
