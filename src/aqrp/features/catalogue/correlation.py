"""Correlation features: dependence on the past, and on other instruments.

Two kinds of dependence, and the difference matters.

**Autocorrelation** asks whether a series predicts itself. A positive one-lag
autocorrelation of returns is momentum; a negative one is mean reversion; and
the *level* of it moves between regimes, which is why it is worth carrying as a
feature rather than measured once and assumed constant.

**Cross-correlation** asks whether another instrument predicts this one. It
needs a reference series in the context, aligned bar for bar - which the context
enforces, because a cross-correlation computed against a misaligned series
measures the misalignment.

**Rolling beta** is the regression coefficient rather than the correlation: how
much this instrument moves *per unit* of the reference's move, which is the
quantity a hedge ratio is set from and which a correlation does not give.

All three are computed on returns rather than on prices. A rolling correlation
of two price *levels* is close to one for almost any pair of instruments over
almost any window, because both are dominated by their own trends - it is the
most common way a spurious relationship enters a study.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from aqrp.features.kernels import (
    autocorrelation,
    rolling_correlation,
    rolling_covariance,
    rolling_var,
    safe_divide,
    shift,
)
from aqrp.features.registry import register_feature
from aqrp.features.spec import FeatureKind

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from aqrp.domain.chunks import BarChunk
    from aqrp.features.context import FeatureContext
    from aqrp.features.registry import FeatureOutput
    from aqrp.features.spec import FeatureSpec

__all__: list[str] = []


def _returns(chunk: BarChunk) -> NDArray[np.float64]:
    """Return one-bar proportional changes in the close.

    Args:
        chunk: The bars.

    Returns:
        The returns, ``nan`` for the first bar.

    Returns rather than prices, throughout this family. A rolling correlation of
    two price levels is close to one for almost any pair over almost any window,
    because both are dominated by their own trends - which is the commonest way
    a spurious relationship enters a study.
    """
    close = chunk.close.astype(np.float64)
    previous = shift(close, 1)
    return safe_divide(close - previous, previous)


def _source(context: FeatureContext, spec: FeatureSpec) -> NDArray[np.float64]:
    """Return the series a correlation feature is computed over.

    Args:
        context: The bars and any features computed so far.
        spec: The specification, whose first input names the source.

    Returns:
        The named input where the specification has one, otherwise the base
        series' one-bar returns.
    """
    if spec.inputs:
        return context.column(spec.inputs[0])
    return _returns(context.chunk)


@register_feature(
    "correlation.autocorrelation",
    kind=FeatureKind.CORRELATION,
    summary="Rolling correlation of a series with its own recent past.",
    defaults={"window": 60, "lag": 1},
    warmup=lambda spec: int(spec.value("window", 60)) + int(spec.value("lag", 1)) - 1,
)
def _autocorrelation(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the rolling autocorrelation.

    Args:
        context: The bars and any features computed so far.
        spec: The specification; ``window`` sets the length, ``lag`` the
            distance, and the first input names the source.

    Returns:
        A value in ``[-1, 1]``.

    Positive at lag one means the series continues; negative means it reverses.
    Carried as a feature rather than measured once because the level of it moves
    between regimes - which is the fact a single sample-wide estimate hides.
    """
    return {
        "": autocorrelation(
            _source(context, spec), int(spec.value("window")), int(spec.value("lag"))
        )
    }


@register_feature(
    "correlation.cross",
    kind=FeatureKind.CORRELATION,
    summary="Rolling correlation of this instrument's returns with a reference's.",
    defaults={"window": 60, "symbol": "", "lag": 0},
    warmup=lambda spec: int(spec.value("window", 60)) + int(spec.value("lag", 0)),
)
def _cross(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the rolling correlation against a reference instrument.

    Args:
        context: The bars, whose context must carry the reference series.
        spec: The specification; ``symbol`` names the reference, ``window`` sets
            the length and ``lag`` shifts the reference into the past.

    Returns:
        A value in ``[-1, 1]``, all ``nan`` when the reference is absent.

    Raises:
        NotFoundError: If ``symbol`` names a reference the context does not
            carry. A named-but-missing reference is a mistake; an *unnamed* one
            is a specification that was never pointed at anything, and that
            yields a ``nan`` column the validation reports rather than an error
            - so a broad feature set can be defined once and run against
            contexts that do and do not carry references.

    A positive ``lag`` shifts the reference *backwards*, which is the only
    direction that is safe: correlating today's return with another
    instrument's return five bars ago is a predictive relationship, and
    correlating it with one five bars ahead is look-ahead.
    """
    window = int(spec.value("window"))
    symbol = str(spec.value("symbol"))
    lag = int(spec.value("lag"))
    if not symbol:
        return {"": np.full(len(context), np.nan, dtype=np.float64)}
    reference = _returns(context.reference(symbol))
    return {"": rolling_correlation(_source(context, spec), shift(reference, lag), window)}


@register_feature(
    "correlation.beta",
    kind=FeatureKind.CORRELATION,
    summary="Rolling regression coefficient against a reference instrument's returns.",
    defaults={"window": 60, "symbol": ""},
    warmup=lambda spec: int(spec.value("window", 60)),
)
def _beta(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the rolling beta against a reference instrument.

    Args:
        context: The bars, whose context must carry the reference series.
        spec: The specification; ``symbol`` names the reference and ``window``
            sets the length.

    Returns:
        The coefficient, all ``nan`` when the reference is absent.

    Raises:
        NotFoundError: If ``symbol`` names a reference the context does not
            carry.

    Beta rather than correlation, because the two answer different questions. A
    correlation of 0.9 says the two move together; a beta of 0.4 says this
    instrument moves four tenths as far when they do. A hedge ratio is set from
    the second and never from the first.
    """
    window = int(spec.value("window"))
    symbol = str(spec.value("symbol"))
    if not symbol:
        return {"": np.full(len(context), np.nan, dtype=np.float64)}
    reference = _returns(context.reference(symbol))
    covariance = rolling_covariance(_source(context, spec), reference, window)
    return {"": safe_divide(covariance, rolling_var(reference, window))}


@register_feature(
    "correlation.relative_strength",
    kind=FeatureKind.CORRELATION,
    summary="This instrument's cumulative return over a window, less a reference's.",
    defaults={"window": 60, "symbol": ""},
    warmup=lambda spec: int(spec.value("window", 60)),
)
def _relative_strength(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the return differential against a reference instrument.

    Args:
        context: The bars, whose context must carry the reference series.
        spec: The specification; ``symbol`` names the reference and ``window``
            sets the lookback.

    Returns:
        This instrument's proportional change over the window less the
        reference's, all ``nan`` when the reference is absent.

    Raises:
        NotFoundError: If ``symbol`` names a reference the context does not
            carry.

    The cross-sectional feature the platform can compute from two series alone.
    A full cross-sectional rank against a whole universe needs the universe, and
    that is a research-orchestration concern rather than a per-series one.
    """
    window = int(spec.value("window"))
    symbol = str(spec.value("symbol"))
    if not symbol:
        return {"": np.full(len(context), np.nan, dtype=np.float64)}

    own = _relative_change(context.chunk.close.astype(np.float64), window)
    other = _relative_change(context.reference(symbol).close.astype(np.float64), window)
    return {"": own - other}


def _relative_change(values: NDArray[np.float64], window: int) -> NDArray[np.float64]:
    """Return the proportional change over a window.

    Args:
        values: The series.
        window: The lookback.

    Returns:
        ``x[t] / x[t - w] - 1``.
    """
    previous = shift(values, window)
    return safe_divide(values - previous, previous)


@register_feature(
    "correlation.higher_timeframe",
    kind=FeatureKind.CORRELATION,
    summary="A coarser timeframe's return, projected onto the base series without look-ahead.",
    defaults={"timeframe": "", "periods": 1},
    warmup=lambda spec: int(spec.value("periods", 1)),
)
def _higher_timeframe(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return a coarser timeframe's return, aligned to the base series.

    Args:
        context: The bars, whose context must carry the coarse view.
        spec: The specification; ``timeframe`` names the view and ``periods``
            sets the horizon in coarse bars.

    Returns:
        One value per base bar, ``nan`` until the first coarse bar has closed,
        and all ``nan`` when the view is absent.

    Raises:
        NotFoundError: If ``timeframe`` names a view the context does not carry.

    The multi-timeframe feature, and the one place look-ahead is easiest to
    introduce by accident. A daily bar is not knowable until the day closes, so
    the projection uses
    :meth:`~aqrp.features.context.TimeframeView.align_to`, which indexes on the
    coarse bars' *close* instants. Aligning on their opening stamps - the obvious
    implementation - hands a 10:00 bar the daily bar that will not close until
    22:00, which is a full day of look-ahead in every feature built on it.
    """
    timeframe = str(spec.value("timeframe"))
    periods = int(spec.value("periods"))
    if not timeframe:
        return {"": np.full(len(context), np.nan, dtype=np.float64)}
    view = context.higher(timeframe)
    coarse = view.chunk.close.astype(np.float64)
    previous = shift(coarse, periods)
    change = safe_divide(coarse - previous, previous)
    return {"": view.project(change, context.timestamps)}
