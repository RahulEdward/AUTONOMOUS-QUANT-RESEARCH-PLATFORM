"""Typed failures the charting layer raises.

Four kinds, separated because the correct response to each differs.

**A specification cannot be built.** :class:`ChartSpecError`, raised at
construction: a series with no name, an axis whose bounds run backwards, an
annotation pointing at a series the chart does not hold, a point whose value is
absent while its status says it is present. Raised where the value is built
rather than where it is rendered, because a malformed specification discovered at
render time has already been fingerprinted and possibly stored.

**A specification and its data disagree.** :class:`ChartDataError`. A series whose
x and y lengths differ, a categorical axis whose categories do not cover the
values plotted, two series claiming the same identity with different points.
Its own type because the remedy is different: the specification is well-formed
and the data behind it is not, so the caller has to go back to whatever produced
the numbers rather than to the chart.

**A renderer cannot produce output.** :class:`ChartRenderError`. An unsupported
chart type, a format the renderer does not implement, a layout it cannot satisfy.
Never raised for *aesthetic* reasons - a renderer that refused an ugly chart would
be making a judgement, and this layer does not make judgements.

**Something asked this layer to decide.** :class:`ForbiddenCapabilityError`.
Raised by :mod:`aqrp.reporting.guard` when a public name in this package claims a
capability Module 028 must not have - ranking series, selecting a best result,
scoring a strategy. Its own type because it is an architecture violation rather
than a programming mistake, and the message names what the layer refuses.
"""

from __future__ import annotations

from aqrp.core.errors import PlatformError

__all__ = [
    "ChartDataError",
    "ChartError",
    "ChartRenderError",
    "ChartSpecError",
    "ForbiddenCapabilityError",
]


class ChartError(PlatformError):
    """Base class for every failure originating in the charting layer."""


class ChartSpecError(ChartError):
    """A chart specification cannot be built from what was supplied.

    A series with a blank name, an axis whose maximum precedes its minimum, an
    annotation naming a series the chart does not hold, a layout with a
    non-positive dimension, or a point declaring a value while its status says
    there is none. Raised at construction so that a malformed specification never
    reaches a digest.
    """


class ChartDataError(ChartError):
    """A specification is well-formed and the data behind it is not.

    Mismatched x and y lengths, a category axis that does not cover what is
    plotted against it, or two series claiming one identity with different
    points. Kept apart from :class:`ChartSpecError` because the remedy is to
    return to whatever produced the numbers, not to the chart.
    """


class ChartRenderError(ChartError):
    """A renderer cannot produce output for this specification.

    An unsupported chart type, an output format the renderer does not implement,
    a layout it cannot satisfy. **Never raised because a chart would look bad** -
    that would be an aesthetic judgement, and a layer that made one would be
    deciding what a reader should see.
    """


class ForbiddenCapabilityError(ChartError):
    """A public name in this package claims a capability Module 028 must not have.

    Ranking series, selecting a best result, scoring a strategy, recommending
    anything. An architecture violation rather than a programming mistake, which
    is why it has its own type and why the message names the layer the judgement
    belongs to.
    """
