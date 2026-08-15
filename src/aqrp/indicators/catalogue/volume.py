"""Volume indicators: the running totals, and the ones that are ratios.

Six conventions, and they split into two kinds with very different properties.

**Two are running totals from the start of the series.** On-balance volume and
the accumulation/distribution line accumulate from wherever the data begins, so
their *level* is arbitrary and only their changes carry information. Both are
declared :attr:`~aqrp.indicators.contract.StreamingSemantics.ANCHORED` for that
reason: a chunked build reproduces the shape and not the level, and calling that
"convergent" would be a claim about an error that does not shrink.

**One is anchored to the session.** A volume-weighted average price is a session
measure - it is what an execution desk is benchmarked against for *that day* -
so it resets at each local calendar date, reckoned in the context's own
timezone. A rolling-window VWAP is a different quantity and already exists as
Module 011's ``volume.vwap_distance`` feature; it is not duplicated here.

**Zero volume is unreported, not "nothing traded".** Module 011's volume family
makes that judgement and it is followed rather than re-litigated: a venue that
reports no volume writes zero, a bar in which nothing traded is usually absent
rather than present with a zero, and a ratio whose denominator is a genuine zero
is undefined anyway. The three cases collapse to one honest ``nan``.

The exception is the two running totals, where a zero contributes zero and a
``nan`` would poison every later bar. :func:`~aqrp.features.kernels.cumulative_sum`
treats a non-finite contribution as nothing for exactly that reason, which is the
same choice :func:`~aqrp.features.kernels.rolling_sum` makes inside a window.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from aqrp.features.kernels import (
    cumulative_sum,
    rolling_mean,
    rolling_sum,
    safe_divide,
    shift,
)
from aqrp.features.spec import FeatureKind
from aqrp.indicators import warmup
from aqrp.indicators.contract import (
    IndicatorCategory,
    IndicatorDefinition,
    IndicatorOutput,
    StreamingSemantics,
)
from aqrp.indicators.parameters import Parameter, ParameterSchema
from aqrp.indicators.registry import register_indicator
from aqrp.sessions.metadata import local_dates

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from aqrp.features.context import FeatureContext
    from aqrp.indicators.contract import BoundIndicator, IndicatorValues

__all__: list[str] = []


def _reported_volume(context: FeatureContext) -> NDArray[np.float64]:
    """Return the volume column, with unreported bars as ``nan``.

    Args:
        context: The bars.

    Returns:
        The volume, with zeros converted to ``nan``. The same judgement Module
        011's volume family makes, applied here so that the two cannot disagree
        about what an unreported bar is.
    """
    volume = context.chunk.volume
    return np.where(volume > 0.0, volume, np.nan)


def _obv(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return on-balance volume.

    Args:
        context: The bars.
        bound: The bound indicator, which takes no parameters.

    Returns:
        The running signed volume total, as the primary output.
    """
    del bound
    volume = context.chunk.volume
    direction = np.sign(context.chunk.close - shift(context.chunk.close, 1))
    signed = volume * np.where(np.isfinite(direction), direction, 0.0)
    if signed.size:
        signed = signed.copy()
        signed[0] = volume[0]
    return {"": cumulative_sum(signed)}


register_indicator(
    IndicatorDefinition(
        name="obv",
        version="1.0.0",
        category=IndicatorCategory.VOLUME,
        kind=FeatureKind.VOLUME,
        summary="On-balance volume: a running total of volume signed by the bar's direction.",
        schema=ParameterSchema(),
        outputs=(
            IndicatorOutput(
                name="obv",
                description="The running total; only its changes are comparable.",
                warmup=warmup.immediate,
            ),
        ),
        compute=_obv,
        formula="OBV(0) = V(0); OBV(t) = OBV(t-1) + sign(C(t) - C(t-1)) * V(t)",
        reference=(
            "Joseph Granville, 1963. Seeded with the first bar's volume, which is the "
            "reference implementations' convention; an unchanged close contributes zero."
        ),
        reuses=("aqrp.features.kernels.cumulative_sum", "aqrp.features.kernels.shift"),
        streaming=StreamingSemantics.ANCHORED,
    )
)


def _accumulation_distribution(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return the accumulation/distribution line.

    Args:
        context: The bars.
        bound: The bound indicator, which takes no parameters.

    Returns:
        The running total of money-flow volume, as the primary output.
    """
    del bound
    chunk = context.chunk
    span = chunk.high - chunk.low
    multiplier = safe_divide((chunk.close - chunk.low) - (chunk.high - chunk.close), span)
    return {"": cumulative_sum(multiplier * chunk.volume)}


register_indicator(
    IndicatorDefinition(
        name="accumulation_distribution",
        version="1.0.0",
        category=IndicatorCategory.VOLUME,
        kind=FeatureKind.VOLUME,
        summary="Accumulation/distribution: volume weighted by where the bar closed in its range.",
        schema=ParameterSchema(),
        outputs=(
            IndicatorOutput(
                name="accumulation_distribution",
                description="The running total; only its changes are comparable.",
                warmup=warmup.immediate,
            ),
        ),
        compute=_accumulation_distribution,
        formula="AD(t) = AD(t-1) + V(t) * ((C-L) - (H-C)) / (H-L)",
        reference=(
            "Marc Chaikin. A bar with no range contributes nothing rather than its whole "
            "volume: the multiplier is undefined there, and both +1 and -1 are readings "
            "the bar does not support."
        ),
        reuses=("aqrp.features.kernels.cumulative_sum", "aqrp.features.kernels.safe_divide"),
        streaming=StreamingSemantics.ANCHORED,
    )
)


def _vwap(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return the session-anchored volume-weighted average price.

    Args:
        context: The bars.
        bound: The bound indicator, which takes no parameters.

    Returns:
        The running volume-weighted average within each local calendar date.
    """
    del bound
    chunk = context.chunk
    rows = len(chunk)
    typical = context.typical_price()
    volume = np.where(np.isfinite(chunk.volume), chunk.volume, 0.0)

    # Prefixed with a zero so that a session's total is one subtraction whatever
    # the session is: `total[t + 1] - total[start]`. Without the prefix the first
    # session would need its own branch, and the branch is where the off-by-one
    # would live.
    traded = np.concatenate(([0.0], cumulative_sum(typical * volume)))
    quantity = np.concatenate(([0.0], cumulative_sum(volume)))

    starts = _session_starts(local_dates(chunk.timestamps, context.timezone))
    current = np.arange(1, rows + 1, dtype=np.intp)
    return {"": safe_divide(traded[current] - traded[starts], quantity[current] - quantity[starts])}


def _session_starts(dates: NDArray[np.datetime64]) -> NDArray[np.intp]:
    """Return, for each bar, the index of the first bar of its own session.

    Args:
        dates: One local calendar date per bar.

    Returns:
        One index per bar. Computed by a cumulative maximum over the positions
        where the date changed, which is linear and needs no loop over sessions -
        a twenty-year minute series has seven million bars and five thousand
        sessions, and iterating the sessions would still touch every bar.
    """
    rows = dates.shape[0]
    changed = np.empty(rows, dtype=bool)
    if rows:
        changed[0] = True
        changed[1:] = dates[1:] != dates[:-1]
    return np.maximum.accumulate(np.where(changed, np.arange(rows), 0)).astype(np.intp)


register_indicator(
    IndicatorDefinition(
        name="vwap",
        version="1.0.0",
        category=IndicatorCategory.VOLUME,
        kind=FeatureKind.VOLUME,
        summary="Volume-weighted average price, accumulated from the start of each session.",
        schema=ParameterSchema(),
        outputs=(
            IndicatorOutput(
                name="vwap",
                description="Traded value divided by traded quantity, since the session opened.",
                warmup=warmup.immediate,
            ),
        ),
        compute=_vwap,
        formula="VWAP(t) = sum(typical * V) / sum(V), both accumulated since the session opened",
        reference=(
            "The session is the local calendar date in the context's own timezone, so a "
            "study that means an exchange session sets the timezone or resamples first. "
            "A rolling-window VWAP is a different quantity and is Module 011's "
            "volume.vwap_distance feature."
        ),
        reuses=(
            "aqrp.features.kernels.cumulative_sum",
            "aqrp.features.kernels.safe_divide",
            "aqrp.sessions.metadata.local_dates",
            "aqrp.features.context.FeatureContext.typical_price",
        ),
        streaming=StreamingSemantics.ANCHORED,
    )
)


def _volume_sma(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return the simple moving average of volume.

    Args:
        context: The bars.
        bound: The bound indicator.

    Returns:
        The average volume, as the primary output.
    """
    return {"": rolling_mean(_reported_volume(context), bound.integer("period"))}


register_indicator(
    IndicatorDefinition(
        name="volume_sma",
        version="1.0.0",
        category=IndicatorCategory.VOLUME,
        kind=FeatureKind.VOLUME,
        summary="Simple moving average of volume: what a normal bar trades.",
        schema=ParameterSchema(
            parameters=(Parameter.integer("period", 20, "Bars the average covers."),)
        ),
        outputs=(
            IndicatorOutput(
                name="volume_sma",
                description="Average volume over the window, in the vendor's own units.",
                warmup=lambda bound: warmup.simple(bound.integer("period")),
            ),
        ),
        compute=_volume_sma,
        formula="mean(V[t-n+1 .. t])",
        reference="Universal. Unreported (zero) volume is nan and excludes the whole window.",
        reuses=("aqrp.features.kernels.rolling_mean",),
    )
)


def _volume_ratio(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return volume relative to its own trailing average.

    Args:
        context: The bars.
        bound: The bound indicator.

    Returns:
        The ratio, as the primary output.
    """
    volume = _reported_volume(context)
    return {"": safe_divide(volume, rolling_mean(volume, bound.integer("period")))}


register_indicator(
    IndicatorDefinition(
        name="volume_ratio",
        version="1.0.0",
        category=IndicatorCategory.VOLUME,
        kind=FeatureKind.VOLUME,
        summary="Volume divided by its own trailing average: two means twice the usual.",
        schema=ParameterSchema(
            parameters=(Parameter.integer("period", 20, "Bars the average covers."),)
        ),
        outputs=(
            IndicatorOutput(
                name="volume_ratio",
                description="Volume as a multiple of its trailing average.",
                warmup=lambda bound: warmup.simple(bound.integer("period")),
            ),
        ),
        compute=_volume_ratio,
        formula="V(t) / mean(V[t-n+1 .. t])",
        reference=(
            "A ratio rather than a level, because a tick-volume feed and a share-volume "
            "feed are not comparable and their ratios are."
        ),
        reuses=("aqrp.features.kernels.rolling_mean", "aqrp.features.kernels.safe_divide"),
    )
)


def _money_flow_index(context: FeatureContext, bound: BoundIndicator) -> IndicatorValues:
    """Return the money flow index.

    Args:
        context: The bars.
        bound: The bound indicator.

    Returns:
        A value in ``[0, 100]``, as the primary output.
    """
    period = bound.integer("period")
    typical = context.typical_price()
    flow = typical * context.chunk.volume
    change = typical - shift(typical, 1)
    positive = np.where(change > 0.0, flow, 0.0)
    negative = np.where(change < 0.0, flow, 0.0)
    if positive.size:
        positive[0] = np.nan
        negative[0] = np.nan
    inflow = rolling_sum(positive, period)
    outflow = rolling_sum(negative, period)
    return {"": 100.0 * safe_divide(inflow, inflow + outflow)}


register_indicator(
    IndicatorDefinition(
        name="money_flow_index",
        version="1.0.0",
        category=IndicatorCategory.VOLUME,
        kind=FeatureKind.VOLUME,
        summary="Money flow index: a relative strength index weighted by traded value.",
        schema=ParameterSchema(
            parameters=(Parameter.integer("period", 14, "Bars the flows are summed over."),)
        ),
        outputs=(
            IndicatorOutput(
                name="money_flow_index",
                description="Share of the window's traded value that moved the price up.",
                warmup=lambda bound: warmup.needs_previous_bar(
                    warmup.simple(bound.integer("period"))
                ),
            ),
        ),
        compute=_money_flow_index,
        formula=(
            "flow = typical * V; MFI = 100 * sum(flow where typical rose) / "
            "sum(flow where typical rose or fell)"
        ),
        reference=(
            "Gene Quong and Avrum Soudack. A bar whose typical price was unchanged "
            "counts as neither inflow nor outflow, which is the published rule and "
            "is what makes a flat market read as 50 rather than as an extreme."
        ),
        reuses=(
            "aqrp.features.kernels.rolling_sum",
            "aqrp.features.kernels.shift",
            "aqrp.features.kernels.safe_divide",
            "aqrp.features.context.FeatureContext.typical_price",
        ),
    )
)
