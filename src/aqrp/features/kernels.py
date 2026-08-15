"""The vectorised rolling primitives every feature is built from.

One implementation of each window computation, used by the whole catalogue and -
from Module 012 - by the indicator engine. The reason this is a module rather
than a handful of one-line helpers scattered through the families is that the
window computations are where the numerical care lives, and care duplicated in
four places is care applied in one of them.

**Two shapes, chosen per operation.**

*Cumulative sums* for the additive reductions - sum, mean, variance, standard
deviation, covariance. Cost is ``O(n)`` regardless of the window, which is what
makes a 500-period rolling mean over ten million bars the same price as a
5-period one.

*Sliding-window views* for the order statistics and the shape measures - min,
max, median, quantile, skewness, kurtosis, entropy, rank. Cost is ``O(n·w)``.
NumPy's ``sliding_window_view`` is a stride trick, so the *view* costs nothing;
only the reduction over it does. A 20-period rolling median on a million bars is
tens of milliseconds, which is acceptable, and there is no ``O(n)`` formulation
of a median that is worth the two hundred lines it would take.

**Variance is centred before it is accumulated.** The textbook cumulative form
``E[x²] - E[x]²`` loses catastrophically on a price series: the two terms agree
to ten significant figures and their difference is the answer. Subtracting the
series mean first makes the terms small and the cancellation harmless. The cost
is one extra pass; the benefit is a standard deviation that is not negative.

**Warm-up is `nan`, and it is exactly `w - 1` long.** A rolling window of 20
cannot be computed for the first 19 bars, so those are ``nan`` rather than a
partial answer computed from fewer bars. A partial answer is the same kind of
mistake as a partial bar: it is a number, it is plausible, and it is measured
over a different sample from every other value in the column. :mod:`~aqrp.features.frame`
tracks the warm-up length so a pipeline can trim it in one place.

**Nothing here reads a bar after the one it is computing.** Every window is
``[t - w + 1, t]`` inclusive, and the only functions that look forward are
:func:`shift` with a negative offset and :func:`forward_window`, both of which
say so in their names and are used only by the label family.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

import numpy as np

from aqrp.core.errors import ValidationError

if TYPE_CHECKING:
    from numpy.typing import NDArray

__all__ = [
    "autocorrelation",
    "cumulative_max",
    "cumulative_min",
    "cumulative_sum",
    "diff",
    "ewm_mean",
    "ewm_std",
    "forward_window",
    "percentile_rank",
    "rolling_argmax",
    "rolling_argmin",
    "rolling_correlation",
    "rolling_covariance",
    "rolling_entropy",
    "rolling_kurtosis",
    "rolling_mad",
    "rolling_max",
    "rolling_mean",
    "rolling_mean_deviation",
    "rolling_median",
    "rolling_min",
    "rolling_quantile",
    "rolling_skewness",
    "rolling_slope",
    "rolling_std",
    "rolling_sum",
    "rolling_var",
    "rolling_weighted_mean",
    "rolling_zscore",
    "safe_divide",
    "shift",
    "wilder_mean",
    "windows",
]

#: Denominators below this are treated as zero. A ratio whose denominator is a
#: rounding artefact is not a large number, it is an undefined one, and
#: producing an infinity here propagates through every later feature.
_EPSILON: Final[float] = 1e-12

#: The smallest window a variance, skewness or kurtosis is defined over. Below
#: it the moment has no degrees of freedom left and the answer is either zero or
#: a division by zero, both of which read as data rather than as "undefined".
_MINIMUM_MOMENT_WINDOW: Final[int] = 2

#: Skewness needs three points and kurtosis four before the standardised moment
#: means anything at all.
_MINIMUM_SKEW_WINDOW: Final[int] = 3
_MINIMUM_KURTOSIS_WINDOW: Final[int] = 4


def _validated(values: NDArray[np.float64], window: int, *, minimum: int = 1) -> int:
    """Check a window against a series and return it.

    Args:
        values: The series.
        window: The window length.
        minimum: The smallest meaningful window for the operation.

    Returns:
        The window.

    Raises:
        ValidationError: If the window is below the operation's minimum. Refused
            rather than clamped: a caller who asked for a two-bar kurtosis has a
            bug, and silently computing a four-bar one hides it.
    """
    if window < minimum:
        message = "the window is too short for this operation"
        raise ValidationError(
            message, context={"window": window, "minimum": minimum, "length": int(values.size)}
        )
    if values.ndim != 1:
        message = "rolling kernels operate on one-dimensional series"
        raise ValidationError(message, context={"shape": list(values.shape)})
    return window


def _empty(values: NDArray[np.float64]) -> NDArray[np.float64]:
    """Return an all-``nan`` array shaped like a series.

    Args:
        values: The series.

    Returns:
        The array.
    """
    return np.full(values.shape[0], np.nan, dtype=np.float64)


def safe_divide(
    numerator: NDArray[np.float64], denominator: NDArray[np.float64]
) -> NDArray[np.float64]:
    """Divide two arrays, yielding ``nan`` where the denominator vanishes.

    Args:
        numerator: The dividend.
        denominator: The divisor.

    Returns:
        The quotient, with ``nan`` wherever ``|denominator|`` is below the
        module's epsilon.

    The single place division happens in the whole package. An infinity produced
    here survives every later operation and turns a whole feature matrix into
    ``inf`` and ``nan``, and by the time a model reports it the cause is four
    transformations back.

    Example:
        >>> import numpy as np
        >>> safe_divide(np.array([1.0, 2.0]), np.array([2.0, 0.0])).tolist()
        [0.5, nan]
    """
    result = np.full(numerator.shape, np.nan, dtype=np.float64)
    usable = np.abs(denominator) > _EPSILON
    np.divide(numerator, denominator, out=result, where=usable)
    return result


def windows(values: NDArray[np.float64], window: int) -> NDArray[np.float64]:
    """Return a sliding view of every full window in a series.

    Args:
        values: The series.
        window: The window length.

    Returns:
        A ``(n - w + 1, w)`` view. A *view*: NumPy builds it with stride tricks,
        so it costs no memory however long the series - which is what makes the
        ``O(n·w)`` order statistics affordable.

    Raises:
        ValidationError: If the window is not positive or the series is not
            one-dimensional.

    Example:
        >>> import numpy as np
        >>> windows(np.arange(4.0), 2).tolist()
        [[0.0, 1.0], [1.0, 2.0], [2.0, 3.0]]
    """
    _validated(values, window)
    if values.shape[0] < window:
        return np.empty((0, window), dtype=np.float64)
    view = np.lib.stride_tricks.sliding_window_view(values, window)
    return view.astype(np.float64, copy=False)


def _from_windows(
    values: NDArray[np.float64], window: int, reduced: NDArray[np.float64]
) -> NDArray[np.float64]:
    """Place a per-window reduction at the right end of each window.

    Args:
        values: The series the windows came from.
        window: The window length.
        reduced: One value per full window.

    Returns:
        A full-length array whose first ``window - 1`` entries are ``nan``.
    """
    result = _empty(values)
    if reduced.size:
        result[window - 1 :] = reduced
    return result


def shift(values: NDArray[np.float64], periods: int) -> NDArray[np.float64]:
    """Move a series along its own index.

    Args:
        values: The series.
        periods: How far to move. **Positive moves values forward in time** -
            ``shift(x, 1)[t]`` is ``x[t - 1]``, which is the lag a feature uses.
            Negative reaches into the future and is legitimate only inside a
            label.

    Returns:
        The shifted series, padded with ``nan`` at whichever end was vacated.

    Example:
        >>> import numpy as np
        >>> shift(np.array([1.0, 2.0, 3.0]), 1).tolist()
        [nan, 1.0, 2.0]
        >>> shift(np.array([1.0, 2.0, 3.0]), -1).tolist()
        [2.0, 3.0, nan]
    """
    result = _empty(values)
    if periods == 0:
        return values.astype(np.float64, copy=True)
    if periods > 0:
        if periods < values.shape[0]:
            result[periods:] = values[:-periods]
        return result
    reach = -periods
    if reach < values.shape[0]:
        result[:-reach] = values[reach:]
    return result


def diff(values: NDArray[np.float64], periods: int = 1) -> NDArray[np.float64]:
    """Return the change over a number of periods.

    Args:
        values: The series.
        periods: How many bars back to compare against.

    Returns:
        ``values[t] - values[t - periods]``, with ``nan`` for the first
        ``periods`` entries.

    Raises:
        ValidationError: If ``periods`` is not positive.

    Example:
        >>> import numpy as np
        >>> diff(np.array([1.0, 3.0, 6.0])).tolist()
        [nan, 2.0, 3.0]
    """
    _validated(values, periods)
    return values - shift(values, periods)


def rolling_sum(values: NDArray[np.float64], window: int) -> NDArray[np.float64]:
    """Return the sum over a trailing window.

    Args:
        values: The series.
        window: The window length.

    Returns:
        One value per bar, ``nan`` for the first ``window - 1``.

    Raises:
        ValidationError: If the window is not positive.

    Computed from a cumulative sum, so the cost does not depend on the window.

    A window containing a ``nan`` or an infinity has an unknown sum and yields
    ``nan``; a window that does not is unaffected. That distinction is the
    reason the non-finite entries are counted separately rather than left in the
    accumulation: one ``nan`` inside a raw cumulative sum poisons *every*
    subsequent value, so a single missing bar - or the warm-up of a lagged input,
    which is a missing bar by construction - would turn the rest of the column
    to ``nan`` and look like a broken kernel rather than a gap in the data.

    Example:
        >>> import numpy as np
        >>> rolling_sum(np.array([1.0, 2.0, 3.0, 4.0]), 2).tolist()
        [nan, 3.0, 5.0, 7.0]
        >>> rolling_sum(np.array([np.nan, 2.0, 3.0, 4.0]), 2).tolist()
        [nan, nan, 5.0, 7.0]
    """
    _validated(values, window)
    result = _empty(values)
    if values.shape[0] < window:
        return result

    finite = np.isfinite(values)
    filled = np.where(finite, values, 0.0)
    totals = np.concatenate(([0.0], np.cumsum(filled)))
    missing = np.concatenate(([0], np.cumsum(~finite)))

    sums = totals[window:] - totals[:-window]
    holes = missing[window:] - missing[:-window]
    result[window - 1 :] = np.where(holes == 0, sums, np.nan)
    return result


def rolling_mean(values: NDArray[np.float64], window: int) -> NDArray[np.float64]:
    """Return the arithmetic mean over a trailing window.

    Args:
        values: The series.
        window: The window length.

    Returns:
        One value per bar, ``nan`` for the first ``window - 1``.

    Raises:
        ValidationError: If the window is not positive.

    Example:
        >>> import numpy as np
        >>> rolling_mean(np.array([1.0, 2.0, 3.0, 4.0]), 2).tolist()
        [nan, 1.5, 2.5, 3.5]
    """
    return rolling_sum(values, window) / window


def rolling_weighted_mean(
    values: NDArray[np.float64], weights: NDArray[np.float64]
) -> NDArray[np.float64]:
    """Return a weighted mean over a trailing window.

    Args:
        values: The series.
        weights: One weight per position in the window, oldest first. The window
            length is the number of weights.

    Returns:
        One value per bar, ``nan`` for the first ``len(weights) - 1`` and
        wherever the window contains a non-finite value.

    Raises:
        ValidationError: If no weights are given, if a weight is not finite, or
            if they sum to zero.

    The general form the linearly weighted average is a special case of. It is
    here rather than in a caller because a weighted window is a *window*
    computation, and the third caller to write ``view @ w / w.sum()`` inline
    would be the one that forgot to normalise.

    ``O(n·w)`` rather than ``O(n)``: an arbitrary weight vector has no
    telescoping form, and the windows a weighted average is used with are short.

    Example:
        >>> import numpy as np
        >>> weights = np.array([1.0, 2.0, 3.0])
        >>> [round(float(x), 4) for x in rolling_weighted_mean(np.arange(5.0), weights)[2:]]
        [1.3333, 2.3333, 3.3333]
    """
    if weights.ndim != 1 or not weights.size:
        message = "a weighted mean needs a one-dimensional, non-empty weight vector"
        raise ValidationError(message, context={"shape": list(weights.shape)})
    if not bool(np.all(np.isfinite(weights))):
        message = "every weight must be finite"
        raise ValidationError(message, context={"weights": weights.size})
    total = float(np.sum(weights))
    if abs(total) <= _EPSILON:
        message = "the weights of a weighted mean must not sum to zero"
        raise ValidationError(message, context={"total": total})

    window = int(weights.size)
    view = windows(values, window)
    if not view.size:
        return _empty(values)
    return _from_windows(values, window, (view @ weights) / total)


def rolling_var(
    values: NDArray[np.float64], window: int, *, sample: bool = True
) -> NDArray[np.float64]:
    """Return the variance over a trailing window.

    Args:
        values: The series.
        window: The window length, at least two.
        sample: Divide by ``w - 1`` rather than ``w``. The sample form is the
            default because a rolling window *is* a sample of a longer process,
            and the population form biases every dispersion measure downward by
            ``(w-1)/w`` - 5% at a twenty-bar window, which is more than most
            volatility signals.

    Returns:
        One value per bar, ``nan`` for the first ``window - 1``. Never negative:
        the result is clipped at zero, because the only way a variance comes out
        negative is floating-point cancellation and a negative variance
        propagates as a ``nan`` standard deviation.

    Raises:
        ValidationError: If the window is below two.

    The series is centred on its own mean before accumulating. The textbook
    ``E[x²] - E[x]²`` form applied to a price series around 4000 computes two
    numbers agreeing to ten significant figures and subtracts them, which leaves
    about six bits of answer.

    Example:
        >>> import numpy as np
        >>> rolling_var(np.array([1.0, 2.0, 3.0, 4.0]), 2).tolist()
        [nan, 0.5, 0.5, 0.5]
    """
    _validated(values, window, minimum=_MINIMUM_MOMENT_WINDOW)
    if values.shape[0] < window:
        return _empty(values)

    finite = values[np.isfinite(values)]
    centre = float(finite.mean()) if finite.size else 0.0
    centred = values - centre

    total = rolling_sum(centred, window)
    squares = rolling_sum(centred * centred, window)
    divisor = float(window - 1) if sample else float(window)
    variance = (squares - total * total / window) / divisor
    return np.maximum(variance, 0.0)


def rolling_std(
    values: NDArray[np.float64], window: int, *, sample: bool = True
) -> NDArray[np.float64]:
    """Return the standard deviation over a trailing window.

    Args:
        values: The series.
        window: The window length, at least two.
        sample: Use the sample denominator.

    Returns:
        One value per bar, ``nan`` for the first ``window - 1``.

    Raises:
        ValidationError: If the window is below two.

    Example:
        >>> import numpy as np
        >>> [round(float(x), 6) for x in rolling_std(np.array([1.0, 2.0, 3.0, 4.0]), 2)[1:]]
        [0.707107, 0.707107, 0.707107]
    """
    return np.sqrt(rolling_var(values, window, sample=sample))


def rolling_min(values: NDArray[np.float64], window: int) -> NDArray[np.float64]:
    """Return the minimum over a trailing window.

    Args:
        values: The series.
        window: The window length.

    Returns:
        One value per bar, ``nan`` for the first ``window - 1``.

    Raises:
        ValidationError: If the window is not positive.

    Example:
        >>> import numpy as np
        >>> rolling_min(np.array([3.0, 1.0, 2.0]), 2).tolist()
        [nan, 1.0, 1.0]
    """
    return _from_windows(values, window, np.min(windows(values, window), axis=-1))


def rolling_max(values: NDArray[np.float64], window: int) -> NDArray[np.float64]:
    """Return the maximum over a trailing window.

    Args:
        values: The series.
        window: The window length.

    Returns:
        One value per bar, ``nan`` for the first ``window - 1``.

    Raises:
        ValidationError: If the window is not positive.

    Example:
        >>> import numpy as np
        >>> rolling_max(np.array([3.0, 1.0, 2.0]), 2).tolist()
        [nan, 3.0, 2.0]
    """
    return _from_windows(values, window, np.max(windows(values, window), axis=-1))


def _extreme_position(
    values: NDArray[np.float64], window: int, *, largest: bool
) -> NDArray[np.float64]:
    """Return where a window's extreme sits within it.

    Args:
        values: The series.
        window: The window length.
        largest: Locate the maximum rather than the minimum.

    Returns:
        One value per bar in ``[0, window - 1]``, zero at the oldest position and
        ``window - 1`` at the current bar. ``nan`` for the first ``window - 1``
        bars and wherever the window holds a non-finite value - an extreme that
        might be a missing observation has no defensible position.

    Ties resolve to the **most recent** occurrence. The choice matters: an
    indicator counting bars since an extreme reports zero for a fresh high, and
    resolving a tie to the older bar would report a stale one instead.
    """
    view = windows(values, window)
    if not view.size:
        return _empty(values)
    reversed_view = view[:, ::-1]
    offsets = np.argmax(reversed_view, axis=-1) if largest else np.argmin(reversed_view, axis=-1)
    positions = (window - 1 - offsets).astype(np.float64)
    holes = ~np.all(np.isfinite(view), axis=-1)
    return _from_windows(values, window, np.where(holes, np.nan, positions))


def rolling_argmax(values: NDArray[np.float64], window: int) -> NDArray[np.float64]:
    """Return the position of a trailing window's maximum within that window.

    Args:
        values: The series.
        window: The window length.

    Returns:
        One value per bar in ``[0, window - 1]``: ``window - 1`` means the
        current bar is the highest in its window and ``0`` means the oldest bar
        is. ``nan`` for the first ``window - 1`` bars.

    Raises:
        ValidationError: If the window is not positive.

    The companion of :func:`rolling_max`, which answers *what* the extreme was
    and not *when* it happened. Distance from an extreme is a different
    measurement from the extreme itself, and computing it by searching for the
    maximum's value would find the wrong bar whenever the value repeats.

    Example:
        >>> import numpy as np
        >>> rolling_argmax(np.array([3.0, 1.0, 2.0]), 3).tolist()
        [nan, nan, 0.0]
    """
    return _extreme_position(values, window, largest=True)


def rolling_argmin(values: NDArray[np.float64], window: int) -> NDArray[np.float64]:
    """Return the position of a trailing window's minimum within that window.

    Args:
        values: The series.
        window: The window length.

    Returns:
        One value per bar in ``[0, window - 1]``, ``nan`` for the first
        ``window - 1``.

    Raises:
        ValidationError: If the window is not positive.

    Example:
        >>> import numpy as np
        >>> rolling_argmin(np.array([3.0, 1.0, 2.0]), 3).tolist()
        [nan, nan, 1.0]
    """
    return _extreme_position(values, window, largest=False)


def rolling_median(values: NDArray[np.float64], window: int) -> NDArray[np.float64]:
    """Return the median over a trailing window.

    Args:
        values: The series.
        window: The window length.

    Returns:
        One value per bar, ``nan`` for the first ``window - 1``.

    Raises:
        ValidationError: If the window is not positive.

    Example:
        >>> import numpy as np
        >>> rolling_median(np.array([1.0, 5.0, 2.0]), 3).tolist()
        [nan, nan, 2.0]
    """
    return _from_windows(values, window, np.median(windows(values, window), axis=-1))


def rolling_mad(values: NDArray[np.float64], window: int) -> NDArray[np.float64]:
    """Return the median absolute deviation over a trailing window.

    Args:
        values: The series.
        window: The window length, at least two.

    Returns:
        One value per bar: the median of ``|x - median(window)|`` *within* that
        window, ``nan`` for the first ``window - 1``.

    Raises:
        ValidationError: If the window is below two.

    Both medians are taken over the same window, which is the only formulation
    that is right. Computing a rolling median of a rolling deviation - the
    obvious composition - measures a different quantity and produces ``nan``
    for the first ``2(w-1)`` bars, because the inner median's own warm-up falls
    inside the outer window.

    Zero for a window in which more than half the observations are identical.
    That is the estimator's genuine behaviour rather than a defect, and it is
    why anything dividing by it - :func:`aqrp.features.transforms.robust_scale`,
    for one - yields ``nan`` there rather than an infinity.

    Example:
        >>> import numpy as np
        >>> float(rolling_mad(np.array([1.0, 2.0, 3.0, 4.0]), 4)[-1])
        1.0
    """
    _validated(values, window, minimum=_MINIMUM_MOMENT_WINDOW)
    view = windows(values, window)
    if not view.size:
        return _empty(values)
    centre = np.median(view, axis=-1, keepdims=True)
    return _from_windows(values, window, np.median(np.abs(view - centre), axis=-1))


def rolling_mean_deviation(values: NDArray[np.float64], window: int) -> NDArray[np.float64]:
    """Return the mean absolute deviation about a trailing window's own mean.

    Args:
        values: The series.
        window: The window length, at least two.

    Returns:
        One value per bar: the average of ``|x - mean(window)|`` *within* that
        window, ``nan`` for the first ``window - 1``.

    Raises:
        ValidationError: If the window is below two.

    Distinct from :func:`rolling_mad`, which centres on the window's *median*.
    Both are called "mean deviation" by different sources, and they are not the
    same number: this one is the ``L1`` spread about the mean and is the
    denominator a commodity channel index divides by, while the median form is
    the robust scale estimate a z-score's robust counterpart uses.

    Both deviations are taken over the same window, for the reason
    :func:`rolling_mad` gives: composing a rolling mean of a rolling deviation
    measures a different quantity and warms up twice.

    Example:
        >>> import numpy as np
        >>> float(rolling_mean_deviation(np.array([1.0, 2.0, 3.0, 4.0]), 4)[-1])
        1.0
    """
    _validated(values, window, minimum=_MINIMUM_MOMENT_WINDOW)
    view = windows(values, window)
    if not view.size:
        return _empty(values)
    centre = view.mean(axis=-1, keepdims=True)
    return _from_windows(values, window, np.mean(np.abs(view - centre), axis=-1))


def rolling_quantile(
    values: NDArray[np.float64], window: int, quantile: float
) -> NDArray[np.float64]:
    """Return a quantile over a trailing window.

    Args:
        values: The series.
        window: The window length.
        quantile: The quantile, in ``[0, 1]``.

    Returns:
        One value per bar, ``nan`` for the first ``window - 1``.

    Raises:
        ValidationError: If the window is not positive or the quantile is
            outside ``[0, 1]``.

    Example:
        >>> import numpy as np
        >>> rolling_quantile(np.array([1.0, 2.0, 3.0]), 3, 0.5).tolist()
        [nan, nan, 2.0]
    """
    if not 0.0 <= quantile <= 1.0:
        message = "a quantile must lie in [0, 1]"
        raise ValidationError(message, context={"quantile": quantile})
    return _from_windows(values, window, np.quantile(windows(values, window), quantile, axis=-1))


def rolling_skewness(values: NDArray[np.float64], window: int) -> NDArray[np.float64]:
    """Return the sample skewness over a trailing window.

    Args:
        values: The series.
        window: The window length, at least three.

    Returns:
        One value per bar, ``nan`` for the first ``window - 1`` and wherever the
        window's dispersion vanishes - a constant window has no shape, and
        reporting zero would put it in the same bucket as a symmetric one.

    Raises:
        ValidationError: If the window is below three.

    Example:
        >>> import numpy as np
        >>> round(float(rolling_skewness(np.array([1.0, 2.0, 6.0]), 3)[-1]), 4)
        1.4579
    """
    _validated(values, window, minimum=_MINIMUM_SKEW_WINDOW)
    view = windows(values, window)
    if not view.size:
        return _empty(values)
    centred = view - view.mean(axis=-1, keepdims=True)
    variance = np.sum(centred**2, axis=-1) / (window - 1)
    third = np.sum(centred**3, axis=-1)
    scale = np.sqrt(variance) ** 3
    factor = window / ((window - 1) * (window - 2))
    return _from_windows(values, window, factor * safe_divide(third, scale))


def rolling_kurtosis(values: NDArray[np.float64], window: int) -> NDArray[np.float64]:
    """Return the excess kurtosis over a trailing window.

    Args:
        values: The series.
        window: The window length, at least four.

    Returns:
        One value per bar, ``nan`` for the first ``window - 1``. *Excess*
        kurtosis: zero for a normal sample, so the sign answers the question
        anyone computing it is actually asking.

    Raises:
        ValidationError: If the window is below four.

    Example:
        >>> import numpy as np
        >>> values = np.array([1.0, 2.0, 3.0, 10.0])
        >>> round(float(rolling_kurtosis(values, 4)[-1]), 4)
        3.228
    """
    _validated(values, window, minimum=_MINIMUM_KURTOSIS_WINDOW)
    view = windows(values, window)
    if not view.size:
        return _empty(values)
    centred = view - view.mean(axis=-1, keepdims=True)
    variance = np.sum(centred**2, axis=-1) / (window - 1)
    fourth = np.sum(centred**4, axis=-1)
    scale = variance**2
    lead = (window * (window + 1)) / ((window - 1) * (window - 2) * (window - 3))
    tail = (3 * (window - 1) ** 2) / ((window - 2) * (window - 3))
    return _from_windows(values, window, lead * safe_divide(fourth, scale) - tail)


def rolling_entropy(
    values: NDArray[np.float64], window: int, *, bins: int = 8
) -> NDArray[np.float64]:
    """Return the Shannon entropy of a trailing window's distribution.

    Args:
        values: The series.
        window: The window length, at least two.
        bins: How many equal-width bins the window is discretised into.

    Returns:
        One value per bar, in ``[0, 1]``: the entropy divided by its maximum, so
        a value is comparable across different bin counts. Zero means every
        observation fell in one bin - a window that did not move; one means the
        window was spread evenly.

    Raises:
        ValidationError: If the window is below two or the bin count is below
            two.

    Normalised deliberately. Raw Shannon entropy is measured in bits and its
    ceiling is ``log2(bins)``, so a feature computed at eight bins and one at
    sixteen are on different scales and cannot be compared - which is exactly
    what a study sweeping the bin count would do.

    Example:
        >>> import numpy as np
        >>> float(rolling_entropy(np.array([1.0, 1.0, 1.0, 1.0]), 4)[-1])
        0.0
    """
    _validated(values, window, minimum=_MINIMUM_MOMENT_WINDOW)
    if bins < _MINIMUM_MOMENT_WINDOW:
        message = "entropy needs at least two bins"
        raise ValidationError(message, context={"bins": bins})
    view = windows(values, window)
    if not view.size:
        return _empty(values)

    lowest = view.min(axis=-1, keepdims=True)
    highest = view.max(axis=-1, keepdims=True)
    span = highest - lowest
    scaled = np.where(span > _EPSILON, (view - lowest) / np.where(span > _EPSILON, span, 1.0), 0.0)
    indices = np.minimum((scaled * bins).astype(np.intp), bins - 1)

    counts = np.zeros((view.shape[0], bins), dtype=np.float64)
    rows = np.repeat(np.arange(view.shape[0]), window)
    np.add.at(counts, (rows, indices.reshape(-1)), 1.0)
    probabilities = counts / window
    with np.errstate(divide="ignore", invalid="ignore"):
        terms = np.where(probabilities > 0, probabilities * np.log2(probabilities), 0.0)
    entropy = np.maximum(-terms.sum(axis=-1) / np.log2(bins), 0.0)
    return _from_windows(values, window, entropy)


def rolling_zscore(values: NDArray[np.float64], window: int) -> NDArray[np.float64]:
    """Return how many trailing standard deviations a bar sits from its mean.

    Args:
        values: The series.
        window: The window length, at least two.

    Returns:
        One value per bar, ``nan`` for the first ``window - 1`` and wherever the
        window's standard deviation vanishes.

    Raises:
        ValidationError: If the window is below two.

    Example:
        >>> import numpy as np
        >>> round(float(rolling_zscore(np.array([1.0, 2.0, 3.0, 10.0]), 4)[-1]), 4)
        1.4697
    """
    return safe_divide(values - rolling_mean(values, window), rolling_std(values, window))


def percentile_rank(values: NDArray[np.float64], window: int) -> NDArray[np.float64]:
    """Return where a bar sits within its own trailing window, in ``[0, 1]``.

    Args:
        values: The series.
        window: The window length, at least two.

    Returns:
        One value per bar: the fraction of the window strictly below it, so the
        window's minimum is 0 and its maximum is 1. ``nan`` for the first
        ``window - 1``.

    Raises:
        ValidationError: If the window is below two.

    The scale-free counterpart of :func:`rolling_zscore`, and the one to reach
    for on a series whose dispersion changes by an order of magnitude across the
    sample - a z-score on such a series measures the regime rather than the bar.

    Example:
        >>> import numpy as np
        >>> percentile_rank(np.array([1.0, 2.0, 3.0]), 3).tolist()
        [nan, nan, 1.0]
    """
    _validated(values, window, minimum=_MINIMUM_MOMENT_WINDOW)
    view = windows(values, window)
    if not view.size:
        return _empty(values)
    current = view[:, -1][:, None]
    below = np.sum(view < current, axis=-1)
    return _from_windows(values, window, below / (window - 1))


def rolling_covariance(
    left: NDArray[np.float64], right: NDArray[np.float64], window: int
) -> NDArray[np.float64]:
    """Return the sample covariance of two series over a trailing window.

    Args:
        left: The first series.
        right: The second series.
        window: The window length, at least two.

    Returns:
        One value per bar, ``nan`` for the first ``window - 1``.

    Raises:
        ValidationError: If the two series differ in length or the window is
            below two.

    Example:
        >>> import numpy as np
        >>> a = np.array([1.0, 2.0, 3.0])
        >>> round(float(rolling_covariance(a, a, 3)[-1]), 6)
        1.0
    """
    if left.shape != right.shape:
        message = "covariance needs two series of the same length"
        raise ValidationError(message, context={"left": int(left.size), "right": int(right.size)})
    _validated(left, window, minimum=_MINIMUM_MOMENT_WINDOW)
    left_mean = rolling_mean(left, window)
    right_mean = rolling_mean(right, window)
    products = rolling_sum(left * right, window)
    return (products - window * left_mean * right_mean) / (window - 1)


def rolling_correlation(
    left: NDArray[np.float64], right: NDArray[np.float64], window: int
) -> NDArray[np.float64]:
    """Return the Pearson correlation of two series over a trailing window.

    Args:
        left: The first series.
        right: The second series.
        window: The window length, at least two.

    Returns:
        One value per bar in ``[-1, 1]``, ``nan`` for the first ``window - 1``
        and wherever either series is constant over the window. Clipped to the
        interval: floating-point error can push a perfect correlation to
        1.0000000000000002, which then fails every downstream range check.

    Raises:
        ValidationError: If the two series differ in length or the window is
            below two.

    Example:
        >>> import numpy as np
        >>> a = np.array([1.0, 2.0, 3.0, 4.0])
        >>> round(float(rolling_correlation(a, -a, 4)[-1]), 6)
        -1.0
    """
    covariance = rolling_covariance(left, right, window)
    scale = rolling_std(left, window) * rolling_std(right, window)
    return np.clip(safe_divide(covariance, scale), -1.0, 1.0)


def autocorrelation(values: NDArray[np.float64], window: int, lag: int = 1) -> NDArray[np.float64]:
    """Return the correlation of a series with its own past over a window.

    Args:
        values: The series.
        window: The window length, at least two.
        lag: How many bars back to correlate against.

    Returns:
        One value per bar in ``[-1, 1]``.

    Raises:
        ValidationError: If the lag is not positive or the window is below two.

    Example:
        >>> import numpy as np
        >>> values = np.array([1.0, 2.0, 3.0, 4.0, 5.0, 6.0])
        >>> round(float(autocorrelation(values, 4, 1)[-1]), 6)
        1.0
    """
    if lag < 1:
        message = "an autocorrelation lag must be positive"
        raise ValidationError(message, context={"lag": lag})
    return rolling_correlation(values, shift(values, lag), window)


def rolling_slope(values: NDArray[np.float64], window: int) -> NDArray[np.float64]:
    """Return the least-squares slope of a trailing window against bar index.

    Args:
        values: The series.
        window: The window length, at least two.

    Returns:
        The change in the fitted line per bar, ``nan`` for the first
        ``window - 1``.

    Raises:
        ValidationError: If the window is below two.

    Computed in closed form against a fixed index ``0..w-1`` rather than by a
    least-squares solve per window: the design matrix is the same for every
    window, so its normal equations reduce to two rolling sums. A ``polyfit``
    per bar is roughly four hundred times slower and gives the same answer.

    Example:
        >>> import numpy as np
        >>> round(float(rolling_slope(np.array([1.0, 3.0, 5.0, 7.0]), 4)[-1]), 6)
        2.0
    """
    _validated(values, window, minimum=_MINIMUM_MOMENT_WINDOW)
    if values.shape[0] < window:
        return _empty(values)
    index = np.arange(window, dtype=np.float64)
    index_mean = index.mean()
    index_variance = float(np.sum((index - index_mean) ** 2))

    weighted = np.convolve(values, (index - index_mean)[::-1], mode="valid")
    return _from_windows(values, window, weighted / index_variance)


def cumulative_sum(values: NDArray[np.float64]) -> NDArray[np.float64]:
    """Return the running total from the start of the series.

    Args:
        values: The series. Non-finite entries contribute nothing rather than
            poisoning every later value, which is the same choice
            :func:`rolling_sum` makes and for the same reason: a single missing
            bar would otherwise turn the whole remainder of the column to
            ``nan`` and look like a broken kernel.

    Returns:
        One value per bar.

    Expanding rather than rolling, and therefore **anchored to wherever the
    series happens to begin**: a running total computed over a later slice of
    the same data differs from this one by whatever the omitted prefix summed
    to. Anything built on it is comparable within one series and not across two.

    Example:
        >>> import numpy as np
        >>> cumulative_sum(np.array([1.0, np.nan, 2.0])).tolist()
        [1.0, 1.0, 3.0]
    """
    return np.cumsum(np.where(np.isfinite(values), values, 0.0), dtype=np.float64)


def cumulative_max(values: NDArray[np.float64]) -> NDArray[np.float64]:
    """Return the running maximum from the start of the series.

    Args:
        values: The series.

    Returns:
        One value per bar. Expanding rather than rolling, for the features -
        drawdown, distance from an all-time high - whose whole meaning is that
        the window has no left edge.

    Example:
        >>> import numpy as np
        >>> cumulative_max(np.array([1.0, 3.0, 2.0])).tolist()
        [1.0, 3.0, 3.0]
    """
    return np.maximum.accumulate(values)


def cumulative_min(values: NDArray[np.float64]) -> NDArray[np.float64]:
    """Return the running minimum from the start of the series.

    Args:
        values: The series.

    Returns:
        One value per bar.

    Example:
        >>> import numpy as np
        >>> cumulative_min(np.array([3.0, 1.0, 2.0])).tolist()
        [3.0, 1.0, 1.0]
    """
    return np.minimum.accumulate(values)


def ewm_mean(values: NDArray[np.float64], span: float) -> NDArray[np.float64]:
    """Return an exponentially weighted mean.

    Args:
        values: The series.
        span: The span, from which the decay is ``2 / (span + 1)``.

    Returns:
        One value per bar, seeded with the first observation rather than with
        ``nan``: an exponential mean has no natural warm-up length, and a
        pipeline that trimmed one would discard a different number of bars for
        every span in it.

    Raises:
        ValidationError: If the span is below one.

    Example:
        >>> import numpy as np
        >>> [round(float(x), 4) for x in ewm_mean(np.array([1.0, 2.0, 3.0]), 2.0)]
        [1.0, 1.6667, 2.5556]
    """
    if span < 1:
        message = "an exponential span must be at least one"
        raise ValidationError(message, context={"span": span})
    return _recursive_mean(values, 2.0 / (span + 1.0))


def ewm_std(values: NDArray[np.float64], span: float) -> NDArray[np.float64]:
    """Return an exponentially weighted standard deviation.

    Args:
        values: The series.
        span: The span, from which the decay is ``2 / (span + 1)``.

    Returns:
        One value per bar, zero at the first (a single observation has no
        dispersion) and never negative.

    Raises:
        ValidationError: If the span is below one.

    The series is centred on its own mean before the second moment is
    accumulated, for the reason :func:`rolling_var` gives: the uncentred form
    subtracts two nearly equal large numbers and loses most of the answer on a
    price series.

    Example:
        >>> import numpy as np
        >>> float(ewm_std(np.array([1.0, 1.0, 1.0]), 2.0)[-1])
        0.0
    """
    if span < 1:
        message = "an exponential span must be at least one"
        raise ValidationError(message, context={"span": span})
    finite = values[np.isfinite(values)]
    centre = float(finite.mean()) if finite.size else 0.0
    centred = values - centre
    mean = ewm_mean(centred, span)
    second = ewm_mean(centred * centred, span)
    return np.sqrt(np.maximum(second - mean * mean, 0.0))


def wilder_mean(values: NDArray[np.float64], window: int) -> NDArray[np.float64]:
    """Return a Wilder-smoothed mean.

    Args:
        values: The series.
        window: The window, from which the decay is ``1 / window``.

    Returns:
        One value per bar.

    Raises:
        ValidationError: If the window is not positive.

    Wilder's smoothing is an exponential mean with decay ``1/n`` rather than
    ``2/(n+1)``, which makes it equivalent to a ``2n-1`` span. It is here as its
    own function rather than as a span conversion because the conversion is the
    single most common off-by-one in technical analysis, and burying it in a
    caller's arithmetic guarantees two callers get it differently.

    Example:
        >>> import numpy as np
        >>> [round(float(x), 4) for x in wilder_mean(np.array([1.0, 2.0, 3.0]), 2)]
        [1.0, 1.5, 2.25]
    """
    _validated(values, window)
    return _recursive_mean(values, 1.0 / window)


#: The largest float64 the reciprocal decay weights may reach before overflowing.
#: The block length is chosen so ``decay ** -(block - 1)`` stays under it.
_WEIGHT_CEILING: Final[float] = 1e300

#: Longest block the recursion processes at once, whatever the decay. Bounds the
#: temporary arrays to a few hundred kilobytes so a hundred-million-bar series
#: costs no more memory than a thousand-bar one.
_MAX_BLOCK: Final[int] = 65_536


def _recursive_mean(values: NDArray[np.float64], alpha: float) -> NDArray[np.float64]:
    """Return a first-order recursive mean, seeded with the first observation.

    Args:
        values: The series.
        alpha: The decay, in ``(0, 1]``.

    Returns:
        One value per bar, satisfying ``y[0] = x[0]`` and
        ``y[t] = alphax[t] + (1-alpha)y[t-1]``.

    Implemented as a scaled cumulative sum rather than as a Python loop. The
    recurrence expands to ``y[t] = d^(t+1)·c + alpha·Σ d^(t-i)·x[i]``, and factoring
    ``d^t`` out of the sum turns it into one ``cumsum`` - ``O(n)`` in C rather
    than ``O(n)`` in the interpreter, and roughly two hundred times faster on a
    million bars.

    The factored form multiplies by ``d^-i``, which overflows a float64 once
    ``i`` is large enough, so the series is processed in blocks short enough for
    the weights to stay finite. Blocking is *exact* rather than approximate: the
    recurrence is first order, so a block seeded with the previous block's last
    value produces the same numbers as an unbroken run.

    The recursion starts at the first **finite** observation, and everything
    before it stays ``nan``. Seeding from a ``nan`` - which is what a lagged or
    differenced input carries at its own warm-up - would poison every later
    value, so a caller would have to strip the warm-up before every exponential
    average. An interior ``nan`` does still propagate, and that is deliberate:
    an exponential mean has infinite memory, so a gap in the middle genuinely
    affects every value after it, and the honest answer is to say so.
    """
    count = values.shape[0]
    if count == 0:
        return _empty(values)

    result = _empty(values)
    finite = np.flatnonzero(np.isfinite(values))
    if not finite.size:
        return result
    first = int(finite[0])
    usable = values[first:]

    decay = 1.0 - alpha
    if decay <= 0.0:
        result[first:] = usable
        return result

    block_length = _block_length(decay)
    carry = float(usable[0])
    for start in range(0, usable.shape[0], block_length):
        block = usable[start : start + block_length]
        exponents = np.arange(block.shape[0], dtype=np.float64)
        weights = decay ** (-exponents)
        contributions = np.cumsum(block * alpha * weights)
        computed = contributions / weights + carry * decay ** (exponents + 1.0)
        result[first + start : first + start + block.shape[0]] = computed
        carry = float(computed[-1])
    return result


def _block_length(decay: float) -> int:
    """Return how many bars the recursion may process before the weights overflow.

    Args:
        decay: One minus the smoothing factor, in ``(0, 1)``.

    Returns:
        A block length of at least one and at most :data:`_MAX_BLOCK`.
    """
    span = np.log(_WEIGHT_CEILING) / -np.log(decay)
    return int(max(1, min(_MAX_BLOCK, int(span))))


def forward_window(values: NDArray[np.float64], horizon: int) -> NDArray[np.float64]:
    """Return the value a number of bars **ahead**.

    Args:
        values: The series.
        horizon: How many bars forward to look; must be positive.

    Returns:
        ``values[t + horizon]``, with ``nan`` for the final ``horizon`` bars.

    Raises:
        ValidationError: If the horizon is not positive.

    **This reads the future.** It exists so that label construction - the one
    place look-ahead is legitimate - has a named, auditable primitive rather
    than an inline negative shift that a reviewer has to notice. Every feature
    built on it carries :attr:`~aqrp.features.spec.FeatureKind.LABEL`, and the
    pipeline refuses to feed one into an input by default.

    Example:
        >>> import numpy as np
        >>> forward_window(np.array([1.0, 2.0, 3.0]), 1).tolist()
        [2.0, 3.0, nan]
    """
    if horizon < 1:
        message = "a forward horizon must be positive"
        raise ValidationError(message, context={"horizon": horizon})
    return shift(values, -horizon)
