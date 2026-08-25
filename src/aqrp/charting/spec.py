"""A whole chart, as a specification rather than as an image.

:class:`ChartSpec` is the module's central record: a title, some series, the axes
they are measured against, the marks a caller asked for, and a geometry. It is
data, it round-trips through canonical JSON, and it fingerprints to a ``ch-``
identifier derived from nothing but itself.

**The separation between specification and rendering is the point.** A stored
specification is the chart; a PNG is one view of it. That matters three ways. A
report can cite ``ch-4f2a…`` and a reader can check, years later, that the picture
in front of them is the one that was cited. A renderer can be improved - better
tick placement, a different font - without invalidating a single citation,
because the identity covers what was specified rather than the pixels that came
out. And a specification can be re-rendered at a different size, or in a
different format, and still be the same chart.

**A specification never reaches back to its data source.** The numbers arrive in
:class:`~aqrp.charting.series.ChartData`, already computed, and the identifiers of
whatever produced them are opaque strings. There is no code path from a chart to
a backtest, a metric or an optimiser, which is what makes "the chart cannot have
changed the numbers" a structural fact rather than a promise.

**Order is meaningful and preserved everywhere.** Series are drawn in the order
given, because draw order decides what overlaps what. Axes and annotations keep
their declared order too. Nothing here sorts anything - a chart that reordered
its series by final value would be ranking them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.charting.enums import ChartType
from aqrp.charting.errors import ChartDataError, ChartSpecError
from aqrp.charting.frame import ChartAnnotation, ChartAxis, ChartLayout
from aqrp.charting.identity import canonical_payload, chart_identity
from aqrp.charting.serialization import (
    field_mapping,
    field_str,
    field_tuple,
    require_text,
    sorted_mapping,
    stamp,
)
from aqrp.charting.series import ChartSeries

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = ["ChartSpec"]


@dataclass(frozen=True, slots=True, kw_only=True)
class ChartSpec:
    """One complete, renderable, fingerprintable chart.

    Attributes:
        title: What the chart is called. Required.
        series: The series, **in draw order**.
        axes: The axes, in declared order. A chart with no axes is legal and
            means the renderer supplies defaults; a chart whose series name an
            axis it does not hold is refused.
        annotations: The marks, in declared order.
        layout: The geometry. Defaults to the standard 800x400 frame.
        chart_type: The default shape, used by any series that states none.
        subtitle: A second line, in the caller's words.
        caption: Explanatory text shown with the chart. The caller's words -
            **nothing here writes a caption**, because a sentence describing what
            a chart shows is an interpretation.
        source_ids: Opaque identifiers of whatever produced the data - a run, an
            experiment record, a statistics report. Never resolved here.
        metadata: Structured metadata. Not in the identity.

    Raises:
        ChartSpecError: If the title is blank, or the metadata is not canonically
            serialisable.
        ChartDataError: If a series names an axis the chart does not hold, if an
            annotation names a series it does not hold, or if two series share an
            identity.

    Example:
        >>> from aqrp.charting.enums import AxisSide
        >>> from aqrp.charting.series import ChartData
        >>> spec = ChartSpec(
        ...     title="Equity",
        ...     series=(ChartSeries(name="strategy", data=ChartData(x=(0.0, 1.0), y=(1.0, 1.1))),),
        ...     axes=(
        ...         ChartAxis(side=AxisSide.BOTTOM, label="Session"),
        ...         ChartAxis(side=AxisSide.LEFT, label="Equity"),
        ...     ),
        ... )
        >>> spec.chart_id.startswith("ch-")
        True
        >>> spec.point_count
        2
    """

    title: str
    series: tuple[ChartSeries, ...] = ()
    axes: tuple[ChartAxis, ...] = ()
    annotations: tuple[ChartAnnotation, ...] = ()
    layout: ChartLayout = field(default_factory=ChartLayout)
    chart_type: ChartType = ChartType.LINE
    subtitle: str = ""
    caption: str = ""
    source_ids: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a chart whose parts do not refer to one another correctly.

        Raises:
            ChartSpecError: If the title is blank or the metadata cannot be
                canonically serialised.
            ChartDataError: If a series is measured against an axis this chart
                does not hold, an annotation attaches to a series it does not
                hold, or two series carry one identity. All three are refused
                rather than dropped: a silently discarded series is a chart
                missing a line nobody will notice.
        """
        object.__setattr__(
            self, "title", require_text(self.title, field="title", subject="a chart")
        )
        canonical_payload(dict(self.metadata), field="chart.metadata")
        self._check_references()

    def _check_references(self) -> None:
        """Refuse dangling axis and series references, and duplicate series.

        Raises:
            ChartDataError: On the first dangling or duplicated reference.
        """
        axis_ids = {axis.axis_id for axis in self.axes}
        for entry in self.series:
            if entry.axis_id and entry.axis_id not in axis_ids:
                message = "a chart series names an axis the chart does not hold"
                raise ChartDataError(
                    message,
                    context={"series": entry.name, "axis_id": entry.axis_id},
                )
        series_ids = {entry.series_id for entry in self.series}
        if len(series_ids) != len(self.series):
            message = "two chart series carry the same identity"
            raise ChartDataError(
                message,
                context={"series": [entry.name for entry in self.series]},
            )
        for mark in self.annotations:
            if mark.series_id and mark.series_id not in series_ids:
                message = "a chart annotation names a series the chart does not hold"
                raise ChartDataError(
                    message,
                    context={"kind": mark.kind.value, "series_id": mark.series_id},
                )

    @property
    def chart_id(self) -> str:
        """Return this chart's deterministic identifier.

        Returns:
            The identifier under the ``ch-`` prefix, over the type, the title and
            subtitle, every series, axis and annotation identifier **in order**,
            the layout and the source identifiers. The caption and the metadata
            annotate the chart and are excluded, so re-wording a caption does not
            invalidate a citation to the chart itself.
        """
        return chart_identity(
            chart_type=self.chart_type.value,
            title=self.title,
            series_ids=[entry.series_id for entry in self.series],
            axis_ids=[axis.axis_id for axis in self.axes],
            annotation_ids=[mark.annotation_id for mark in self.annotations],
            layout_id=self.layout.layout_id,
            subtitle=self.subtitle,
            source_ids=self.source_ids,
        )

    @property
    def point_count(self) -> int:
        """Return how many points the chart draws in total, gaps included."""
        return sum(entry.point_count for entry in self.series)

    @property
    def defined_count(self) -> int:
        """Return how many of those points carry a number.

        Returns:
            The count. Reported beside :attr:`point_count` so a reader can see
            that a chart of 1,000 points rests on 240 values.
        """
        return sum(entry.data.defined_count for entry in self.series)

    @property
    def has_gaps(self) -> bool:
        """Return whether any series has a point with no value.

        Returns:
            Whether anything is missing. Surfaced because a renderer must break a
            joined line at a gap, and a reader is entitled to know a gap exists
            before deciding what the picture means.
        """
        return self.defined_count != self.point_count

    def axis_for(self, side: str) -> ChartAxis | None:
        """Return the first axis on one side, or ``None``.

        Args:
            side: The value of a :class:`~aqrp.charting.enums.AxisSide` member.

        Returns:
            The axis, or ``None`` when the chart declares none on that side. A
            renderer uses this to decide whether to supply a default.
        """
        for axis in self.axes:
            if axis.side.value == side:
                return axis
        return None

    def to_dict(self) -> dict[str, Any]:
        """Return the whole chart as a canonical JSON-ready mapping.

        Returns:
            Every part nested in its own serialised form, schema stamped, with
            every sequence in its declared order. This is the chart: rebuilding
            from it through :meth:`from_dict` yields the same ``ch-``.
        """
        return stamp(
            {
                "title": self.title,
                "subtitle": self.subtitle,
                "caption": self.caption,
                "chart_type": self.chart_type.value,
                "series": [entry.to_dict() for entry in self.series],
                "axes": [axis.to_dict() for axis in self.axes],
                "annotations": [mark.to_dict() for mark in self.annotations],
                "layout": self.layout.to_dict(),
                "source_ids": list(self.source_ids),
                "metadata": sorted_mapping(dict(self.metadata)),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the chart as a JSON-ready mapping, derived values included.

        Returns:
            :meth:`to_dict` with the identifier and the coverage counts added,
            and each nested part described rather than merely serialised.
        """
        return {
            **self.to_dict(),
            "chart_id": self.chart_id,
            "series": [entry.describe() for entry in self.series],
            "axes": [axis.describe() for axis in self.axes],
            "annotations": [mark.describe() for mark in self.annotations],
            "layout": self.layout.describe(),
            "point_count": self.point_count,
            "defined_count": self.defined_count,
            "has_gaps": self.has_gaps,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ChartSpec:
        """Rebuild a chart from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The chart, with the same ``ch-`` identifier it had when written.

        Raises:
            ChartSpecError: If a vocabulary value names no known member, or a
                rebuilt part is invalid.
            ChartDataError: If the rebuilt parts do not refer to one another
                correctly.

        Example:
            >>> from aqrp.charting.series import ChartData
            >>> original = ChartSpec(
            ...     title="Equity",
            ...     series=(ChartSeries(name="s", data=ChartData(x=(0.0,), y=(1.0,))),),
            ... )
            >>> ChartSpec.from_dict(original.to_dict()).chart_id == original.chart_id
            True
        """
        return cls(
            title=field_str(payload, "title"),
            subtitle=field_str(payload, "subtitle"),
            caption=field_str(payload, "caption"),
            chart_type=_chart_type(payload),
            series=tuple(ChartSeries.from_dict(entry) for entry in _entries(payload, "series")),
            axes=tuple(ChartAxis.from_dict(entry) for entry in _entries(payload, "axes")),
            annotations=tuple(
                ChartAnnotation.from_dict(entry) for entry in _entries(payload, "annotations")
            ),
            layout=ChartLayout.from_dict(field_mapping(payload, "layout")),
            source_ids=field_tuple(payload, "source_ids"),
            metadata=field_mapping(payload, "metadata"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.title} ({len(self.series)} series, {self.defined_count} values)"


def _entries(payload: Mapping[str, Any], key: str) -> list[Mapping[str, Any]]:
    """Read a list of nested documents out of a serialised chart.

    Args:
        payload: The chart mapping.
        key: The field name.

    Returns:
        The entries in order, or an empty list when the key is absent.

    Raises:
        ChartSpecError: If the value is present and is not a list of mappings.
    """
    raw = payload.get(key, [])
    if not isinstance(raw, list) or not all(isinstance(entry, dict) for entry in raw):
        message = "a chart's nested records must be a list of documents"
        raise ChartSpecError(message, context={"field": key, "found": type(raw).__name__})
    return list(raw)


def _chart_type(payload: Mapping[str, Any]) -> ChartType:
    """Read the default chart type out of a serialised chart.

    Args:
        payload: The chart mapping.

    Returns:
        The member, or ``LINE`` when the field is absent.

    Raises:
        ChartSpecError: If the value names no member.
    """
    raw = field_str(payload, "chart_type", default=ChartType.LINE.value)
    try:
        return ChartType(raw)
    except ValueError as error:
        message = "a chart names a type this build does not know"
        raise ChartSpecError(
            message, context={"found": raw, "known": [m.value for m in ChartType]}
        ) from error


def _in_order(values: Sequence[Any]) -> tuple[Any, ...]:
    """Return a sequence as a tuple with its order intact.

    Args:
        values: The values.

    Returns:
        The tuple. Written out rather than inlined so that every place this
        package preserves order says so.
    """
    return tuple(values)
