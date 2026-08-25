"""Which chart this is, derived from its specification alone.

Every identifier in this package is a digest of the thing it names, and nothing
else goes in - not the clock, not a random token, not the process that rendered
it, not the machine it ran on. The requirement is stated directly in Module 028's
contract: *stable report/chart identities derived only from their inputs; no
clock, randomness, process ID, hostname, or environment-dependent identity.*

The property this buys is the one a chart used as evidence needs. Two people
rendering the same specification on two machines in two years get the same
``ch-``, so "is this the chart the report cited?" is a string comparison rather
than a visual inspection. And because the identity covers the *specification*
rather than the rendered bytes, a renderer improvement that moves a gridline by a
pixel does not invalidate a citation.

**Five registers.**

``ChartId`` - "which chart?" The type, the title, every series, every axis, the
annotations and the layout. Prefix ``ch-``.

``ChartSeriesId`` - "which line?" The name, the role, the chart type override and
the data fingerprint. Prefix ``cy-``.

``ChartAxisId`` - "which axis?" The side, the scale, the label, the stated bounds
and the categories. Prefix ``ax-``.

``ChartAnnotationId`` - "which mark?" The kind, the coordinates, the text and the
series it attaches to. Prefix ``an-``.

``ChartLayoutId`` - "drawn how large?" The dimensions, the margins and the legend
placement. Prefix ``ly-``.

**Data is fingerprinted, not embedded.** A series identity covers a digest of its
points rather than the points themselves, so the identity is cheap to compute for
a million-bar equity curve and still changes if one value changes.

**Nothing here is a new primitive.** ``canonical_json`` and ``hash_value`` are
Module 002's, and the prefixed-digest discipline is the one Modules 022, 025 and
026 already use.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from aqrp.charting.errors import ChartSpecError
from aqrp.core.errors import SerializationError
from aqrp.utils.hashing import canonical_json, hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = [
    "ANNOTATION_ID_PREFIX",
    "AXIS_ID_PREFIX",
    "CHARTING_ENGINE_VERSION",
    "CHART_ID_PREFIX",
    "LAYOUT_ID_PREFIX",
    "SERIES_ID_PREFIX",
    "annotation_identity",
    "axis_identity",
    "canonical_payload",
    "chart_identity",
    "content_digest",
    "layout_identity",
    "series_identity",
]

#: The charting layer's own version. Bumped when a change here could alter the
#: identifier an unchanged specification derives. It is inside every identifier,
#: so a chart specified by a different build is never silently mistaken for one
#: specified by this one.
CHARTING_ENGINE_VERSION: Final[str] = "1.0.0"

#: Prefix on every chart identifier.
CHART_ID_PREFIX: Final[str] = "ch-"

#: Prefix on every series identifier.
SERIES_ID_PREFIX: Final[str] = "cy-"

#: Prefix on every axis identifier.
AXIS_ID_PREFIX: Final[str] = "ax-"

#: Prefix on every annotation identifier.
ANNOTATION_ID_PREFIX: Final[str] = "an-"

#: Prefix on every layout identifier.
LAYOUT_ID_PREFIX: Final[str] = "ly-"


def canonical_payload(value: Any, *, field: str = "payload") -> Any:
    """Return a value proven to be canonically serialisable.

    Every payload this package fingerprints passes through here first. The check
    is a real serialisation rather than a type inspection, because the failure it
    prevents is subtle: an object JSON cannot represent would otherwise be
    rendered by its ``repr``, which frequently embeds a memory address, which
    would make the identifier depend on where the object happened to live in RAM.
    That chart would look perfectly normal and would never reproduce.

    Args:
        value: The candidate payload.
        field: Name used in the error message.

    Returns:
        The value, unchanged. Nothing is coerced.

    Raises:
        ChartSpecError: If the value cannot be canonically serialised.

    Example:
        >>> canonical_payload({"unit": "fraction"})
        {'unit': 'fraction'}
    """
    try:
        canonical_json(value)
    except (SerializationError, TypeError, ValueError) as error:
        message = "a chart field must be canonically serialisable data"
        raise ChartSpecError(
            message, context={"field": field, "found": type(value).__name__}
        ) from error
    return value


def content_digest(payload: Any, *, field: str = "content") -> str:
    """Return the digest of a canonical payload.

    Args:
        payload: The value to fingerprint.
        field: Name used in the error message.

    Returns:
        The digest, unprefixed. Used for series data, where the points are
        fingerprinted rather than carried into the identity.

    Raises:
        ChartSpecError: If the payload cannot be canonically serialised.

    Example:
        >>> content_digest([1.0, 2.0]) == content_digest([1.0, 2.0])
        True
    """
    return hash_value(canonical_payload(payload, field=field))


def _digest(prefix: str, payload: Mapping[str, Any]) -> str:
    """Return a prefixed digest over a payload, engine version included.

    Args:
        prefix: The register's prefix.
        payload: The identity-bearing mapping.

    Returns:
        The identifier.
    """
    return f"{prefix}{hash_value({'engine': CHARTING_ENGINE_VERSION, **payload})}"


def series_identity(
    *,
    name: str,
    role: str,
    chart_type: str,
    data_digest: str,
    axis: str = "",
) -> str:
    """Return the identifier of one plotted series.

    Args:
        name: What the series is called, in the caller's words.
        role: The member of :class:`~aqrp.charting.enums.SeriesRole`, as a value.
        chart_type: The shape it is drawn as, as a value.
        data_digest: The fingerprint of its points.
        axis: The identifier of the y axis it is measured against, where the
            chart states one.

    Returns:
        The identifier under the ``cy-`` prefix.

    Example:
        >>> series_identity(
        ...     name="equity", role="subject", chart_type="line", data_digest="d"
        ... ).startswith("cy-")
        True
    """
    return _digest(
        SERIES_ID_PREFIX,
        {"name": name, "role": role, "type": chart_type, "data": data_digest, "axis": axis},
    )


def axis_identity(
    *,
    side: str,
    scale: str,
    label: str,
    minimum: float | None = None,
    maximum: float | None = None,
    categories: Sequence[str] = (),
) -> str:
    """Return the identifier of one axis.

    Args:
        side: The member of :class:`~aqrp.charting.enums.AxisSide`, as a value.
        scale: The member of :class:`~aqrp.charting.enums.AxisScale`, as a value.
        label: What the axis is called.
        minimum: The stated lower bound, or ``None`` for "not stated".
        maximum: The stated upper bound, or ``None`` for "not stated".
        categories: The ordered categories, for a categorical axis.

    Returns:
        The identifier under the ``ax-`` prefix. An unstated bound is ``None`` in
        the digest and stays distinguishable from a bound of zero.

    Example:
        >>> axis_identity(side="left", scale="linear", label="Equity").startswith("ax-")
        True
    """
    return _digest(
        AXIS_ID_PREFIX,
        {
            "side": side,
            "scale": scale,
            "label": label,
            "min": minimum,
            "max": maximum,
            "categories": list(categories),
        },
    )


def annotation_identity(
    *,
    kind: str,
    text: str = "",
    x: float | None = None,
    y: float | None = None,
    x_end: float | None = None,
    y_end: float | None = None,
    series_id: str = "",
) -> str:
    """Return the identifier of one annotation.

    Args:
        kind: The member of :class:`~aqrp.charting.enums.AnnotationKind`, as a
            value.
        text: The label, in the caller's words.
        x: The x coordinate, where the kind uses one.
        y: The y coordinate, where the kind uses one.
        x_end: The far x coordinate, for a band.
        y_end: The far y coordinate, for a band.
        series_id: The series this attaches to, where it attaches to one.

    Returns:
        The identifier under the ``an-`` prefix.

    Example:
        >>> annotation_identity(kind="vertical_line", x=1.0).startswith("an-")
        True
    """
    return _digest(
        ANNOTATION_ID_PREFIX,
        {
            "kind": kind,
            "text": text,
            "x": x,
            "y": y,
            "x_end": x_end,
            "y_end": y_end,
            "series": series_id,
        },
    )


def layout_identity(
    *,
    width: int,
    height: int,
    margin: Mapping[str, int],
    legend: str,
    grid: bool,
) -> str:
    """Return the identifier of one layout.

    Args:
        width: Drawing width in units.
        height: Drawing height in units.
        margin: The four margins, by name.
        legend: Where the legend sits, as a value.
        grid: Whether gridlines are drawn.

    Returns:
        The identifier under the ``ly-`` prefix.

    Example:
        >>> layout_identity(
        ...     width=800, height=400, margin={"left": 8}, legend="right", grid=True
        ... ).startswith("ly-")
        True
    """
    return _digest(
        LAYOUT_ID_PREFIX,
        {
            "width": width,
            "height": height,
            "margin": {str(key): margin[key] for key in sorted(margin)},
            "legend": legend,
            "grid": grid,
        },
    )


def chart_identity(
    *,
    chart_type: str,
    title: str,
    series_ids: Sequence[str],
    axis_ids: Sequence[str],
    annotation_ids: Sequence[str],
    layout_id: str,
    subtitle: str = "",
    source_ids: Sequence[str] = (),
) -> str:
    """Return the identifier of one whole chart.

    Args:
        chart_type: The default shape, as a value.
        title: The chart title.
        series_ids: The ``cy-`` identifiers, **in the order they are drawn**.
        axis_ids: The ``ax-`` identifiers, in the order declared.
        annotation_ids: The ``an-`` identifiers, in the order declared.
        layout_id: The ``ly-`` identifier.
        subtitle: The subtitle, where one is given.
        source_ids: Opaque identifiers of whatever produced the data.

    Returns:
        The identifier under the ``ch-`` prefix.

        **Every sequence keeps its order.** Two charts differing only in which
        series is drawn first are two charts - draw order decides what overlaps
        what - and an identity that sorted them would call them one.

    Example:
        >>> chart_identity(
        ...     chart_type="line",
        ...     title="Equity",
        ...     series_ids=["cy-1"],
        ...     axis_ids=["ax-1"],
        ...     annotation_ids=[],
        ...     layout_id="ly-1",
        ... ).startswith("ch-")
        True
    """
    return _digest(
        CHART_ID_PREFIX,
        {
            "type": chart_type,
            "title": title,
            "subtitle": subtitle,
            "series": list(series_ids),
            "axes": list(axis_ids),
            "annotations": list(annotation_ids),
            "layout": layout_id,
            "sources": list(source_ids),
        },
    )
