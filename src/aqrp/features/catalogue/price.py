"""Price features: levels, and where the current one sits among them.

The simplest family, and the one most often used wrongly. A raw price is not a
feature: it is non-stationary, it is on a different scale for every instrument,
and a model fitted on it learns the sample's price range rather than anything
about the market. Everything here is therefore either a *transformation* that
removes the level (log price, distance from a moving average in units of that
average) or a *position* that is scale-free by construction (where the close sits
in the trailing range).

The two raw levels that are here - ``price.close`` and ``price.typical`` - exist
because a transform has to have something to consume, and because a study that
genuinely wants the level should be able to ask for it explicitly rather than by
reaching around the pipeline.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from aqrp.features.kernels import rolling_max, rolling_mean, rolling_min, safe_divide
from aqrp.features.registry import register_feature
from aqrp.features.spec import FeatureKind

if TYPE_CHECKING:
    from aqrp.features.context import FeatureContext
    from aqrp.features.registry import FeatureOutput
    from aqrp.features.spec import FeatureSpec

__all__: list[str] = []


@register_feature(
    "price.close",
    kind=FeatureKind.PRICE,
    summary="The bar's closing price, unmodified.",
)
def _close(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the closing price.

    Args:
        context: The bars.
        spec: The specification, which takes no parameters.

    Returns:
        The close, as the primary output.
    """
    del spec
    return {"": context.chunk.close.astype(np.float64)}


@register_feature(
    "price.typical",
    kind=FeatureKind.PRICE,
    summary="Average of the bar's high, low and close.",
)
def _typical(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the typical price.

    Args:
        context: The bars.
        spec: The specification, which takes no parameters.

    Returns:
        The typical price, as the primary output.
    """
    del spec
    return {"": context.typical_price()}


@register_feature(
    "price.log",
    kind=FeatureKind.PRICE,
    summary="Natural logarithm of the close, for a series whose moves are proportional.",
)
def _log_price(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the natural logarithm of the close.

    Args:
        context: The bars.
        spec: The specification, which takes no parameters.

    Returns:
        The log price, ``nan`` wherever the close is not positive - which is a
        real case for a difference-adjusted futures history, and is why the
        result is masked rather than allowed to produce ``-inf``.
    """
    del spec
    close = context.chunk.close
    return {"": np.where(close > 0, np.log(np.where(close > 0, close, 1.0)), np.nan)}


@register_feature(
    "price.range_position",
    kind=FeatureKind.PRICE,
    summary="Where the close sits in the trailing high-low range, 0 at the low and 1 at the high.",
    defaults={"window": 20},
    warmup=lambda spec: int(spec.value("window", 20)) - 1,
)
def _range_position(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the close's position within its trailing range.

    Args:
        context: The bars.
        spec: The specification; ``window`` sets the lookback.

    Returns:
        A value in ``[0, 1]``, ``nan`` where the range is flat.

    Scale-free by construction, which is what makes it comparable across
    instruments and across a sample in which the price level changed by an order
    of magnitude - the property a raw price does not have.
    """
    window = int(spec.value("window"))
    lowest = rolling_min(context.chunk.low, window)
    highest = rolling_max(context.chunk.high, window)
    return {"": safe_divide(context.chunk.close - lowest, highest - lowest)}


@register_feature(
    "price.distance_from_mean",
    kind=FeatureKind.PRICE,
    summary="Close relative to its own moving average, as a fraction of that average.",
    defaults={"window": 20},
    warmup=lambda spec: int(spec.value("window", 20)) - 1,
)
def _distance_from_mean(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the close's relative distance from its moving average.

    Args:
        context: The bars.
        spec: The specification; ``window`` sets the average's length.

    Returns:
        ``(close - mean) / mean``, which is a fraction rather than a price and
        therefore comparable across instruments.
    """
    window = int(spec.value("window"))
    mean = rolling_mean(context.chunk.close, window)
    return {"": safe_divide(context.chunk.close - mean, mean)}


@register_feature(
    "price.drawdown",
    unbounded_memory=True,
    kind=FeatureKind.PRICE,
    summary="Fractional decline from the highest close seen so far.",
)
def _drawdown(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the fractional drawdown from the running maximum close.

    Args:
        context: The bars.
        spec: The specification, which takes no parameters.

    Returns:
        A value at or below zero, where zero means the bar set a new high.

    Expanding rather than rolling, deliberately: a "drawdown from the highest
    price in the last twenty bars" is a range position under another name, and
    the measure everyone means by drawdown has no left edge.
    """
    del spec
    peak = np.maximum.accumulate(context.chunk.close)
    return {"": safe_divide(context.chunk.close - peak, peak)}
