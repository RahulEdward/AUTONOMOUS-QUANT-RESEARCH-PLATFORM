"""Momentum features: how fast, how persistently, and in which direction.

Momentum is the family with the most published conventions and the fewest
defensible ones, so the rule stated in
`ADR-0014 <../../../../docs/adr/0014-features-before-indicators.md>`_ is applied
strictly here: what is registered is the *computation* with its window as a
parameter, and no claim is made that any particular window is standard. A
fourteen-period relative-strength computation is a feature; RSI(14) - with its
Wilder average, its published reference values and its overbought threshold - is
Module 012's indicator, and it will bind to
:func:`momentum.relative_strength <_relative_strength>` rather than
reimplement it.

Four distinct measurements, often confused:

*Rate of change* is where the price is now relative to where it was.
*Relative strength* is how the up-moves compare with the down-moves.
*Acceleration* is whether the rate of change is itself increasing.
*Streaks* are how many bars the direction has persisted, which is a different
question from all three and the one that behaves most differently across
instruments.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from aqrp.features.kernels import (
    rolling_mean,
    rolling_sum,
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


@register_feature(
    "momentum.rate_of_change",
    kind=FeatureKind.MOMENTUM,
    summary="Proportional change in the close over a lookback.",
    defaults={"window": 10},
    warmup=lambda spec: int(spec.value("window", 10)),
)
def _rate_of_change(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the proportional change over a lookback.

    Args:
        context: The bars.
        spec: The specification; ``window`` sets the lookback.

    Returns:
        ``P_t / P_{t-n} - 1``.
    """
    window = int(spec.value("window"))
    close = context.chunk.close
    previous = shift(close, window)
    return {"": safe_divide(close - previous, previous)}


@register_feature(
    "momentum.relative_strength",
    unbounded_memory=True,
    kind=FeatureKind.MOMENTUM,
    summary="Share of a window's total movement that was upward, in [0, 100].",
    defaults={"window": 14, "wilder": True},
    warmup=lambda spec: int(spec.value("window", 14)),
)
def _relative_strength(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the relative-strength measure of a window.

    Args:
        context: The bars.
        spec: The specification; ``window`` sets the averaging length and
            ``wilder`` selects Wilder's ``1/n`` decay over a simple mean.

    Returns:
        A value in ``[0, 100]``: 50 means the up-moves and down-moves were equal
        in total size, and 100 means the window contained no down-move.

    The computation, not the convention. Module 012 binds the fourteen-period
    Wilder parameterisation to the name RSI and proves it against reference
    values; this makes no claim about which window is right, and takes it as a
    parameter for exactly that reason.
    """
    window = int(spec.value("window"))
    smooth = wilder_mean if bool(spec.value("wilder")) else rolling_mean
    # The first bar has no previous close and therefore no move in either
    # direction. Zero rather than nan: a nan would be the recursion's seed and
    # would carry through the whole column.
    change = np.nan_to_num(context.chunk.close - shift(context.chunk.close, 1), nan=0.0)
    gains = smooth(np.maximum(change, 0.0), window)
    losses = smooth(np.maximum(-change, 0.0), window)
    total = gains + losses
    return {"": 100.0 * safe_divide(gains, total)}


@register_feature(
    "momentum.acceleration",
    kind=FeatureKind.MOMENTUM,
    summary="Change in the rate of change - the second difference of the price.",
    defaults={"window": 10},
    warmup=lambda spec: 2 * int(spec.value("window", 10)),
)
def _acceleration(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the change in the rate of change.

    Args:
        context: The bars.
        spec: The specification; ``window`` sets both lookbacks.

    Returns:
        The current rate of change less the rate of change one window ago.

    A trend that is still rising and a trend that is levelling off have the same
    momentum and opposite accelerations, which is the distinction this feature
    exists to make and the one a single rate of change cannot.
    """
    window = int(spec.value("window"))
    close = context.chunk.close
    previous = shift(close, window)
    rate = safe_divide(close - previous, previous)
    return {"": rate - shift(rate, window)}


@register_feature(
    "momentum.streak",
    kind=FeatureKind.MOMENTUM,
    summary="Consecutive bars in one direction, positive up and negative down.",
)
def _streak(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the length of the current directional run.

    Args:
        context: The bars.
        spec: The specification, which takes no parameters.

    Returns:
        A signed count: ``+3`` after three consecutive higher closes, ``-2``
        after two lower ones, ``0`` on an unchanged close.

    Computed by segmenting on sign changes rather than by iterating: the run
    length within a segment is the row index less the index at which the segment
    began, and the segment starts are a cumulative maximum. Linear, vectorised,
    and the same answer a loop would give.
    """
    del spec
    close = context.chunk.close
    direction = np.sign(close - shift(close, 1))
    direction = np.where(np.isfinite(direction), direction, 0.0)
    return {"": _run_lengths(direction)}


def _run_lengths(direction: NDArray[np.float64]) -> NDArray[np.float64]:
    """Return the signed length of the run each bar belongs to.

    Args:
        direction: One of ``-1``, ``0`` or ``1`` per bar.

    Returns:
        The run length, signed by direction. A zero direction resets the run,
        because an unchanged close ends both an up-run and a down-run.
    """
    count = direction.shape[0]
    if count == 0:
        return np.zeros(0, dtype=np.float64)
    index = np.arange(count)
    changed = np.empty(count, dtype=bool)
    changed[0] = True
    changed[1:] = direction[1:] != direction[:-1]
    starts = np.maximum.accumulate(np.where(changed, index, 0))
    return direction * (index - starts + 1).astype(np.float64)


@register_feature(
    "momentum.up_share",
    kind=FeatureKind.MOMENTUM,
    summary="Share of the last n bars that closed higher than they opened.",
    defaults={"window": 20},
    warmup=lambda spec: int(spec.value("window", 20)) - 1,
)
def _up_share(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the fraction of a window's bars that closed up.

    Args:
        context: The bars.
        spec: The specification; ``window`` sets the lookback.

    Returns:
        A value in ``[0, 1]``.

    Counts *bars* rather than movement, which makes it insensitive to the single
    outsized move that dominates every magnitude-weighted momentum measure. A
    window with nineteen small down-bars and one enormous up-bar has a high rate
    of change and a low up-share, and the disagreement is information.
    """
    window = int(spec.value("window"))
    chunk = context.chunk
    up = (chunk.close > chunk.open).astype(np.float64)
    return {"": rolling_sum(up, window) / window}
