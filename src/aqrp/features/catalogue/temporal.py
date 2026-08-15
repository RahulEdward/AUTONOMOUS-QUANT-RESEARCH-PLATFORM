"""Time, session and regime features: where a bar sits, and in what market.

Three related families, together because all three answer "what kind of moment
is this?" rather than "what did the price do?".

**Time is encoded cyclically, never as an ordinal.** Hour 23 and hour 0 are one
hour apart and a model given the integers sees them as twenty-three apart, which
is the single most common way calendar information is fed to a model wrongly.
Every periodic quantity here is emitted as a sine and a cosine pair, so the
distance between two moments in feature space is the distance between them in
time.

**Session features come from the session engine, and are absent without one.**
:mod:`aqrp.sessions` owns what a session is; this family only projects its
answers onto a column. A context with no engine gets no session features rather
than approximate ones - an approximate session boundary is an hour wrong twice a
year and looks exactly like a real one.

**Regime is a classification, and it is stated as a number rather than a label.**
A model cannot consume the string ``"trending"``. The regime features emit
continuous scores in ``[0, 1]`` and a discrete code, and both are documented so
that a study conditioning on one knows what it conditioned on.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

import numpy as np

from aqrp.features.kernels import (
    percentile_rank,
    rolling_slope,
    rolling_std,
    safe_divide,
    shift,
)
from aqrp.features.registry import register_feature
from aqrp.features.spec import FeatureKind

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from aqrp.features.context import FeatureContext
    from aqrp.features.registry import FeatureOutput
    from aqrp.features.spec import FeatureSpec

__all__: list[str] = []

#: Nanoseconds in a day, for the intraday phase.
_NANOSECONDS_PER_DAY: Final[int] = 86_400_000_000_000

#: Days in a week and months in a year, for the calendar phases.
_DAYS_IN_WEEK: Final[int] = 7
_MONTHS_IN_YEAR: Final[int] = 12

#: The regime codes :func:`temporal.regime <_regime>` emits, in the order the
#: docstring lists them. Integers rather than strings because a model consumes
#: numbers, and stated here so a study can say which code it conditioned on.
_REGIME_QUIET: Final[float] = 0.0
_REGIME_RANGING: Final[float] = 1.0
_REGIME_TRENDING: Final[float] = 2.0
_REGIME_VOLATILE: Final[float] = 3.0


def _cyclic(phase: NDArray[np.float64]) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Return the sine and cosine of a phase in ``[0, 1)``.

    Args:
        phase: The position within the cycle.

    Returns:
        The two components. Together they place a moment on a circle, so that
        the last hour of the day and the first are adjacent - which the integers
        23 and 0 are not, and which is the single commonest way calendar
        information reaches a model wrongly.
    """
    radians = 2.0 * np.pi * phase
    return (np.sin(radians), np.cos(radians))


@register_feature(
    "temporal.time_of_day",
    kind=FeatureKind.TIME,
    summary="Position within the UTC day, as a sine and cosine pair.",
    outputs=("", "_cos"),
)
def _time_of_day(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the cyclic encoding of the time of day.

    Args:
        context: The bars.
        spec: The specification, which takes no parameters.

    Returns:
        The sine as the primary output and the cosine as ``_cos``.

    Reckoned in UTC rather than in the context's timezone, deliberately: the
    *local* time of day is what the session family answers, using the session
    engine that knows when a venue is open. A timezone-shifted clock without a
    calendar is neither one thing nor the other.
    """
    del spec
    nanoseconds = context.timestamps.astype("datetime64[ns]").astype("int64")
    sine, cosine = _cyclic((nanoseconds % _NANOSECONDS_PER_DAY) / _NANOSECONDS_PER_DAY)
    return {"": sine, "_cos": cosine}


@register_feature(
    "temporal.day_of_week",
    kind=FeatureKind.TIME,
    summary="Position within the week, as a sine and cosine pair.",
    outputs=("", "_cos"),
)
def _day_of_week(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the cyclic encoding of the weekday.

    Args:
        context: The bars.
        spec: The specification, which takes no parameters.

    Returns:
        The sine as the primary output and the cosine as ``_cos``.
    """
    del spec
    days = context.timestamps.astype("datetime64[D]").astype("int64")
    # 1970-01-01 was a Thursday, which is weekday index 3.
    weekday = (days + 3) % _DAYS_IN_WEEK
    sine, cosine = _cyclic(weekday / _DAYS_IN_WEEK)
    return {"": sine, "_cos": cosine}


@register_feature(
    "temporal.month_of_year",
    kind=FeatureKind.TIME,
    summary="Position within the year, as a sine and cosine pair.",
    outputs=("", "_cos"),
)
def _month_of_year(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the cyclic encoding of the calendar month.

    Args:
        context: The bars.
        spec: The specification, which takes no parameters.

    Returns:
        The sine as the primary output and the cosine as ``_cos``.
    """
    del spec
    months = context.timestamps.astype("datetime64[M]").astype("int64")
    sine, cosine = _cyclic((months % _MONTHS_IN_YEAR) / _MONTHS_IN_YEAR)
    return {"": sine, "_cos": cosine}


@register_feature(
    "temporal.session_open",
    kind=FeatureKind.SESSION,
    summary="Whether a tradable session contains the bar: 1 or 0.",
)
def _session_open(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return whether the bar falls inside a tradable session.

    Args:
        context: The bars, whose context must carry a session engine.
        spec: The specification, which takes no parameters.

    Returns:
        ``1.0`` inside a session, ``0.0`` outside, and all ``nan`` when the
        context carries no engine.

    ``nan`` rather than zero without an engine. A column of zeros says "the
    market was never open", which is a claim; ``nan`` says "not known", which is
    the truth, and the validation reports the column as empty rather than
    letting a study condition on a fiction.
    """
    del spec
    if context.engine is None:
        return {"": np.full(len(context), np.nan, dtype=np.float64)}
    from aqrp.sessions.metadata import session_labels  # noqa: PLC0415 - optional dependency

    labels = session_labels(context.timestamps, context.engine)
    return {"": labels.is_open.astype(np.float64)}


@register_feature(
    "temporal.session_progress",
    kind=FeatureKind.SESSION,
    summary="How far through its session the bar sits, in [0, 1].",
)
def _session_progress(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return how far through the active session the bar lies.

    Args:
        context: The bars, whose context must carry a session engine.
        spec: The specification, which takes no parameters.

    Returns:
        A value in ``[0, 1]``, ``nan`` outside every session and when the
        context carries no engine.

    The first and last few minutes of a session behave nothing like its middle,
    and a study that pools them measures an average of three different
    distributions. This is the column that lets it stop.
    """
    del spec
    if context.engine is None:
        return {"": np.full(len(context), np.nan, dtype=np.float64)}
    from aqrp.sessions.metadata import session_labels  # noqa: PLC0415 - optional dependency

    labels = session_labels(context.timestamps, context.engine)
    return {"": np.where(labels.progress >= 0.0, labels.progress, np.nan)}


@register_feature(
    "temporal.minutes_until_close",
    kind=FeatureKind.SESSION,
    summary="Minutes remaining in the bar's session.",
)
def _minutes_until_close(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return how many minutes remain in the active session.

    Args:
        context: The bars, whose context must carry a session engine.
        spec: The specification, which takes no parameters.

    Returns:
        Minutes, ``nan`` outside every session and when the context carries no
        engine.
    """
    del spec
    if context.engine is None:
        return {"": np.full(len(context), np.nan, dtype=np.float64)}
    from aqrp.sessions.metadata import session_labels  # noqa: PLC0415 - optional dependency

    labels = session_labels(context.timestamps, context.engine)
    remaining = labels.minutes_until_close.astype(np.float64)
    return {"": np.where(remaining >= 0.0, remaining, np.nan)}


@register_feature(
    "temporal.volatility_regime",
    kind=FeatureKind.REGIME,
    summary="Where current volatility sits in its own long-run distribution, in [0, 1].",
    defaults={"window": 20, "reference": 250},
    warmup=lambda spec: int(spec.value("window", 20)) + int(spec.value("reference", 250)),
)
def _volatility_regime(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the percentile rank of current volatility.

    Args:
        context: The bars.
        spec: The specification; ``window`` sets the volatility estimate's
            length and ``reference`` the distribution it is ranked against.

    Returns:
        A value in ``[0, 1]``: zero means the quietest the instrument has been
        over the reference period, one the most volatile.

    A rank rather than a level, because the level of volatility differs by an
    order of magnitude between instruments and across a decade - so a threshold
    set on the level transfers nowhere, and a threshold set on the rank
    transfers everywhere.
    """
    window = int(spec.value("window"))
    reference = int(spec.value("reference"))
    close = context.chunk.close
    changes = safe_divide(close - shift(close, 1), shift(close, 1))
    return {"": percentile_rank(rolling_std(changes, window), reference)}


@register_feature(
    "temporal.regime",
    kind=FeatureKind.REGIME,
    summary="Discrete market state: 0 quiet, 1 ranging, 2 trending, 3 volatile.",
    defaults={"window": 20, "reference": 250, "trend_threshold": 1.0},
    warmup=lambda spec: int(spec.value("window", 20)) + int(spec.value("reference", 250)),
)
def _regime(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return a discrete classification of the current market state.

    Args:
        context: The bars.
        spec: The specification; ``window`` sets the measurement length,
            ``reference`` the distribution volatility is ranked against, and
            ``trend_threshold`` how many standard deviations of one-bar movement
            the window's net move must reach to count as a trend.

    Returns:
        A code: ``0`` quiet, ``1`` ranging, ``2`` trending, ``3`` volatile.

    The two axes are *volatility rank* and *trend strength*, and the four codes
    are their quadrants: low volatility with no direction is quiet, low
    volatility with direction is trending, high volatility with direction is also
    trending, and high volatility without direction is volatile. The middle band
    is ranging.

    A code rather than a label, because a model consumes numbers. A study that
    wants the labels reads them from this docstring, which is why the mapping is
    documented here rather than implied by an enum a model never sees.
    """
    window = int(spec.value("window"))
    reference = int(spec.value("reference"))
    threshold = float(spec.value("trend_threshold"))

    close = context.chunk.close
    changes = safe_divide(close - shift(close, 1), shift(close, 1))
    dispersion = rolling_std(changes, window)
    rank = percentile_rank(dispersion, reference)
    strength = np.abs(safe_divide(rolling_slope(close, window) * window, close * dispersion))

    trending = strength >= threshold
    quiet = rank < 0.25  # noqa: PLR2004 - the lowest quartile of the instrument's own history
    loud = rank > 0.75  # noqa: PLR2004 - the highest quartile

    code = np.full(close.shape[0], _REGIME_RANGING, dtype=np.float64)
    code = np.where(trending, _REGIME_TRENDING, code)
    code = np.where(loud & ~trending, _REGIME_VOLATILE, code)
    code = np.where(quiet & ~trending, _REGIME_QUIET, code)
    return {"": np.where(np.isfinite(rank) & np.isfinite(strength), code, np.nan)}
