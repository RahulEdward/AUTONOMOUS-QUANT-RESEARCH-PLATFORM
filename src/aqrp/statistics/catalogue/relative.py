"""Benchmark metrics, every one of which needs a benchmark the caller named.

Ten measurements, and each declares
:attr:`~aqrp.statistics.enums.MetricInput.BENCHMARK`. With no benchmark supplied
the whole family is ``NOT_APPLICABLE``, and there is no fallback: this package
never picks a benchmark. A benchmark chosen by the thing being measured is a
benchmark chosen to be beaten, and the alpha computed against it has no content.

**Alignment is required and never performed.** A benchmark must hold exactly one
return per strategy return, in the same order. A mismatch is reported as "no
benchmark comparison could be made" rather than repaired by resampling, because
every way of making two series meet - forward filling, reindexing, truncating - is
a modelling decision belonging to the caller who knows what the benchmark is, and
a silent one moves beta by more than most strategy differences.

**Alpha is annualised only where a convention was declared.** The estimator
produces a per-observation intercept; the annualised metric scales it by the
declared period count and is undefined without one. Both are registered, and each
names its horizon.

Complexity. Every metric here is ``O(1)`` over the comparison the context computed
once in ``O(n)``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from aqrp.statistics.catalogue.support import define
from aqrp.statistics.enums import MetricCategory, MetricInput, MetricUnit
from aqrp.statistics.spec import Direction

if TYPE_CHECKING:
    from aqrp.statistics.benchmark import BenchmarkComparison
    from aqrp.statistics.context import MetricContext
    from aqrp.statistics.registry import Metric

__all__ = ["metrics"]

_BENCHMARK = (MetricInput.RETURNS, MetricInput.BENCHMARK)
_ANNUAL = (MetricInput.RETURNS, MetricInput.BENCHMARK, MetricInput.ANNUALISATION)

_ABSENT = "no benchmark was supplied, or it does not align with the return series"


def _comparison(context: MetricContext) -> BenchmarkComparison | None:
    """Return the benchmark comparison, when one could be made.

    Args:
        context: The derived comparison.

    Returns:
        The comparison, or ``None``.
    """
    return context.comparison()


def _field(context: MetricContext, name: str) -> float | None:
    """Return one field of the benchmark comparison.

    Args:
        context: The derived comparison.
        name: The field's attribute name.

    Returns:
        The value, or ``None`` when no comparison could be made or the estimator
        had no answer.
    """
    found = _comparison(context)
    if found is None:
        return None
    value = getattr(found, name)
    return None if value is None else float(value)


def _annualised_alpha(context: MetricContext) -> float | None:
    """Return the per-observation alpha scaled to a year.

    Args:
        context: The derived comparison and the conventions.

    Returns:
        ``alpha * periods_per_year``, or ``None`` when either is absent. The
        arithmetic scaling rather than the geometric one, because alpha is a
        regression intercept and compounding an intercept is not defined.
    """
    alpha = _field(context, "alpha")
    periods = context.periods_per_year()
    if alpha is None or periods is None or periods <= 0:
        return None
    return alpha * periods


def _tracking_error_annualised(context: MetricContext) -> float | None:
    """Return the tracking error scaled to a year.

    Args:
        context: The derived comparison and the conventions.

    Returns:
        The per-observation tracking error times the square root of the declared
        period count, or ``None`` when either is absent.
    """
    from math import sqrt  # noqa: PLC0415 - one import for one call site

    error = _field(context, "tracking_error")
    periods = context.periods_per_year()
    if error is None or periods is None or periods <= 0:
        return None
    return error * sqrt(periods)


def _information_ratio_annualised(context: MetricContext) -> float | None:
    """Return the information ratio scaled to a year.

    Args:
        context: The derived comparison and the conventions.

    Returns:
        The per-observation ratio times the square root of the declared period
        count, or ``None`` when either is absent.
    """
    from math import sqrt  # noqa: PLC0415 - one import for one call site

    ratio = _field(context, "information_ratio")
    periods = context.periods_per_year()
    if ratio is None or periods is None or periods <= 0:
        return None
    return ratio * sqrt(periods)


def metrics() -> tuple[Metric, ...]:
    """Return every benchmark metric.

    Returns:
        The metrics, in declaration order.
    """
    return (
        define(
            "benchmark.return",
            "benchmark return",
            "the supplied benchmark's returns compounded over the same horizon",
            lambda context: _field(context, "benchmark_return"),
            category=MetricCategory.BENCHMARK,
            unit=MetricUnit.FRACTION,
            requires=_BENCHMARK,
            reason=_ABSENT,
        ),
        define(
            "benchmark.excess_return",
            "excess return",
            (
                "the strategy's compounded return minus the benchmark's; the difference of "
                "compounded totals, which is what the account actually ended with, not the "
                "compounded difference"
            ),
            lambda context: _field(context, "excess_return"),
            category=MetricCategory.BENCHMARK,
            unit=MetricUnit.FRACTION,
            requires=_BENCHMARK,
            direction=Direction.HIGHER,
            reason=_ABSENT,
        ),
        define(
            "benchmark.active_return",
            "mean active return",
            "the mean per-observation difference between strategy and benchmark returns",
            lambda context: _field(context, "active_mean"),
            category=MetricCategory.BENCHMARK,
            unit=MetricUnit.FRACTION,
            requires=_BENCHMARK,
            direction=Direction.HIGHER,
            reason=_ABSENT,
        ),
        define(
            "benchmark.tracking_error",
            "tracking error",
            ("the per-observation standard deviation of the active return, sample divisor"),
            lambda context: _field(context, "tracking_error"),
            category=MetricCategory.BENCHMARK,
            unit=MetricUnit.FRACTION,
            requires=_BENCHMARK,
            direction=Direction.LOWER,
            reason=_ABSENT,
        ),
        define(
            "benchmark.tracking_error_annualised",
            "annualised tracking error",
            "the tracking error times the square root of the declared periods per year",
            _tracking_error_annualised,
            category=MetricCategory.BENCHMARK,
            unit=MetricUnit.FRACTION,
            requires=_ANNUAL,
            annualised=True,
            direction=Direction.LOWER,
            reason="no annualisation convention was declared, or no benchmark was supplied",
        ),
        define(
            "benchmark.information_ratio",
            "information ratio",
            (
                "mean active return over tracking error, per observation; the "
                "active-return form, not the Sharpe-with-a-benchmark form"
            ),
            lambda context: _field(context, "information_ratio"),
            category=MetricCategory.BENCHMARK,
            unit=MetricUnit.RATIO,
            requires=_BENCHMARK,
            direction=Direction.HIGHER,
            reason=_ABSENT,
        ),
        define(
            "benchmark.information_ratio_annualised",
            "annualised information ratio",
            "the information ratio times the square root of the declared periods per year",
            _information_ratio_annualised,
            category=MetricCategory.BENCHMARK,
            unit=MetricUnit.RATIO,
            requires=_ANNUAL,
            annualised=True,
            direction=Direction.HIGHER,
            reason="no annualisation convention was declared, or no benchmark was supplied",
        ),
        define(
            "benchmark.beta",
            "beta",
            (
                "the ordinary-least-squares slope of the strategy's excess return on the "
                "benchmark's excess return, both over the declared risk-free rate"
            ),
            lambda context: _field(context, "beta"),
            category=MetricCategory.BENCHMARK,
            unit=MetricUnit.RATIO,
            requires=_BENCHMARK,
            reason="the benchmark's excess return has no variance, so no slope exists",
        ),
        define(
            "benchmark.alpha",
            "alpha",
            (
                "the per-observation regression intercept: mean strategy excess minus beta "
                "times mean benchmark excess"
            ),
            lambda context: _field(context, "alpha"),
            category=MetricCategory.BENCHMARK,
            unit=MetricUnit.FRACTION,
            requires=_BENCHMARK,
            direction=Direction.HIGHER,
            reason="beta could not be estimated, so no intercept exists",
        ),
        define(
            "benchmark.alpha_annualised",
            "annualised alpha",
            (
                "the per-observation alpha times the declared periods per year; scaled "
                "arithmetically, because compounding a regression intercept is not defined"
            ),
            _annualised_alpha,
            category=MetricCategory.BENCHMARK,
            unit=MetricUnit.FRACTION,
            requires=_ANNUAL,
            annualised=True,
            direction=Direction.HIGHER,
            reason="no annualisation convention was declared, or beta could not be estimated",
        ),
        define(
            "benchmark.correlation",
            "benchmark correlation",
            "the Pearson correlation between the strategy and benchmark return series",
            lambda context: _field(context, "correlation"),
            category=MetricCategory.BENCHMARK,
            unit=MetricUnit.RATIO,
            requires=_BENCHMARK,
            reason="one of the two series has no spread, so no correlation exists",
        ),
        define(
            "benchmark.up_capture",
            "up capture",
            (
                "mean strategy return over mean benchmark return across the observations "
                "where the benchmark rose; the arithmetic-mean form"
            ),
            lambda context: _field(context, "up_capture"),
            category=MetricCategory.BENCHMARK,
            unit=MetricUnit.RATIO,
            requires=_BENCHMARK,
            direction=Direction.HIGHER,
            reason="the benchmark never rose, so there is nothing to capture",
        ),
        define(
            "benchmark.down_capture",
            "down capture",
            (
                "mean strategy return over mean benchmark return across the observations "
                "where the benchmark fell; the arithmetic-mean form"
            ),
            lambda context: _field(context, "down_capture"),
            category=MetricCategory.BENCHMARK,
            unit=MetricUnit.RATIO,
            requires=_BENCHMARK,
            direction=Direction.LOWER,
            reason="the benchmark never fell, so there is nothing to capture",
        ),
    )
