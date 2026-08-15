"""Trend indicators: the published smoothings, and what is read from them.

Eleven conventions, and every one of them is a *seeding rule and a set of
defaults* wrapped around arithmetic Module 011 already performs. The simple
average is :func:`~aqrp.features.kernels.rolling_mean`; the weighted one is
:func:`~aqrp.features.kernels.rolling_weighted_mean`; the exponential ones are
:func:`~aqrp.features.kernels.ewm_mean` started the way
:mod:`aqrp.indicators.smoothing` says technical analysis starts it. Nothing in
this file computes a mean.

Four points where implementations disagree, settled here and stated so a reader
can check the numbers against whatever they compare them with:

**The exponential average is seeded from a simple mean of the first ``period``
values**, not from the first value. That is Wilder's rule and every reference
implementation's; the alternative is a legitimate feature and is not an EMA.

**A Hull average truncates.** The half-length is ``period // 2`` and the final
smoothing length is ``floor(sqrt(period))``, both floored and both at least one.
Rounding instead changes the output at most lengths, and neither choice is more
correct - what matters is that the platform makes one and says which.

**Aroon's window holds ``period + 1`` bars.** The indicator counts *bars since*
an extreme, so a fourteen-period Aroon looks at fifteen bars: the current one
and the fourteen before it. An implementation using ``period`` bars reports 100
one bar too eagerly.

**A tie in Aroon resolves to the most recent bar.** A fresh high that equals the
previous high is a fresh high, and resolving to the older occurrence would
report the indicator as decaying while the market keeps making the same high.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

import numpy as np

from aqrp.features.kernels import (
    rolling_argmax,
    rolling_argmin,
    rolling_mean,
    rolling_slope,
    rolling_weighted_mean,
    safe_divide,
)
from aqrp.features.spec import FeatureKind
from aqrp.indicators import warmup
from aqrp.indicators.components import directional_movement, true_range
from aqrp.indicators.contract import (
    IndicatorCategory,
    IndicatorDefinition,
    IndicatorOutput,
    StreamingSemantics,
)
from aqrp.indicators.parameters import Constraint, Parameter, ParameterSchema
from aqrp.indicators.registry import register_indicator
from aqrp.indicators.smoothing import exponential_mean, linear_weights, wilder_smoothed
from aqrp.indicators.sources import series_for, source_parameter

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from aqrp.features.context import FeatureContext
    from aqrp.indicators.contract import BoundIndicator, IndicatorValues

__all__: list[str] = []


def _period_schema(default: int, description: str, *, minimum: int = 1) -> ParameterSchema:
    """Return the schema of an indicator taking one period and a source.

    Args:
        default: The published default period.
        description: What the period controls.
        minimum: The shortest period the computation is defined at. One for
            an average, which a single observation satisfies; two for a fitted
            line, which needs two points to have a gradient. Declared here so
            the refusal names the parameter rather than surfacing from a
            kernel four frames down.

    Returns:
        The schema.
    """
    return ParameterSchema(
        parameters=(
            Parameter.integer("period", default, description, minimum=minimum),
            source_parameter(),
        )
    )


def _period_warmup(bound: BoundIndicator) -> int:
    """Return the warm-up of a simple window of the bound period.

    Args:
        bound: The bound indicator.

    Returns:
        ``period - 1``.
    """
    return warmup.simple(bound.integer("period"))


def _sma(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return the simple moving average.

    Args:
        context: The bars, and any column computed alongside them.
        bound: The bound indicator.

    Returns:
        The average, as the primary output.
    """
    return {"": rolling_mean(series_for(context, bound), bound.integer("period"))}


register_indicator(
    IndicatorDefinition(
        name="sma",
        version="1.0.0",
        category=IndicatorCategory.TREND,
        kind=FeatureKind.TREND,
        summary="Simple moving average: the unweighted mean of the last n values.",
        schema=_period_schema(20, "How many observations the mean is taken over."),
        outputs=(
            IndicatorOutput(
                name="sma",
                description="The unweighted mean of the trailing window.",
                warmup=_period_warmup,
            ),
        ),
        compute=_sma,
        formula="SMA(t) = mean(P[t-n+1 .. t])",
        reference="Universal; no implementation disagrees.",
        reuses=("aqrp.features.kernels.rolling_mean",),
        accepts_input=True,
    )
)


def _ema(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return the exponential moving average.

    Args:
        context: The bars, and any column computed alongside them.
        bound: The bound indicator.

    Returns:
        The average, as the primary output.
    """
    return {"": exponential_mean(series_for(context, bound), bound.integer("period"))}


register_indicator(
    IndicatorDefinition(
        name="ema",
        version="1.0.0",
        category=IndicatorCategory.TREND,
        kind=FeatureKind.TREND,
        summary="Exponential moving average, seeded from a simple mean of the first n values.",
        schema=_period_schema(20, "The averaging length; the decay is 2/(n+1)."),
        outputs=(
            IndicatorOutput(
                name="ema",
                description="The exponentially weighted mean.",
                warmup=lambda bound: warmup.exponential(bound.integer("period")),
            ),
        ),
        compute=_ema,
        formula="EMA(t) = a*P(t) + (1-a)*EMA(t-1), a = 2/(n+1), EMA(n-1) = mean(P[0..n-1])",
        reference="Wilder-style seeding; matches every published reference implementation.",
        reuses=("aqrp.features.kernels.ewm_mean", "aqrp.features.kernels.rolling_mean"),
        streaming=StreamingSemantics.CONVERGENT,
        accepts_input=True,
    )
)


def _wma(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return the linearly weighted moving average.

    Args:
        context: The bars, and any column computed alongside them.
        bound: The bound indicator.

    Returns:
        The average, as the primary output.
    """
    period = bound.integer("period")
    return {"": rolling_weighted_mean(series_for(context, bound), linear_weights(period))}


register_indicator(
    IndicatorDefinition(
        name="wma",
        version="1.0.0",
        category=IndicatorCategory.TREND,
        kind=FeatureKind.TREND,
        summary="Linearly weighted moving average: the newest bar carries n times the oldest.",
        schema=_period_schema(20, "How many observations the weighted mean covers."),
        outputs=(
            IndicatorOutput(
                name="wma",
                description="The linearly weighted mean of the trailing window.",
                warmup=_period_warmup,
            ),
        ),
        compute=_wma,
        formula="WMA(t) = sum(i * P[t-n+i]) / sum(1..n), i = 1..n",
        reference="Universal; the weights are 1..n, oldest first.",
        reuses=("aqrp.features.kernels.rolling_weighted_mean",),
        accepts_input=True,
    )
)


def _hull_lengths(period: int) -> tuple[int, int]:
    """Return a Hull average's half-length and final smoothing length.

    Args:
        period: The nominal period.

    Returns:
        ``(period // 2, floor(sqrt(period)))``, each at least one. Truncated
        rather than rounded, and floored to one so that a period of two or three
        produces an average rather than a division by zero.
    """
    return (max(1, period // 2), max(1, int(math.sqrt(period))))


def _hma(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return the Hull moving average.

    Args:
        context: The bars, and any column computed alongside them.
        bound: The bound indicator.

    Returns:
        The average, as the primary output.
    """
    period = bound.integer("period")
    half, root = _hull_lengths(period)
    values = series_for(context, bound)
    raw = 2.0 * rolling_weighted_mean(values, linear_weights(half)) - rolling_weighted_mean(
        values, linear_weights(period)
    )
    return {"": rolling_weighted_mean(raw, linear_weights(root))}


register_indicator(
    IndicatorDefinition(
        name="hma",
        version="1.0.0",
        category=IndicatorCategory.TREND,
        kind=FeatureKind.TREND,
        summary="Hull moving average: a weighted average built to lag far less than its length.",
        schema=_period_schema(20, "The nominal length; the internal lengths derive from it."),
        outputs=(
            IndicatorOutput(
                name="hma",
                description="The Hull average.",
                warmup=lambda bound: warmup.chain(
                    warmup.simple(bound.integer("period")),
                    warmup.simple(_hull_lengths(bound.integer("period"))[1]),
                ),
            ),
        ),
        compute=_hma,
        formula="HMA(n) = WMA(2*WMA(n/2) - WMA(n), floor(sqrt(n)))",
        reference="Alan Hull; the half and root lengths are floored here.",
        reuses=("aqrp.features.kernels.rolling_weighted_mean",),
        accepts_input=True,
    )
)


def _dema(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return the double exponential moving average.

    Args:
        context: The bars, and any column computed alongside them.
        bound: The bound indicator.

    Returns:
        The average, as the primary output.
    """
    period = bound.integer("period")
    first = exponential_mean(series_for(context, bound), period)
    second = exponential_mean(first, period)
    return {"": 2.0 * first - second}


register_indicator(
    IndicatorDefinition(
        name="dema",
        version="1.0.0",
        category=IndicatorCategory.TREND,
        kind=FeatureKind.TREND,
        summary="Double exponential average: an EMA with most of its own lag subtracted out.",
        schema=_period_schema(20, "The averaging length of each exponential stage."),
        outputs=(
            IndicatorOutput(
                name="dema",
                description="The lag-reduced exponential average.",
                warmup=lambda bound: warmup.chain(
                    warmup.exponential(bound.integer("period")),
                    warmup.exponential(bound.integer("period")),
                ),
            ),
        ),
        compute=_dema,
        formula="DEMA = 2*EMA(P) - EMA(EMA(P))",
        reference="Patrick Mulloy, 1994.",
        reuses=("aqrp.features.kernels.ewm_mean", "aqrp.features.kernels.rolling_mean"),
        streaming=StreamingSemantics.CONVERGENT,
        accepts_input=True,
    )
)


def _tema(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return the triple exponential moving average.

    Args:
        context: The bars, and any column computed alongside them.
        bound: The bound indicator.

    Returns:
        The average, as the primary output.
    """
    period = bound.integer("period")
    first = exponential_mean(series_for(context, bound), period)
    second = exponential_mean(first, period)
    third = exponential_mean(second, period)
    return {"": 3.0 * first - 3.0 * second + third}


register_indicator(
    IndicatorDefinition(
        name="tema",
        version="1.0.0",
        category=IndicatorCategory.TREND,
        kind=FeatureKind.TREND,
        summary="Triple exponential average: a further lag reduction over the double form.",
        schema=_period_schema(20, "The averaging length of each exponential stage."),
        outputs=(
            IndicatorOutput(
                name="tema",
                description="The triple-smoothed, lag-reduced average.",
                warmup=lambda bound: 3 * warmup.exponential(bound.integer("period")),
            ),
        ),
        compute=_tema,
        formula="TEMA = 3*EMA - 3*EMA(EMA) + EMA(EMA(EMA))",
        reference="Patrick Mulloy, 1994.",
        reuses=("aqrp.features.kernels.ewm_mean", "aqrp.features.kernels.rolling_mean"),
        streaming=StreamingSemantics.CONVERGENT,
        accepts_input=True,
    )
)


def _macd(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return the moving-average convergence/divergence lines.

    Args:
        context: The bars, and any column computed alongside them.
        bound: The bound indicator.

    Returns:
        The line, its signal and the histogram between them.
    """
    values = series_for(context, bound)
    line = exponential_mean(values, bound.integer("fast")) - exponential_mean(
        values, bound.integer("slow")
    )
    signal = exponential_mean(line, bound.integer("signal"))
    return {"": line, "_signal": signal, "_histogram": line - signal}


def _macd_line_warmup(bound: BoundIndicator) -> int:
    """Return the warm-up of the MACD line itself.

    Args:
        bound: The bound indicator.

    Returns:
        The longer of the two exponential averages' warm-ups: the difference is
        defined as soon as both terms are.
    """
    return warmup.longest(
        warmup.exponential(bound.integer("fast")), warmup.exponential(bound.integer("slow"))
    )


def _macd_signal_warmup(bound: BoundIndicator) -> int:
    """Return the warm-up of the MACD signal line.

    Args:
        bound: The bound indicator.

    Returns:
        The line's warm-up plus the signal average's, because the signal is
        computed *over* the line and its window does not fill until the line has.
    """
    return warmup.chain(_macd_line_warmup(bound), warmup.exponential(bound.integer("signal")))


register_indicator(
    IndicatorDefinition(
        name="macd",
        version="1.0.0",
        category=IndicatorCategory.TREND,
        kind=FeatureKind.TREND,
        summary="Moving-average convergence/divergence: two exponential averages and their signal.",
        schema=ParameterSchema(
            parameters=(
                Parameter.integer("fast", 12, "Length of the fast exponential average."),
                Parameter.integer("slow", 26, "Length of the slow exponential average."),
                Parameter.integer("signal", 9, "Length of the average taken over the line."),
                source_parameter(),
            ),
            constraints=(
                Constraint.ordered(
                    "fast",
                    "slow",
                    reason=(
                        "the fast average must be shorter than the slow one, or the line's "
                        "sign is reversed and every crossover reads backwards"
                    ),
                ),
            ),
        ),
        outputs=(
            IndicatorOutput(
                name="macd",
                description="Fast exponential average less slow.",
                warmup=_macd_line_warmup,
            ),
            IndicatorOutput(
                name="signal",
                description="Exponential average of the line.",
                warmup=_macd_signal_warmup,
                suffix="_signal",
            ),
            IndicatorOutput(
                name="histogram",
                description="The line less its signal.",
                warmup=_macd_signal_warmup,
                suffix="_histogram",
            ),
        ),
        compute=_macd,
        formula="MACD = EMA(fast) - EMA(slow); signal = EMA(MACD, signal); hist = MACD - signal",
        reference="Gerald Appel; the 12/26/9 defaults are his.",
        reuses=("aqrp.features.kernels.ewm_mean", "aqrp.features.kernels.rolling_mean"),
        streaming=StreamingSemantics.CONVERGENT,
        accepts_input=True,
    )
)


def _directional(
    context: FeatureContext, period: int
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Return the positive and negative directional indicators.

    Args:
        context: The bars.
        period: The Wilder smoothing length.

    Returns:
        ``(+DI, -DI)``, each in ``[0, 100]``.

    The one implementation both the directional index and the average
    directional index read, so that the two cannot disagree about what a
    directional indicator is.
    """
    plus_dm, minus_dm = directional_movement(context)
    average_range = wilder_smoothed(true_range(context), period)
    plus = 100.0 * safe_divide(wilder_smoothed(plus_dm, period), average_range)
    minus = 100.0 * safe_divide(wilder_smoothed(minus_dm, period), average_range)
    return (plus, minus)


def _adx(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return the average directional index and its two directional indicators.

    Args:
        context: The bars.
        bound: The bound indicator.

    Returns:
        The index, and the positive and negative directional indicators.
    """
    period = bound.integer("period")
    plus, minus = _directional(context, period)
    index = 100.0 * safe_divide(np.abs(plus - minus), plus + minus)
    return {"": wilder_smoothed(index, period), "_plus_di": plus, "_minus_di": minus}


def _di_warmup(bound: BoundIndicator) -> int:
    """Return the warm-up of a directional indicator.

    Args:
        bound: The bound indicator.

    Returns:
        One bar for the previous close a directional movement needs, plus the
        Wilder average's own.
    """
    return warmup.needs_previous_bar(warmup.wilder(bound.integer("period")))


register_indicator(
    IndicatorDefinition(
        name="adx",
        version="1.0.0",
        category=IndicatorCategory.TREND,
        kind=FeatureKind.TREND,
        summary="Average directional index: how strongly the market is trending, without a sign.",
        schema=ParameterSchema(
            parameters=(
                Parameter.integer(
                    "period",
                    14,
                    "The Wilder smoothing length for both stages.",
                    minimum=2,
                ),
            )
        ),
        outputs=(
            IndicatorOutput(
                name="adx",
                description="Smoothed strength of the trend, in [0, 100], unsigned.",
                warmup=lambda bound: warmup.chain(
                    _di_warmup(bound), warmup.wilder(bound.integer("period"))
                ),
            ),
            IndicatorOutput(
                name="plus_di",
                description="Positive directional indicator: the share of movement that was up.",
                warmup=_di_warmup,
                suffix="_plus_di",
            ),
            IndicatorOutput(
                name="minus_di",
                description="Negative directional indicator: the share that was down.",
                warmup=_di_warmup,
                suffix="_minus_di",
            ),
        ),
        compute=_adx,
        formula=(
            "+DI = 100*wilder(+DM)/wilder(TR); -DI likewise; "
            "DX = 100*|+DI - -DI|/(+DI + -DI); ADX = wilder(DX)"
        ),
        reference="J. Welles Wilder, New Concepts in Technical Trading Systems, 1978.",
        reuses=(
            "aqrp.features.kernels.wilder_mean",
            "aqrp.features.kernels.rolling_mean",
            "aqrp.features.kernels.safe_divide",
            "aqrp.features.context.FeatureContext.true_range",
        ),
        streaming=StreamingSemantics.CONVERGENT,
    )
)


def _aroon(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return the Aroon oscillator and its two halves.

    Args:
        context: The bars.
        bound: The bound indicator.

    Returns:
        The oscillator, and the up and down lines.
    """
    period = bound.integer("period")
    window = period + 1
    chunk = context.chunk
    up = 100.0 * rolling_argmax(chunk.high, window) / period
    down = 100.0 * rolling_argmin(chunk.low, window) / period
    return {"": up - down, "_up": up, "_down": down}


register_indicator(
    IndicatorDefinition(
        name="aroon",
        version="1.0.0",
        category=IndicatorCategory.TREND,
        kind=FeatureKind.TREND,
        summary="Aroon: how recently the window's extremes were set, and the balance between them.",
        schema=ParameterSchema(
            parameters=(
                Parameter.integer(
                    "period",
                    14,
                    "How many bars back the extremes are looked for; the window is one longer.",
                ),
            )
        ),
        outputs=(
            IndicatorOutput(
                name="aroon",
                description="Up less down, in [-100, 100]: positive while highs are the fresher.",
                warmup=lambda bound: warmup.simple(bound.integer("period") + 1),
            ),
            IndicatorOutput(
                name="up",
                description="100 at a fresh high, falling to 0 as the high ages.",
                warmup=lambda bound: warmup.simple(bound.integer("period") + 1),
                suffix="_up",
            ),
            IndicatorOutput(
                name="down",
                description="100 at a fresh low, falling to 0 as the low ages.",
                warmup=lambda bound: warmup.simple(bound.integer("period") + 1),
                suffix="_down",
            ),
        ),
        compute=_aroon,
        formula="up = 100*(n - bars since highest high)/n over n+1 bars; down likewise on lows",
        reference="Tushar Chande, 1995; ties resolve to the most recent bar.",
        reuses=("aqrp.features.kernels.rolling_argmax", "aqrp.features.kernels.rolling_argmin"),
    )
)


def _linear_regression(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return the fitted value of a least-squares line at the current bar.

    Args:
        context: The bars, and any column computed alongside them.
        bound: The bound indicator.

    Returns:
        The fitted value, as the primary output.
    """
    period = bound.integer("period")
    values = series_for(context, bound)
    slope = rolling_slope(values, period)
    return {"": rolling_mean(values, period) + slope * (period - 1) / 2.0}


register_indicator(
    IndicatorDefinition(
        name="linear_regression",
        version="1.0.0",
        category=IndicatorCategory.TREND,
        kind=FeatureKind.TREND,
        summary="Least-squares line fitted to the window, read at its most recent bar.",
        schema=_period_schema(20, "How many observations the line is fitted to.", minimum=2),
        outputs=(
            IndicatorOutput(
                name="linear_regression",
                description="The fitted value at the current bar.",
                warmup=_period_warmup,
            ),
        ),
        compute=_linear_regression,
        formula="fit(t) = mean(window) + slope * (n - 1) / 2",
        reference=(
            "The ordinary least-squares fit evaluated at the window's last bar; "
            "read at the first bar instead it would be the intercept."
        ),
        reuses=("aqrp.features.kernels.rolling_slope", "aqrp.features.kernels.rolling_mean"),
        accepts_input=True,
    )
)


def _linear_regression_slope(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return the gradient of the least-squares line.

    Args:
        context: The bars, and any column computed alongside them.
        bound: The bound indicator.

    Returns:
        The gradient in price per bar, as the primary output.
    """
    return {"": rolling_slope(series_for(context, bound), bound.integer("period"))}


register_indicator(
    IndicatorDefinition(
        name="linear_regression_slope",
        version="1.0.0",
        category=IndicatorCategory.TREND,
        kind=FeatureKind.TREND,
        summary="Gradient of the least-squares line fitted to the window, in units per bar.",
        schema=_period_schema(20, "How many observations the line is fitted to.", minimum=2),
        outputs=(
            IndicatorOutput(
                name="linear_regression_slope",
                description="The fitted gradient, per bar.",
                warmup=_period_warmup,
            ),
        ),
        compute=_linear_regression_slope,
        formula="slope(t) = cov(index, window) / var(index)",
        reference="The ordinary least-squares gradient against the bar index 0..n-1.",
        reuses=("aqrp.features.kernels.rolling_slope",),
        accepts_input=True,
    )
)
