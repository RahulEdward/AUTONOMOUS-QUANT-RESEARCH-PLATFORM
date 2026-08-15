"""Return features: the changes a study is almost always actually about.

A return is the first thing that makes a price series stationary enough to model,
and the choice between the two definitions is not cosmetic:

*Simple* returns, ``P_t / P_{t-1} - 1``, aggregate correctly **across
instruments** - a portfolio's return is the weighted average of its holdings'
simple returns, and nothing else.

*Logarithmic* returns, ``ln(P_t / P_{t-1})``, aggregate correctly **across
time** - a ten-bar log return is the sum of ten one-bar log returns, and nothing
else. They are also symmetric, so a rise and the fall that undoes it are equal
and opposite, which is what makes them the right input to anything that assumes
a symmetric distribution.

Both are here, and neither is the default, because a module that picked one
would be making the study's decision.

**A log return is undefined on a non-positive price.** That is a real case for a
difference-adjusted futures series - see
:attr:`aqrp.instruments.AdjustmentMethod.BACKWARD_DIFFERENCE` - so it produces
``nan`` rather than ``-inf``, which would otherwise propagate through every
feature computed afterwards.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from aqrp.features.kernels import rolling_sum, safe_divide, shift
from aqrp.features.registry import register_feature
from aqrp.features.spec import FeatureKind

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from aqrp.features.context import FeatureContext
    from aqrp.features.registry import FeatureOutput
    from aqrp.features.spec import FeatureSpec

__all__: list[str] = []


def _log_ratio(
    numerator: NDArray[np.float64], denominator: NDArray[np.float64]
) -> NDArray[np.float64]:
    """Return the logarithm of a price ratio, masked where it is undefined.

    Args:
        numerator: The later prices.
        denominator: The earlier prices.

    Returns:
        ``ln(numerator / denominator)``, ``nan`` wherever either price is not
        strictly positive.
    """
    usable = (numerator > 0) & (denominator > 0)
    ratio = np.where(usable, numerator / np.where(usable, denominator, 1.0), np.nan)
    return np.where(usable, np.log(np.where(usable, ratio, 1.0)), np.nan)


@register_feature(
    "returns.simple",
    kind=FeatureKind.RETURN,
    summary="Proportional change in the close over a number of bars.",
    defaults={"periods": 1},
    warmup=lambda spec: int(spec.value("periods", 1)),
)
def _simple(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the simple return over a number of bars.

    Args:
        context: The bars.
        spec: The specification; ``periods`` sets the horizon.

    Returns:
        ``P_t / P_{t-n} - 1``. The definition that aggregates across
        instruments: a portfolio's return is the weighted average of its
        holdings' simple returns and of nothing else.
    """
    periods = int(spec.value("periods"))
    close = context.chunk.close
    previous = shift(close, periods)
    return {"": safe_divide(close - previous, previous)}


@register_feature(
    "returns.log",
    kind=FeatureKind.RETURN,
    summary="Logarithmic change in the close over a number of bars.",
    defaults={"periods": 1},
    warmup=lambda spec: int(spec.value("periods", 1)),
)
def _log(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the logarithmic return over a number of bars.

    Args:
        context: The bars.
        spec: The specification; ``periods`` sets the horizon.

    Returns:
        ``ln(P_t / P_{t-n})``, ``nan`` where either price is not positive. The
        definition that aggregates across *time*: an n-bar log return is the sum
        of n one-bar log returns exactly.
    """
    periods = int(spec.value("periods"))
    close = context.chunk.close
    return {"": _log_ratio(close, shift(close, periods))}


@register_feature(
    "returns.rolling",
    kind=FeatureKind.RETURN,
    summary="Sum of the last n one-bar log returns - the cumulative return over a window.",
    defaults={"window": 20},
    warmup=lambda spec: int(spec.value("window", 20)),
)
def _rolling(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the cumulative log return over a trailing window.

    Args:
        context: The bars.
        spec: The specification; ``window`` sets the lookback.

    Returns:
        The sum of the window's one-bar log returns.

    Summed rather than computed as a single n-bar ratio. The two are
    algebraically identical for an unbroken series and differ where a bar is
    missing: the sum omits the gap and the ratio spans it. Omitting is the
    honest answer, and it is the one that stays consistent with the volatility
    family, which sums the same terms.
    """
    window = int(spec.value("window"))
    close = context.chunk.close
    return {"": rolling_sum(_log_ratio(close, shift(close, 1)), window)}


@register_feature(
    "returns.overnight",
    kind=FeatureKind.RETURN,
    summary="Log return from the previous close to this bar's open - the gap.",
)
def _overnight(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the log return across the gap between bars.

    Args:
        context: The bars.
        spec: The specification, which takes no parameters.

    Returns:
        ``ln(open_t / close_{t-1})``.

    On a daily equity series this is the overnight session, which is a
    materially different distribution from the day session and is where a large
    share of the total drift accrues. On a continuous futures series it is the
    settlement break, and on an unbroken intraday series it is nearly zero -
    which is itself a useful check that the series really is unbroken.
    """
    del spec
    return {"": _log_ratio(context.chunk.open, shift(context.chunk.close, 1))}


@register_feature(
    "returns.intraday",
    kind=FeatureKind.RETURN,
    summary="Log return from this bar's open to its close - the session's own move.",
)
def _intraday(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the log return within the bar.

    Args:
        context: The bars.
        spec: The specification, which takes no parameters.

    Returns:
        ``ln(close_t / open_t)``. Together with
        :func:`returns.overnight <_overnight>` this decomposes the total return
        exactly, which is what makes the pair worth having rather than either
        alone.
    """
    del spec
    return {"": _log_ratio(context.chunk.close, context.chunk.open)}


@register_feature(
    "returns.sign",
    kind=FeatureKind.RETURN,
    summary="Direction of the last close-to-close move: 1, 0 or -1.",
    defaults={"periods": 1},
    warmup=lambda spec: int(spec.value("periods", 1)),
)
def _sign(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the sign of the return over a number of bars.

    Args:
        context: The bars.
        spec: The specification; ``periods`` sets the horizon.

    Returns:
        ``1``, ``0`` or ``-1``, with ``nan`` preserved through the warm-up
        rather than becoming zero - a bar whose return is unknown is not a bar
        whose return was flat, and collapsing the two puts the warm-up into
        whichever bucket a model treats as neutral.
    """
    periods = int(spec.value("periods"))
    close = context.chunk.close
    change = close - shift(close, periods)
    return {"": np.where(np.isfinite(change), np.sign(change), np.nan)}
