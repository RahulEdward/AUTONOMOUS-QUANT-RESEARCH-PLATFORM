"""Comparison against a benchmark the caller supplied, and against no other.

There is no automatic benchmark selection in this package and there never will
be. A benchmark chosen by the thing being measured is a benchmark chosen to be
beaten, and an alpha computed against it is a number with no content. The caller
names the series; if none is named, every metric in this family reports
``NOT_APPLICABLE``.

**Alignment is required, not performed.** A benchmark must have exactly one
observation per strategy return, in the same order. This module will not resample,
forward-fill, reindex or truncate to make two series meet - each of those is a
modelling decision that belongs to the caller who knows what the benchmark is, and
a silent one changes beta by more than most strategy differences.

**The estimators are the ordinary ones, stated in full.** Beta is the ordinary
least-squares slope of strategy excess return on benchmark excess return, which is
``cov / var`` of the excess series. Alpha is the intercept implied by that slope,
reported per observation and annualised only where a convention was declared.
Tracking error is the standard deviation of the active return, sample divisor.
The information ratio is the mean active return over that tracking error - the
active-return form, not the Sharpe-with-a-benchmark form, because the two differ
whenever a risk-free rate is non-zero and only one of them has "information" in
its name.

Complexity. Every estimator here is one or two passes over the aligned series:
``O(n)`` time, ``O(1)`` extra space beyond the centred copies NumPy makes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

from aqrp.statistics.errors import SourceUnusableError
from aqrp.statistics.numerics import (
    as_array,
    correlation,
    covariance,
    is_finite_series,
    mean,
    safe_ratio,
    standard_deviation,
    variance,
)
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Sequence

    from numpy.typing import NDArray

__all__ = [
    "BenchmarkComparison",
    "BenchmarkSeries",
    "compare",
]

#: A level series must hold two points before it implies a single return.
_MINIMUM_LEVELS = 2


@dataclass(frozen=True, slots=True, kw_only=True)
class BenchmarkSeries:
    """A benchmark return series, supplied explicitly by the caller.

    Attributes:
        name: What the benchmark is. Recorded, because "excess return 4.2%" without
            a named benchmark is not a statement.
        returns: One simple return per strategy return observation, in the same
            chronological order.

    Example:
        >>> series = BenchmarkSeries.of("SPX", [0.01, -0.02, 0.015])
        >>> len(series)
        3
        >>> series.fingerprint() == BenchmarkSeries.of("SPX", [0.01, -0.02, 0.015]).fingerprint()
        True
    """

    name: str
    returns: NDArray[np.float64]

    @classmethod
    def of(cls, name: str, returns: Sequence[float] | NDArray[np.float64]) -> BenchmarkSeries:
        """Build a benchmark from a return series.

        Args:
            name: What the benchmark is.
            returns: Simple returns, one per strategy observation.

        Returns:
            The series.

        Raises:
            SourceUnusableError: If a return is not finite. Refused rather than
                dropped: a benchmark with a hole in it silently re-aligns every
                subsequent observation against the wrong period.

        Example:
            >>> BenchmarkSeries.of("SPX", [0.01, 0.02]).name
            'SPX'
        """
        values = as_array(returns)
        if not is_finite_series(values):
            message = "every benchmark return must be finite"
            raise SourceUnusableError(
                message,
                context={"benchmark": name, "observations": int(values.shape[0])},
            )
        return cls(name=name, returns=values)

    @classmethod
    def from_levels(
        cls,
        name: str,
        levels: Sequence[float] | NDArray[np.float64],
    ) -> BenchmarkSeries:
        """Build a benchmark from an index level series.

        Args:
            name: What the benchmark is.
            levels: The index levels, one per strategy *observation* - so one more
                than the number of returns, exactly as an equity curve is one
                longer than the returns derived from it.

        Returns:
            The series of simple returns between consecutive levels.

        Raises:
            SourceUnusableError: If a level is not positive, which makes the
                return between it and its neighbour meaningless.

        Example:
            >>> BenchmarkSeries.from_levels("SPX", [100.0, 110.0]).returns.round(4).tolist()
            [0.1]
        """
        values = as_array(levels)
        if values.size and not bool(np.all(values > 0.0)):
            message = "every benchmark level must be positive"
            raise SourceUnusableError(message, context={"benchmark": name})
        if values.size < _MINIMUM_LEVELS:
            return cls(name=name, returns=np.zeros(0, dtype=np.float64))
        return cls(name=name, returns=(values[1:] - values[:-1]) / values[:-1])

    def __len__(self) -> int:
        """Return how many returns the benchmark holds."""
        return int(self.returns.shape[0])

    def aligns_with(self, returns: NDArray[np.float64]) -> bool:
        """Return whether the benchmark matches a strategy return series.

        Args:
            returns: The strategy's return series.

        Returns:
            ``True`` only when the lengths are equal. Nothing is resampled to make
            them equal: a benchmark forward-filled to fit is a benchmark that
            reports a zero return on every day it was not observed, which pulls
            beta towards zero and tracking error up.
        """
        return len(self) == int(returns.shape[0])

    def fingerprint(self) -> str:
        """Return a content digest of the benchmark.

        Returns:
            A hex digest over the name and the raw return bytes, so that two
            results compared against different benchmarks can never share an
            identity.
        """
        return hash_value(
            {
                "name": self.name,
                "returns": np.ascontiguousarray(self.returns).tobytes().hex(),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return a JSON-ready summary of the benchmark.

        Returns:
            The name, the observation count and the digest. Not the values: a
            benchmark of ten million returns does not belong in a report header.
        """
        return {
            "name": self.name,
            "observations": len(self),
            "fingerprint": self.fingerprint(),
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class BenchmarkComparison:
    """Every relative statistic, computed once over one aligned pair.

    Attributes:
        name: The benchmark's name.
        observations: How many aligned observations the estimates rest on.
        benchmark_return: The benchmark's compounded return over the horizon.
        strategy_return: The strategy's compounded return over the horizon.
        excess_return: The difference of the two compounded returns.
        active_mean: The mean per-observation active return.
        tracking_error: The per-observation standard deviation of the active
            return, sample divisor.
        beta: The ordinary-least-squares slope of strategy excess on benchmark
            excess, or ``None`` when the benchmark has no variance.
        alpha: The per-observation intercept implied by that slope, or ``None``
            when beta is.
        correlation: Pearson correlation of the two return series.
        information_ratio: Mean active return over tracking error.
        up_capture: Mean strategy return over mean benchmark return across the
            observations where the benchmark rose.
        down_capture: The same across the observations where it fell.

    Example:
        >>> comparison = compare(
        ...     as_array([0.02, -0.01, 0.03]),
        ...     BenchmarkSeries.of("B", [0.01, -0.02, 0.01]),
        ...     risk_free=as_array([0.0, 0.0, 0.0]),
        ... )
        >>> comparison.observations
        3
        >>> round(comparison.beta, 4)
        1.1667
    """

    name: str
    observations: int
    benchmark_return: float | None = None
    strategy_return: float | None = None
    excess_return: float | None = None
    active_mean: float | None = None
    tracking_error: float | None = None
    beta: float | None = None
    alpha: float | None = None
    correlation: float | None = None
    information_ratio: float | None = None
    up_capture: float | None = None
    down_capture: float | None = None

    def describe(self) -> dict[str, Any]:
        """Return the comparison as a JSON-ready mapping.

        Returns:
            Every statistic, with an unavailable one rendered as ``None`` rather
            than as zero.
        """
        return {
            "name": self.name,
            "observations": self.observations,
            "benchmark_return": self.benchmark_return,
            "strategy_return": self.strategy_return,
            "excess_return": self.excess_return,
            "active_mean": self.active_mean,
            "tracking_error": self.tracking_error,
            "beta": self.beta,
            "alpha": self.alpha,
            "correlation": self.correlation,
            "information_ratio": self.information_ratio,
            "up_capture": self.up_capture,
            "down_capture": self.down_capture,
        }


def compare(
    returns: NDArray[np.float64],
    benchmark: BenchmarkSeries,
    *,
    risk_free: NDArray[np.float64] | None = None,
    sample: bool = True,
) -> BenchmarkComparison:
    """Return every relative statistic for one aligned pair.

    Args:
        returns: The strategy's per-observation simple returns.
        benchmark: The benchmark, which must align one-to-one.
        risk_free: The per-observation risk-free rate, for the excess series beta
            and alpha are estimated on. Treated as zero when omitted, which is a
            convention the configuration records rather than a shortcut.
        sample: Use the ``n - 1`` divisor in the variance and covariance.

    Returns:
        The comparison. Every field that cannot be estimated is ``None`` rather
        than zero: a beta of zero is a claim about a strategy, and a beta that
        could not be estimated is a claim about the data.

    Raises:
        SourceUnusableError: If the benchmark does not align. Refused rather than
            re-aligned, because every way of making two series meet is a modelling
            decision belonging to the caller who knows what the benchmark is.

    Example:
        >>> compare(as_array([0.01, 0.02]), BenchmarkSeries.of("B", [0.01, 0.02])).correlation
        1.0
    """
    if not benchmark.aligns_with(returns):
        message = "the benchmark must hold exactly one return per strategy observation"
        raise SourceUnusableError(
            message,
            context={
                "benchmark": benchmark.name,
                "benchmark_observations": len(benchmark),
                "strategy_observations": int(returns.shape[0]),
            },
        )
    count = int(returns.shape[0])
    rates = risk_free if risk_free is not None else np.zeros(count, dtype=np.float64)
    active = returns - benchmark.returns
    slope = _beta(returns - rates, benchmark.returns - rates, sample=sample)
    dispersion = standard_deviation(active, sample=sample)
    average = mean(active)
    return BenchmarkComparison(
        name=benchmark.name,
        observations=count,
        benchmark_return=_compounded(benchmark.returns),
        strategy_return=_compounded(returns),
        excess_return=_excess(returns, benchmark.returns),
        active_mean=average,
        tracking_error=dispersion,
        beta=slope,
        alpha=_alpha(returns, benchmark.returns, rates, slope),
        correlation=correlation(returns, benchmark.returns),
        information_ratio=(
            safe_ratio(average, dispersion)
            if average is not None and dispersion is not None
            else None
        ),
        up_capture=_capture(returns, benchmark.returns, rising=True),
        down_capture=_capture(returns, benchmark.returns, rising=False),
    )


def _compounded(values: NDArray[np.float64]) -> float | None:
    """Return the geometric total of a return series.

    Args:
        values: Per-observation simple returns.

    Returns:
        The compounded return, or ``None`` for an empty series.
    """
    from aqrp.statistics.numerics import compound  # noqa: PLC0415 - avoids a cycle at import time

    if values.size == 0:
        return None
    return compound(values)


def _excess(returns: NDArray[np.float64], benchmark: NDArray[np.float64]) -> float | None:
    """Return the difference of two compounded returns.

    Args:
        returns: The strategy's returns.
        benchmark: The benchmark's returns.

    Returns:
        ``strategy_total - benchmark_total``, or ``None`` for an empty pair. The
        difference of *compounded* totals rather than the compounded difference:
        the two are not equal, and only the first answers "how much more did the
        account end with".
    """
    left = _compounded(returns)
    right = _compounded(benchmark)
    if left is None or right is None:
        return None
    return left - right


def _beta(
    excess: NDArray[np.float64],
    benchmark_excess: NDArray[np.float64],
    *,
    sample: bool,
) -> float | None:
    """Return the least-squares slope of one excess series on another.

    Args:
        excess: The strategy's excess returns.
        benchmark_excess: The benchmark's excess returns.
        sample: Use the ``n - 1`` divisor.

    Returns:
        ``cov(strategy, benchmark) / var(benchmark)``, or ``None`` when the
        benchmark has no variance - a benchmark that never moved supports no
        slope, and reporting ``0.0`` would state an independence nobody measured.
    """
    joint = covariance(excess, benchmark_excess)
    spread = variance(benchmark_excess, sample=sample)
    if joint is None or spread is None:
        return None
    return safe_ratio(joint, spread)


def _alpha(
    returns: NDArray[np.float64],
    benchmark: NDArray[np.float64],
    rates: NDArray[np.float64],
    slope: float | None,
) -> float | None:
    """Return the per-observation intercept implied by a slope.

    Args:
        returns: The strategy's returns.
        benchmark: The benchmark's returns.
        rates: The per-observation risk-free rate.
        slope: The estimated beta.

    Returns:
        ``mean(r - rf) - beta * mean(b - rf)``, per observation, or ``None`` when
        the slope could not be estimated. Per observation rather than annualised:
        annualising is the annualisation policy's job and happens in the metric
        that reports it, so that a report never carries an alpha scaled under a
        convention nobody declared.
    """
    if slope is None:
        return None
    strategy_excess = mean(returns - rates)
    benchmark_excess = mean(benchmark - rates)
    if strategy_excess is None or benchmark_excess is None:
        return None
    return strategy_excess - slope * benchmark_excess


def _capture(
    returns: NDArray[np.float64],
    benchmark: NDArray[np.float64],
    *,
    rising: bool,
) -> float | None:
    """Return the capture ratio over the benchmark's up or down observations.

    Args:
        returns: The strategy's returns.
        benchmark: The benchmark's returns.
        rising: Select the observations where the benchmark rose.

    Returns:
        ``mean(strategy) / mean(benchmark)`` over the selected observations, or
        ``None`` when there are none or their mean benchmark return is zero. The
        arithmetic-mean form, which is the one most commonly quoted; the geometric
        form differs and this package does not silently substitute it.
    """
    mask = benchmark > 0.0 if rising else benchmark < 0.0
    if not bool(mask.any()):
        return None
    numerator = mean(returns[mask])
    denominator = mean(benchmark[mask])
    if numerator is None or denominator is None:
        return None
    return safe_ratio(numerator, denominator)
