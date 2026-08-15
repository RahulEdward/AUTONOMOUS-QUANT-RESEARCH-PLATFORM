"""Transform features: reshaping a column that already exists.

Every feature here consumes another feature rather than the bars, which is what
makes them the dependency graph's whole reason for existing. They are declared
with ``consumes_inputs=True``, so a specification without an input is refused at
construction rather than producing a column of ``nan`` nobody investigates.

The family covers the four things done to a feature after it is computed:

*Scaling* - z-score, robust score, min-max, rank. Every one is rolling, because
a scaler fitted on the whole sample tells a bar in 2019 what happened in 2024
and the improvement it produces in a backtest is entirely fictional.

*Clipping* - winsorisation to rolling quantiles rather than to constants, so the
threshold moves with the data.

*Shifting* - :func:`transform.lag <_lag>` moves a column into the past, which is
always safe. There is deliberately no ``transform.lead``: shifting a feature
*forward* is a label, it lives in :mod:`aqrp.features.catalogue.labels`, and
having two ways to do it would be having one that is not flagged.

*Filling* - forward fill with a required limit, or zero. Never a mean, which is
whole-sample look-ahead and puts a value in the series that no observation took.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from aqrp.features.kernels import diff, safe_divide, shift
from aqrp.features.registry import register_feature
from aqrp.features.spec import FeatureKind
from aqrp.features.transforms import (
    MissingPolicy,
    fill_missing,
    minmax_scale,
    rank_scale,
    robust_scale,
    standardise,
    winsorize,
)

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from aqrp.features.context import FeatureContext
    from aqrp.features.registry import FeatureOutput
    from aqrp.features.spec import FeatureSpec

__all__: list[str] = []


def _input(context: FeatureContext, spec: FeatureSpec) -> NDArray[np.float64]:
    """Return the column a transform operates on.

    Args:
        context: The bars and every feature computed so far.
        spec: The specification, whose first input names the column.

    Returns:
        The column.

    Raises:
        NotFoundError: If the named column has not been computed. Cannot happen
            through a pipeline, which orders by the dependency graph; reachable
            only by calling a transform directly.
    """
    return context.column(spec.inputs[0])


@register_feature(
    "transform.zscore",
    kind=FeatureKind.TRANSFORM,
    summary="Centre and scale a feature by its own trailing mean and standard deviation.",
    defaults={"window": 60},
    consumes_inputs=True,
    warmup=lambda spec: int(spec.value("window", 60)) - 1,
)
def _zscore(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the rolling z-score of a feature.

    Args:
        context: The bars and every feature computed so far.
        spec: The specification; ``window`` sets the trailing length and the
            first input names the column.

    Returns:
        A signed score.
    """
    return {"": standardise(_input(context, spec), int(spec.value("window")))}


@register_feature(
    "transform.robust_zscore",
    kind=FeatureKind.TRANSFORM,
    summary="Centre on the rolling median and scale by the median absolute deviation.",
    defaults={"window": 60},
    consumes_inputs=True,
    warmup=lambda spec: int(spec.value("window", 60)) - 1,
)
def _robust_zscore(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the robust rolling score of a feature.

    Args:
        context: The bars and every feature computed so far.
        spec: The specification; ``window`` sets the trailing length and the
            first input names the column.

    Returns:
        A signed score on the same scale as a z-score for normal data.

    The scaler to reach for on a feature with outliers, which is most of them.
    One eight-sigma observation inflates a sixty-bar standard deviation by about
    fifteen per cent and compresses every other value in the window toward zero;
    a median and a median absolute deviation are unmoved.
    """
    return {"": robust_scale(_input(context, spec), int(spec.value("window")))}


@register_feature(
    "transform.minmax",
    kind=FeatureKind.TRANSFORM,
    summary="Rescale a feature into [0, 1] against its own trailing extremes.",
    defaults={"window": 60},
    consumes_inputs=True,
    warmup=lambda spec: int(spec.value("window", 60)) - 1,
)
def _minmax(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the rolling min-max scaling of a feature.

    Args:
        context: The bars and every feature computed so far.
        spec: The specification; ``window`` sets the trailing length and the
            first input names the column.

    Returns:
        A value in ``[0, 1]``, ``nan`` where the window is flat.
    """
    return {"": minmax_scale(_input(context, spec), int(spec.value("window")))}


@register_feature(
    "transform.rank",
    kind=FeatureKind.TRANSFORM,
    summary="Replace a feature by its rank within its own trailing window.",
    defaults={"window": 60},
    consumes_inputs=True,
    warmup=lambda spec: int(spec.value("window", 60)) - 1,
)
def _rank(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the rolling rank of a feature.

    Args:
        context: The bars and every feature computed so far.
        spec: The specification; ``window`` sets the trailing length and the
            first input names the column.

    Returns:
        A value in ``[0, 1]``.

    The only scaler here invariant to any monotone transformation of its input,
    which makes it the one to use when the *shape* of a feature's distribution
    is a nuisance rather than a signal.
    """
    return {"": rank_scale(_input(context, spec), int(spec.value("window")))}


@register_feature(
    "transform.winsorize",
    kind=FeatureKind.TRANSFORM,
    summary="Clip a feature to its own rolling quantiles.",
    defaults={"window": 60, "lower": 0.01, "upper": 0.99},
    consumes_inputs=True,
    warmup=lambda spec: int(spec.value("window", 60)) - 1,
)
def _winsorize(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return a feature clipped to its rolling quantiles.

    Args:
        context: The bars and every feature computed so far.
        spec: The specification; ``window``, ``lower`` and ``upper`` set the
            clipping, and the first input names the column.

    Returns:
        The clipped column.
    """
    return {
        "": winsorize(
            _input(context, spec),
            int(spec.value("window")),
            lower=float(spec.value("lower")),
            upper=float(spec.value("upper")),
        )
    }


@register_feature(
    "transform.lag",
    kind=FeatureKind.LAG,
    summary="Shift a feature into the past by a number of bars. Always safe.",
    defaults={"periods": 1},
    consumes_inputs=True,
    warmup=lambda spec: int(spec.value("periods", 1)),
)
def _lag(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return a feature shifted into the past.

    Args:
        context: The bars and every feature computed so far.
        spec: The specification; ``periods`` sets the distance and the first
            input names the column.

    Returns:
        ``x[t - n]``, ``nan`` for the first ``n`` rows.

    Raises:
        ValidationError: If ``periods`` is not positive. A negative lag is a
            lead, it reads the future, and it belongs in
            :mod:`aqrp.features.catalogue.labels` where it is flagged - allowing
            it here would be allowing an unflagged one.
    """
    periods = int(spec.value("periods"))
    if periods < 1:
        from aqrp.core.errors import ValidationError  # noqa: PLC0415 - one local raise

        message = "a lag must be positive; a negative shift is a label, not a feature"
        raise ValidationError(message, context={"periods": periods, "feature": spec.name})
    return {"": shift(_input(context, spec), periods)}


@register_feature(
    "transform.difference",
    kind=FeatureKind.TRANSFORM,
    summary="Change in a feature over a number of bars.",
    defaults={"periods": 1},
    consumes_inputs=True,
    warmup=lambda spec: int(spec.value("periods", 1)),
)
def _difference(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the change in a feature over a number of bars.

    Args:
        context: The bars and every feature computed so far.
        spec: The specification; ``periods`` sets the distance and the first
            input names the column.

    Returns:
        ``x[t] - x[t - n]``.

    The usual way to make a level-like feature stationary: a moving average is
    non-stationary and its first difference is not, and the difference is what a
    model can actually learn from.
    """
    return {"": diff(_input(context, spec), int(spec.value("periods")))}


@register_feature(
    "transform.ratio",
    kind=FeatureKind.TRANSFORM,
    summary="One feature divided by another.",
    consumes_inputs=True,
)
def _ratio(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the ratio of two features.

    Args:
        context: The bars and every feature computed so far.
        spec: The specification, whose two inputs name numerator and
            denominator.

    Returns:
        The quotient, ``nan`` where the denominator vanishes.

    Raises:
        ValidationError: If fewer than two inputs are named.
    """
    if len(spec.inputs) < 2:  # noqa: PLR2004 - a ratio needs both terms
        from aqrp.core.errors import ValidationError  # noqa: PLC0415 - one local raise

        message = "a ratio needs two inputs: numerator then denominator"
        raise ValidationError(message, context={"feature": spec.name, "inputs": list(spec.inputs)})
    return {"": safe_divide(context.column(spec.inputs[0]), context.column(spec.inputs[1]))}


@register_feature(
    "transform.fill",
    kind=FeatureKind.TRANSFORM,
    summary="Apply a missing-value policy to a feature.",
    defaults={"policy": "forward_fill", "limit": 1},
    consumes_inputs=True,
)
def _fill(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return a feature with its gaps handled.

    Args:
        context: The bars and every feature computed so far.
        spec: The specification; ``policy`` is one of ``keep``,
            ``forward_fill`` or ``zero``, ``limit`` bounds a forward fill, and
            the first input names the column.

    Returns:
        The filled column.

    Raises:
        ValidationError: If the policy is unrecognised, or if a forward fill has
            no positive limit. An unlimited forward fill turns a delisted
            instrument into a flat line that every volatility estimator reads as
            an extraordinarily calm period, which is why the limit is required
            rather than optional.
    """
    policy = MissingPolicy(str(spec.value("policy")))
    return {"": fill_missing(_input(context, spec), policy, limit=int(spec.value("limit")))}


@register_feature(
    "transform.clip",
    kind=FeatureKind.TRANSFORM,
    summary="Clip a feature to stated constant bounds.",
    defaults={"lower": -10.0, "upper": 10.0},
    consumes_inputs=True,
)
def _clip(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return a feature clipped to constant bounds.

    Args:
        context: The bars and every feature computed so far.
        spec: The specification; ``lower`` and ``upper`` set the bounds and the
            first input names the column.

    Returns:
        The clipped column.

    Constant bounds, unlike :func:`transform.winsorize <_winsorize>`. Correct
    only for a feature whose scale is fixed by construction - a z-score, a rank,
    a bounded oscillator - and wrong for anything whose dispersion changes across
    the sample, which is what the rolling form is for.
    """
    return {
        "": np.clip(_input(context, spec), float(spec.value("lower")), float(spec.value("upper")))
    }
