"""Volatility features: six estimators, and the reason there are six.

Realised volatility from close-to-close returns throws away four fifths of every
bar. The high and the low are the two most informative numbers in an OHLC bar
about how far the price actually travelled, and the range-based estimators are
built to use them - a Parkinson estimator is roughly five times more efficient
than a close-to-close one at the same sample size, which is the difference
between a twenty-bar estimate and a hundred-bar one.

Each has a different blind spot, and that is why all of them are here:

``realised``
    Close-to-close. Sees everything and uses only two prices per bar. The
    baseline, and the only one that needs no assumption about the price process.
``parkinson``
    High-low range. Efficient, and *biased downward* by any gap: it assumes the
    price is observed continuously, so an overnight jump it never saw is
    volatility it never counts.
``garman_klass``
    High, low, open and close. More efficient still, and shares Parkinson's
    blindness to gaps while adding sensitivity to the open-to-close term.
``rogers_satchell``
    High, low, open and close, and the only range estimator that is unbiased in
    the presence of **drift**. The one to use on a trending instrument, where
    Parkinson and Garman-Klass both read the trend as volatility.
``yang_zhang``
    Combines an overnight term, an open-to-close term and Rogers-Satchell.
    Handles drift *and* gaps, at the cost of the most parameters and the longest
    warm-up. The best general answer, and the slowest.
``atr``
    Average true range, in price units rather than as a return. Not a variance
    estimator at all - it is what a stop distance is set from, and it is here
    because that is what most people mean when they say "volatility" out loud.

**Every one except the ATR is returned as a per-bar standard deviation**, not a
variance and not annualised. Annualisation needs a bars-per-year convention that
depends on the instrument's calendar, and a feature that guessed one would
encode a convention no reader could see. Module 017 owns annualisation and takes
it from the session engine.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

import numpy as np

from aqrp.features.kernels import (
    rolling_mean,
    rolling_std,
    safe_divide,
    shift,
    wilder_mean,
)
from aqrp.features.registry import register_feature
from aqrp.features.spec import FeatureKind

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from aqrp.features.context import FeatureContext
    from aqrp.features.registry import FeatureOutput
    from aqrp.features.spec import FeatureSpec

__all__: list[str] = []

#: The constant in Parkinson's estimator: ``1 / (4 ln 2)``.
_PARKINSON: Final[float] = 1.0 / (4.0 * np.log(2.0))

#: The constant in the Garman-Klass open-to-close term: ``2 ln 2 - 1``.
_GARMAN_KLASS: Final[float] = 2.0 * np.log(2.0) - 1.0


def _log_prices(context: FeatureContext) -> tuple[NDArray[np.float64], ...]:
    """Return the four log prices, masked where a price is not positive.

    Args:
        context: The bars.

    Returns:
        Log open, high, low and close. Masked rather than clamped: a
        non-positive price is real on a difference-adjusted futures history, and
        clamping it to a tiny positive number would produce a volatility of
        several hundred rather than an honest ``nan``.
    """
    chunk = context.chunk
    columns = (chunk.open, chunk.high, chunk.low, chunk.close)
    usable = np.ones(len(chunk), dtype=bool)
    for column in columns:
        usable &= column > 0
    return tuple(
        np.where(usable, np.log(np.where(usable, column, 1.0)), np.nan) for column in columns
    )


@register_feature(
    "volatility.realised",
    kind=FeatureKind.VOLATILITY,
    summary="Standard deviation of one-bar log returns over a trailing window.",
    defaults={"window": 20},
    warmup=lambda spec: int(spec.value("window", 20)),
)
def _realised(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the close-to-close realised volatility.

    Args:
        context: The bars.
        spec: The specification; ``window`` sets the lookback.

    Returns:
        A per-bar standard deviation.
    """
    window = int(spec.value("window"))
    _, _, _, log_close = _log_prices(context)
    return {"": rolling_std(log_close - shift(log_close, 1), window)}


@register_feature(
    "volatility.parkinson",
    kind=FeatureKind.VOLATILITY,
    summary="Range-based volatility from the high-low spread; blind to gaps.",
    defaults={"window": 20},
    warmup=lambda spec: int(spec.value("window", 20)) - 1,
)
def _parkinson(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the Parkinson volatility estimate.

    Args:
        context: The bars.
        spec: The specification; ``window`` sets the lookback.

    Returns:
        A per-bar standard deviation.

    About five times more efficient than the close-to-close estimator at the
    same sample size, because it reads the two most informative prices in the
    bar. Its cost is that it assumes continuous observation, so an overnight gap
    is volatility it never sees - which biases it downward on any instrument
    that closes.
    """
    window = int(spec.value("window"))
    _, log_high, log_low, _ = _log_prices(context)
    squared = _PARKINSON * (log_high - log_low) ** 2
    return {"": np.sqrt(rolling_mean(squared, window))}


@register_feature(
    "volatility.garman_klass",
    kind=FeatureKind.VOLATILITY,
    summary="Range-based volatility using all four prices; efficient, biased by drift.",
    defaults={"window": 20},
    warmup=lambda spec: int(spec.value("window", 20)) - 1,
)
def _garman_klass(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the Garman-Klass volatility estimate.

    Args:
        context: The bars.
        spec: The specification; ``window`` sets the lookback.

    Returns:
        A per-bar standard deviation.
    """
    window = int(spec.value("window"))
    log_open, log_high, log_low, log_close = _log_prices(context)
    squared = 0.5 * (log_high - log_low) ** 2 - _GARMAN_KLASS * (log_close - log_open) ** 2
    return {"": np.sqrt(np.maximum(rolling_mean(squared, window), 0.0))}


@register_feature(
    "volatility.rogers_satchell",
    kind=FeatureKind.VOLATILITY,
    summary="Range-based volatility that stays unbiased when the price is trending.",
    defaults={"window": 20},
    warmup=lambda spec: int(spec.value("window", 20)) - 1,
)
def _rogers_satchell(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the Rogers-Satchell volatility estimate.

    Args:
        context: The bars.
        spec: The specification; ``window`` sets the lookback.

    Returns:
        A per-bar standard deviation.

    The only range estimator here that is unbiased in the presence of drift, and
    therefore the one to reach for on a trending instrument - where Parkinson
    and Garman-Klass both read the trend itself as volatility and overstate it,
    sometimes by a factor of two.
    """
    window = int(spec.value("window"))
    log_open, log_high, log_low, log_close = _log_prices(context)
    squared = (log_high - log_close) * (log_high - log_open) + (log_low - log_close) * (
        log_low - log_open
    )
    return {"": np.sqrt(np.maximum(rolling_mean(squared, window), 0.0))}


@register_feature(
    "volatility.yang_zhang",
    kind=FeatureKind.VOLATILITY,
    summary="Drift-independent, gap-aware volatility combining three components.",
    defaults={"window": 20},
    warmup=lambda spec: int(spec.value("window", 20)) + 1,
)
def _yang_zhang(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the Yang-Zhang volatility estimate.

    Args:
        context: The bars.
        spec: The specification; ``window`` sets the lookback.

    Returns:
        A per-bar standard deviation.

    The most complete of the six: an overnight term captures the gap Parkinson
    misses, an open-to-close term captures the session, and a Rogers-Satchell
    term keeps the whole thing unbiased under drift. The weighting constant
    ``k`` is Yang and Zhang's own, chosen to minimise the estimator's variance.
    """
    window = int(spec.value("window"))
    log_open, log_high, log_low, log_close = _log_prices(context)

    overnight = log_open - shift(log_close, 1)
    open_to_close = log_close - log_open
    rogers = (log_high - log_close) * (log_high - log_open) + (log_low - log_close) * (
        log_low - log_open
    )

    overnight_variance = rolling_std(overnight, window) ** 2
    session_variance = rolling_std(open_to_close, window) ** 2
    rogers_variance = rolling_mean(rogers, window)

    weight = 0.34 / (1.34 + (window + 1.0) / (window - 1.0))
    total = overnight_variance + weight * session_variance + (1.0 - weight) * rogers_variance
    return {"": np.sqrt(np.maximum(total, 0.0))}


@register_feature(
    "volatility.true_range",
    kind=FeatureKind.VOLATILITY,
    summary="The bar's range extended by any gap from the previous close, in price units.",
)
def _true_range(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the true range.

    Args:
        context: The bars.
        spec: The specification, which takes no parameters.

    Returns:
        The true range in price units.
    """
    del spec
    return {"": context.true_range()}


@register_feature(
    "volatility.atr",
    unbounded_memory=True,
    kind=FeatureKind.VOLATILITY,
    summary="Average true range: a smoothed true range, in price units.",
    defaults={"window": 14, "wilder": True},
    warmup=lambda spec: int(spec.value("window", 14)),
)
def _atr(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the average true range.

    Args:
        context: The bars.
        spec: The specification; ``window`` sets the smoothing length and
            ``wilder`` selects Wilder's ``1/n`` decay over a simple mean.

    Returns:
        The average true range in price units.

    In price units rather than as a fraction, because the thing it is used for -
    setting a stop distance, sizing a position - is in price units. The
    scale-free counterpart is
    :func:`volatility.normalised_range <_normalised_range>`, and having both
    stops every caller from dividing by a price themselves and disagreeing about
    which one.
    """
    window = int(spec.value("window"))
    true_range = context.true_range()
    smoothed = (
        wilder_mean(true_range, window)
        if bool(spec.value("wilder"))
        else rolling_mean(true_range, window)
    )
    return {"": smoothed}


@register_feature(
    "volatility.normalised_range",
    unbounded_memory=True,
    kind=FeatureKind.VOLATILITY,
    summary="Average true range as a fraction of the close - comparable across instruments.",
    defaults={"window": 14},
    warmup=lambda spec: int(spec.value("window", 14)),
)
def _normalised_range(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the average true range relative to the close.

    Args:
        context: The bars.
        spec: The specification; ``window`` sets the smoothing length.

    Returns:
        A fraction, which is comparable between an instrument priced at 1.08 and
        one priced at 4000 - which the raw average true range is not.
    """
    window = int(spec.value("window"))
    return {"": safe_divide(wilder_mean(context.true_range(), window), context.chunk.close)}


@register_feature(
    "volatility.ratio",
    kind=FeatureKind.VOLATILITY,
    summary="Short-window volatility divided by long-window volatility.",
    defaults={"fast": 10, "slow": 60},
    warmup=lambda spec: int(spec.value("slow", 60)),
)
def _ratio(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the ratio of a fast to a slow realised volatility.

    Args:
        context: The bars.
        spec: The specification; ``fast`` and ``slow`` set the two windows.

    Returns:
        The ratio, above one when volatility is rising.

    Scale-free and regime-sensitive: the level of volatility differs by an order
    of magnitude between instruments and across a decade, and the *ratio* of two
    windows is comparable across both - which is what makes it usable as a
    regime input where the level is not.
    """
    fast = int(spec.value("fast"))
    slow = int(spec.value("slow"))
    _, _, _, log_close = _log_prices(context)
    changes = log_close - shift(log_close, 1)
    return {"": safe_divide(rolling_std(changes, fast), rolling_std(changes, slow))}
