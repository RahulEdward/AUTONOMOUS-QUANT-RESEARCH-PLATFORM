"""How a recursive average is *started* - the one thing Module 011 leaves open.

An exponential average is a first-order recurrence, and a recurrence needs a
seed. The recursion itself belongs to Module 011:
:func:`~aqrp.features.kernels.ewm_mean` and
:func:`~aqrp.features.kernels.wilder_mean` implement it once, as a blocked
closed form, and nothing here reimplements a line of it. What is *not* settled
there is where the recursion begins, and that is a convention rather than a
computation - which makes it this module's, under
`ADR-0014 <../../../docs/adr/0014-features-before-indicators.md>`_.

**The two answers, and why they differ.**

Module 011's kernels seed from the **first finite observation**, which is what
``pandas`` does with ``ewm(adjust=False)``. It is the right default for a
feature: it needs no minimum history, it produces a value at every bar, and it
makes no claim about which window is standard.

Every published technical indicator seeds from the **simple mean of the first
``period`` observations**. Wilder's own 1978 formulation of the relative
strength index says so explicitly, and every reference implementation of RSI,
ATR, ADX, MACD and the Keltner channels follows it. Under that convention the
average has a finite, stated warm-up - ``period - 1`` - and matches published
values bar for bar.

The two disagree, materially and for a long time. With a fourteen-period Wilder
decay the seed still carries about ``(13/14)^n`` of the answer, which is a
quarter of it after fifty bars and a tenth after a hundred. An RSI seeded either
way is a plausible-looking oscillator; only one of them is RSI.

So this module holds exactly one idea::

    seeded = sma_seed(true_range, 14)  # everything before the seed becomes nan
    average = wilder_mean(seeded, 14)  # Module 011's recursion, unchanged

:func:`sma_seed` replaces the first ``period`` observations with a single value -
their mean - at the position of the last of them, and leaves everything after
untouched. Module 011's recursion starts at the first finite observation and
seeds itself from it, so feeding it that series *is* the published convention,
expressed without a second recursion existing anywhere.

**A leading gap is respected rather than skipped.** A true range is undefined at
the first bar, a directional movement at the first two. Marking those ``nan``
and letting the seed form over the first ``period`` *defined* observations is
what makes an average true range start at bar fourteen rather than bar thirteen,
which is where every reference implementation starts it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from aqrp.core.errors import ValidationError
from aqrp.features.kernels import ewm_mean, rolling_mean, wilder_mean

if TYPE_CHECKING:
    from numpy.typing import NDArray

__all__ = [
    "exponential_mean",
    "linear_weights",
    "sma_seed",
    "wilder_smoothed",
]


def sma_seed(values: NDArray[np.float64], period: int) -> NDArray[np.float64]:
    """Return a series prepared for a recursion seeded from a simple mean.

    Args:
        values: The series to smooth.
        period: How many observations the seed averages.

    Returns:
        A copy in which every position before the seed is ``nan``, the seed
        position holds the mean of the first ``period`` defined observations,
        and every later position holds the original value. All ``nan`` when the
        series never accumulates ``period`` defined observations - an average
        that has not started is not a partial average.

    Raises:
        ValidationError: If the period is not positive.

    The seed lands at the last of the observations it averages, not the first.
    That is what makes the warm-up exactly ``period - 1`` and what makes the
    result agree with a published reference bar for bar; seeding at the first
    would report an average of future observations at a bar that could not have
    known them.

    Example:
        >>> import numpy as np
        >>> sma_seed(np.array([1.0, 2.0, 3.0, 10.0]), 3).tolist()
        [nan, nan, 2.0, 10.0]
    """
    if period < 1:
        message = "a seeding period must be positive"
        raise ValidationError(message, context={"period": period})

    means = rolling_mean(values, period)
    seeded = np.full(values.shape[0], np.nan, dtype=np.float64)
    defined = np.flatnonzero(np.isfinite(means))
    if not defined.size:
        return seeded
    start = int(defined[0])
    seeded[start] = means[start]
    seeded[start + 1 :] = values[start + 1 :]
    return seeded


def exponential_mean(values: NDArray[np.float64], period: int) -> NDArray[np.float64]:
    """Return the exponential moving average as technical analysis defines it.

    Args:
        values: The series to smooth.
        period: The averaging length, from which the decay is ``2 / (period + 1)``.

    Returns:
        One value per bar, ``nan`` for the first ``period - 1``.

    Raises:
        ValidationError: If the period is not positive.

    The recursion is :func:`aqrp.features.kernels.ewm_mean`; what this adds is
    the seed. Passing a raw series to that kernel gives the ``adjust=False``
    exponential average, which is a legitimate *feature* and is not the EMA a
    chart draws.

    Example:
        >>> import numpy as np
        >>> [round(float(x), 4) for x in exponential_mean(np.arange(1.0, 6.0), 3)]
        [nan, nan, 2.0, 3.0, 4.0]
    """
    if period < 1:
        message = "an exponential period must be positive"
        raise ValidationError(message, context={"period": period})
    return ewm_mean(sma_seed(values, period), float(period))


def wilder_smoothed(values: NDArray[np.float64], period: int) -> NDArray[np.float64]:
    """Return a Wilder-smoothed average as technical analysis defines it.

    Args:
        values: The series to smooth.
        period: The averaging length, from which the decay is ``1 / period``.

    Returns:
        One value per bar, ``nan`` for the first ``period - 1`` *defined*
        observations' worth of bars.

    Raises:
        ValidationError: If the period is not positive.

    Wilder's smoothing is an exponential average with decay ``1/n`` rather than
    ``2/(n+1)``, which makes it equivalent to a ``2n-1`` span. The conversion is
    the commonest off-by-one in the subject, which is why
    :func:`aqrp.features.kernels.wilder_mean` exists as its own function and why
    nothing here converts between the two.

    Example:
        >>> import numpy as np
        >>> [round(float(x), 4) for x in wilder_smoothed(np.arange(1.0, 6.0), 3)]
        [nan, nan, 2.0, 2.6667, 3.4444]
    """
    if period < 1:
        message = "a Wilder period must be positive"
        raise ValidationError(message, context={"period": period})
    return wilder_mean(sma_seed(values, period), period)


def linear_weights(period: int) -> NDArray[np.float64]:
    """Return the weights of a linearly weighted moving average.

    Args:
        period: The window length.

    Returns:
        ``[1, 2, ..., period]``, oldest first, ready for
        :func:`aqrp.features.kernels.rolling_weighted_mean`.

    Raises:
        ValidationError: If the period is not positive.

    Oldest first, because that is the order a trailing window is laid out in and
    reversing it silently produces an average that leans on the *stalest* bar -
    a weighting that is still a plausible curve and is the opposite of the one
    intended.

    Example:
        >>> linear_weights(4).tolist()
        [1.0, 2.0, 3.0, 4.0]
    """
    if period < 1:
        message = "a weighting period must be positive"
        raise ValidationError(message, context={"period": period})
    return np.arange(1.0, period + 1.0, dtype=np.float64)
