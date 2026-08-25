"""Turning a specification into output, without touching what it says.

:class:`ChartRenderer` is a Protocol, and the two implementations here are
deliberately the only two: canonical JSON and SVG. Both are text, both are
byte-identical for the same specification, and neither reads a clock, a font
metric, a locale or an environment variable.

**A renderer is a pure function of its specification.** It does not filter points,
fill gaps, choose a scale, pick a colour by meaning, or reorder series. The one
thing it is permitted to compute is *geometry* - where a value sits in pixels -
and even that is derived from the axis bounds, which are the caller's when stated
and fitted from the supplied data when not. When they are fitted, the fitted
bounds are written into the output so a reader can see what the picture was drawn
against.

**Gaps break lines.** :meth:`SvgChartRenderer.render` emits a separate path
segment either side of an undefined point rather than one path across it. This is
the single most consequential line of rendering code in the module: a bridged gap
is a claim the data does not support, and once it is drawn nobody can tell.

**There is no raster output.** A PNG needs a rasteriser, a rasteriser needs fonts,
and font rendering differs between machines - so a PNG could not be promised
byte-identical, and a chart whose bytes differ between runs cannot be cited by
digest. A caller who needs one converts the SVG downstream, where the
non-determinism is visible and owned. This is recorded as a limitation in
``docs/REPORTING.md`` rather than worked around.

**Colour carries no meaning.** The palette is positional - the *n*-th series gets
the *n*-th colour - and is never chosen by role, sign or magnitude. Colouring
gains green and losses red would be the renderer asserting which outcomes are
good.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final, Protocol, runtime_checkable
from xml.sax.saxutils import escape

from aqrp.charting.enums import ChartFormat, ChartType
from aqrp.charting.errors import ChartRenderError
from aqrp.charting.serialization import stamp
from aqrp.utils.hashing import canonical_json, hash_value

if TYPE_CHECKING:
    from collections.abc import Sequence

    from aqrp.charting.series import ChartSeries
    from aqrp.charting.spec import ChartSpec

__all__ = [
    "SERIES_PALETTE",
    "ChartRenderer",
    "JsonChartRenderer",
    "RenderedChart",
    "SvgChartRenderer",
]

#: The colours series are drawn in, applied **by position and never by meaning**.
#: The first series gets the first colour whether it gained or lost, whether it is
#: the subject or a benchmark. A palette keyed on outcome would be the renderer
#: telling the reader which line to approve of.
SERIES_PALETTE: Final[tuple[str, ...]] = (
    "#3b6ea5",
    "#a5643b",
    "#4f8a5b",
    "#8a4f7d",
    "#7d7d3b",
    "#3b7d8a",
)


class RenderedChart:
    """The output of one render, with the specification it came from named.

    Attributes:
        chart_id: The ``ch-`` identifier of the specification rendered.
        chart_format: Which form this is.
        content: The rendered text.
        fitted_bounds: The axis bounds actually used, per side, for any axis
            whose bounds the caller did not state. Empty when every axis was
            pinned. Recorded because a reader comparing two fitted charts needs
            to know they were drawn against different ranges.

    Example:
        >>> from aqrp.charting.catalogue import equity_curve_chart
        >>> spec = equity_curve_chart(x=(0.0, 1.0), equity=(1.0, 1.1))
        >>> out = JsonChartRenderer().render(spec)
        >>> out.chart_id == spec.chart_id
        True
        >>> out.chart_format
        <ChartFormat.SPEC_JSON: 'spec_json'>
    """

    __slots__ = ("chart_format", "chart_id", "content", "fitted_bounds")

    def __init__(
        self,
        *,
        chart_id: str,
        chart_format: ChartFormat,
        content: str,
        fitted_bounds: dict[str, tuple[float, float]] | None = None,
    ) -> None:
        """Store one rendered chart.

        Args:
            chart_id: The specification's identifier.
            chart_format: Which form this is.
            content: The rendered text.
            fitted_bounds: Bounds the renderer had to fit, per axis side.
        """
        self.chart_id = chart_id
        self.chart_format = chart_format
        self.content = content
        self.fitted_bounds = dict(fitted_bounds or {})

    @property
    def content_digest(self) -> str:
        """Return the digest of the rendered bytes.

        Returns:
            A digest over the format and the content. Distinct from
            :attr:`chart_id`, deliberately: the chart identity says *what was
            specified* and survives a renderer improvement, whereas this says
            *what came out* and does not. A caller archiving an artefact wants
            both.
        """
        return hash_value({"format": self.chart_format.value, "content": self.content})

    def describe(self) -> dict[str, Any]:
        """Return the render as a JSON-ready mapping, content excluded.

        Returns:
            The identifiers, the format, the content length and any fitted
            bounds. The content itself is excluded because this is the record
            that goes into a report manifest beside the artefact, not the
            artefact.
        """
        return stamp(
            {
                "chart_id": self.chart_id,
                "format": self.chart_format.value,
                "content_digest": self.content_digest,
                "content_length": len(self.content),
                "fitted_bounds": {
                    side: list(bounds) for side, bounds in sorted(self.fitted_bounds.items())
                },
            }
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.chart_format.value} {self.chart_id} ({len(self.content)} chars)"


@runtime_checkable
class ChartRenderer(Protocol):
    """What every chart renderer provides.

    A Protocol rather than a base class, so a caller can supply their own back
    end - an interactive one, a house-style SVG, a LaTeX emitter - without
    inheriting from anything here and without this package knowing it exists.

    Two rules bind any implementation, and neither can be checked mechanically
    from outside, so they are stated as the contract:

    1. **Render is a pure function of the specification.** The same specification
       renders to the same bytes, on any machine, in any year. No clock, no
       locale, no environment, no randomness, no filesystem.
    2. **Render changes nothing.** A renderer may compute geometry; it may not
       fill a gap, drop a point, reorder a series or choose what to emphasise.
    """

    @property
    def chart_format(self) -> ChartFormat:
        """Return the form this renderer emits."""
        ...

    def render(self, spec: ChartSpec) -> RenderedChart:
        """Return the rendered form of a specification.

        Args:
            spec: The chart to render.

        Returns:
            The rendered output.

        Raises:
            ChartRenderError: If this renderer cannot draw this specification.
        """
        ...


class JsonChartRenderer:
    """Emits the specification itself, as canonical JSON.

    The reference renderer, and the one every other renderer is checked against:
    its output *is* the chart, losslessly, so a caller can rebuild a
    :class:`~aqrp.charting.spec.ChartSpec` from it and get the same ``ch-``.

    Example:
        >>> from aqrp.charting.catalogue import drawdown_chart
        >>> from aqrp.charting.spec import ChartSpec
        >>> import json
        >>> spec = drawdown_chart(x=(0.0, 1.0), drawdown=(0.0, -0.05))
        >>> out = JsonChartRenderer().render(spec)
        >>> ChartSpec.from_dict(json.loads(out.content)).chart_id == spec.chart_id
        True
    """

    @property
    def chart_format(self) -> ChartFormat:
        """Return :attr:`~aqrp.charting.enums.ChartFormat.SPEC_JSON`."""
        return ChartFormat.SPEC_JSON

    def render(self, spec: ChartSpec) -> RenderedChart:
        """Return the specification as canonical JSON.

        Args:
            spec: The chart to render.

        Returns:
            The rendered output. Byte-identical for the same specification,
            because ``canonical_json`` sorts keys and fixes number formatting.
        """
        return RenderedChart(
            chart_id=spec.chart_id,
            chart_format=ChartFormat.SPEC_JSON,
            content=canonical_json(spec.to_dict()),
        )


class SvgChartRenderer:
    """Emits deterministic SVG for the shapes that can be drawn without a font engine.

    Supports ``LINE``, ``STEP``, ``AREA``, ``SCATTER``, ``BAR`` and ``HISTOGRAM``.
    ``CANDLESTICK`` is refused rather than approximated: drawing it needs four
    values per x and :class:`~aqrp.charting.series.ChartData` carries one, so a
    caller wanting candles supplies four series or uses a renderer of their own.

    **Text is placed, not measured.** Labels are emitted with anchors and let the
    viewer's font do the rest, because measuring a string needs font metrics and a
    chart whose geometry depended on installed fonts would not be reproducible.
    The trade is that a very long axis label can overflow its margin; that is
    visible, and it is preferable to a specification that renders differently on
    two machines.

    Example:
        >>> from aqrp.charting.catalogue import equity_curve_chart
        >>> spec = equity_curve_chart(x=(0.0, 1.0, 2.0), equity=(1.0, None, 1.2))
        >>> out = SvgChartRenderer().render(spec)
        >>> out.content.startswith("<svg")
        True
        >>> out.content == SvgChartRenderer().render(spec).content
        True
    """

    @property
    def chart_format(self) -> ChartFormat:
        """Return :attr:`~aqrp.charting.enums.ChartFormat.SVG`."""
        return ChartFormat.SVG

    def render(self, spec: ChartSpec) -> RenderedChart:
        """Return the specification as SVG markup.

        Args:
            spec: The chart to render.

        Returns:
            The rendered output, with any fitted axis bounds recorded on it.

        Raises:
            ChartRenderError: If any series asks for ``CANDLESTICK``, which this
                renderer cannot draw from one value per x.
        """
        for entry in spec.series:
            shape = entry.chart_type or spec.chart_type
            if shape is ChartType.CANDLESTICK:
                message = "this renderer cannot draw a candlestick from one value per point"
                raise ChartRenderError(
                    message,
                    context={"series": entry.name, "chart_id": spec.chart_id},
                )

        layout = spec.layout
        left_margin = layout.margin.get("left", 64)
        top_margin = layout.margin.get("top", 24)
        x_bounds, x_fitted = _bounds(spec, axis="bottom")
        y_bounds, y_fitted = _bounds(spec, axis="left")

        opening = (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{layout.width}" '
            f'height="{layout.height}" viewBox="0 0 {layout.width} {layout.height}" '
            f'role="img" aria-label="{escape(spec.title)}">'
        )
        parts: list[str] = [opening, f"<title>{escape(spec.title)}</title>"]
        if spec.subtitle:
            parts.append(f"<desc>{escape(spec.subtitle)}</desc>")
        parts.append(
            f'<rect x="0" y="0" width="{layout.width}" height="{layout.height}" fill="#ffffff"/>'
        )
        parts.append(
            f'<g transform="translate({left_margin},{top_margin})" '
            f'data-plot-width="{layout.plot_width}" data-plot-height="{layout.plot_height}">'
        )

        for index, entry in enumerate(spec.series):
            colour = SERIES_PALETTE[index % len(SERIES_PALETTE)]
            shape = entry.chart_type or spec.chart_type
            parts.extend(
                _draw(
                    entry,
                    shape=shape,
                    colour=colour,
                    x_bounds=x_bounds,
                    y_bounds=y_bounds,
                    width=layout.plot_width,
                    height=layout.plot_height,
                )
            )

        parts.append("</g>")
        parts.append("</svg>")

        fitted: dict[str, tuple[float, float]] = {}
        if x_fitted:
            fitted["bottom"] = x_bounds
        if y_fitted:
            fitted["left"] = y_bounds
        return RenderedChart(
            chart_id=spec.chart_id,
            chart_format=ChartFormat.SVG,
            content="".join(parts),
            fitted_bounds=fitted,
        )


def _bounds(spec: ChartSpec, *, axis: str) -> tuple[tuple[float, float], bool]:
    """Return the range an axis is drawn against, and whether it was fitted.

    Args:
        spec: The chart.
        axis: ``"bottom"`` or ``"left"``.

    Returns:
        The ``(minimum, maximum)`` pair and a flag saying whether the renderer
        had to fit it. A stated bound always wins; a fitted one is derived from
        the supplied values alone and is reported on the output, because a fitted
        axis is a rendering decision and a reader is entitled to see it.

        A degenerate range - one distinct value, or none - is widened by one unit
        so that division by zero cannot occur. The widening is symmetric and does
        not move the data.
    """
    declared = spec.axis_for(axis)
    if declared is not None and declared.minimum is not None and declared.maximum is not None:
        return (declared.minimum, declared.maximum), False

    values: list[float] = []
    for entry in spec.series:
        if axis == "bottom":
            values.extend(entry.data.x)
        else:
            values.extend(value for value in entry.data.y if value is not None)
    if not values:
        return (0.0, 1.0), True
    low, high = min(values), max(values)
    if declared is not None and declared.minimum is not None:
        low = declared.minimum
    if declared is not None and declared.maximum is not None:
        high = declared.maximum
    if low == high:
        return (low - 0.5, high + 0.5), True
    return (low, high), True


def _project(value: float, *, bounds: tuple[float, float], extent: int, invert: bool) -> float:
    """Map one value onto one pixel axis.

    Args:
        value: The data value.
        bounds: The ``(minimum, maximum)`` range being drawn.
        extent: The pixel length of the axis.
        invert: Whether larger values move towards zero, which is true for the y
            axis because SVG's origin is at the top.

    Returns:
        The pixel position, rounded to three decimals so that the same
        specification produces the same bytes on any platform's float formatting.
    """
    low, high = bounds
    span = high - low
    fraction = 0.0 if span == 0 else (value - low) / span
    position = (1.0 - fraction) * extent if invert else fraction * extent
    return round(position, 3)


def _draw(
    series: ChartSeries,
    *,
    shape: ChartType,
    colour: str,
    x_bounds: tuple[float, float],
    y_bounds: tuple[float, float],
    width: int,
    height: int,
) -> list[str]:
    """Return the SVG elements for one series.

    Args:
        series: The series to draw.
        shape: The shape to draw it as.
        colour: The stroke or fill colour, chosen by position.
        x_bounds: The horizontal range.
        y_bounds: The vertical range.
        width: The plot width in pixels.
        height: The plot height in pixels.

    Returns:
        The elements, as strings. **A joined shape emits one path per unbroken
        run of defined points**, so an undefined value leaves a visible gap
        rather than a straight line across it.
    """
    points: list[tuple[float, float] | None] = []
    for x_value, y_value, status in zip(
        series.data.x, series.data.y, series.data.status, strict=True
    ):
        if not status.has_value or y_value is None:
            points.append(None)
            continue
        points.append(
            (
                _project(x_value, bounds=x_bounds, extent=width, invert=False),
                _project(y_value, bounds=y_bounds, extent=height, invert=True),
            )
        )

    label = escape(series.name)
    elements: list[str] = [f'<g data-series="{label}" data-series-id="{series.series_id}">']

    if shape in {ChartType.LINE, ChartType.STEP, ChartType.AREA}:
        for run in _runs(points):
            path = _path(run, stepped=shape is ChartType.STEP)
            if shape is ChartType.AREA:
                baseline = _project(
                    series.baseline if series.baseline is not None else y_bounds[0],
                    bounds=y_bounds,
                    extent=height,
                    invert=True,
                )
                closed = f"{path} L {run[-1][0]} {baseline} L {run[0][0]} {baseline} Z"
                elements.append(f'<path d="{closed}" fill="{colour}" fill-opacity="0.25"/>')
            elements.append(f'<path d="{path}" fill="none" stroke="{colour}" stroke-width="1.5"/>')
    elif shape is ChartType.SCATTER:
        elements.extend(
            f'<circle cx="{point[0]}" cy="{point[1]}" r="2.5" fill="{colour}"/>'
            for point in points
            if point is not None
        )
    else:
        zero = _project(0.0, bounds=y_bounds, extent=height, invert=True)
        slot = width / max(len(points), 1)
        bar_width = round(slot * 0.7, 3)
        for index, point in enumerate(points):
            if point is None:
                continue
            left = round(index * slot + (slot - bar_width) / 2, 3)
            top = min(point[1], zero)
            bar_height = round(abs(zero - point[1]), 3)
            elements.append(
                f'<rect x="{left}" y="{round(top, 3)}" width="{bar_width}" '
                f'height="{bar_height}" fill="{colour}"/>'
            )

    elements.append("</g>")
    return elements


def _runs(
    points: Sequence[tuple[float, float] | None],
) -> list[list[tuple[float, float]]]:
    """Split a point column into unbroken runs of defined points.

    Args:
        points: The projected points, ``None`` where there is no value.

    Returns:
        The runs, in order, each with at least one point. **This is where a gap
        becomes a gap**: a joined shape draws one path per run, so an undefined
        value is never bridged.
    """
    runs: list[list[tuple[float, float]]] = []
    current: list[tuple[float, float]] = []
    for point in points:
        if point is None:
            if current:
                runs.append(current)
                current = []
            continue
        current.append(point)
    if current:
        runs.append(current)
    return runs


def _path(run: Sequence[tuple[float, float]], *, stepped: bool) -> str:
    """Return the SVG path data for one unbroken run.

    Args:
        run: The projected points.
        stepped: Whether to move horizontally then vertically, holding each value
            until the next - the honest shape for a quantity that changes in
            steps.

    Returns:
        The ``d`` attribute.
    """
    first = run[0]
    parts = [f"M {first[0]} {first[1]}"]
    previous = first
    for point in run[1:]:
        if stepped:
            parts.append(f"L {point[0]} {previous[1]}")
        parts.append(f"L {point[0]} {point[1]}")
        previous = point
    return " ".join(parts)
