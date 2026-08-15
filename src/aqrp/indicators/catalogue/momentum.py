"""Momentum indicators: the oscillators, and the conventions inside them.

Eight published conventions. Every one of them is a ratio of two rolling
quantities, and every one of those rolling quantities is a Module 011 kernel.
What is fixed here is the part practitioners argue about: which average, seeded
how, over which window, and what the answer is when the denominator vanishes.

**A vanishing denominator is `nan`, never a number.** A window in which the
price never moved has no relative strength, no position within its range and no
deviation from its mean. The three plausible substitutes - 0, 50 and 100 - are
all values a study would read as information, and one of them is the value the
indicator takes at its most extreme. An honest ``nan`` is the only answer that
cannot be mistaken for a signal, and it is what
:func:`~aqrp.features.kernels.safe_divide` produces without anything here
deciding.

**The relative strength index is Wilder's, not a simple average's.** Module 011
ships :func:`momentum.relative_strength <aqrp.features.catalogue.momentum>`,
which is the same ratio with the averaging length as a parameter and no claim
about which is right. RSI is that computation at fourteen periods, on a Wilder
average, seeded from the simple mean of the first fourteen changes. The seeding
is why this does not simply delegate to the feature: the feature seeds from the
first defined change, which is correct for a feature and is not RSI.

**The stochastic oscillator here is the 14/3/3 form.** A raw ``%K`` is
``smooth_k = 1``; the published defaults smooth it over three bars and take a
three-bar signal from that. Both are reachable, the parameters say which is
which, and the warm-up follows the parameters rather than a constant.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from aqrp.features.kernels import (
    rolling_max,
    rolling_mean,
    rolling_mean_deviation,
    rolling_min,
    rolling_sum,
    safe_divide,
    shift,
)
from aqrp.features.spec import FeatureKind
from aqrp.indicators import warmup
from aqrp.indicators.components import stochastic_position
from aqrp.indicators.contract import (
    IndicatorCategory,
    IndicatorDefinition,
    IndicatorOutput,
    StreamingSemantics,
)
from aqrp.indicators.parameters import Constraint, Parameter, ParameterSchema
from aqrp.indicators.registry import register_indicator
from aqrp.indicators.smoothing import wilder_smoothed
from aqrp.indicators.sources import PriceSource, series_for, source_parameter

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from aqrp.features.context import FeatureContext
    from aqrp.indicators.contract import BoundIndicator, IndicatorValues

__all__: list[str] = []


def _ordered(shorter: str, longer: str) -> Constraint:
    """Return the rule that one lookback must be shorter than another.

    Args:
        shorter: The parameter that must be smaller.
        longer: The parameter that must be larger.

    Returns:
        The constraint.
    """
    return Constraint.ordered(
        shorter,
        longer,
        reason=(
            "the lookbacks must increase, or two of the oscillator's three terms "
            "measure the same horizon and its weighting means nothing"
        ),
    )


def _relative_strength(values: NDArray[np.float64], period: int) -> NDArray[np.float64]:
    """Return the relative strength index of a series.

    Args:
        values: The series.
        period: The Wilder averaging length.

    Returns:
        A value in ``[0, 100]``, ``nan`` for the first ``period`` bars and
        wherever the window contained no movement at all.

    The single implementation both the index and its stochastic read.
    """
    change = values - shift(values, 1)
    gains = wilder_smoothed(np.maximum(change, 0.0), period)
    losses = wilder_smoothed(np.maximum(-change, 0.0), period)
    return 100.0 * safe_divide(gains, gains + losses)


def _rsi(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return the relative strength index.

    Args:
        context: The bars, and any column computed alongside them.
        bound: The bound indicator.

    Returns:
        The index, as the primary output.
    """
    return {"": _relative_strength(series_for(context, bound), bound.integer("period"))}


def _rsi_warmup(bound: BoundIndicator) -> int:
    """Return the warm-up of a relative strength index.

    Args:
        bound: The bound indicator.

    Returns:
        One bar for the change the index is computed from, plus the Wilder
        average's own.
    """
    return warmup.needs_previous_bar(warmup.wilder(bound.integer("period")))


register_indicator(
    IndicatorDefinition(
        name="rsi",
        version="1.0.0",
        category=IndicatorCategory.MOMENTUM,
        kind=FeatureKind.MOMENTUM,
        summary="Relative strength index: the share of recent movement that was upward.",
        schema=ParameterSchema(
            parameters=(
                Parameter.integer("period", 14, "The Wilder averaging length."),
                source_parameter(),
            )
        ),
        outputs=(
            IndicatorOutput(
                name="rsi",
                description="The index, in [0, 100]; 50 means up and down moves balanced.",
                warmup=_rsi_warmup,
            ),
        ),
        compute=_rsi,
        formula="RSI = 100 * wilder(gains) / (wilder(gains) + wilder(losses))",
        reference="J. Welles Wilder, New Concepts in Technical Trading Systems, 1978.",
        reuses=(
            "aqrp.features.kernels.wilder_mean",
            "aqrp.features.kernels.rolling_mean",
            "aqrp.features.kernels.shift",
            "aqrp.features.kernels.safe_divide",
        ),
        streaming=StreamingSemantics.CONVERGENT,
        accepts_input=True,
    )
)


def _stochastic_schema(period_default: int, description: str) -> tuple[Parameter, ...]:
    """Return the three smoothing parameters a stochastic oscillator takes.

    Args:
        period_default: The default lookback for the range.
        description: What the lookback controls.

    Returns:
        The parameter declarations.
    """
    return (
        Parameter.integer("period", period_default, description),
        Parameter.integer("smooth_k", 3, "Bars the raw %K is averaged over; 1 leaves it raw."),
        Parameter.integer("smooth_d", 3, "Bars the signal line averages %K over."),
    )


def _stochastic(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return the stochastic oscillator's two lines.

    Args:
        context: The bars.
        bound: The bound indicator.

    Returns:
        ``%K`` and ``%D``.
    """
    chunk = context.chunk
    raw = stochastic_position(chunk.close, chunk.high, chunk.low, bound.integer("period"))
    percent_k = rolling_mean(raw, bound.integer("smooth_k"))
    return {"": percent_k, "_d": rolling_mean(percent_k, bound.integer("smooth_d"))}


def _stochastic_k_warmup(bound: BoundIndicator) -> int:
    """Return the warm-up of a smoothed ``%K``.

    Args:
        bound: The bound indicator.

    Returns:
        The range's own warm-up plus the smoothing's.
    """
    return warmup.chain(
        warmup.simple(bound.integer("period")), warmup.simple(bound.integer("smooth_k"))
    )


def _stochastic_d_warmup(bound: BoundIndicator) -> int:
    """Return the warm-up of a stochastic signal line.

    Args:
        bound: The bound indicator.

    Returns:
        ``%K``'s warm-up plus the signal average's.
    """
    return warmup.chain(_stochastic_k_warmup(bound), warmup.simple(bound.integer("smooth_d")))


register_indicator(
    IndicatorDefinition(
        name="stochastic",
        version="1.0.0",
        category=IndicatorCategory.MOMENTUM,
        kind=FeatureKind.MOMENTUM,
        summary="Stochastic oscillator: where the close sits in its trailing high-low range.",
        schema=ParameterSchema(
            parameters=_stochastic_schema(14, "Bars the high-low range is measured over.")
        ),
        outputs=(
            IndicatorOutput(
                name="percent_k",
                description="Position in the range, in [0, 100], smoothed over smooth_k bars.",
                warmup=_stochastic_k_warmup,
            ),
            IndicatorOutput(
                name="percent_d",
                description="The signal line: a simple average of %K.",
                warmup=_stochastic_d_warmup,
                suffix="_d",
            ),
        ),
        compute=_stochastic,
        formula=(
            "%K = SMA(100*(C - min(L,n))/(max(H,n) - min(L,n)), smooth_k); %D = SMA(%K, smooth_d)"
        ),
        reference="George Lane; the 14/3/3 defaults are the published ones.",
        reuses=(
            "aqrp.features.kernels.rolling_max",
            "aqrp.features.kernels.rolling_min",
            "aqrp.features.kernels.rolling_mean",
            "aqrp.features.kernels.safe_divide",
        ),
    )
)


def _stochastic_rsi(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return the stochastic oscillator of a relative strength index.

    Args:
        context: The bars, and any column computed alongside them.
        bound: The bound indicator.

    Returns:
        ``%K`` and ``%D``, both computed on the index rather than on price.
    """
    index = _relative_strength(series_for(context, bound), bound.integer("rsi_period"))
    period = bound.integer("period")
    raw = stochastic_position(index, index, index, period)
    percent_k = rolling_mean(raw, bound.integer("smooth_k"))
    return {"": percent_k, "_d": rolling_mean(percent_k, bound.integer("smooth_d"))}


def _stochastic_rsi_k_warmup(bound: BoundIndicator) -> int:
    """Return the warm-up of a stochastic RSI's ``%K``.

    Args:
        bound: The bound indicator.

    Returns:
        The index's warm-up, then the range's, then the smoothing's - three
        stages in a chain, each shifting the next along.
    """
    return warmup.chain(
        warmup.needs_previous_bar(warmup.wilder(bound.integer("rsi_period"))),
        warmup.simple(bound.integer("period")),
        warmup.simple(bound.integer("smooth_k")),
    )


register_indicator(
    IndicatorDefinition(
        name="stochastic_rsi",
        version="1.0.0",
        category=IndicatorCategory.MOMENTUM,
        kind=FeatureKind.MOMENTUM,
        summary="Stochastic RSI: where the relative strength index sits in its own range.",
        schema=ParameterSchema(
            parameters=(
                Parameter.integer("rsi_period", 14, "The Wilder length of the underlying index."),
                *_stochastic_schema(14, "Bars the index's own range is measured over."),
                source_parameter(),
            )
        ),
        outputs=(
            IndicatorOutput(
                name="percent_k",
                description="The index's position in its own range, in [0, 100].",
                warmup=_stochastic_rsi_k_warmup,
            ),
            IndicatorOutput(
                name="percent_d",
                description="The signal line: a simple average of %K.",
                warmup=lambda bound: warmup.chain(
                    _stochastic_rsi_k_warmup(bound), warmup.simple(bound.integer("smooth_d"))
                ),
                suffix="_d",
            ),
        ),
        compute=_stochastic_rsi,
        formula="StochRSI = stochastic(RSI(rsi_period), period, smooth_k, smooth_d)",
        reference="Tushar Chande and Stanley Kroll, 1994.",
        reuses=(
            "aqrp.features.kernels.wilder_mean",
            "aqrp.features.kernels.rolling_max",
            "aqrp.features.kernels.rolling_min",
            "aqrp.features.kernels.rolling_mean",
        ),
        streaming=StreamingSemantics.CONVERGENT,
        accepts_input=True,
    )
)


def _roc(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return the rate of change, as a percentage.

    Args:
        context: The bars, and any column computed alongside them.
        bound: The bound indicator.

    Returns:
        The percentage change, as the primary output.
    """
    values = series_for(context, bound)
    previous = shift(values, bound.integer("period"))
    return {"": 100.0 * safe_divide(values - previous, previous)}


register_indicator(
    IndicatorDefinition(
        name="roc",
        version="1.0.0",
        category=IndicatorCategory.MOMENTUM,
        kind=FeatureKind.MOMENTUM,
        summary="Rate of change: the percentage move over a lookback.",
        schema=ParameterSchema(
            parameters=(
                Parameter.integer("period", 10, "How many bars back the comparison is made."),
                source_parameter(),
            )
        ),
        outputs=(
            IndicatorOutput(
                name="roc",
                description="Percentage change over the lookback; zero means unchanged.",
                warmup=lambda bound: warmup.lag(bound.integer("period")),
            ),
        ),
        compute=_roc,
        formula="ROC = 100 * (P(t) / P(t-n) - 1)",
        reference="Published as a percentage; the same quantity as a fraction is a feature.",
        reuses=("aqrp.features.kernels.shift", "aqrp.features.kernels.safe_divide"),
        accepts_input=True,
    )
)


def _momentum(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return the absolute change over a lookback.

    Args:
        context: The bars, and any column computed alongside them.
        bound: The bound indicator.

    Returns:
        The change in price units, as the primary output.
    """
    values = series_for(context, bound)
    return {"": values - shift(values, bound.integer("period"))}


register_indicator(
    IndicatorDefinition(
        name="momentum",
        version="1.0.0",
        category=IndicatorCategory.MOMENTUM,
        kind=FeatureKind.MOMENTUM,
        summary="Momentum: the move over a lookback, in price units rather than as a ratio.",
        schema=ParameterSchema(
            parameters=(
                Parameter.integer("period", 10, "How many bars back the comparison is made."),
                source_parameter(),
            )
        ),
        outputs=(
            IndicatorOutput(
                name="momentum",
                description="Change in price units over the lookback.",
                warmup=lambda bound: warmup.lag(bound.integer("period")),
            ),
        ),
        compute=_momentum,
        formula="MOM = P(t) - P(t-n)",
        reference=(
            "Price units deliberately: momentum and the rate of change differ only in "
            "whether the move is divided by the earlier price, and both names are published."
        ),
        reuses=("aqrp.features.kernels.shift",),
        accepts_input=True,
    )
)


def _williams_r(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return Williams' %R.

    Args:
        context: The bars.
        bound: The bound indicator.

    Returns:
        A value in ``[-100, 0]``, as the primary output.
    """
    period = bound.integer("period")
    chunk = context.chunk
    highest = rolling_max(chunk.high, period)
    lowest = rolling_min(chunk.low, period)
    return {"": -100.0 * safe_divide(highest - chunk.close, highest - lowest)}


register_indicator(
    IndicatorDefinition(
        name="williams_r",
        version="1.0.0",
        category=IndicatorCategory.MOMENTUM,
        kind=FeatureKind.MOMENTUM,
        summary="Williams %R: distance from the window's high, as a negative percentage.",
        schema=ParameterSchema(
            parameters=(
                Parameter.integer("period", 14, "Bars the high-low range is measured over."),
            )
        ),
        outputs=(
            IndicatorOutput(
                name="williams_r",
                description="Zero at the window's high, -100 at its low.",
                warmup=lambda bound: warmup.simple(bound.integer("period")),
            ),
        ),
        compute=_williams_r,
        formula="%R = -100 * (max(H,n) - C) / (max(H,n) - min(L,n))",
        reference=(
            "Larry Williams; the inverted sign is the published one, and is what "
            "distinguishes it from a stochastic %K measuring the same range."
        ),
        reuses=(
            "aqrp.features.kernels.rolling_max",
            "aqrp.features.kernels.rolling_min",
            "aqrp.features.kernels.safe_divide",
        ),
    )
)


#: Lambert's constant. It scales the mean deviation so that roughly seventy to
#: eighty per cent of the index falls within +/-100, which is the range every
#: published interpretation of the indicator is written against. It is not a
#: free parameter: changing it renames the thresholds.
_LAMBERT_CONSTANT = 0.015


def _cci(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return the commodity channel index.

    Args:
        context: The bars, and any column computed alongside them.
        bound: The bound indicator.

    Returns:
        The index, as the primary output.
    """
    period = bound.integer("period")
    values = series_for(context, bound)
    deviation = values - rolling_mean(values, period)
    return {"": safe_divide(deviation, _LAMBERT_CONSTANT * rolling_mean_deviation(values, period))}


register_indicator(
    IndicatorDefinition(
        name="cci",
        version="1.0.0",
        category=IndicatorCategory.MOMENTUM,
        kind=FeatureKind.MOMENTUM,
        summary="Commodity channel index: distance from the mean, in mean deviations.",
        schema=ParameterSchema(
            parameters=(
                Parameter.integer(
                    "period", 20, "Bars the mean and the deviation cover.", minimum=2
                ),
                source_parameter(PriceSource.TYPICAL),
            )
        ),
        outputs=(
            IndicatorOutput(
                name="cci",
                description="Scaled deviation from the mean; +/-100 are the published bands.",
                warmup=lambda bound: warmup.simple(bound.integer("period")),
            ),
        ),
        compute=_cci,
        formula="CCI = (P - SMA(P,n)) / (0.015 * mean(|P - SMA(P,n)|) over the same window)",
        reference=(
            "Donald Lambert, 1980. The denominator is the mean absolute deviation about "
            "the window mean, not the median absolute deviation; the two are different "
            "numbers and both are called a mean deviation somewhere."
        ),
        reuses=(
            "aqrp.features.kernels.rolling_mean",
            "aqrp.features.kernels.rolling_mean_deviation",
            "aqrp.features.kernels.safe_divide",
        ),
        accepts_input=True,
    )
)


def _ultimate_oscillator(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return the ultimate oscillator.

    Args:
        context: The bars.
        bound: The bound indicator.

    Returns:
        A value in ``[0, 100]``, as the primary output.
    """
    chunk = context.chunk
    previous = shift(chunk.close, 1)
    buying = chunk.close - np.minimum(chunk.low, previous)
    span = np.maximum(chunk.high, previous) - np.minimum(chunk.low, previous)
    fast, middle, slow = (
        bound.integer("fast"),
        bound.integer("middle"),
        bound.integer("slow"),
    )
    averages = [
        safe_divide(rolling_sum(buying, length), rolling_sum(span, length))
        for length in (fast, middle, slow)
    ]
    weighted = 4.0 * averages[0] + 2.0 * averages[1] + averages[2]
    return {"": 100.0 * weighted / 7.0}


register_indicator(
    IndicatorDefinition(
        name="ultimate_oscillator",
        version="1.0.0",
        category=IndicatorCategory.MOMENTUM,
        kind=FeatureKind.MOMENTUM,
        summary="Ultimate oscillator: buying pressure over three lookbacks at once.",
        schema=ParameterSchema(
            parameters=(
                Parameter.integer("fast", 7, "The shortest lookback, weighted four."),
                Parameter.integer("middle", 14, "The middle lookback, weighted two."),
                Parameter.integer("slow", 28, "The longest lookback, weighted one."),
            ),
            constraints=(
                _ordered("fast", "middle"),
                _ordered("middle", "slow"),
            ),
        ),
        outputs=(
            IndicatorOutput(
                name="ultimate_oscillator",
                description="Weighted buying pressure, in [0, 100].",
                warmup=lambda bound: warmup.needs_previous_bar(
                    warmup.simple(bound.integer("slow"))
                ),
            ),
        ),
        compute=_ultimate_oscillator,
        formula=(
            "BP = C - min(L, C[-1]); TR = max(H, C[-1]) - min(L, C[-1]); "
            "UO = 100 * (4*sum(BP,f)/sum(TR,f) + 2*sum(BP,m)/sum(TR,m) + sum(BP,s)/sum(TR,s)) / 7"
        ),
        reference=(
            "Larry Williams, 1976. The weights are 4/2/1 and the divisor is their sum, "
            "which is what keeps the result inside [0, 100]."
        ),
        reuses=("aqrp.features.kernels.rolling_sum", "aqrp.features.kernels.shift"),
    )
)
