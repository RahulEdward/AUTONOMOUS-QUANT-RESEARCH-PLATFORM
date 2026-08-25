"""Module 028 - Charting.

**Module 028 draws what it is given; it does not work anything out.**

That sentence is the package. Everything below it is a consequence.

Scope
    Declarative, deterministic chart specifications and the renderers that turn
    them into text. Equity curves, drawdowns, trades, distributions, exposures,
    costs and benchmark comparisons - each a :class:`ChartSpec` built from numbers
    a caller already has, fingerprinted to a ``ch-`` identifier derived from
    nothing but itself.

What it does
    Separates the specification from its rendering, so a report can cite a chart
    by identifier and a reader can check years later that the picture in front of
    them is the one that was cited. Derives every identifier from content, with no
    clock in one. Keeps a missing value missing: a point is a number, or it is
    ``UNDEFINED``, or it is ``NOT_APPLICABLE``, and a joined line **breaks** at
    the last two rather than bridging them. Preserves declared order everywhere -
    series draw order, axis categories, annotation order. Round-trips through
    canonical JSON, losslessly, so the JSON renderer's output rebuilds the chart
    it came from. Emits SVG whose every coordinate is computed from the
    specification, so the same chart renders to the same bytes on any machine.

What it does not do
    It does not compute. No cumulative sum that would turn returns into equity,
    no running maximum that would turn equity into a drawdown, no binning that
    would turn observations into a histogram, no totalling of costs, no excess
    return against a benchmark. Each of those has a choice inside it, and the
    choices belong to Modules 019-021 where they are recorded against a
    configuration somebody wrote down. It does not rank, sort by outcome, or mark
    one series as the important one. It does not choose an axis scale, invent a
    bound, generate an annotation or write a caption. It never fills a gap.

Where a judgement belongs
    With whoever produced the numbers. A chart that decided which line mattered
    would be making an argument in the one layer nobody audits, and a reader
    could not tell the difference between an emphasis somebody chose and one the
    renderer applied.

Boundary
    Layer: **application**.
    It imports **no application package at all** - not :mod:`aqrp.statistics`, not
    :mod:`aqrp.engine`, not :mod:`aqrp.reporting` above it. Every reference to
    another module's work is an opaque identifier. A charting layer that could
    import the statistics engine could compute the metric it was supposed to be
    handed, and nothing in the artefact would show it had. See the
    ``charting-draws-and-does-not-decide`` boundary in ``architecture.yaml`` and
    ``docs/adr/0040-a-report-presents-and-does-not-judge.md``.

See ``docs/REPORTING.md`` for the full account and ``docs/ROADMAP.md`` for this
module's dependencies, deliverables and completion criteria.
"""

from __future__ import annotations

from aqrp.charting.catalogue import (
    benchmark_chart,
    cost_chart,
    distribution_chart,
    drawdown_chart,
    equity_curve_chart,
    exposure_chart,
    trade_chart,
)
from aqrp.charting.enums import (
    AnnotationKind,
    AxisScale,
    AxisSide,
    ChartFormat,
    ChartType,
    PointStatus,
    SeriesRole,
)
from aqrp.charting.errors import (
    ChartDataError,
    ChartError,
    ChartRenderError,
    ChartSpecError,
    ForbiddenCapabilityError,
)
from aqrp.charting.frame import (
    DEFAULT_MARGIN,
    ChartAnnotation,
    ChartAxis,
    ChartLayout,
    LegendPlacement,
)
from aqrp.charting.identity import (
    CHARTING_ENGINE_VERSION,
    annotation_identity,
    axis_identity,
    chart_identity,
    content_digest,
    layout_identity,
    series_identity,
)
from aqrp.charting.render import (
    SERIES_PALETTE,
    ChartRenderer,
    JsonChartRenderer,
    RenderedChart,
    SvgChartRenderer,
)
from aqrp.charting.serialization import CHART_SCHEMA_VERSION, SUPPORTED_SCHEMA_VERSIONS
from aqrp.charting.series import ChartData, ChartSeries
from aqrp.charting.spec import ChartSpec

__all__ = [
    "CHARTING_ENGINE_VERSION",
    "CHART_SCHEMA_VERSION",
    "DEFAULT_MARGIN",
    "SERIES_PALETTE",
    "SUPPORTED_SCHEMA_VERSIONS",
    "AnnotationKind",
    "AxisScale",
    "AxisSide",
    "ChartAnnotation",
    "ChartAxis",
    "ChartData",
    "ChartDataError",
    "ChartError",
    "ChartFormat",
    "ChartLayout",
    "ChartRenderError",
    "ChartRenderer",
    "ChartSeries",
    "ChartSpec",
    "ChartSpecError",
    "ChartType",
    "ForbiddenCapabilityError",
    "JsonChartRenderer",
    "LegendPlacement",
    "PointStatus",
    "RenderedChart",
    "SeriesRole",
    "SvgChartRenderer",
    "annotation_identity",
    "axis_identity",
    "benchmark_chart",
    "chart_identity",
    "content_digest",
    "cost_chart",
    "distribution_chart",
    "drawdown_chart",
    "equity_curve_chart",
    "exposure_chart",
    "layout_identity",
    "series_identity",
    "trade_chart",
]
