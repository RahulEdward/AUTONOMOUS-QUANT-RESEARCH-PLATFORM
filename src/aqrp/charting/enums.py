"""The closed vocabularies a chart specification is written in.

Six enumerations, each naming a distinction a renderer has to be able to make
from the specification alone, without asking what the numbers mean.

**A chart type is a shape, not an interpretation.** :class:`ChartType` says
``LINE`` or ``BAR``; it never says "equity curve" or "drawdown", because those are
claims about what the numbers *are* and this layer is handed numbers. The named
charts in :mod:`aqrp.charting.catalogue` supply the meaning, by naming their
series and axes - which is the caller's assertion, recorded, not this layer's
inference.

**Three absences are deliberate.**

*There is no ``AUTO`` anywhere.* Not for the axis scale, not for the bounds, not
for the layout. An automatically chosen log scale would change what a reader sees
about a drawdown without anybody recording the choice, and two runs of the same
study could then produce two different-looking charts from identical data. Every
choice here is the caller's or it is the documented default.

*There is no ``BEST``, ``HIGHLIGHT`` or ``PRIMARY`` series role.* A chart that
could mark one of five parameter sets as the important one would be selecting a
winner in the rendering layer, where nobody would think to look for it.
:class:`SeriesRole` distinguishes a *subject* from a *benchmark* from a *reference
band*, which is a fact about what the caller supplied.

*There is no ``MISSING`` point that is also a number.* :class:`PointStatus` keeps
the three states Module 019 already uses - present, undefined, not applicable -
so a gap in an equity curve stays a gap. A renderer that plotted an undefined
Sharpe ratio as zero would be inventing a result, and the reader could not tell.
"""

from __future__ import annotations

import enum

__all__ = [
    "AnnotationKind",
    "AxisScale",
    "AxisSide",
    "ChartFormat",
    "ChartType",
    "PointStatus",
    "SeriesRole",
]


class ChartType(enum.StrEnum):
    """The shape a series is drawn as.

    Deliberately generic. A ``LINE`` is a line whether it carries equity, exposure
    or a rolling standard deviation; what the line *means* comes from the series
    name and the axis labels the caller supplied, which are recorded rather than
    inferred.
    """

    LINE = "line"
    """Points joined in x order."""

    STEP = "step"
    """Points joined by horizontal segments - the honest shape for a quantity that
    holds a value until it changes, such as a position size or an exposure."""

    AREA = "area"
    """A line with the region between it and a baseline filled. The baseline is
    stated on the series, never assumed to be zero: a drawdown area filled to zero
    and one filled to the running peak are different charts."""

    BAR = "bar"
    """A discrete value per category or per interval."""

    SCATTER = "scatter"
    """Unjoined points, for a relationship rather than a progression."""

    HISTOGRAM = "histogram"
    """Counts per bucket. **The buckets are supplied**, never computed here -
    choosing a bin width changes the shape of a return distribution, and a bin
    width chosen by the renderer is an analytical decision nobody recorded."""

    CANDLESTICK = "candlestick"
    """Open, high, low and close per interval."""

    @property
    def joins_points(self) -> bool:
        """Return whether this shape connects consecutive points.

        Returns:
            ``True`` for ``LINE``, ``STEP`` and ``AREA``. A renderer needs it to
            decide how to treat a gap: a joined shape must **break** at an
            undefined point rather than bridging it, because a bridged gap is a
            line the data does not support.

        Example:
            >>> ChartType.LINE.joins_points
            True
            >>> ChartType.SCATTER.joins_points
            False
        """
        return self in {ChartType.LINE, ChartType.STEP, ChartType.AREA}


class AxisScale(enum.StrEnum):
    """How an axis maps values to positions."""

    LINEAR = "linear"
    """Equal value differences occupy equal distance. The default everywhere."""

    LOG = "log"
    """Equal ratios occupy equal distance. Stated by the caller and never chosen
    here: a log axis makes a 50% drawdown look like a 25% one, and the choice
    belongs to whoever is answerable for the chart."""

    TIME = "time"
    """Positions come from instants. Ordering is chronological and explicit."""

    CATEGORY = "category"
    """Positions come from a stated, ordered list of categories. The order is the
    caller's; nothing here sorts categories, because sorting bars by height is
    ranking."""


class AxisSide(enum.StrEnum):
    """Where an axis is drawn, and therefore which series it governs."""

    BOTTOM = "bottom"
    """The primary x axis."""

    LEFT = "left"
    """The primary y axis."""

    RIGHT = "right"
    """A secondary y axis, for a series in different units. Explicit because two
    series on one axis in different units is the most common way a chart misleads
    without anybody intending it."""


class AnnotationKind(enum.StrEnum):
    """What a mark added to a chart refers to."""

    POINT = "point"
    """One coordinate - a trade entry, a regime change, a single observation."""

    VERTICAL_LINE = "vertical_line"
    """One x position across the plot - a split date, a sample boundary."""

    HORIZONTAL_LINE = "horizontal_line"
    """One y position across the plot - a threshold the caller stated."""

    BAND = "band"
    """A region between two x or two y positions - an out-of-sample window, a
    confidence interval somebody computed elsewhere and supplied."""

    TEXT = "text"
    """A label at a coordinate. The text is the caller's; nothing here writes
    one."""


class SeriesRole(enum.StrEnum):
    """What a series is, relative to the others on the chart.

    Three members, and none of them means "the important one". A chart may carry
    six subjects and no benchmark, or one subject and four references; the roles
    describe what the caller supplied and imply no ordering between them.
    """

    SUBJECT = "subject"
    """Something the report is about."""

    BENCHMARK = "benchmark"
    """A comparison the caller nominated. **Nominated, never chosen here** - a
    benchmark selected by the charting layer would be a benchmark selected after
    seeing the result."""

    REFERENCE = "reference"
    """A band, envelope or baseline supplied for context - a perturbation
    envelope, a stated threshold, a zero line."""


class PointStatus(enum.StrEnum):
    """Whether a point carries a number, and if not, which kind of absence.

    The same three states Module 019 uses for a metric value, mirrored here
    because this package imports no application package and must still carry the
    distinction through to the render. Preserving it is the point: an undefined
    Sharpe ratio drawn as zero is a result the chart invented.
    """

    PRESENT = "present"
    """There is a number."""

    UNDEFINED = "undefined"
    """The value could not be computed - a zero denominator, too few
    observations. A joined series **breaks** here."""

    NOT_APPLICABLE = "not_applicable"
    """The value does not apply to this subject at all. A joined series breaks
    here too, and the two absences stay distinguishable, because "we could not
    work it out" and "the question does not arise" are different answers."""

    @property
    def has_value(self) -> bool:
        """Return whether a number accompanies this status.

        Returns:
            ``True`` only for ``PRESENT``. Used at construction to refuse a point
            that carries a number while claiming to have none, or the reverse.

        Example:
            >>> PointStatus.PRESENT.has_value
            True
            >>> PointStatus.UNDEFINED.has_value
            False
        """
        return self is PointStatus.PRESENT


class ChartFormat(enum.StrEnum):
    """The form a renderer emits.

    Only the two a deterministic layer can guarantee. Raster output is
    deliberately absent - see ``docs/REPORTING.md`` for why, and for what a caller
    who needs a PNG does instead.
    """

    SPEC_JSON = "spec_json"
    """The specification itself, as canonical JSON. The reference output: it is
    the chart, losslessly, and any renderer anywhere can be checked against it."""

    SVG = "svg"
    """Scalable vector markup. Deterministic because every coordinate is computed
    from the specification with no font metrics, no layout engine and no
    randomness involved."""
