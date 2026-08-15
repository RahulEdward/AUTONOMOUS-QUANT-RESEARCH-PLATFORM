"""Intermediate series more than one published indicator is defined on.

Three quantities appear inside several conventions each, and each of them has a
detail at the first bar or at a tie that every implementation must get the same
way or produce different numbers. They live here so that the average true range
and the Keltner channel agree about what a true range is, and so that the
stochastic oscillator and the stochastic RSI agree about what a position within
a range is.

Nothing here is a statistical kernel. The windows, the sums and the extremes all
come from :mod:`aqrp.features.kernels`; what these functions add is the *shape*
of the input the published formula is written in terms of.

**The true range is undefined at the first bar.** Module 011's
:meth:`~aqrp.features.context.FeatureContext.true_range` fills it with the bar's
own range, which is the right choice for a feature: it is defined, it is
correct, and it stops a warm-up bar propagating into every average built on it.
Every published indicator instead has no true range at the first bar, because
the definition names the previous close - so an average true range starts at bar
``n`` and not at bar ``n-1``. Both answers are right for their purpose, and the
difference between them is exactly the kind of convention this module owns.

**Directional movement resolves an equal move to neither direction.** Wilder's
rule is that the larger of the two moves counts and the other is zero; when they
are equal, neither counts. An implementation that resolved a tie to the upside
would produce a positive directional indicator that is biased in a market that
brackets - which is the market the indicator exists to identify.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from aqrp.features.kernels import rolling_max, rolling_min, safe_divide, shift

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from aqrp.features.context import FeatureContext

__all__ = [
    "directional_movement",
    "stochastic_position",
    "true_range",
]


def true_range(context: FeatureContext) -> NDArray[np.float64]:
    """Return the true range with its first bar left undefined.

    Args:
        context: The bars.

    Returns:
        ``max(high - low, |high - close[-1]|, |low - close[-1]|)`` per bar, with
        ``nan`` at the first bar.

    Example:
        >>> import numpy as np
        >>> from aqrp.domain.chunks import BarChunk
        >>> from aqrp.features.context import FeatureContext
        >>> stamps = np.array(["2026-01-01", "2026-01-02"], dtype="datetime64[ns]")
        >>> chunk = BarChunk.from_arrays(
        ...     stamps, [1.0, 2.0], [2.0, 4.0], [1.0, 2.0], [2.0, 3.0], [1.0, 1.0]
        ... )
        >>> true_range(FeatureContext(chunk=chunk)).tolist()
        [nan, 2.0]
    """
    values = np.array(context.true_range(), dtype=np.float64, copy=True)
    if values.size:
        values[0] = np.nan
    return values


def directional_movement(
    context: FeatureContext,
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Return Wilder's positive and negative directional movement.

    Args:
        context: The bars.

    Returns:
        ``(+DM, -DM)``, each ``nan`` at the first bar and zero wherever the move
        in that direction was not the larger one.

    A bar that made a higher high *and* a lower low contributes to whichever
    extension was larger and nothing to the other; a bar whose two extensions
    are equal contributes to neither. An inside bar contributes to neither
    either, which is what makes a long run of them drive the directional index
    toward zero rather than toward a direction.

    Example:
        >>> import numpy as np
        >>> from aqrp.domain.chunks import BarChunk
        >>> from aqrp.features.context import FeatureContext
        >>> stamps = np.array(["2026-01-01", "2026-01-02"], dtype="datetime64[ns]")
        >>> chunk = BarChunk.from_arrays(
        ...     stamps, [1.0, 2.0], [2.0, 4.0], [1.0, 1.5], [2.0, 3.0], [1.0, 1.0]
        ... )
        >>> plus, minus = directional_movement(FeatureContext(chunk=chunk))
        >>> plus.tolist(), minus.tolist()
        ([nan, 2.0], [nan, 0.0])
    """
    chunk = context.chunk
    up = chunk.high - shift(chunk.high, 1)
    down = shift(chunk.low, 1) - chunk.low
    plus = np.where((up > down) & (up > 0.0), up, 0.0)
    minus = np.where((down > up) & (down > 0.0), down, 0.0)
    if plus.size:
        plus[0] = np.nan
        minus[0] = np.nan
    return (plus, minus)


def stochastic_position(
    values: NDArray[np.float64],
    highs: NDArray[np.float64],
    lows: NDArray[np.float64],
    period: int,
) -> NDArray[np.float64]:
    """Return where a series sits in its own trailing range, in ``[0, 100]``.

    Args:
        values: The series being located - a close, or an oscillator's value.
        highs: The series the range's top is taken from.
        lows: The series the range's bottom is taken from.
        period: The lookback the range is measured over.

    Returns:
        ``100 · (value - lowest) / (highest - lowest)``, ``nan`` for the first
        ``period - 1`` bars and wherever the range is flat.

    A flat range yields ``nan`` rather than fifty or a hundred. An instrument
    that did not move over the whole lookback has no position within its range,
    and both of the plausible alternatives are a number a study would read as
    information: fifty says "the middle" and a hundred says "at the high", and
    neither happened.

    Example:
        >>> import numpy as np
        >>> highs = np.array([2.0, 3.0, 4.0])
        >>> lows = np.array([1.0, 1.0, 2.0])
        >>> closes = np.array([1.5, 2.0, 4.0])
        >>> stochastic_position(closes, highs, lows, 3).tolist()
        [nan, nan, 100.0]
    """
    highest = rolling_max(highs, period)
    lowest = rolling_min(lows, period)
    return 100.0 * safe_divide(values - lowest, highest - lowest)
