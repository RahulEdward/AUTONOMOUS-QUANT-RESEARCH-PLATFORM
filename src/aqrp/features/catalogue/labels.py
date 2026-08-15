"""Labels: the one place look-ahead is legitimate, and therefore the only place.

A supervised model needs a target, and a target is by definition something that
has not happened yet at the bar it is attached to. That is not a leak - it is
the whole point. What *is* a leak is a target reaching an input, and the
platform's answer is structural rather than procedural:

* every feature here carries :attr:`~aqrp.features.spec.FeatureKind.LABEL`;
* :class:`~aqrp.features.frame.FeatureMetadata` derives ``leaks`` from the kind
  rather than from a flag an author can forget;
* :meth:`~aqrp.features.frame.FeatureFrame.to_matrix` excludes them by default;
* :func:`~aqrp.features.validation.validate_frame` reports them, and makes them
  *fatal* when the caller says the frame is a model input;
* and :mod:`aqrp.features.catalogue.transform` refuses a negative lag, so there
  is no unflagged way to shift a column forward.

Five constructions, covering what a study actually predicts:

``forward_return``
    The proportional change over the next *n* bars. The default target of nearly
    every price study.
``forward_volatility``
    The realised volatility of the next *n* bars. What a position-sizing or an
    option study predicts.
``forward_max`` / ``forward_min``
    The best and worst price reached over the next *n* bars, as fractions of the
    current close. The pair a stop-and-target study needs, and the pair a plain
    forward return hides: two windows with the same end price and completely
    different paths are indistinguishable to a forward return and opposite to
    these.
``triple_barrier``
    Which of an upper barrier, a lower barrier or a time limit was reached
    first, as ``+1``, ``-1`` or ``0``. The labelling that matches how a position
    is actually exited, and the only one here whose answer depends on the *path*
    rather than on two endpoints.

**Every label's final rows are `nan`**, because the future they need does not
exist yet. Trimming them is the caller's decision - dropping them silently would
make a frame's length depend on which labels it happened to contain.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from aqrp.core.errors import ValidationError
from aqrp.features.kernels import forward_window, rolling_std, safe_divide, shift, windows
from aqrp.features.registry import register_feature
from aqrp.features.spec import FeatureKind

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from aqrp.features.context import FeatureContext
    from aqrp.features.registry import FeatureOutput
    from aqrp.features.spec import FeatureSpec

__all__: list[str] = []


def _horizon(spec: FeatureSpec, default: int = 1) -> int:
    """Return a label's forward horizon.

    Args:
        spec: The specification.
        default: The horizon when none is stated.

    Returns:
        The horizon.

    Raises:
        ValidationError: If the horizon is not positive. A zero-bar label is the
            current bar under another name, and a negative one is an ordinary
            feature that has been routed through the label machinery - both are
            mistakes worth naming.
    """
    horizon = int(spec.value("horizon", default))
    if horizon < 1:
        message = "a label's horizon must be positive"
        raise ValidationError(message, context={"horizon": horizon, "feature": spec.name})
    return horizon


def _forward_windows(values: NDArray[np.float64], horizon: int) -> NDArray[np.float64] | None:
    """Return the next ``horizon`` values for every bar.

    Args:
        values: The series.
        horizon: How many bars ahead to gather.

    Returns:
        A ``(n, horizon)`` view whose row ``t`` holds ``values[t+1 .. t+horizon]``,
        or ``None`` when the series is too short. Rows without a full forward
        window are not present; the caller pads them with ``nan``.
    """
    if values.shape[0] <= horizon:
        return None
    return windows(values[1:], horizon)


@register_feature(
    "labels.forward_return",
    kind=FeatureKind.LABEL,
    summary="Proportional change in the close over the next n bars. READS THE FUTURE.",
    defaults={"horizon": 1},
)
def _forward_return(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the proportional change over the next bars.

    Args:
        context: The bars.
        spec: The specification; ``horizon`` sets how far ahead.

    Returns:
        ``P_{t+n} / P_t - 1``, ``nan`` for the final ``n`` bars.

    Raises:
        ValidationError: If the horizon is not positive.
    """
    horizon = _horizon(spec)
    close = context.chunk.close.astype(np.float64)
    return {"": safe_divide(forward_window(close, horizon) - close, close)}


@register_feature(
    "labels.forward_volatility",
    kind=FeatureKind.LABEL,
    summary="Realised volatility of the next n bars. READS THE FUTURE.",
    defaults={"horizon": 20},
)
def _forward_volatility(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the realised volatility of the coming bars.

    Args:
        context: The bars.
        spec: The specification; ``horizon`` sets how far ahead.

    Returns:
        The standard deviation of the next ``n`` one-bar returns, ``nan`` for
        the final ``n`` bars.

    Raises:
        ValidationError: If the horizon is not positive.

    Computed by shifting a *trailing* volatility forward rather than by a second
    windowing pass. The two are identical by construction, and reusing the
    trailing kernel means there is one implementation of the arithmetic to be
    wrong in rather than two.
    """
    horizon = _horizon(spec, default=20)
    close = context.chunk.close.astype(np.float64)
    previous = shift(close, 1)
    changes = safe_divide(close - previous, previous)
    trailing = rolling_std(changes, horizon)
    return {"": shift(trailing, -horizon)}


@register_feature(
    "labels.forward_max",
    kind=FeatureKind.LABEL,
    summary="Highest high over the next n bars, over the current close. READS THE FUTURE.",
    defaults={"horizon": 20},
)
def _forward_max(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the best price reached over the coming bars.

    Args:
        context: The bars.
        spec: The specification; ``horizon`` sets how far ahead.

    Returns:
        ``max(high[t+1 .. t+n]) / close[t] - 1``, ``nan`` for the final ``n``
        bars.

    Raises:
        ValidationError: If the horizon is not positive.

    Together with :func:`labels.forward_min <_forward_min>` this is what a
    stop-and-target study needs and what a forward return hides: two windows
    ending at the same price, one that rose ten per cent first and one that fell
    ten per cent first, have the same forward return and opposite outcomes.
    """
    horizon = _horizon(spec, default=20)
    close = context.chunk.close.astype(np.float64)
    view = _forward_windows(context.chunk.high.astype(np.float64), horizon)
    extreme = np.full(close.shape[0], np.nan, dtype=np.float64)
    if view is not None:
        extreme[: view.shape[0]] = view.max(axis=-1)
    return {"": safe_divide(extreme - close, close)}


@register_feature(
    "labels.forward_min",
    kind=FeatureKind.LABEL,
    summary="Lowest low over the next n bars, over the current close. READS THE FUTURE.",
    defaults={"horizon": 20},
)
def _forward_min(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the worst price reached over the coming bars.

    Args:
        context: The bars.
        spec: The specification; ``horizon`` sets how far ahead.

    Returns:
        ``min(low[t+1 .. t+n]) / close[t] - 1``, ``nan`` for the final ``n``
        bars.

    Raises:
        ValidationError: If the horizon is not positive.
    """
    horizon = _horizon(spec, default=20)
    close = context.chunk.close.astype(np.float64)
    view = _forward_windows(context.chunk.low.astype(np.float64), horizon)
    extreme = np.full(close.shape[0], np.nan, dtype=np.float64)
    if view is not None:
        extreme[: view.shape[0]] = view.min(axis=-1)
    return {"": safe_divide(extreme - close, close)}


@register_feature(
    "labels.triple_barrier",
    kind=FeatureKind.LABEL,
    summary="Which barrier was hit first over the next n bars: +1, -1 or 0. READS THE FUTURE.",
    defaults={"horizon": 20, "upper": 0.02, "lower": 0.02},
)
def _triple_barrier(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return which of three barriers the price reached first.

    Args:
        context: The bars.
        spec: The specification; ``horizon`` sets the time limit, ``upper`` the
            profit barrier as a fraction of the close, and ``lower`` the loss
            barrier as a positive fraction.

    Returns:
        ``+1`` when the upper barrier was reached first, ``-1`` when the lower
        was, ``0`` when neither was reached inside the horizon, and ``nan`` for
        the final ``n`` bars.

    Raises:
        ValidationError: If the horizon is not positive or either barrier is
            not.

    The only label here whose answer depends on the *path* rather than on two
    endpoints, which is what makes it the one that matches how a position is
    actually exited. A trade with a two-per-cent target and a two-per-cent stop
    does not care where the price is in twenty bars; it cares which level it
    touched first, and that is a different question with a different answer for
    a large share of all windows.

    Ties - both barriers reached inside the same bar - resolve to the **lower**
    barrier. The bar's own high and low give no ordering within it, and
    resolving in the favourable direction would produce a label that is
    optimistic exactly where the market was most volatile, which is the worst
    place available for an optimistic assumption.
    """
    horizon = _horizon(spec, default=20)
    upper = float(spec.value("upper"))
    lower = float(spec.value("lower"))
    if upper <= 0 or lower <= 0:
        message = "both triple-barrier levels must be positive fractions"
        raise ValidationError(
            message, context={"upper": upper, "lower": lower, "feature": spec.name}
        )

    close = context.chunk.close.astype(np.float64)
    highs = _forward_windows(context.chunk.high.astype(np.float64), horizon)
    lows = _forward_windows(context.chunk.low.astype(np.float64), horizon)
    result = np.full(close.shape[0], np.nan, dtype=np.float64)
    if highs is None or lows is None:
        return {"": result}

    rows = highs.shape[0]
    anchor = close[:rows][:, None]
    hit_upper = highs >= anchor * (1.0 + upper)
    hit_lower = lows <= anchor * (1.0 - lower)

    first_upper = _first_true(hit_upper, horizon)
    first_lower = _first_true(hit_lower, horizon)
    outcome = np.zeros(rows, dtype=np.float64)
    outcome = np.where(first_upper < first_lower, 1.0, outcome)
    outcome = np.where(first_lower <= first_upper, -1.0, outcome)
    outcome = np.where((first_upper >= horizon) & (first_lower >= horizon), 0.0, outcome)
    result[:rows] = outcome
    return {"": result}


def _first_true(mask: NDArray[np.bool_], horizon: int) -> NDArray[np.intp]:
    """Return the first column index at which each row is true.

    Args:
        mask: A ``(rows, horizon)`` boolean array.
        horizon: The row width, returned where no column is true.

    Returns:
        One index per row.

    ``argmax`` on a boolean row returns the first ``True``, and ``0`` when there
    is none - which is indistinguishable from a hit on the first bar. The
    ``any`` check is what separates them, and leaving it out is the classic way
    a barrier label reports every window as an immediate hit.
    """
    found = mask.any(axis=-1)
    return np.where(found, mask.argmax(axis=-1), horizon).astype(np.intp)
