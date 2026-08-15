"""Trend features: direction, its quality, and how it is changing.

Momentum asks *how far has it moved*. Trend asks *how straight was the path*,
which is a different question and often the more useful one: two windows with
the same start and end price, one a smooth ramp and one a round trip through a
crash, have identical rates of change and completely different trends.

So the family is built around a fitted line rather than around endpoints:

``slope``
    The least-squares gradient per bar, in price units.
``normalised_slope``
    The same, as a fraction of the window's mean price - which is comparable
    between an instrument at 1.08 and one at 4000.
``quality``
    The fit's ``R²``. A slope with a low ``R²`` is a number describing a path
    that was not a line, and reporting the slope without it is how a round trip
    is mistaken for a trend.
``curvature``
    The change in slope between two adjacent windows: whether the trend is
    steepening or flattening.
``mean_cross``
    The distance between a fast and a slow moving average, as a fraction of the
    slow one. The computation behind every moving-average crossover rule,
    expressed as a continuous feature rather than as a binary signal - because a
    binary signal throws away the magnitude, which is where most of the
    information is.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from aqrp.core.errors import ValidationError
from aqrp.features.kernels import (
    rolling_mean,
    rolling_slope,
    rolling_std,
    rolling_sum,
    safe_divide,
    shift,
    windows,
)
from aqrp.features.registry import register_feature
from aqrp.features.spec import FeatureKind

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from aqrp.features.context import FeatureContext
    from aqrp.features.registry import FeatureOutput
    from aqrp.features.spec import FeatureSpec

__all__: list[str] = []


@register_feature(
    "trend.slope",
    kind=FeatureKind.TREND,
    summary="Least-squares gradient of the close over a window, in price per bar.",
    defaults={"window": 20},
    warmup=lambda spec: int(spec.value("window", 20)) - 1,
)
def _slope(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the fitted gradient of the close.

    Args:
        context: The bars.
        spec: The specification; ``window`` sets the fit length.

    Returns:
        The gradient in price per bar.
    """
    window = int(spec.value("window"))
    return {"": rolling_slope(context.chunk.close, window)}


@register_feature(
    "trend.normalised_slope",
    kind=FeatureKind.TREND,
    summary="Fitted gradient as a fraction of the window's mean price.",
    defaults={"window": 20},
    warmup=lambda spec: int(spec.value("window", 20)) - 1,
)
def _normalised_slope(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the fitted gradient relative to the price level.

    Args:
        context: The bars.
        spec: The specification; ``window`` sets the fit length.

    Returns:
        A per-bar fractional gradient, comparable across instruments and across
        a sample in which the price level changed by an order of magnitude -
        which the raw gradient is not.
    """
    window = int(spec.value("window"))
    close = context.chunk.close
    return {"": safe_divide(rolling_slope(close, window), rolling_mean(close, window))}


@register_feature(
    "trend.quality",
    kind=FeatureKind.TREND,
    summary="R-squared of the fitted line: how straight the path actually was.",
    defaults={"window": 20},
    warmup=lambda spec: int(spec.value("window", 20)) - 1,
)
def _quality(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the fit quality of the trend line.

    Args:
        context: The bars.
        spec: The specification; ``window`` sets the fit length.

    Returns:
        ``R²`` in ``[0, 1]``, ``nan`` where the window is flat.

    The number that makes a slope interpretable. Two windows with identical
    slopes, one a smooth ramp and one a round trip that happened to end where it
    began plus a little, differ here by almost the whole range - and a study that
    conditioned on slope alone would treat them as the same market.
    """
    window = int(spec.value("window"))
    close = context.chunk.close
    view = windows(close, window)
    if not view.size:
        return {"": np.full(close.shape[0], np.nan, dtype=np.float64)}

    index = np.arange(window, dtype=np.float64)
    centred_index = index - index.mean()
    centred_values = view - view.mean(axis=-1, keepdims=True)
    covariance = centred_values @ centred_index
    index_variance = float(np.dot(centred_index, centred_index))
    value_variance = np.sum(centred_values**2, axis=-1)

    explained = safe_divide(covariance**2, index_variance * value_variance)
    result = np.full(close.shape[0], np.nan, dtype=np.float64)
    result[window - 1 :] = np.clip(explained, 0.0, 1.0)
    return {"": result}


@register_feature(
    "trend.curvature",
    kind=FeatureKind.TREND,
    summary="Change in the fitted gradient between adjacent windows.",
    defaults={"window": 20},
    warmup=lambda spec: 2 * int(spec.value("window", 20)) - 1,
)
def _curvature(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the change in fitted gradient over one window.

    Args:
        context: The bars.
        spec: The specification; ``window`` sets both the fit length and the
            comparison distance.

    Returns:
        The current gradient less the gradient one window earlier, normalised by
        the price level so that it is comparable across instruments.
    """
    window = int(spec.value("window"))
    close = context.chunk.close
    gradient = safe_divide(rolling_slope(close, window), rolling_mean(close, window))
    return {"": gradient - shift(gradient, window)}


@register_feature(
    "trend.mean_cross",
    kind=FeatureKind.TREND,
    summary="Fast moving average less slow, as a fraction of the slow one.",
    defaults={"fast": 10, "slow": 50},
    warmup=lambda spec: int(spec.value("slow", 50)) - 1,
)
def _mean_cross(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the relative distance between two moving averages.

    Args:
        context: The bars.
        spec: The specification; ``fast`` and ``slow`` set the two lengths.

    Returns:
        ``(fast - slow) / slow``: positive when the fast average is above.

    Raises:
        ValidationError: If the fast window is not shorter than the slow one.

    Continuous rather than binary. A crossover rule reduces this to its sign and
    throws away the magnitude, which is where most of the information is: a fast
    average one basis point above a slow one and one two per cent above are the
    same signal to a crossover rule and very different states.
    """
    fast = int(spec.value("fast"))
    slow = int(spec.value("slow"))
    _require_ordered(fast, slow)
    close = context.chunk.close
    quick = rolling_mean(close, fast)
    steady = rolling_mean(close, slow)
    return {"": safe_divide(quick - steady, steady)}


@register_feature(
    "trend.efficiency",
    kind=FeatureKind.TREND,
    summary="Net movement over a window divided by the total path travelled.",
    defaults={"window": 20},
    warmup=lambda spec: int(spec.value("window", 20)),
)
def _efficiency(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the fraction of the window's travel that was net movement.

    Args:
        context: The bars.
        spec: The specification; ``window`` sets the lookback.

    Returns:
        A value in ``[0, 1]``: one means the price moved in a straight line, and
        values near zero mean it went a long way and ended where it started.

    A different question from :func:`trend.quality <_quality>` and often a more
    robust one: quality measures the fit to a *line*, so a smooth curve scores
    poorly, while efficiency measures only how much of the travel was net - and
    a smooth curve is efficient.
    """
    window = int(spec.value("window"))
    close = context.chunk.close
    net = np.abs(close - shift(close, window))
    travel = _rolling_absolute_change(close, window)
    return {"": safe_divide(net, travel)}


def _rolling_absolute_change(values: NDArray[np.float64], window: int) -> NDArray[np.float64]:
    """Return the total absolute bar-to-bar movement over a window.

    Args:
        values: The series.
        window: The window length.

    Returns:
        The sum of ``|x[t] - x[t-1]|`` over the window.
    """
    return rolling_sum(np.abs(values - shift(values, 1)), window)


def _require_ordered(fast: int, slow: int) -> None:
    """Check that two windows are in increasing order.

    Args:
        fast: The shorter window.
        slow: The longer window.

    Raises:
        ValidationError: If the fast window is not shorter. Refused rather than
            swapped: a caller who wrote them the wrong way round has the sign of
            the feature backwards throughout their study, and silently fixing it
            would leave the study's own description wrong.
    """
    if fast >= slow:
        message = "the fast window must be shorter than the slow one"
        raise ValidationError(message, context={"fast": fast, "slow": slow})


@register_feature(
    "trend.dispersion_ratio",
    kind=FeatureKind.TREND,
    summary="Trend strength as net movement divided by the window's own dispersion.",
    defaults={"window": 20},
    warmup=lambda spec: int(spec.value("window", 20)),
)
def _dispersion_ratio(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return net movement scaled by the window's dispersion.

    Args:
        context: The bars.
        spec: The specification; ``window`` sets the lookback.

    Returns:
        A signed measure: how many standard deviations of one-bar movement the
        window's net move amounted to.

    The scaling is what makes a trend comparable across regimes. A 2% move in a
    quiet market and a 2% move in a crisis are the same rate of change and
    entirely different events, and this is the feature that tells them apart.
    """
    window = int(spec.value("window"))
    close = context.chunk.close
    changes = close - shift(close, 1)
    return {"": safe_divide(close - shift(close, window), rolling_std(changes, window))}
