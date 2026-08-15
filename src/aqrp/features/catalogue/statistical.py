"""Statistical features: the shape of a window's distribution.

The family with no market content at all. Every feature here is a moment, an
order statistic or an information measure of whatever series it is pointed at,
and they are useful precisely because they are generic: the same
:func:`statistical.kurtosis <_kurtosis>` reads a return series, a volume series
or another feature.

That is why almost all of them take an ``inputs`` reference. Applied to the
close they measure the price level, which is rarely what anyone wants; applied
to a return column they measure the return distribution, which is nearly always
what was meant. The default source is the close so that a bare specification
does something sensible, and every docstring says what a reference would change.

**Skewness and kurtosis are the sample forms with the standard corrections**,
and kurtosis is *excess* - zero for a normal sample. Both conventions are stated
because the alternatives are equally common and a study that mixed two libraries
would silently mix conventions.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from aqrp.features.kernels import (
    percentile_rank,
    rolling_entropy,
    rolling_kurtosis,
    rolling_mean,
    rolling_median,
    rolling_skewness,
    rolling_std,
    rolling_var,
    rolling_zscore,
)
from aqrp.features.registry import register_feature
from aqrp.features.spec import FeatureKind

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from aqrp.features.context import FeatureContext
    from aqrp.features.registry import FeatureOutput
    from aqrp.features.spec import FeatureSpec

__all__: list[str] = []


def _source(context: FeatureContext, spec: FeatureSpec) -> NDArray[np.float64]:
    """Return the series a statistical feature is computed over.

    Args:
        context: The bars and any features computed so far.
        spec: The specification, whose first input names the source.

    Returns:
        The named input where the specification has one, otherwise the close.

    The close is the fallback so that a bare specification produces something,
    and it is almost never the right answer: the moments of a *price level* are
    a statement about the sample's range rather than about the market. Pointing
    these at a return column is the intended use.
    """
    if spec.inputs:
        return context.column(spec.inputs[0])
    return context.chunk.close.astype(np.float64)


@register_feature(
    "statistical.mean",
    kind=FeatureKind.STATISTICAL,
    summary="Rolling arithmetic mean of a series.",
    defaults={"window": 20},
    warmup=lambda spec: int(spec.value("window", 20)) - 1,
)
def _mean(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the rolling mean.

    Args:
        context: The bars and any features computed so far.
        spec: The specification; ``window`` sets the length and the first input
            names the source.

    Returns:
        The mean.
    """
    return {"": rolling_mean(_source(context, spec), int(spec.value("window")))}


@register_feature(
    "statistical.median",
    kind=FeatureKind.STATISTICAL,
    summary="Rolling median of a series - the robust counterpart of the mean.",
    defaults={"window": 20},
    warmup=lambda spec: int(spec.value("window", 20)) - 1,
)
def _median(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the rolling median.

    Args:
        context: The bars and any features computed so far.
        spec: The specification; ``window`` sets the length and the first input
            names the source.

    Returns:
        The median, which is unmoved by the single outsized observation that
        drags a mean.
    """
    return {"": rolling_median(_source(context, spec), int(spec.value("window")))}


@register_feature(
    "statistical.std",
    kind=FeatureKind.STATISTICAL,
    summary="Rolling sample standard deviation of a series.",
    defaults={"window": 20},
    warmup=lambda spec: int(spec.value("window", 20)) - 1,
)
def _std(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the rolling standard deviation.

    Args:
        context: The bars and any features computed so far.
        spec: The specification; ``window`` sets the length and the first input
            names the source.

    Returns:
        The sample standard deviation, divided by ``w - 1``.
    """
    return {"": rolling_std(_source(context, spec), int(spec.value("window")))}


@register_feature(
    "statistical.variance",
    kind=FeatureKind.STATISTICAL,
    summary="Rolling sample variance of a series.",
    defaults={"window": 20},
    warmup=lambda spec: int(spec.value("window", 20)) - 1,
)
def _variance(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the rolling variance.

    Args:
        context: The bars and any features computed so far.
        spec: The specification; ``window`` sets the length and the first input
            names the source.

    Returns:
        The sample variance.
    """
    return {"": rolling_var(_source(context, spec), int(spec.value("window")))}


@register_feature(
    "statistical.skewness",
    kind=FeatureKind.STATISTICAL,
    summary="Rolling sample skewness - the asymmetry of a window's distribution.",
    defaults={"window": 60},
    warmup=lambda spec: int(spec.value("window", 60)) - 1,
)
def _skewness(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the rolling skewness.

    Args:
        context: The bars and any features computed so far.
        spec: The specification; ``window`` sets the length and the first input
            names the source.

    Returns:
        The bias-corrected sample skewness. Negative means the left tail is
        longer, which for a return series is the shape most equity indices
        actually have and the shape a symmetric model does not.
    """
    return {"": rolling_skewness(_source(context, spec), int(spec.value("window")))}


@register_feature(
    "statistical.kurtosis",
    kind=FeatureKind.STATISTICAL,
    summary="Rolling excess kurtosis - how heavy a window's tails are.",
    defaults={"window": 60},
    warmup=lambda spec: int(spec.value("window", 60)) - 1,
)
def _kurtosis(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the rolling excess kurtosis.

    Args:
        context: The bars and any features computed so far.
        spec: The specification; ``window`` sets the length and the first input
            names the source.

    Returns:
        The bias-corrected *excess* kurtosis - zero for a normal sample, so the
        sign answers the question anyone computing it is actually asking.
    """
    return {"": rolling_kurtosis(_source(context, spec), int(spec.value("window")))}


@register_feature(
    "statistical.entropy",
    kind=FeatureKind.STATISTICAL,
    summary="Normalised Shannon entropy of a window's distribution, in [0, 1].",
    defaults={"window": 60, "bins": 8},
    warmup=lambda spec: int(spec.value("window", 60)) - 1,
)
def _entropy(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the rolling normalised entropy.

    Args:
        context: The bars and any features computed so far.
        spec: The specification; ``window`` sets the length, ``bins`` the
            discretisation, and the first input names the source.

    Returns:
        A value in ``[0, 1]``: zero when every observation fell in one bin - a
        window that did not move - and one when the window was spread evenly.

    Normalised by its own maximum, so a feature computed at eight bins and one at
    sixteen are on the same scale and can be compared. Raw Shannon entropy
    cannot, which is exactly what a study sweeping the bin count would try.
    """
    return {
        "": rolling_entropy(
            _source(context, spec),
            int(spec.value("window")),
            bins=int(spec.value("bins")),
        )
    }


@register_feature(
    "statistical.zscore",
    kind=FeatureKind.STATISTICAL,
    summary="How many trailing standard deviations a value sits from its own mean.",
    defaults={"window": 60},
    warmup=lambda spec: int(spec.value("window", 60)) - 1,
)
def _zscore(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the rolling z-score.

    Args:
        context: The bars and any features computed so far.
        spec: The specification; ``window`` sets the length and the first input
            names the source.

    Returns:
        A signed score, ``nan`` where the window's dispersion vanishes.
    """
    return {"": rolling_zscore(_source(context, spec), int(spec.value("window")))}


@register_feature(
    "statistical.percentile_rank",
    kind=FeatureKind.STATISTICAL,
    summary="Where a value sits in its own trailing window, in [0, 1].",
    defaults={"window": 60},
    warmup=lambda spec: int(spec.value("window", 60)) - 1,
)
def _percentile_rank(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the rolling percentile rank.

    Args:
        context: The bars and any features computed so far.
        spec: The specification; ``window`` sets the length and the first input
            names the source.

    Returns:
        A value in ``[0, 1]``.

    The scale-free counterpart of :func:`statistical.zscore <_zscore>`, and the
    one to reach for on a series whose dispersion changes by an order of
    magnitude across the sample - where a z-score measures the regime rather
    than the observation.
    """
    return {"": percentile_rank(_source(context, spec), int(spec.value("window")))}
