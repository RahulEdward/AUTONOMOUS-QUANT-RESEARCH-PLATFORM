"""Reshaping features: scaling, outliers, and missing values.

The operations that come *after* a feature has been computed and before a model
sees it. They are together in one module because they share one hazard: every
one of them can be computed over the whole sample, and every one of them is
wrong when it is.

**Fitting on the whole sample is look-ahead.** A z-score computed against the
full history's mean and standard deviation tells a bar in 2019 what the market
did in 2024. The number looks ordinary, the backtest improves, and the
improvement is entirely fictional. So every function here is **rolling by
default**, and the whole-sample forms exist only as
:class:`ScalingWindow.EXPANDING` - which uses data up to the current bar and no
further - and as an explicit ``fit``/``apply`` pair for the case where a study
genuinely fits on a training fold and applies to a test fold.

**Winsorising is not clipping to a constant.** Clipping to ±3 on a series whose
dispersion changes by an order of magnitude across the sample removes half of
2008 and nothing of 2017. :func:`winsorize` clips to rolling quantiles, so the
threshold moves with the data.

**Missing values are never filled with a mean.** Filling with the sample mean is
whole-sample look-ahead and puts a value in the series that no observation ever
took. The supported answers are: leave it (``nan`` is information), carry the
last observation forward with a stated limit, or drop the row - and the third is
the frame's job, not a column's.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

import numpy as np

from aqrp.core.errors import ValidationError
from aqrp.features.kernels import (
    percentile_rank,
    rolling_mad,
    rolling_max,
    rolling_mean,
    rolling_median,
    rolling_min,
    rolling_quantile,
    rolling_std,
    safe_divide,
)

if TYPE_CHECKING:
    from numpy.typing import NDArray

__all__ = [
    "MissingPolicy",
    "OutlierReport",
    "ScalingWindow",
    "detect_outliers",
    "fill_missing",
    "mad_score",
    "minmax_scale",
    "rank_scale",
    "robust_scale",
    "standardise",
    "winsorize",
]

#: Scale factor making the median absolute deviation a consistent estimator of
#: the standard deviation for normally distributed data. Without it a robust
#: score is on a different scale from a z-score and the two cannot be compared,
#: which is the first thing anyone tries.
MAD_SCALE: Final[float] = 1.4826

#: The shortest window a rolling scaler will accept. Below it the dispersion
#: estimate is noise and the scaled series measures the estimator.
_MINIMUM_WINDOW: Final[int] = 2


class ScalingWindow(enum.StrEnum):
    """Which observations a scaler is fitted on."""

    ROLLING = "rolling"
    """A trailing window of stated length. The default, and the only form whose
    cost in look-ahead is provably zero."""

    EXPANDING = "expanding"
    """Every observation up to and including the current bar. Uses more data as
    the series progresses, which suits a study whose early sample is thin, and
    still never reads a future bar. Its cost is that the transformation is
    non-stationary by construction: the same input value maps to different
    outputs at the start and the end of the sample."""

    def is_rolling(self) -> bool:
        """Return whether the window has a fixed length."""
        return self is ScalingWindow.ROLLING


class MissingPolicy(enum.StrEnum):
    """What to do with a gap in a feature column."""

    KEEP = "keep"
    """Leave the ``nan``. The default: absent data is not wrong data, and a
    model that handles missing values natively wants to see them."""

    FORWARD_FILL = "forward_fill"
    """Carry the last observation forward, up to a stated limit. Legitimate for
    a slowly varying feature - a daily value projected onto minute bars - and
    dishonest past a few bars, which is why the limit is required rather than
    optional."""

    ZERO = "zero"
    """Replace with zero. Correct only where zero is the feature's neutral value
    - a return, a centred score - and wrong for a level, where it invents a
    price of nothing."""


def _validate_window(window: int) -> int:
    """Check a scaling window.

    Args:
        window: The window length.

    Returns:
        The window.

    Raises:
        ValidationError: If it is below two.
    """
    if window < _MINIMUM_WINDOW:
        message = "a scaling window must cover at least two observations"
        raise ValidationError(message, context={"window": window})
    return window


def _expanding_mean(values: NDArray[np.float64]) -> NDArray[np.float64]:
    """Return the mean of every prefix of a series.

    Args:
        values: The series.

    Returns:
        One value per bar, computed from observations up to and including it.
        Non-finite entries are excluded from both the sum and the count, so a
        gap neither propagates nor biases.
    """
    finite = np.isfinite(values)
    totals = np.cumsum(np.where(finite, values, 0.0))
    counts = np.cumsum(finite).astype(np.float64)
    return safe_divide(totals, counts)


def _expanding_std(values: NDArray[np.float64]) -> NDArray[np.float64]:
    """Return the sample standard deviation of every prefix of a series.

    Args:
        values: The series.

    Returns:
        One value per bar, ``nan`` until two observations have been seen.
    """
    finite = np.isfinite(values)
    counts = np.cumsum(finite).astype(np.float64)
    filled = np.where(finite, values, 0.0)
    totals = np.cumsum(filled)
    squares = np.cumsum(filled * filled)
    variance = safe_divide(squares - safe_divide(totals * totals, counts), counts - 1.0)
    return np.sqrt(np.maximum(variance, 0.0))


def standardise(
    values: NDArray[np.float64],
    window: int = 60,
    *,
    mode: ScalingWindow = ScalingWindow.ROLLING,
) -> NDArray[np.float64]:
    """Centre and scale a series by its own trailing statistics.

    Args:
        values: The series.
        window: The trailing window, ignored when expanding.
        mode: Which observations to fit on.

    Returns:
        One value per bar, ``nan`` during warm-up and wherever the dispersion
        vanishes.

    Raises:
        ValidationError: If the window is below two.

    Example:
        >>> import numpy as np
        >>> values = np.array([1.0, 2.0, 3.0, 10.0])
        >>> round(float(standardise(values, 4)[-1]), 4)
        1.4697
    """
    if mode.is_rolling():
        _validate_window(window)
        return safe_divide(values - rolling_mean(values, window), rolling_std(values, window))
    return safe_divide(values - _expanding_mean(values), _expanding_std(values))


def robust_scale(values: NDArray[np.float64], window: int = 60) -> NDArray[np.float64]:
    """Centre on the rolling median and scale by the median absolute deviation.

    Args:
        values: The series.
        window: The trailing window.

    Returns:
        One value per bar, on the same scale as a z-score for normal data.

    Raises:
        ValidationError: If the window is below two.

    The scaler to reach for on a series with outliers, which is most financial
    series. A mean and a standard deviation are both dragged by the observation
    a robust scaler exists to survive: one 8-sigma print inflates a 60-bar
    standard deviation by about 15%, which compresses every other value in the
    window toward zero.

    Example:
        >>> import numpy as np
        >>> values = np.array([1.0, 2.0, 3.0, 4.0, 100.0])
        >>> float(robust_scale(values, 5)[-1]) > 10
        True
    """
    _validate_window(window)
    return safe_divide(values - rolling_median(values, window), mad_score(values, window))


def mad_score(values: NDArray[np.float64], window: int = 60) -> NDArray[np.float64]:
    """Return the scaled median absolute deviation over a trailing window.

    Args:
        values: The series.
        window: The trailing window.

    Returns:
        One value per bar, scaled by :data:`MAD_SCALE` so that it estimates the
        same quantity as a standard deviation for normal data.

    Raises:
        ValidationError: If the window is below two.

    Both medians are taken over the same window - see
    :func:`~aqrp.features.kernels.rolling_mad`, which is where the arithmetic
    lives and where the reason the obvious composition is wrong is recorded.

    Example:
        >>> import numpy as np
        >>> round(float(mad_score(np.array([1.0, 2.0, 3.0, 4.0]), 4)[-1]), 4)
        1.4826
    """
    _validate_window(window)
    return MAD_SCALE * rolling_mad(values, window)


def minmax_scale(values: NDArray[np.float64], window: int = 60) -> NDArray[np.float64]:
    """Rescale a series into ``[0, 1]`` against its own trailing extremes.

    Args:
        values: The series.
        window: The trailing window.

    Returns:
        One value per bar, ``nan`` where the window is flat.

    Raises:
        ValidationError: If the window is below two.

    Example:
        >>> import numpy as np
        >>> minmax_scale(np.array([1.0, 2.0, 3.0]), 3).tolist()
        [nan, nan, 1.0]
    """
    _validate_window(window)
    lowest = rolling_min(values, window)
    highest = rolling_max(values, window)
    return safe_divide(values - lowest, highest - lowest)


def rank_scale(values: NDArray[np.float64], window: int = 60) -> NDArray[np.float64]:
    """Replace each value by its rank within its own trailing window.

    Args:
        values: The series.
        window: The trailing window.

    Returns:
        One value per bar in ``[0, 1]``.

    Raises:
        ValidationError: If the window is below two.

    The only scaler here that is invariant to any monotone transformation of the
    input, which makes it the one to use when the *shape* of the distribution is
    a nuisance rather than a signal.

    Example:
        >>> import numpy as np
        >>> rank_scale(np.array([3.0, 1.0, 2.0]), 3).tolist()
        [nan, nan, 0.5]
    """
    _validate_window(window)
    return percentile_rank(values, window)


def winsorize(
    values: NDArray[np.float64],
    window: int = 60,
    *,
    lower: float = 0.01,
    upper: float = 0.99,
) -> NDArray[np.float64]:
    """Clip a series to its own rolling quantiles.

    Args:
        values: The series.
        window: The trailing window.
        lower: The lower quantile.
        upper: The upper quantile.

    Returns:
        One value per bar, clipped, ``nan`` during warm-up.

    Raises:
        ValidationError: If the window is below two or the quantiles are not an
            increasing pair inside ``[0, 1]``.

    Rolling rather than whole-sample, and quantiles rather than constants. A
    constant bound of ±3 on a series whose dispersion changes by an order of
    magnitude across the sample removes half of a crisis and nothing of a calm
    year, which is a filter on the regime dressed up as a filter on outliers.

    Example:
        >>> import numpy as np
        >>> values = np.array([1.0, 2.0, 3.0, 4.0, 100.0])
        >>> float(winsorize(values, 5, lower=0.0, upper=0.75)[-1])
        4.0
    """
    _validate_window(window)
    if not 0.0 <= lower < upper <= 1.0:
        message = "winsorisation quantiles must be an increasing pair inside [0, 1]"
        raise ValidationError(message, context={"lower": lower, "upper": upper})
    floor = rolling_quantile(values, window, lower)
    ceiling = rolling_quantile(values, window, upper)
    return np.clip(values, floor, ceiling)


@dataclass(frozen=True, slots=True)
class OutlierReport:
    """Which observations a detector flagged, and how it decided.

    Attributes:
        mask: One boolean per bar; ``True`` marks an outlier.
        scores: The robust score each bar was judged on.
        threshold: The score above which a bar was flagged.
        window: The window the score was computed over.

    Example:
        >>> import numpy as np
        >>> report = OutlierReport(
        ...     mask=np.array([False, True]),
        ...     scores=np.array([0.5, 9.0]),
        ...     threshold=8.0,
        ...     window=5,
        ... )
        >>> report.count
        1
        >>> report.rate
        0.5
    """

    mask: NDArray[np.bool_]
    scores: NDArray[np.float64]
    threshold: float
    window: int

    @property
    def count(self) -> int:
        """Return how many observations were flagged."""
        return int(np.count_nonzero(self.mask))

    @property
    def rate(self) -> float:
        """Return the flagged share of the series."""
        total = int(self.mask.shape[0])
        return self.count / total if total else 0.0

    def positions(self, limit: int = 10) -> tuple[int, ...]:
        """Return the first flagged row positions.

        Args:
            limit: How many to return.

        Returns:
            The positions, capped - a report must never be larger than the data
            it describes.
        """
        return tuple(int(row) for row in np.flatnonzero(self.mask)[:limit])

    def describe(self) -> dict[str, Any]:
        """Return the report as a JSON-ready mapping.

        Returns:
            The counts, the threshold and a sample of positions.
        """
        return {
            "count": self.count,
            "rate": self.rate,
            "threshold": self.threshold,
            "window": self.window,
            "positions": list(self.positions()),
        }


def detect_outliers(
    values: NDArray[np.float64], window: int = 60, *, threshold: float = 8.0
) -> OutlierReport:
    """Flag observations far from their own trailing distribution.

    Args:
        values: The series.
        window: The trailing window.
        threshold: How many robust deviations count as an outlier. Eight rather
            than three, matching :mod:`aqrp.quality`'s price-anomaly rule: a
            three-sigma threshold on a fat-tailed financial series flags several
            percent of every sample, and a detector that fires on one bar in
            thirty is a detector nobody reads.

    Returns:
        The report.

    Raises:
        ValidationError: If the window is below two or the threshold is not
            positive.

    Judged on a median-and-MAD score rather than a z-score, because the
    observation being detected is exactly the one that inflates a standard
    deviation enough to hide itself.

    Example:
        >>> import numpy as np
        >>> values = np.concatenate([np.arange(20.0), [1000.0]])
        >>> detect_outliers(values, 20).count
        1
    """
    _validate_window(window)
    if threshold <= 0:
        message = "an outlier threshold must be positive"
        raise ValidationError(message, context={"threshold": threshold})
    scores = np.abs(robust_scale(values, window))
    mask = np.isfinite(scores) & (scores > threshold)
    return OutlierReport(mask=mask, scores=scores, threshold=threshold, window=window)


def fill_missing(
    values: NDArray[np.float64],
    policy: MissingPolicy = MissingPolicy.KEEP,
    *,
    limit: int = 0,
) -> NDArray[np.float64]:
    """Apply a missing-value policy to a column.

    Args:
        values: The series.
        policy: What to do with the gaps.
        limit: How many consecutive bars a forward fill may cover. Required and
            positive for :attr:`MissingPolicy.FORWARD_FILL`: an unlimited fill
            turns a delisted instrument into a flat line that every volatility
            estimator reads as an extraordinarily calm period.

    Returns:
        A new column.

    Raises:
        ValidationError: If a forward fill is requested without a positive
            limit.

    Example:
        >>> import numpy as np
        >>> values = np.array([1.0, np.nan, np.nan, 4.0])
        >>> fill_missing(values, MissingPolicy.FORWARD_FILL, limit=1).tolist()
        [1.0, 1.0, nan, 4.0]
        >>> fill_missing(values, MissingPolicy.ZERO).tolist()
        [1.0, 0.0, 0.0, 4.0]
    """
    if policy is MissingPolicy.KEEP:
        return values.astype(np.float64, copy=True)
    if policy is MissingPolicy.ZERO:
        return np.where(np.isfinite(values), values, 0.0)
    if limit < 1:
        message = "a forward fill needs a positive limit"
        raise ValidationError(message, context={"limit": limit})
    return _forward_fill(values, limit)


def _forward_fill(values: NDArray[np.float64], limit: int) -> NDArray[np.float64]:
    """Carry the last finite observation forward, up to a limit.

    Args:
        values: The series.
        limit: How many consecutive bars a fill may cover.

    Returns:
        A new column.

    Implemented with a running index rather than a loop over the gaps: the
    position of the most recent finite observation is a cumulative maximum, and
    the distance from it is the difference between that and the row index -
    which is the whole limit check, vectorised.
    """
    finite = np.isfinite(values)
    positions = np.where(finite, np.arange(values.shape[0]), -1)
    sources = np.maximum.accumulate(positions)
    distance = np.arange(values.shape[0]) - sources
    usable = (sources >= 0) & (distance <= limit)
    result = np.where(usable, values[np.maximum(sources, 0)], np.nan)
    return np.where(finite, values, result)
