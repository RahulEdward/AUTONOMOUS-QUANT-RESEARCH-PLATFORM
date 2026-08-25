"""The frame a chart is drawn in: its axes, its marks and its geometry.

Three records, kept in one module because they are the parts of a chart that
carry no data. A :class:`ChartAxis` says how positions map to values, a
:class:`ChartAnnotation` marks something a caller wanted marked, and a
:class:`ChartLayout` says how large the drawing is.

**No bound is ever computed.** An axis with no stated minimum has *no stated
minimum*, and that is what it serialises as. A renderer is free to fit the data
it was given, but the fitting happens at render time, is documented, and is not
recorded as though somebody chose it. The alternative - an axis that quietly
computed its own range - would mean two charts of the same data at different
zoom levels claiming the same specification, and a drawdown looking half as deep
because a later run had one worse day in it.

**No annotation is ever generated.** Nothing here finds the maximum drawdown and
marks it, or spots a regime change and draws a line at it. Both are analytical
findings; a caller who has one, supplied by Modules 019-021 where it was
computed and recorded, passes it in.

**The layout has fixed defaults and no responsive behaviour.** A specification
that rendered differently at different widths would not be reproducible, which
is the property the whole module exists to have.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

from aqrp.charting.enums import AnnotationKind, AxisScale, AxisSide
from aqrp.charting.errors import ChartSpecError
from aqrp.charting.identity import annotation_identity, axis_identity, layout_identity
from aqrp.charting.serialization import (
    field_number,
    field_str,
    field_tuple,
    require_text,
    stamp,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = ["DEFAULT_MARGIN", "ChartAnnotation", "ChartAxis", "ChartLayout", "LegendPlacement"]

#: The margins every layout uses unless a caller states others, in drawing units.
#: Fixed rather than derived from the labels, because a margin that depended on
#: text length would depend on font metrics, and a specification whose geometry
#: depends on an installed font is not reproducible.
DEFAULT_MARGIN: Final[Mapping[str, int]] = {"top": 24, "right": 24, "bottom": 48, "left": 64}

#: Where a legend may be placed. A plain tuple rather than an enumeration: it is
#: a rendering hint with no structural rule attached, and the package already has
#: six closed vocabularies that do carry rules.
LegendPlacement: Final[tuple[str, ...]] = ("none", "top", "right", "bottom", "left")


@dataclass(frozen=True, slots=True, kw_only=True)
class ChartAxis:
    """How one axis maps values to positions.

    Attributes:
        side: Which axis this is, and therefore which series it governs.
        label: What it is called. Required - an unlabelled y axis is a column of
            numbers whose units nobody can recover.
        scale: How values map to distance.
        minimum: The stated lower bound. ``None`` means *not stated*, which is
            different from zero and stays different all the way to the render.
        maximum: The stated upper bound. ``None`` means not stated.
        categories: The ordered categories, for a ``CATEGORY`` scale. The order
            is the caller's; **nothing here sorts them**, because sorting bars by
            height is ranking.
        unit: What the axis measures in - "fraction", "USD", "days".
        tick_format: A caller-supplied format hint for tick labels.

    Raises:
        ChartSpecError: If the label is blank, if the maximum precedes the
            minimum, or if a categorical axis states no categories.

    Example:
        >>> axis = ChartAxis(side=AxisSide.LEFT, label="Equity", unit="fraction")
        >>> axis.axis_id.startswith("ax-")
        True
        >>> axis.is_bounded
        False
    """

    side: AxisSide
    label: str
    scale: AxisScale = AxisScale.LINEAR
    minimum: float | None = None
    maximum: float | None = None
    categories: tuple[str, ...] = ()
    unit: str = ""
    tick_format: str = ""

    def __post_init__(self) -> None:
        """Refuse an axis that cannot be drawn or read.

        Raises:
            ChartSpecError: If the label is blank; if both bounds are stated and
                the maximum precedes the minimum - refused rather than swapped,
                because a swapped axis silently inverts the chart; or if the
                scale is ``CATEGORY`` and no categories are given.
        """
        object.__setattr__(
            self, "label", require_text(self.label, field="label", subject="a chart axis")
        )
        if self.minimum is not None and self.maximum is not None and self.maximum < self.minimum:
            message = "a chart axis maximum precedes its minimum"
            raise ChartSpecError(
                message,
                context={"minimum": self.minimum, "maximum": self.maximum, "axis": self.label},
            )
        if self.scale is AxisScale.CATEGORY and not self.categories:
            message = "a categorical chart axis states no categories"
            raise ChartSpecError(message, context={"axis": self.label})

    @property
    def axis_id(self) -> str:
        """Return this axis's deterministic identifier.

        Returns:
            The identifier under the ``ax-`` prefix, over the side, the scale,
            the label, the stated bounds and the categories. The unit and the
            tick format annotate it and are excluded.
        """
        return axis_identity(
            side=self.side.value,
            scale=self.scale.value,
            label=self.label,
            minimum=self.minimum,
            maximum=self.maximum,
            categories=self.categories,
        )

    @property
    def is_bounded(self) -> bool:
        """Return whether both bounds were stated.

        Returns:
            ``True`` only when the caller fixed the range. A reader comparing two
            charts needs to know whether the axes were pinned or fitted, because
            two fitted charts of the same quantity are not visually comparable.
        """
        return self.minimum is not None and self.maximum is not None

    def to_dict(self) -> dict[str, Any]:
        """Return the axis as a canonical JSON-ready mapping."""
        return stamp(
            {
                "side": self.side.value,
                "label": self.label,
                "scale": self.scale.value,
                "minimum": self.minimum,
                "maximum": self.maximum,
                "categories": list(self.categories),
                "unit": self.unit,
                "tick_format": self.tick_format,
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the axis as a JSON-ready mapping, identifier included."""
        return {**self.to_dict(), "axis_id": self.axis_id, "bounded": self.is_bounded}

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ChartAxis:
        """Rebuild an axis from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The axis.

        Raises:
            ChartSpecError: If a vocabulary value names no member, or the rebuilt
                axis is invalid.
        """
        return cls(
            side=_member(payload, "side", AxisSide, AxisSide.LEFT),
            label=field_str(payload, "label"),
            scale=_member(payload, "scale", AxisScale, AxisScale.LINEAR),
            minimum=field_number(payload, "minimum"),
            maximum=field_number(payload, "maximum"),
            categories=field_tuple(payload, "categories"),
            unit=field_str(payload, "unit"),
            tick_format=field_str(payload, "tick_format"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.side.value}: {self.label} ({self.scale.value})"


@dataclass(frozen=True, slots=True, kw_only=True)
class ChartAnnotation:
    """One mark a caller asked to be drawn on a chart.

    Attributes:
        kind: What the mark refers to.
        text: The label, in the caller's words. Never generated here.
        x: The x coordinate, for a point, vertical line or band start.
        y: The y coordinate, for a point, horizontal line or band start.
        x_end: The far x, for a vertical band.
        y_end: The far y, for a horizontal band.
        series_id: The ``cy-`` series this attaches to, where it attaches to one.
        source_id: An opaque identifier of whatever established this mark - the
            validation run that fixed the split date, say. Recorded so a reader
            can ask where a line came from.

    Raises:
        ChartSpecError: If the coordinates the kind requires are missing, or a
            band's far coordinate precedes its near one.

    Example:
        >>> mark = ChartAnnotation(
        ...     kind=AnnotationKind.VERTICAL_LINE, x=42.0, text="out-of-sample begins"
        ... )
        >>> mark.annotation_id.startswith("an-")
        True
    """

    kind: AnnotationKind
    text: str = ""
    x: float | None = None
    y: float | None = None
    x_end: float | None = None
    y_end: float | None = None
    series_id: str = ""
    source_id: str = ""

    def __post_init__(self) -> None:
        """Refuse a mark with nowhere to be drawn.

        Raises:
            ChartSpecError: If a coordinate the kind needs is absent, or a band
                runs backwards. Both refused rather than defaulted: a vertical
                line quietly placed at zero is a line the caller did not ask for,
                in a place that looks deliberate.
        """
        required: tuple[str, ...] = {
            AnnotationKind.POINT: ("x", "y"),
            AnnotationKind.VERTICAL_LINE: ("x",),
            AnnotationKind.HORIZONTAL_LINE: ("y",),
            AnnotationKind.BAND: (),
            AnnotationKind.TEXT: ("x", "y"),
        }[self.kind]
        for name in required:
            if getattr(self, name) is None:
                message = "a chart annotation is missing a coordinate its kind requires"
                raise ChartSpecError(message, context={"kind": self.kind.value, "missing": name})
        if self.kind is AnnotationKind.BAND:
            self._check_band()

    def _check_band(self) -> None:
        """Refuse a band that spans nothing or runs backwards.

        Raises:
            ChartSpecError: If neither axis pair is complete, or a pair is
                reversed.
        """
        horizontal = self.x is not None and self.x_end is not None
        vertical = self.y is not None and self.y_end is not None
        if not horizontal and not vertical:
            message = "a chart band states neither an x range nor a y range"
            raise ChartSpecError(message, context={"kind": self.kind.value})
        if horizontal and self.x_end is not None and self.x is not None and self.x_end < self.x:
            message = "a chart band ends before it begins"
            raise ChartSpecError(message, context={"axis": "x", "from": self.x, "to": self.x_end})
        if vertical and self.y_end is not None and self.y is not None and self.y_end < self.y:
            message = "a chart band ends before it begins"
            raise ChartSpecError(message, context={"axis": "y", "from": self.y, "to": self.y_end})

    @property
    def annotation_id(self) -> str:
        """Return this mark's deterministic identifier.

        Returns:
            The identifier under the ``an-`` prefix, over the kind, the text, the
            coordinates and the series. The source is excluded: two callers
            marking the same place with the same words marked the same thing.
        """
        return annotation_identity(
            kind=self.kind.value,
            text=self.text,
            x=self.x,
            y=self.y,
            x_end=self.x_end,
            y_end=self.y_end,
            series_id=self.series_id,
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the annotation as a canonical JSON-ready mapping."""
        return stamp(
            {
                "kind": self.kind.value,
                "text": self.text,
                "x": self.x,
                "y": self.y,
                "x_end": self.x_end,
                "y_end": self.y_end,
                "series_id": self.series_id,
                "source_id": self.source_id,
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the annotation as a JSON-ready mapping, identifier included."""
        return {**self.to_dict(), "annotation_id": self.annotation_id}

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ChartAnnotation:
        """Rebuild an annotation from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The annotation.

        Raises:
            ChartSpecError: If the kind names no member, or the rebuilt mark is
                invalid.
        """
        return cls(
            kind=_member(payload, "kind", AnnotationKind, AnnotationKind.TEXT),
            text=field_str(payload, "text"),
            x=field_number(payload, "x"),
            y=field_number(payload, "y"),
            x_end=field_number(payload, "x_end"),
            y_end=field_number(payload, "y_end"),
            series_id=field_str(payload, "series_id"),
            source_id=field_str(payload, "source_id"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.kind.value}: {self.text}" if self.text else self.kind.value


@dataclass(frozen=True, slots=True, kw_only=True)
class ChartLayout:
    """How large a chart is drawn, and where its furniture sits.

    Attributes:
        width: Drawing width in units.
        height: Drawing height in units.
        margin: The four margins by name. Defaults to :data:`DEFAULT_MARGIN`.
        legend: Where the legend sits - one of :data:`LegendPlacement`.
        grid: Whether gridlines are drawn.

    Raises:
        ChartSpecError: If a dimension is not positive, if a margin is negative,
            if the margins leave no room to draw, or if the legend placement is
            not one of the five.

    Example:
        >>> layout = ChartLayout()
        >>> layout.plot_width, layout.plot_height
        (712, 328)
        >>> layout.layout_id.startswith("ly-")
        True
    """

    width: int = 800
    height: int = 400
    margin: Mapping[str, int] = field(default_factory=lambda: dict(DEFAULT_MARGIN))
    legend: str = "right"
    grid: bool = True

    def __post_init__(self) -> None:
        """Refuse a geometry nothing can be drawn in.

        Raises:
            ChartSpecError: If a dimension is not positive, a margin is negative
                or unknown, the margins consume the whole drawing, or the legend
                placement is not one of the five.
        """
        for name, value in (("width", self.width), ("height", self.height)):
            if value <= 0:
                message = "a chart layout dimension must be positive"
                raise ChartSpecError(message, context={"field": name, "found": value})
        known = set(DEFAULT_MARGIN)
        unknown = sorted(set(self.margin) - known)
        if unknown:
            message = "a chart layout margin names a side that does not exist"
            raise ChartSpecError(message, context={"found": unknown, "known": sorted(known)})
        if any(value < 0 for value in self.margin.values()):
            message = "a chart layout margin must not be negative"
            raise ChartSpecError(message, context={"margin": dict(self.margin)})
        if self.legend not in LegendPlacement:
            message = "a chart layout legend placement is not one of the five"
            raise ChartSpecError(
                message, context={"found": self.legend, "known": list(LegendPlacement)}
            )
        if self.plot_width <= 0 or self.plot_height <= 0:
            message = "a chart layout's margins leave no room to draw"
            raise ChartSpecError(
                message,
                context={
                    "width": self.width,
                    "height": self.height,
                    "margin": dict(self.margin),
                },
            )

    def _margin(self, side: str) -> int:
        """Return one margin, defaulting to the standard value.

        Args:
            side: One of ``top``, ``right``, ``bottom``, ``left``.

        Returns:
            The stated margin, or the default for that side.
        """
        return int(self.margin.get(side, DEFAULT_MARGIN[side]))

    @property
    def plot_width(self) -> int:
        """Return the drawable width inside the margins."""
        return self.width - self._margin("left") - self._margin("right")

    @property
    def plot_height(self) -> int:
        """Return the drawable height inside the margins."""
        return self.height - self._margin("top") - self._margin("bottom")

    @property
    def layout_id(self) -> str:
        """Return this layout's deterministic identifier.

        Returns:
            The identifier under the ``ly-`` prefix.
        """
        return layout_identity(
            width=self.width,
            height=self.height,
            margin={side: self._margin(side) for side in sorted(DEFAULT_MARGIN)},
            legend=self.legend,
            grid=self.grid,
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the layout as a canonical JSON-ready mapping."""
        return stamp(
            {
                "width": self.width,
                "height": self.height,
                "margin": {side: self._margin(side) for side in sorted(DEFAULT_MARGIN)},
                "legend": self.legend,
                "grid": self.grid,
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the layout as a JSON-ready mapping, derived values included."""
        return {
            **self.to_dict(),
            "layout_id": self.layout_id,
            "plot_width": self.plot_width,
            "plot_height": self.plot_height,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ChartLayout:
        """Rebuild a layout from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The layout.

        Raises:
            ChartSpecError: If the rebuilt geometry is invalid.
        """
        raw = payload.get("margin", {})
        margin = dict(DEFAULT_MARGIN)
        if isinstance(raw, dict):
            margin.update({str(key): int(value) for key, value in raw.items()})
        return cls(
            width=int(payload.get("width", 800)),
            height=int(payload.get("height", 400)),
            margin=margin,
            legend=field_str(payload, "legend", default="right"),
            grid=bool(payload.get("grid", True)),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.width}x{self.height}"


def _member(payload: Mapping[str, Any], key: str, enum_type: type[Any], default: Any) -> Any:
    """Read one closed-vocabulary member out of a serialised record.

    Args:
        payload: The document.
        key: The field name.
        enum_type: The enumeration the value must name.
        default: Returned when the field is absent.

    Returns:
        The member.

    Raises:
        ChartSpecError: If the value names no member.
    """
    raw = field_str(payload, key)
    if not raw:
        return default
    try:
        return enum_type(raw)
    except ValueError as error:
        message = "a chart record names a vocabulary member this build does not know"
        raise ChartSpecError(
            message,
            context={"field": key, "found": raw, "known": [m.value for m in enum_type]},
        ) from error


def _ordered(values: Sequence[str]) -> tuple[str, ...]:
    """Return a sequence of strings with its order preserved.

    Args:
        values: The strings.

    Returns:
        The tuple, unsorted and not de-duplicated - axis categories are a
        sequence the caller chose.
    """
    return tuple(values)
