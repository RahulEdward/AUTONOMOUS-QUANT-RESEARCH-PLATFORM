"""Volatility indicators and the three channel families drawn from them.

Seven conventions. Three of them - Bollinger, Keltner and Donchian - are
*channels*, and a channel is one indicator with several outputs rather than
several indicators: an upper band computed separately from its own middle line
would be the same arithmetic written twice, and the second copy is the one that
would be fixed a month later than the first. Every band is reachable by name -
``bollinger_bands.upper``, ``donchian_channels.lower`` - and every one carries
its own metadata and warm-up.

Four conventions are settled here.

**A Bollinger band's dispersion is the population standard deviation**, dividing
by ``n`` rather than by ``n - 1``. That is Bollinger's own definition and every
charting package's, and it is *not* the platform's default elsewhere: Module 011
uses the sample form, because a rolling window is a sample of a longer process
and the population form biases dispersion downward by ``(n-1)/n``. Both are
right for their purpose. A twenty-period band computed the sample way is about
2.5% wider, which is a quarter of a band width and enough to change which bars
touch it, so the parameter is explicit and the default is the published one.

**A Donchian channel includes the current bar.** That is the charting
convention, and it makes the channel a description of the window rather than a
breakout signal: a bar that sets a new high *is* the upper band, so
``close >= upper`` is true by construction rather than informative. A breakout
study wants the channel as it stood before the bar, which is
``transform.lag`` at one period - a composition, not a second indicator.

**Historical volatility states its annualisation.** Module 011 refuses to
annualise at all, because the bars-per-year figure depends on the instrument's
calendar and a feature that guessed one would encode a convention no reader
could see. An indicator may guess, provided it says so: ``periods_per_year``
defaults to 252 - the customary count of equity trading days - and appears in
the metadata, the column name and the cache key.

**The average true range drops the first bar.** See
:mod:`aqrp.indicators.components`: a true range needs a previous close, so a
fourteen-period average true range is defined from bar fourteen rather than bar
thirteen, which is where every reference implementation puts it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from aqrp.features.kernels import (
    rolling_max,
    rolling_mean,
    rolling_min,
    rolling_std,
    safe_divide,
    shift,
)
from aqrp.features.spec import FeatureKind
from aqrp.indicators import warmup
from aqrp.indicators.components import true_range
from aqrp.indicators.contract import (
    IndicatorCategory,
    IndicatorDefinition,
    IndicatorOutput,
    StreamingSemantics,
)
from aqrp.indicators.parameters import Parameter, ParameterSchema
from aqrp.indicators.registry import register_indicator
from aqrp.indicators.smoothing import exponential_mean, wilder_smoothed
from aqrp.indicators.sources import series_for, source_parameter

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from aqrp.features.context import FeatureContext
    from aqrp.indicators.contract import BoundIndicator, IndicatorValues

__all__: list[str] = []

#: The estimator choices a dispersion parameter offers, and what each divides by.
_ESTIMATORS: tuple[str, ...] = ("population", "sample")


def _estimator_parameter(default: str = "population") -> Parameter:
    """Return the declaration of the dispersion-estimator parameter.

    Args:
        default: The published default for the indicator declaring it.

    Returns:
        The parameter declaration.
    """
    return Parameter.text(
        "estimator",
        default,
        "Whether the standard deviation divides by n (population) or n-1 (sample).",
        choices=_ESTIMATORS,
    )


def _dispersion(values: NDArray[np.float64], period: int, estimator: str) -> NDArray[np.float64]:
    """Return a rolling standard deviation under the named estimator.

    Args:
        values: The series.
        period: The window length.
        estimator: ``population`` or ``sample``.

    Returns:
        One value per bar.
    """
    return rolling_std(values, period, sample=estimator == "sample")


def _one_bar(bound: BoundIndicator) -> int:
    """Return the warm-up of a quantity defined from the previous bar alone.

    Args:
        bound: The bound indicator, which nothing about the answer depends on.

    Returns:
        One bar.
    """
    del bound
    return warmup.needs_previous_bar()


def _atr(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return the average true range.

    Args:
        context: The bars.
        bound: The bound indicator.

    Returns:
        The average true range in price units, as the primary output.
    """
    return {"": wilder_smoothed(true_range(context), bound.integer("period"))}


def _atr_warmup(bound: BoundIndicator) -> int:
    """Return the warm-up of an average true range.

    Args:
        bound: The bound indicator.

    Returns:
        One bar for the previous close a true range needs, plus the Wilder
        average's own.
    """
    return warmup.needs_previous_bar(warmup.wilder(bound.integer("period")))


register_indicator(
    IndicatorDefinition(
        name="atr",
        version="1.0.0",
        category=IndicatorCategory.VOLATILITY,
        kind=FeatureKind.VOLATILITY,
        summary="Average true range: Wilder's smoothed true range, in price units.",
        schema=ParameterSchema(
            parameters=(Parameter.integer("period", 14, "The Wilder smoothing length."),)
        ),
        outputs=(
            IndicatorOutput(
                name="atr",
                description="Smoothed true range, in price units.",
                warmup=_atr_warmup,
            ),
        ),
        compute=_atr,
        formula="TR = max(H-L, |H-C[-1]|, |L-C[-1]|); ATR = wilder(TR, n)",
        reference=(
            "J. Welles Wilder, 1978. The first bar has no true range, so a "
            "fourteen-period average is defined from bar fourteen."
        ),
        reuses=(
            "aqrp.features.kernels.wilder_mean",
            "aqrp.features.kernels.rolling_mean",
            "aqrp.features.context.FeatureContext.true_range",
        ),
        streaming=StreamingSemantics.CONVERGENT,
    )
)


def _true_range(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return the true range itself.

    Args:
        context: The bars.
        bound: The bound indicator, which takes no parameters.

    Returns:
        The true range in price units, as the primary output.
    """
    del bound
    return {"": true_range(context)}


register_indicator(
    IndicatorDefinition(
        name="true_range",
        version="1.0.0",
        category=IndicatorCategory.VOLATILITY,
        kind=FeatureKind.VOLATILITY,
        summary="True range: the bar's own range extended by any gap from the previous close.",
        schema=ParameterSchema(),
        outputs=(
            IndicatorOutput(
                name="true_range",
                description="The bar's true range in price units.",
                warmup=_one_bar,
            ),
        ),
        compute=_true_range,
        formula="TR = max(H - L, |H - C[-1]|, |L - C[-1]|)",
        reference=(
            "J. Welles Wilder, 1978. Undefined at the first bar; Module 011's "
            "volatility.true_range feature fills it with the bar's own range instead."
        ),
        reuses=("aqrp.features.context.FeatureContext.true_range",),
    )
)


def _standard_deviation(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return the rolling standard deviation.

    Args:
        context: The bars, and any column computed alongside them.
        bound: The bound indicator.

    Returns:
        The dispersion, as the primary output.
    """
    return {
        "": _dispersion(
            series_for(context, bound), bound.integer("period"), bound.text("estimator")
        )
    }


register_indicator(
    IndicatorDefinition(
        name="standard_deviation",
        version="1.0.0",
        category=IndicatorCategory.VOLATILITY,
        kind=FeatureKind.VOLATILITY,
        summary="Rolling standard deviation, under a stated estimator.",
        schema=ParameterSchema(
            parameters=(
                Parameter.integer("period", 20, "The window length.", minimum=2),
                _estimator_parameter(),
                source_parameter(),
            )
        ),
        outputs=(
            IndicatorOutput(
                name="standard_deviation",
                description="Dispersion of the window, in the source's own units.",
                warmup=lambda bound: warmup.simple(bound.integer("period")),
            ),
        ),
        compute=_standard_deviation,
        formula="sd = sqrt(sum((P - mean)^2) / d), d = n for population and n-1 for sample",
        reference=(
            "The population form is what charting packages draw and what a Bollinger "
            "band is defined on; the sample form is Module 011's default."
        ),
        reuses=("aqrp.features.kernels.rolling_std",),
        accepts_input=True,
    )
)


def _historical_volatility(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return annualised historical volatility.

    Args:
        context: The bars, and any column computed alongside them.
        bound: The bound indicator.

    Returns:
        The annualised dispersion of log returns, as the primary output.
    """
    values = series_for(context, bound)
    previous = shift(values, 1)
    usable = (values > 0.0) & (previous > 0.0)
    ratio = np.where(usable, values / np.where(usable, previous, 1.0), np.nan)
    changes = np.where(usable, np.log(np.where(usable, ratio, 1.0)), np.nan)
    dispersion = _dispersion(changes, bound.integer("period"), bound.text("estimator"))
    return {"": dispersion * np.sqrt(bound.real("periods_per_year"))}


register_indicator(
    IndicatorDefinition(
        name="historical_volatility",
        version="1.0.0",
        category=IndicatorCategory.VOLATILITY,
        kind=FeatureKind.VOLATILITY,
        summary="Annualised standard deviation of log returns, at a stated bars-per-year.",
        schema=ParameterSchema(
            parameters=(
                Parameter.integer("period", 20, "Bars the dispersion is measured over.", minimum=2),
                Parameter.real(
                    "periods_per_year",
                    252.0,
                    "Bars in a year, the figure the annualisation scales by.",
                    minimum=1.0,
                ),
                _estimator_parameter("sample"),
                source_parameter(),
            )
        ),
        outputs=(
            IndicatorOutput(
                name="historical_volatility",
                description="Annualised dispersion; 0.2 means twenty per cent a year.",
                warmup=lambda bound: warmup.needs_previous_bar(
                    warmup.simple(bound.integer("period"))
                ),
            ),
        ),
        compute=_historical_volatility,
        formula="HV = sd(ln(P(t)/P(t-1)), n) * sqrt(periods_per_year)",
        reference=(
            "The annualisation factor is a convention, not a measurement: 252 for daily "
            "equity bars, 365 for crypto, and something else for every intraday series. "
            "It is a parameter so a study states it rather than inheriting it."
        ),
        reuses=("aqrp.features.kernels.rolling_std", "aqrp.features.kernels.shift"),
        accepts_input=True,
    )
)


def _bollinger(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return the Bollinger bands and the two measures read from them.

    Args:
        context: The bars, and any column computed alongside them.
        bound: The bound indicator.

    Returns:
        The middle line, the two bands, the bandwidth and the percent-b.
    """
    values = series_for(context, bound)
    period = bound.integer("period")
    middle = rolling_mean(values, period)
    spread = bound.real("multiplier") * _dispersion(values, period, bound.text("estimator"))
    upper = middle + spread
    lower = middle - spread
    return {
        "": middle,
        "_upper": upper,
        "_lower": lower,
        "_bandwidth": safe_divide(upper - lower, middle),
        "_percent_b": safe_divide(values - lower, upper - lower),
    }


def _band_warmup(bound: BoundIndicator) -> int:
    """Return the warm-up of a Bollinger band and everything derived from it.

    Args:
        bound: The bound indicator.

    Returns:
        The window's own warm-up: the mean and the dispersion fill together.
    """
    return warmup.simple(bound.integer("period"))


register_indicator(
    IndicatorDefinition(
        name="bollinger_bands",
        version="1.0.0",
        category=IndicatorCategory.CHANNEL,
        kind=FeatureKind.VOLATILITY,
        summary="Bollinger bands: a simple average with standard-deviation bands around it.",
        schema=ParameterSchema(
            parameters=(
                Parameter.integer("period", 20, "The averaging and dispersion length.", minimum=2),
                Parameter.real(
                    "multiplier",
                    2.0,
                    "How many standard deviations each band sits from the middle.",
                    minimum=0.0,
                ),
                _estimator_parameter(),
                source_parameter(),
            )
        ),
        outputs=(
            IndicatorOutput(
                name="middle",
                description="The simple moving average the bands are drawn around.",
                warmup=_band_warmup,
            ),
            IndicatorOutput(
                name="upper",
                description="The middle line plus the multiplier's standard deviations.",
                warmup=_band_warmup,
                suffix="_upper",
            ),
            IndicatorOutput(
                name="lower",
                description="The middle line less the multiplier's standard deviations.",
                warmup=_band_warmup,
                suffix="_lower",
            ),
            IndicatorOutput(
                name="bandwidth",
                description="Band separation as a fraction of the middle line.",
                warmup=_band_warmup,
                suffix="_bandwidth",
            ),
            IndicatorOutput(
                name="percent_b",
                description="Where the price sits between the bands; 0 lower, 1 upper.",
                warmup=_band_warmup,
                suffix="_percent_b",
            ),
        ),
        compute=_bollinger,
        formula=(
            "middle = SMA(P,n); upper = middle + k*sd; lower = middle - k*sd; "
            "bandwidth = (upper-lower)/middle; %b = (P-lower)/(upper-lower)"
        ),
        reference=(
            "John Bollinger; 20 periods and two population standard deviations are his "
            "published defaults."
        ),
        reuses=("aqrp.features.kernels.rolling_mean", "aqrp.features.kernels.rolling_std"),
        accepts_input=True,
    )
)


def _keltner(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return the Keltner channel.

    Args:
        context: The bars.
        bound: The bound indicator.

    Returns:
        The middle line and the two bands.
    """
    middle = exponential_mean(context.chunk.close, bound.integer("period"))
    spread = bound.real("multiplier") * wilder_smoothed(
        true_range(context), bound.integer("atr_period")
    )
    return {"": middle, "_upper": middle + spread, "_lower": middle - spread}


def _keltner_middle_warmup(bound: BoundIndicator) -> int:
    """Return the warm-up of a Keltner channel's middle line.

    Args:
        bound: The bound indicator.

    Returns:
        The exponential average's own warm-up. The middle line does not wait for
        the average true range: it is not drawn from it, and declaring the band's
        warm-up here would discard rows the line can fill.
    """
    return warmup.exponential(bound.integer("period"))


def _keltner_band_warmup(bound: BoundIndicator) -> int:
    """Return the warm-up of a Keltner band.

    Args:
        bound: The bound indicator.

    Returns:
        The longer of the middle line's warm-up and the average true range's: a
        band is defined as soon as both of its terms are.
    """
    return warmup.longest(
        _keltner_middle_warmup(bound),
        warmup.needs_previous_bar(warmup.wilder(bound.integer("atr_period"))),
    )


register_indicator(
    IndicatorDefinition(
        name="keltner_channels",
        version="1.0.0",
        category=IndicatorCategory.CHANNEL,
        kind=FeatureKind.VOLATILITY,
        summary="Keltner channel: an exponential average with average-true-range bands.",
        schema=ParameterSchema(
            parameters=(
                Parameter.integer("period", 20, "Length of the exponential middle line."),
                Parameter.integer("atr_period", 10, "Length of the average true range."),
                Parameter.real(
                    "multiplier",
                    2.0,
                    "How many average true ranges each band sits from the middle.",
                    minimum=0.0,
                ),
            )
        ),
        outputs=(
            IndicatorOutput(
                name="middle",
                description="The exponential average the channel is drawn around.",
                warmup=_keltner_middle_warmup,
            ),
            IndicatorOutput(
                name="upper",
                description="The middle line plus the multiplier's average true ranges.",
                warmup=_keltner_band_warmup,
                suffix="_upper",
            ),
            IndicatorOutput(
                name="lower",
                description="The middle line less the multiplier's average true ranges.",
                warmup=_keltner_band_warmup,
                suffix="_lower",
            ),
        ),
        compute=_keltner,
        formula="middle = EMA(C,n); upper = middle + m*ATR(a); lower = middle - m*ATR(a)",
        reference=(
            "The Linda Raschke revision of Chester Keltner's original, which used a "
            "simple average of the typical price and the bar range; the average-true-range "
            "form is the one every modern package draws."
        ),
        reuses=(
            "aqrp.features.kernels.ewm_mean",
            "aqrp.features.kernels.wilder_mean",
            "aqrp.features.kernels.rolling_mean",
            "aqrp.features.context.FeatureContext.true_range",
        ),
        streaming=StreamingSemantics.CONVERGENT,
    )
)


def _donchian(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return the Donchian channel.

    Args:
        context: The bars.
        bound: The bound indicator.

    Returns:
        The mid-line and the two extremes.
    """
    period = bound.integer("period")
    upper = rolling_max(context.chunk.high, period)
    lower = rolling_min(context.chunk.low, period)
    return {"": (upper + lower) / 2.0, "_upper": upper, "_lower": lower}


register_indicator(
    IndicatorDefinition(
        name="donchian_channels",
        version="1.0.0",
        category=IndicatorCategory.CHANNEL,
        kind=FeatureKind.RANGE,
        summary="Donchian channel: the highest high and lowest low of the window, and their mid.",
        schema=ParameterSchema(
            parameters=(Parameter.integer("period", 20, "Bars the extremes are taken over."),)
        ),
        outputs=(
            IndicatorOutput(
                name="middle",
                description="The mid-point between the two extremes.",
                warmup=lambda bound: warmup.simple(bound.integer("period")),
            ),
            IndicatorOutput(
                name="upper",
                description="The highest high of the window, this bar included.",
                warmup=lambda bound: warmup.simple(bound.integer("period")),
                suffix="_upper",
            ),
            IndicatorOutput(
                name="lower",
                description="The lowest low of the window, this bar included.",
                warmup=lambda bound: warmup.simple(bound.integer("period")),
                suffix="_lower",
            ),
        ),
        compute=_donchian,
        formula="upper = max(H, n); lower = min(L, n); middle = (upper + lower) / 2",
        reference=(
            "Richard Donchian. The current bar is inside the window, which is the "
            "charting convention; a breakout rule wants the channel lagged one bar, "
            "which transform.lag composes."
        ),
        reuses=("aqrp.features.kernels.rolling_max", "aqrp.features.kernels.rolling_min"),
    )
)
