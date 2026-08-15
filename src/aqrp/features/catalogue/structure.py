"""Bar-structure features: range, body, wicks and gaps.

The geometry of the bar itself, which is information the four prices carry and
a close-to-close series throws away entirely. A bar that opened at its low and
closed at its high is a different event from one that opened at its high, fell
two per cent and recovered - and both have the same close and the same range.

Everything here is expressed as a **fraction of the bar's own range or of its
price**, never in price units. A range of 12 points means one thing on an index
at 4000 and another on an FX pair at 1.08, and a feature quoted in points cannot
be pooled across instruments or across a decade of one instrument.

The gap features are separated from the range features because a gap is a
property of the *join* between two bars rather than of either one, and because
on an unbroken intraday series every gap is zero - which makes them the cheapest
available check that a series really is unbroken.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from aqrp.features.kernels import rolling_mean, safe_divide, shift
from aqrp.features.registry import register_feature
from aqrp.features.spec import FeatureKind

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from aqrp.features.context import FeatureContext
    from aqrp.features.registry import FeatureOutput
    from aqrp.features.spec import FeatureSpec

__all__: list[str] = []


def _range(context: FeatureContext) -> NDArray[np.float64]:
    """Return the bar's high-low range.

    Args:
        context: The bars.

    Returns:
        The range in price units.
    """
    return context.chunk.high - context.chunk.low


@register_feature(
    "structure.range",
    kind=FeatureKind.RANGE,
    summary="High minus low, as a fraction of the close.",
)
def _relative_range(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the bar's range relative to its close.

    Args:
        context: The bars.
        spec: The specification, which takes no parameters.

    Returns:
        A fraction, comparable across instruments and price levels.
    """
    del spec
    return {"": safe_divide(_range(context), context.chunk.close)}


@register_feature(
    "structure.body",
    kind=FeatureKind.RANGE,
    summary="Signed open-to-close move as a fraction of the bar's range.",
)
def _body(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the bar's body as a signed fraction of its range.

    Args:
        context: The bars.
        spec: The specification, which takes no parameters.

    Returns:
        A value in ``[-1, 1]``: ``+1`` for a bar that opened at its low and
        closed at its high, ``-1`` for the reverse, near zero for a bar that
        travelled and returned.
    """
    del spec
    chunk = context.chunk
    return {"": safe_divide(chunk.close - chunk.open, _range(context))}


@register_feature(
    "structure.upper_wick",
    kind=FeatureKind.RANGE,
    summary="Distance from the bar's top to the higher of its open and close, over its range.",
)
def _upper_wick(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the upper wick as a fraction of the range.

    Args:
        context: The bars.
        spec: The specification, which takes no parameters.

    Returns:
        A value in ``[0, 1]``: how much of the bar's travel was above the
        open-close band and was given back.
    """
    del spec
    chunk = context.chunk
    body_top = np.maximum(chunk.open, chunk.close)
    return {"": safe_divide(chunk.high - body_top, _range(context))}


@register_feature(
    "structure.lower_wick",
    kind=FeatureKind.RANGE,
    summary="Distance from the lower of open and close to the bar's bottom, over its range.",
)
def _lower_wick(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the lower wick as a fraction of the range.

    Args:
        context: The bars.
        spec: The specification, which takes no parameters.

    Returns:
        A value in ``[0, 1]``.
    """
    del spec
    chunk = context.chunk
    body_bottom = np.minimum(chunk.open, chunk.close)
    return {"": safe_divide(body_bottom - chunk.low, _range(context))}


@register_feature(
    "structure.close_position",
    kind=FeatureKind.RANGE,
    summary="Where the close sits within the bar's own range, 0 at the low and 1 at the high.",
)
def _close_position(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the close's position within the bar.

    Args:
        context: The bars.
        spec: The specification, which takes no parameters.

    Returns:
        A value in ``[0, 1]``, ``nan`` for a bar with no range.
    """
    del spec
    chunk = context.chunk
    return {"": safe_divide(chunk.close - chunk.low, _range(context))}


@register_feature(
    "structure.range_expansion",
    kind=FeatureKind.RANGE,
    summary="This bar's range relative to the trailing average range.",
    defaults={"window": 20},
    warmup=lambda spec: int(spec.value("window", 20)) - 1,
)
def _range_expansion(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the bar's range relative to its trailing average.

    Args:
        context: The bars.
        spec: The specification; ``window`` sets the lookback.

    Returns:
        A ratio above one when the bar is wider than usual.
    """
    window = int(spec.value("window"))
    span = _range(context)
    return {"": safe_divide(span, rolling_mean(span, window))}


@register_feature(
    "structure.gap",
    kind=FeatureKind.GAP,
    summary="Open less the previous close, as a fraction of that close.",
)
def _gap(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the gap from the previous close to this bar's open.

    Args:
        context: The bars.
        spec: The specification, which takes no parameters.

    Returns:
        A signed fraction. Identically zero on an unbroken intraday series,
        which makes this the cheapest available check that a series really is
        unbroken.
    """
    del spec
    previous = shift(context.chunk.close, 1)
    return {"": safe_divide(context.chunk.open - previous, previous)}


@register_feature(
    "structure.gap_over_range",
    kind=FeatureKind.GAP,
    summary="The gap measured in units of the recent average range.",
    defaults={"window": 20},
    warmup=lambda spec: int(spec.value("window", 20)),
)
def _gap_over_range(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return the gap scaled by the trailing average range.

    Args:
        context: The bars.
        spec: The specification; ``window`` sets the lookback.

    Returns:
        The gap in units of a typical bar's travel.

    A one-per-cent gap in a market whose bars usually move a tenth of a per cent
    is an event, and in one whose bars usually move two per cent it is nothing.
    Scaling by the recent range is what makes the two distinguishable, and it is
    why this exists alongside the plain gap rather than instead of it.
    """
    window = int(spec.value("window"))
    previous = shift(context.chunk.close, 1)
    gap = context.chunk.open - previous
    return {"": safe_divide(gap, rolling_mean(context.true_range(), window))}


@register_feature(
    "structure.gap_filled",
    kind=FeatureKind.GAP,
    summary="Whether the bar traded back through the previous close: 1 or 0.",
)
def _gap_filled(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return whether the bar closed its own opening gap.

    Args:
        context: The bars.
        spec: The specification, which takes no parameters.

    Returns:
        ``1.0`` when the bar's range contains the previous close, ``0.0``
        otherwise, ``nan`` for the first bar.

    Uses only the current bar's own high and low, so it reads no future
    information: whether *this* bar traded back through the previous close is
    known when this bar closes.
    """
    del spec
    chunk = context.chunk
    previous = shift(chunk.close, 1)
    filled = (chunk.low <= previous) & (previous <= chunk.high)
    return {"": np.where(np.isfinite(previous), filled.astype(np.float64), np.nan)}


@register_feature(
    "structure.inside_bar",
    kind=FeatureKind.RANGE,
    summary="Whether the bar's range sits entirely inside the previous bar's: 1 or 0.",
)
def _inside_bar(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
    """Return whether the bar is contained by its predecessor.

    Args:
        context: The bars.
        spec: The specification, which takes no parameters.

    Returns:
        ``1.0`` for an inside bar, ``0.0`` otherwise, ``nan`` for the first bar.
    """
    del spec
    chunk = context.chunk
    previous_high = shift(chunk.high, 1)
    previous_low = shift(chunk.low, 1)
    inside = (chunk.high <= previous_high) & (chunk.low >= previous_low)
    return {"": np.where(np.isfinite(previous_high), inside.astype(np.float64), np.nan)}
