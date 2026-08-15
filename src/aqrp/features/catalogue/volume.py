"""Volume and liquidity features: how much traded, and what it cost.

Volume is the most vendor-dependent column in an OHLCV bar. A foreign-exchange
feed reports *tick* volume - the number of quote updates - and calls it volume;
a futures feed reports contracts; an equity feed reports shares. The three are
not comparable and none of them is comparable across instruments.

So nothing here uses a raw volume. Every feature is a **ratio**: volume against
its own trailing average, price move against volume, turnover against its own
history. A ratio of tick volumes and a ratio of share volumes are both "how busy
is this bar relative to normal", which is the question that actually transfers.

The liquidity end of the family is the Amihud illiquidity measure and its
relatives - price impact per unit of volume. They are here rather than in a
family of their own because they are computed from the same two columns and a
separate family of three features is a filing decision rather than a conceptual
one.

**A venue that reports no volume gets `nan`, not zero.** A zero volume and an
unreported volume are indistinguishable in the column and opposite in meaning,
and the platform's standing answer - visible in
:mod:`aqrp.quality` and in :mod:`aqrp.resampling` - is that an unknown is never
silently a number.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from aqrp.features.kernels import (
    cumulative_sum,
    percentile_rank,
    rolling_mean,
    rolling_std,
    rolling_sum,
    safe_divide,
    shift,
)
from aqrp.features.registry import register_feature
from aqrp.features.spec import FeatureKind

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from aqrp.features.context import FeatureContext
    from aqrp.features.registry import FeatureOutput
    from aqrp.features.spec import FeatureSpec

__all__: list[str] = []


def _volume(context: FeatureContext) -> NDArray[np.float64]:
    """Return the volume column, with unreported bars as ``nan``.

    Args:
        context: The bars.

    Returns:
        The volume, with zeros converted to ``nan``.

    Zero is treated as unreported rather than as "nothing traded". A venue that
    reports no volume writes zero, a bar in which nothing traded is usually
    absent rather than present with a zero, and a ratio whose denominator is a
    genuine zero is undefined anyway - so the three cases collapse to the one
    honest answer.
    """
    volume = context.chunk.volume
    return np.where(volume > 0, volume, np.nan)


@register_feature(
    "volume.relative",
    kind=FeatureKind.VOLUME,
    summary="Volume divided by its own trailing average - how busy this bar was.",
    defaults={"window": 20},
    warmup=lambda spec: int(spec.value("window", 20)) - 1,
)
def _relative(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return volume relative to its trailing average.

    Args:
        context: The bars.
        spec: The specification; ``window`` sets the lookback.

    Returns:
        A ratio: two means twice the usual volume.

    The one volume feature that transfers between a tick-volume feed and a
    share-volume feed, which is why everything else in this family is expressed
    as a ratio too.
    """
    window = int(spec.value("window"))
    volume = _volume(context)
    return {"": safe_divide(volume, rolling_mean(volume, window))}


@register_feature(
    "volume.zscore",
    kind=FeatureKind.VOLUME,
    summary="Volume in trailing standard deviations from its own mean.",
    defaults={"window": 60},
    warmup=lambda spec: int(spec.value("window", 60)) - 1,
)
def _zscore(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the standardised volume.

    Args:
        context: The bars.
        spec: The specification; ``window`` sets the lookback.

    Returns:
        A signed score.
    """
    window = int(spec.value("window"))
    volume = _volume(context)
    return {"": safe_divide(volume - rolling_mean(volume, window), rolling_std(volume, window))}


@register_feature(
    "volume.rank",
    kind=FeatureKind.VOLUME,
    summary="Where this bar's volume sits in its trailing distribution, in [0, 1].",
    defaults={"window": 60},
    warmup=lambda spec: int(spec.value("window", 60)) - 1,
)
def _rank(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the volume's percentile rank in its trailing window.

    Args:
        context: The bars.
        spec: The specification; ``window`` sets the lookback.

    Returns:
        A value in ``[0, 1]``.

    Preferred over :func:`volume.zscore <_zscore>` for volume specifically:
    volume is strongly right-skewed, so a z-score's scale is set by whichever
    single enormous bar is in the window, and a rank is not.
    """
    window = int(spec.value("window"))
    return {"": percentile_rank(_volume(context), window)}


@register_feature(
    "volume.on_balance",
    unbounded_memory=True,
    kind=FeatureKind.VOLUME,
    summary="Running total of volume signed by the bar's direction, as a rate of change.",
    defaults={"window": 20},
    warmup=lambda spec: int(spec.value("window", 20)) + 1,
)
def _on_balance(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the rate of change of signed cumulative volume.

    Args:
        context: The bars.
        spec: The specification; ``window`` sets the comparison distance.

    Returns:
        The change in on-balance volume over the window, scaled by the window's
        own total volume.

    The raw running total is unbounded and depends on where the series happens to
    start, which makes it useless as a model input and is why it appears here
    only as a *change*, scaled by the volume actually traded in the window.
    """
    window = int(spec.value("window"))
    volume = np.nan_to_num(_volume(context), nan=0.0)
    direction = np.sign(context.chunk.close - shift(context.chunk.close, 1))
    signed = cumulative_sum(volume * np.where(np.isfinite(direction), direction, 0.0))
    return {"": safe_divide(signed - shift(signed, window), rolling_sum(volume, window))}


@register_feature(
    "volume.price_trend",
    kind=FeatureKind.VOLUME,
    summary="Volume weighted by the bar's own return, summed over a window.",
    defaults={"window": 20},
    warmup=lambda spec: int(spec.value("window", 20)),
)
def _price_trend(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the volume-weighted return over a window.

    Args:
        context: The bars.
        spec: The specification; ``window`` sets the lookback.

    Returns:
        The sum of ``return x relative volume`` over the window.

    Distinguishes a move that happened on heavy volume from one that happened on
    none, which a plain return cannot - and which is the whole reason anyone
    looks at volume alongside price.
    """
    window = int(spec.value("window"))
    close = context.chunk.close
    previous = shift(close, 1)
    change = safe_divide(close - previous, previous)
    volume = _volume(context)
    weight = safe_divide(volume, rolling_mean(volume, window))
    return {"": rolling_sum(change * weight, window)}


@register_feature(
    "volume.vwap_distance",
    kind=FeatureKind.VOLUME,
    summary="Close relative to the window's volume-weighted average price.",
    defaults={"window": 20},
    warmup=lambda spec: int(spec.value("window", 20)) - 1,
)
def _vwap_distance(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the close's distance from the rolling VWAP.

    Args:
        context: The bars.
        spec: The specification; ``window`` sets the lookback.

    Returns:
        ``(close - vwap) / vwap``, a fraction.

    Rolling rather than session-anchored. A session VWAP is what an execution
    desk measures against and needs the session engine to define; this is the
    instrument-agnostic form, and a study that wants the session one anchors the
    window to a session with :mod:`aqrp.resampling` first.
    """
    window = int(spec.value("window"))
    volume = np.nan_to_num(_volume(context), nan=0.0)
    typical = context.typical_price()
    vwap = safe_divide(rolling_sum(typical * volume, window), rolling_sum(volume, window))
    return {"": safe_divide(context.chunk.close - vwap, vwap)}


@register_feature(
    "volume.illiquidity",
    kind=FeatureKind.LIQUIDITY,
    summary="Amihud illiquidity: absolute return per unit of volume, averaged.",
    defaults={"window": 20},
    warmup=lambda spec: int(spec.value("window", 20)),
)
def _illiquidity(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the Amihud illiquidity measure.

    Args:
        context: The bars.
        spec: The specification; ``window`` sets the averaging length.

    Returns:
        Average absolute return per unit of volume. Higher means the price moves
        further for the same amount traded, which is what illiquidity is.

    The measure survives because it needs only the two columns every vendor
    supplies. It is not comparable across instruments in absolute terms - the
    volume units differ - which is why a study comparing instruments should rank
    it first.
    """
    window = int(spec.value("window"))
    close = context.chunk.close
    previous = shift(close, 1)
    change = np.abs(safe_divide(close - previous, previous))
    return {"": rolling_mean(safe_divide(change, _volume(context)), window)}


@register_feature(
    "volume.turnover_ratio",
    kind=FeatureKind.LIQUIDITY,
    summary="Traded value over a window, relative to its own longer-run average.",
    defaults={"window": 20, "reference": 120},
    warmup=lambda spec: int(spec.value("reference", 120)) - 1,
)
def _turnover_ratio(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return recent traded value relative to its longer-run level.

    Args:
        context: The bars.
        spec: The specification; ``window`` sets the recent period and
            ``reference`` the comparison period.

    Returns:
        A ratio above one when the instrument is trading more actively than
        usual.

    Value rather than volume - price times quantity - so that a series spanning a
    ten-fold change in price level does not report the early years as illiquid
    purely because the same money bought more shares.
    """
    window = int(spec.value("window"))
    reference = int(spec.value("reference"))
    value = np.nan_to_num(_volume(context) * context.typical_price(), nan=0.0)
    return {"": safe_divide(rolling_mean(value, window), rolling_mean(value, reference))}


@register_feature(
    "volume.spread_ratio",
    kind=FeatureKind.LIQUIDITY,
    summary="Quoted spread relative to its own trailing average.",
    defaults={"window": 20},
    requires=("spread",),
    warmup=lambda spec: int(spec.value("window", 20)) - 1,
)
def _spread_ratio(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the quoted spread relative to its trailing average.

    Args:
        context: The bars, which must carry a ``spread`` auxiliary column.
        spec: The specification; ``window`` sets the lookback.

    Returns:
        A ratio above one when the spread is wider than usual.

    Declared through ``requires`` rather than read defensively, so a pipeline
    built against a context with no spread column fails at *construction* with
    the column named, rather than four minutes into a run.
    """
    window = int(spec.value("window"))
    spread = context.column("spread")
    return {"": safe_divide(spread, rolling_mean(spread, window))}
