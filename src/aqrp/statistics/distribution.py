"""Distribution statistics over any sample, computed once and read many times.

Three different families in this package want the shape of a sample: the return
series, the trade P&L series, and each bucket of a time breakdown. Computing the
moments separately in each would mean three implementations that eventually
disagree about a divisor, so there is one :class:`DistributionSummary` and every
family builds it.

**Every field can be absent.** A sample of one has a mean and no variance; a
sample of three has a skewness and no kurtosis; a constant sample has neither. Each
is ``None`` rather than ``0.0``, and the metric that reports it turns ``None`` into
an ``UNDEFINED`` status with the reason. A standard deviation of zero over a
constant sample is a real answer and is reported as ``0.0``; a skewness over one is
not, and is reported as absent.

**The conventions are stated, not implied.** The variance divisor is ``n - 1``
unless a caller says otherwise; the kurtosis is excess unless a caller says
otherwise; the quantile rule is linear interpolation between order statistics.
Each appears in the definition of every metric that reports it, because the
estimate moves between conventions and a number whose convention is unrecorded
cannot be reproduced.

Complexity. :func:`summarise` is a small constant number of passes over the
sample: ``O(n)`` for the moments and ``O(n)`` per quantile by introselect, so
``O(n * (1 + q))`` for ``q`` requested levels.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.statistics.numerics import (
    kurtosis,
    maximum,
    mean,
    median,
    minimum,
    quantile,
    skewness,
    stable_sum,
    standard_deviation,
    variance,
)

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

__all__ = ["DistributionSummary", "summarise"]


@dataclass(frozen=True, slots=True, kw_only=True)
class DistributionSummary:
    """The shape of one sample, with every estimate that could not be made absent.

    Attributes:
        count: How many observations the sample held.
        total: Their sum.
        mean: The arithmetic mean.
        median: The middle observation.
        variance: The variance, under the recorded divisor.
        standard_deviation: Its square root.
        skewness: The adjusted Fisher-Pearson standardised third moment.
        kurtosis: The standardised fourth moment, excess where recorded.
        minimum: The smallest observation.
        maximum: The largest.
        quantiles: Level to estimate, by linear interpolation between order
            statistics.
        sample_divisor: ``True`` when the variance used ``n - 1``.
        excess_kurtosis: ``True`` when three was subtracted from the kurtosis.

    Example:
        >>> from aqrp.statistics.numerics import as_array
        >>> summary = summarise(as_array([1.0, 2.0, 3.0, 4.0]), levels=(0.5,))
        >>> summary.count
        4
        >>> summary.mean
        2.5
        >>> summary.quantiles[0.5]
        2.5
        >>> summarise(as_array([])).mean is None
        True
    """

    count: int = 0
    total: float = 0.0
    mean: float | None = None
    median: float | None = None
    variance: float | None = None
    standard_deviation: float | None = None
    skewness: float | None = None
    kurtosis: float | None = None
    minimum: float | None = None
    maximum: float | None = None
    quantiles: dict[float, float] | None = None
    sample_divisor: bool = True
    excess_kurtosis: bool = True

    @property
    def is_empty(self) -> bool:
        """Return whether the sample held nothing."""
        return self.count == 0

    @property
    def range(self) -> float | None:
        """Return the difference between the extremes.

        Returns:
            ``maximum - minimum``, or ``None`` for an empty sample.
        """
        if self.minimum is None or self.maximum is None:
            return None
        return self.maximum - self.minimum

    def quantile(self, level: float) -> float | None:
        """Return one quantile estimate.

        Args:
            level: The level, which must have been requested when the summary was
                built.

        Returns:
            The estimate, or ``None`` when the level was not requested or the
            sample was empty. ``None`` rather than computing it now: a summary is
            a record of what was measured, and one that quietly measured more when
            asked would not fingerprint stably.
        """
        if not self.quantiles:
            return None
        return self.quantiles.get(level)

    def describe(self) -> dict[str, Any]:
        """Return the summary as a JSON-ready mapping.

        Returns:
            Every field, with the quantile levels rendered as strings so the
            mapping survives a JSON round trip.
        """
        return {
            "count": self.count,
            "total": self.total,
            "mean": self.mean,
            "median": self.median,
            "variance": self.variance,
            "standard_deviation": self.standard_deviation,
            "skewness": self.skewness,
            "kurtosis": self.kurtosis,
            "minimum": self.minimum,
            "maximum": self.maximum,
            "range": self.range,
            "quantiles": (
                {f"{level:g}": value for level, value in sorted((self.quantiles or {}).items())}
            ),
            "sample_divisor": self.sample_divisor,
            "excess_kurtosis": self.excess_kurtosis,
        }


def summarise(
    values: NDArray[np.float64],
    *,
    levels: tuple[float, ...] = (),
    sample: bool = True,
    excess: bool = True,
) -> DistributionSummary:
    """Return the shape of one sample.

    Args:
        values: The observations, in whatever order the caller holds them. Nothing
            here depends on order, which is why a trade P&L series and a return
            series can share this function.
        levels: The quantile levels to estimate.
        sample: Use the ``n - 1`` divisor in the variance.
        excess: Subtract three from the kurtosis.

    Returns:
        The summary. Every estimate the sample size cannot support is ``None``.

    Example:
        >>> from aqrp.statistics.numerics import as_array
        >>> summarise(as_array([1.0, 1.0, 1.0])).standard_deviation
        0.0
        >>> summarise(as_array([1.0, 1.0, 1.0])).skewness is None
        True
    """
    return DistributionSummary(
        count=int(values.shape[0]),
        total=stable_sum(values),
        mean=mean(values),
        median=median(values),
        variance=variance(values, sample=sample),
        standard_deviation=standard_deviation(values, sample=sample),
        skewness=skewness(values),
        kurtosis=kurtosis(values, excess=excess),
        minimum=minimum(values),
        maximum=maximum(values),
        quantiles={
            level: found for level in levels if (found := quantile(values, level)) is not None
        },
        sample_divisor=sample,
        excess_kurtosis=excess,
    )
