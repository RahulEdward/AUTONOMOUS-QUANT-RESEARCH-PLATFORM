"""Numerically stable primitives every metric family is built from.

A performance statistic is a small number computed from a long series, and the
two most common ways to get it wrong are not conceptual. They are catastrophic
cancellation - subtracting two nearly equal large numbers, which is what a
textbook variance does - and naive accumulation, where the running total grows
until the next addend falls below its last bit.

Five decisions are made once here rather than in every metric.

**Sums are compensated or pairwise.** :func:`stable_sum` uses Neumaier
compensation over a Python sequence and NumPy's pairwise summation over an array.
The difference matters at the scale a tick backtest reaches: ten million
per-bar costs summed naively lose several significant figures.

**Variance is two-pass, not the computational formula.** :func:`variance` centres
the sample before squaring. ``E[x^2] - E[x]^2`` is a subtraction of two nearly
equal numbers whenever the mean is large relative to the spread - which is
exactly what an equity series in currency units is - and it can return a negative
variance.

**Higher moments are centred and standardised in one pass over centred values.**
Skewness and kurtosis are computed from the already-centred deviations rather
than from raw power sums, for the same reason.

**Quantiles interpolate linearly and are documented as doing so.** There are nine
defensible quantile definitions; the estimate moves between them, and a report
that does not say which it used cannot be reproduced. This package uses NumPy's
linear interpolation throughout, and says so in every quantile metric's
definition.

**A ratio is never silently infinite.** :func:`safe_ratio` returns ``None`` for a
zero denominator and leaves the policy decision to the caller, which is the one
place - :class:`~aqrp.statistics.config.StatisticsConfig` - where it belongs.

Complexity. Every function here is a single pass or a small constant number of
passes over its input: ``O(n)`` time and ``O(1)`` extra space, except
:func:`quantile` and :func:`median`, which are ``O(n)`` by introselect, and
:func:`drawdown_path`, whose running maximum is one pass.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Final

import numpy as np

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from numpy.typing import NDArray

__all__ = [
    "MINIMUM_FOR_KURTOSIS",
    "MINIMUM_FOR_SKEW",
    "MINIMUM_FOR_VARIANCE",
    "as_array",
    "compound",
    "correlation",
    "covariance",
    "downside_deviation",
    "drawdown_path",
    "is_finite_series",
    "kurtosis",
    "maximum",
    "mean",
    "median",
    "minimum",
    "quantile",
    "running_maximum",
    "safe_ratio",
    "skewness",
    "stable_sum",
    "standard_deviation",
    "upside_deviation",
    "variance",
]

#: A variance needs two observations. One observation has no spread; reporting
#: ``0.0`` for it would claim a certainty the sample cannot support.
MINIMUM_FOR_VARIANCE: Final[int] = 2

#: A third moment needs three observations under the unbiased estimator.
MINIMUM_FOR_SKEW: Final[int] = 3

#: A fourth moment needs four.
MINIMUM_FOR_KURTOSIS: Final[int] = 4

#: Below this magnitude a denominator is treated as zero. Absolute rather than
#: relative because every denominator in this package is a standard deviation, a
#: drawdown or a sum of magnitudes - all of which are zero exactly when the thing
#: they measure did not happen.
_ZERO: Final[float] = 1e-15


def as_array(values: Iterable[float] | NDArray[np.float64]) -> NDArray[np.float64]:
    """Return a value sequence as a contiguous float array.

    Args:
        values: The observations, as any iterable of numbers or as an array.

    Returns:
        A one-dimensional ``float64`` array. An array already of that dtype is
        returned without a copy, so a metric reading a curve's column pays
        nothing for the conversion.

    Example:
        >>> as_array([1, 2, 3]).dtype
        dtype('float64')
        >>> as_array([]).shape
        (0,)
    """
    if isinstance(values, np.ndarray):
        if values.dtype == np.float64:
            return np.ascontiguousarray(values)
        return np.asarray(values, dtype=np.float64)
    return np.asarray(list(values), dtype=np.float64)


def is_finite_series(values: NDArray[np.float64]) -> bool:
    """Return whether every observation is finite.

    Args:
        values: The observations.

    Returns:
        ``True`` when no value is ``nan`` or infinite. An empty series is finite
        by this definition - it holds nothing that is not.

    Example:
        >>> is_finite_series(as_array([1.0, 2.0]))
        True
        >>> is_finite_series(as_array([1.0, float("nan")]))
        False
    """
    return bool(np.isfinite(values).all())


def stable_sum(values: Sequence[float] | NDArray[np.float64]) -> float:
    """Return the sum, compensated against accumulation error.

    Args:
        values: The addends.

    Returns:
        The sum. An array is summed by NumPy's pairwise algorithm, whose error
        grows as ``log n`` rather than ``n``; a Python sequence is summed by
        :func:`math.fsum`, which is exact.

    Example:
        >>> stable_sum([0.1] * 10)
        1.0
        >>> stable_sum(as_array([1.0, 2.0, 3.0]))
        6.0
    """
    if isinstance(values, np.ndarray):
        return float(np.sum(values, dtype=np.float64))
    return math.fsum(values)


def mean(values: NDArray[np.float64]) -> float | None:
    """Return the arithmetic mean.

    Args:
        values: The observations.

    Returns:
        The mean, or ``None`` for an empty sample. ``None`` rather than ``0.0``
        because the mean of nothing is not zero.

    Example:
        >>> mean(as_array([1.0, 2.0, 3.0]))
        2.0
        >>> mean(as_array([])) is None
        True
    """
    if values.size == 0:
        return None
    return float(np.mean(values, dtype=np.float64))


def variance(values: NDArray[np.float64], *, sample: bool = True) -> float | None:
    """Return the variance, computed in two passes.

    Args:
        values: The observations.
        sample: Divide by ``n - 1`` rather than ``n``. The default: a backtest's
            returns are a sample of the process that produced them, not the
            population.

    Returns:
        The variance, or ``None`` when the sample is too small for the chosen
        divisor.

    Example:
        >>> variance(as_array([2.0, 4.0, 4.0, 4.0, 5.0, 5.0, 7.0, 9.0]))
        4.571428571428571
        >>> variance(as_array([1.0])) is None
        True
    """
    count = int(values.size)
    divisor = count - 1 if sample else count
    if count < (MINIMUM_FOR_VARIANCE if sample else 1) or divisor <= 0:
        return None
    centre = float(np.mean(values, dtype=np.float64))
    deviations = values - centre
    return float(np.dot(deviations, deviations) / divisor)


def standard_deviation(values: NDArray[np.float64], *, sample: bool = True) -> float | None:
    """Return the standard deviation.

    Args:
        values: The observations.
        sample: Use the ``n - 1`` divisor.

    Returns:
        The square root of :func:`variance`, or ``None`` when the variance is.

    Example:
        >>> round(standard_deviation(as_array([1.0, 2.0, 3.0, 4.0])), 6)
        1.290994
    """
    computed = variance(values, sample=sample)
    return None if computed is None else math.sqrt(max(computed, 0.0))


def downside_deviation(
    values: NDArray[np.float64],
    threshold: float = 0.0,
    *,
    full_sample: bool = True,
) -> float | None:
    """Return the root-mean-square shortfall below a threshold.

    Args:
        values: The observations.
        threshold: The minimum acceptable return per observation.
        full_sample: Divide by the whole sample size rather than by the number of
            observations that fell short. The default, and the convention behind
            the Sortino ratio as originally defined: dividing by the shortfall
            count would make a strategy that lost once look riskier than one that
            lost fifty times by the same amount each.

    Returns:
        The deviation, or ``None`` for an empty sample. ``0.0`` when nothing fell
        below the threshold, which is a real answer rather than a missing one -
        the shortfalls are genuinely all zero.

    Example:
        >>> round(downside_deviation(as_array([0.1, -0.2, 0.3, -0.1])), 6)
        0.111803
        >>> downside_deviation(as_array([0.1, 0.2]))
        0.0
    """
    if values.size == 0:
        return None
    shortfall = np.minimum(values - threshold, 0.0)
    if not full_sample:
        return _partial_downside(shortfall)
    return math.sqrt(float(np.dot(shortfall, shortfall)) / values.size)


def _partial_downside(shortfall: NDArray[np.float64]) -> float | None:
    """Return the root-mean-square shortfall over the shortfalls alone.

    Args:
        shortfall: Per-observation shortfalls, zero where none occurred.

    Returns:
        The deviation, or ``None`` when nothing fell short - under this divisor
        the statistic is genuinely undefined rather than zero.
    """
    below = shortfall[shortfall < 0.0]
    if below.size == 0:
        return None
    return float(math.sqrt(float(np.dot(below, below)) / below.size))


def upside_deviation(
    values: NDArray[np.float64],
    threshold: float = 0.0,
) -> float | None:
    """Return the root-mean-square excess above a threshold.

    Args:
        values: The observations.
        threshold: The reference level per observation.

    Returns:
        The deviation over the whole sample, or ``None`` for an empty one.

    Example:
        >>> round(upside_deviation(as_array([0.1, -0.2, 0.3, -0.1])), 6)
        0.158114
    """
    if values.size == 0:
        return None
    excess = np.maximum(values - threshold, 0.0)
    return float(math.sqrt(float(np.dot(excess, excess)) / values.size))


def skewness(values: NDArray[np.float64]) -> float | None:
    """Return the adjusted Fisher-Pearson sample skewness.

    Args:
        values: The observations.

    Returns:
        The standardised third moment with the ``n / ((n-1)(n-2))`` bias
        adjustment, or ``None`` when the sample is smaller than three or has no
        spread. Zero spread yields ``None`` rather than ``0.0``: a constant series
        is not symmetric, it is shapeless.

    Example:
        >>> round(skewness(as_array([1.0, 2.0, 3.0, 10.0])), 6)
        1.763633
        >>> skewness(as_array([2.0, 2.0, 2.0])) is None
        True
    """
    count = int(values.size)
    if count < MINIMUM_FOR_SKEW:
        return None
    deviations = values - float(np.mean(values, dtype=np.float64))
    spread = math.sqrt(float(np.dot(deviations, deviations)) / (count - 1))
    if spread <= _ZERO:
        return None
    standardised = deviations / spread
    third = float(np.sum(standardised**3, dtype=np.float64))
    return third * count / ((count - 1) * (count - 2))


def kurtosis(values: NDArray[np.float64], *, excess: bool = True) -> float | None:
    """Return the sample kurtosis.

    Args:
        values: The observations.
        excess: Subtract three, so that a normal sample reports approximately
            zero. The default, and stated in every metric that uses it, because
            "kurtosis of 3" and "excess kurtosis of 0" describe the same sample.

    Returns:
        The bias-corrected fourth standardised moment, or ``None`` when the
        sample is smaller than four or has no spread.

    Example:
        >>> round(kurtosis(as_array([1.0, 2.0, 3.0, 4.0, 100.0])), 4)
        4.9869
    """
    count = int(values.size)
    if count < MINIMUM_FOR_KURTOSIS:
        return None
    deviations = values - float(np.mean(values, dtype=np.float64))
    spread = math.sqrt(float(np.dot(deviations, deviations)) / (count - 1))
    if spread <= _ZERO:
        return None
    standardised = deviations / spread
    fourth = float(np.sum(standardised**4, dtype=np.float64))
    leading = count * (count + 1) / ((count - 1) * (count - 2) * (count - 3))
    tail = 3 * (count - 1) ** 2 / ((count - 2) * (count - 3))
    corrected = leading * fourth - tail
    return corrected if excess else corrected + 3.0


def median(values: NDArray[np.float64]) -> float | None:
    """Return the median.

    Args:
        values: The observations.

    Returns:
        The middle value, averaging the two central observations for an even
        sample, or ``None`` for an empty one.

    Example:
        >>> median(as_array([3.0, 1.0, 2.0]))
        2.0
    """
    if values.size == 0:
        return None
    return float(np.median(values))


def quantile(values: NDArray[np.float64], level: float) -> float | None:
    """Return a quantile by linear interpolation between order statistics.

    Args:
        values: The observations.
        level: The quantile level in ``[0, 1]``.

    Returns:
        The estimate, or ``None`` for an empty sample. The interpolation rule is
        NumPy's ``linear`` method - the seventh of the nine standard definitions -
        and it is named in the definition of every metric that calls this, because
        the estimate moves between definitions and a quantile whose rule is not
        recorded cannot be reproduced.

    Example:
        >>> quantile(as_array([1.0, 2.0, 3.0, 4.0]), 0.5)
        2.5
    """
    if values.size == 0:
        return None
    return float(np.quantile(values, level, method="linear"))


def minimum(values: NDArray[np.float64]) -> float | None:
    """Return the smallest observation, or ``None`` for an empty sample.

    Args:
        values: The observations.

    Returns:
        The minimum.

    Example:
        >>> minimum(as_array([3.0, 1.0, 2.0]))
        1.0
    """
    return None if values.size == 0 else float(np.min(values))


def maximum(values: NDArray[np.float64]) -> float | None:
    """Return the largest observation, or ``None`` for an empty sample.

    Args:
        values: The observations.

    Returns:
        The maximum.

    Example:
        >>> maximum(as_array([3.0, 1.0, 2.0]))
        3.0
    """
    return None if values.size == 0 else float(np.max(values))


def covariance(left: NDArray[np.float64], right: NDArray[np.float64]) -> float | None:
    """Return the sample covariance of two aligned series.

    Args:
        left: The first series.
        right: The second, of the same length.

    Returns:
        The covariance with the ``n - 1`` divisor, or ``None`` when the series
        are shorter than two observations or of different lengths. Different
        lengths yield ``None`` rather than an exception because the caller that
        aligned them has already been told; this is the estimator's refusal.

    Example:
        >>> covariance(as_array([1.0, 2.0, 3.0]), as_array([2.0, 4.0, 6.0]))
        2.0
    """
    if left.size != right.size or left.size < MINIMUM_FOR_VARIANCE:
        return None
    centred_left = left - float(np.mean(left, dtype=np.float64))
    centred_right = right - float(np.mean(right, dtype=np.float64))
    return float(np.dot(centred_left, centred_right) / (left.size - 1))


def correlation(left: NDArray[np.float64], right: NDArray[np.float64]) -> float | None:
    """Return the Pearson correlation of two aligned series.

    Args:
        left: The first series.
        right: The second, of the same length.

    Returns:
        The correlation, or ``None`` when the covariance is undefined or either
        series has no spread. A constant series has no correlation with anything,
        and reporting ``0.0`` would state independence that was never measured.

    Example:
        >>> correlation(as_array([1.0, 2.0, 3.0]), as_array([2.0, 4.0, 6.0]))
        1.0
    """
    joint = covariance(left, right)
    spread_left = standard_deviation(left)
    spread_right = standard_deviation(right)
    if joint is None or spread_left is None or spread_right is None:
        return None
    denominator = spread_left * spread_right
    if denominator <= _ZERO:
        return None
    return float(joint / denominator)


def running_maximum(values: NDArray[np.float64]) -> NDArray[np.float64]:
    """Return the running maximum of a series.

    Args:
        values: The observations, in chronological order.

    Returns:
        An array of the same length whose element ``i`` is the largest
        observation at or before ``i``. One pass.

    Example:
        >>> running_maximum(as_array([1.0, 3.0, 2.0, 5.0])).tolist()
        [1.0, 3.0, 3.0, 5.0]
    """
    return np.maximum.accumulate(values)


def drawdown_path(equity: NDArray[np.float64]) -> NDArray[np.float64]:
    """Return the fractional drawdown at every observation.

    Args:
        equity: The equity curve, in chronological order.

    Returns:
        An array of the same length holding ``1 - equity / peak`` as a
        non-negative fraction, and ``0.0`` wherever the running peak is not
        positive. A non-positive peak has no fraction below it, and dividing by it
        would produce an infinity that poisons every statistic downstream.

    Example:
        >>> drawdown_path(as_array([100.0, 120.0, 90.0, 130.0])).round(4).tolist()
        [0.0, 0.0, 0.25, 0.0]
    """
    if equity.size == 0:
        return np.zeros(0, dtype=np.float64)
    peak = running_maximum(equity)
    result = np.zeros(equity.shape, dtype=np.float64)
    usable = peak > 0
    np.divide(peak - equity, peak, out=result, where=usable)
    return np.maximum(result, 0.0)


def safe_ratio(numerator: float, denominator: float) -> float | None:
    """Return a quotient, or ``None`` when the denominator is zero.

    Args:
        numerator: The dividend.
        denominator: The divisor.

    Returns:
        The quotient, or ``None`` when the divisor's magnitude is below the
        package's zero tolerance. The policy decision - whether ``None`` becomes
        an ``UNDEFINED`` status or an infinity - belongs to the configuration and
        is made in exactly one place.

    Example:
        >>> safe_ratio(3.0, 2.0)
        1.5
        >>> safe_ratio(3.0, 0.0) is None
        True
    """
    if abs(denominator) <= _ZERO:
        return None
    return numerator / denominator


def compound(returns: NDArray[np.float64]) -> float:
    """Return the geometric total of a return series.

    Args:
        returns: Per-period simple returns.

    Returns:
        ``prod(1 + r) - 1``, computed through logarithms when every gross return
        is positive and by direct multiplication otherwise. The logarithmic path
        avoids the underflow a long series of small negative returns produces;
        the direct path is required when a gross return is not positive, where the
        logarithm does not exist.

    Example:
        >>> round(compound(as_array([0.1, 0.1])), 10)
        0.21
        >>> compound(as_array([]))
        0.0
    """
    if returns.size == 0:
        return 0.0
    gross = 1.0 + returns
    if bool(np.all(gross > 0.0)):
        return float(np.expm1(np.sum(np.log(gross), dtype=np.float64)))
    return float(np.prod(gross, dtype=np.float64) - 1.0)
