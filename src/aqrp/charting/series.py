"""The numbers a chart draws, and the gaps it must not fill.

Two records. :class:`ChartData` is a column of x values and a column of y values,
each y carrying a status. :class:`ChartSeries` is that data plus what it is
called, what it is, and how it is drawn.

**The gap is the whole design.** A y value is a number *or* one of two kinds of
absence, and the two are kept apart: ``UNDEFINED`` means the arithmetic could not
answer - a zero denominator, four observations where thirty were needed - and
``NOT_APPLICABLE`` means the question does not arise for this subject. Module 019
already draws that distinction on every metric it computes, and a charting layer
that collapsed it would undo the most careful thing the statistics layer does.

So there is no interpolation here, no forward-fill, no ``dropna``, no ``or 0.0``
and no default. :meth:`ChartData.append` will not accept a number for a point
whose status says there is none, and it will not accept a status of ``PRESENT``
with no number. A renderer drawing a joined shape **breaks the line** at an
absent point rather than bridging it, because a bridged gap is a line the data
does not support and a reader cannot tell the difference afterwards.

**Nothing here computes.** There is no cumulative sum that would turn returns
into an equity curve, no running maximum that would turn equity into a drawdown,
no bucketing that would turn observations into a histogram. Every one of those is
an analytical step with a choice inside it, and the choices belong to Modules
019-021 where they are recorded. This layer is handed the answer and draws it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.charting.enums import ChartType, PointStatus, SeriesRole
from aqrp.charting.errors import ChartDataError, ChartSpecError
from aqrp.charting.identity import canonical_payload, content_digest, series_identity
from aqrp.charting.serialization import (
    field_mapping,
    field_str,
    require_text,
    sorted_mapping,
    stamp,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = ["ChartData", "ChartSeries"]


@dataclass(frozen=True, slots=True, kw_only=True)
class ChartData:
    """One column of x values and one of y values, absences preserved.

    Attributes:
        x: The positions. Numbers for a linear or log axis, epoch seconds for a
            time axis, indices into the category list for a categorical one -
            whichever the axis declares. Never ``None``: a point with no position
            has nowhere to be drawn.
        y: The values, one per x. ``None`` wherever the status is not
            ``PRESENT``.
        status: One status per point. Defaults to all ``PRESENT`` when omitted,
            which is only valid if no ``y`` is ``None``.
        labels: An optional label per point, for a categorical axis or a
            hover text. The caller's words; nothing here writes one.

    Raises:
        ChartDataError: If the columns have different lengths.
        ChartSpecError: If a point's value and its status disagree.

    Example:
        >>> data = ChartData(
        ...     x=(0.0, 1.0, 2.0),
        ...     y=(1.0, None, 1.2),
        ...     status=(PointStatus.PRESENT, PointStatus.UNDEFINED, PointStatus.PRESENT),
        ... )
        >>> len(data)
        3
        >>> data.gaps
        (1,)
        >>> data.defined_count
        2
    """

    x: tuple[float, ...]
    y: tuple[float | None, ...]
    status: tuple[PointStatus, ...] = ()
    labels: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Refuse columns that disagree with each other or with themselves.

        Raises:
            ChartDataError: If ``y``, ``status`` or ``labels`` is a different
                length from ``x``. Refused rather than truncated or padded:
                either would draw a chart from data the caller did not supply.
            ChartSpecError: If a point carries a number while its status says it
                has none, or carries none while its status says it has one. Both
                are refused because the pair is what a renderer trusts.
        """
        if not self.status:
            object.__setattr__(self, "status", tuple(_implied_status(value) for value in self.y))
        self._check_lengths()
        self._check_statuses()

    def _check_lengths(self) -> None:
        """Refuse columns of differing length.

        Raises:
            ChartDataError: If any column disagrees with ``x``.
        """
        expected = len(self.x)
        for name, column in (
            ("y", self.y),
            ("status", self.status),
        ):
            if len(column) != expected:
                message = "a chart series column does not match its x column"
                raise ChartDataError(
                    message,
                    context={"column": name, "x_length": expected, "length": len(column)},
                )
        if self.labels and len(self.labels) != expected:
            message = "a chart series label column does not match its x column"
            raise ChartDataError(
                message, context={"x_length": expected, "length": len(self.labels)}
            )

    def _check_statuses(self) -> None:
        """Refuse a point whose value and status disagree.

        Raises:
            ChartSpecError: On the first disagreement, naming its index.
        """
        for index, (value, status) in enumerate(zip(self.y, self.status, strict=True)):
            if status.has_value and value is None:
                message = "a chart point claims a value and carries none"
                raise ChartSpecError(message, context={"index": index, "status": status.value})
            if not status.has_value and value is not None:
                message = "a chart point carries a value its status says it has not"
                raise ChartSpecError(
                    message,
                    context={"index": index, "status": status.value, "value": value},
                )

    def __len__(self) -> int:
        """Return how many points there are."""
        return len(self.x)

    @property
    def gaps(self) -> tuple[int, ...]:
        """Return the indices where there is no value.

        Returns:
            The positions a joined shape must break at, in order. Both kinds of
            absence are included, because both break a line; which kind it was
            stays available in :attr:`status`.
        """
        return tuple(index for index, status in enumerate(self.status) if not status.has_value)

    @property
    def defined_count(self) -> int:
        """Return how many points carry a number.

        Returns:
            The count. Reported so a reader can see that a chart of 250 sessions
            rests on 31 values, which is the sort of thing a smooth-looking line
            hides.
        """
        return sum(1 for status in self.status if status.has_value)

    @property
    def digest(self) -> str:
        """Return the fingerprint of these points.

        Returns:
            A digest over the three columns together. Carried into the series
            identity in place of the points themselves, so a million-bar curve
            has a cheap identifier that still changes when one value does.
        """
        return content_digest(
            {
                "x": list(self.x),
                "y": list(self.y),
                "status": [status.value for status in self.status],
                "labels": list(self.labels),
            },
            field="series.data",
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the data as a canonical JSON-ready mapping.

        Returns:
            The three columns and the labels, schema stamped. ``None`` is
            preserved as JSON ``null``, never as ``0``.
        """
        return stamp(
            {
                "x": list(self.x),
                "y": list(self.y),
                "status": [status.value for status in self.status],
                "labels": list(self.labels),
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ChartData:
        """Rebuild data from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The data, with every absence still absent.

        Raises:
            ChartSpecError: If a status names no known member, or a value and its
                status disagree.
            ChartDataError: If the columns disagree in length.

        Example:
            >>> original = ChartData(x=(0.0,), y=(None,), status=(PointStatus.NOT_APPLICABLE,))
            >>> ChartData.from_dict(original.to_dict()) == original
            True
        """
        return cls(
            x=tuple(float(value) for value in payload.get("x", ())),
            y=tuple(None if value is None else float(value) for value in payload.get("y", ())),
            status=tuple(_status(value) for value in payload.get("status", ())),
            labels=tuple(str(value) for value in payload.get("labels", ())),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ChartSeries:
    """One named, typed, plotted line, bar or cloud of points.

    Attributes:
        name: What it is called, in the caller's words. Required - an unnamed
            series in a four-series chart is unreadable six months later.
        data: Its points.
        role: What it is relative to the others. **No role means "important"**;
            see :class:`~aqrp.charting.enums.SeriesRole`.
        chart_type: The shape it is drawn as, overriding the chart's default.
        axis_id: The ``ax-`` identifier of the y axis it is measured against.
            Explicit, because two series in different units sharing one axis is
            the commonest way a chart misleads by accident.
        unit: What the values are measured in - "fraction", "USD", "count". Free
            text the caller supplies; nothing here converts between units.
        baseline: For an ``AREA`` series, the y value the fill runs to. Stated
            rather than assumed to be zero: a drawdown filled to zero and one
            filled to the running peak are different charts.
        source_id: An opaque identifier of whatever produced these numbers.
        metadata: Structured metadata. Not in the identity.

    Raises:
        ChartSpecError: If the name is blank or the metadata is not canonically
            serialisable.

    Example:
        >>> series = ChartSeries(
        ...     name="equity",
        ...     data=ChartData(x=(0.0, 1.0), y=(1.0, 1.1)),
        ...     unit="fraction",
        ... )
        >>> series.series_id.startswith("cy-")
        True
        >>> series.role
        <SeriesRole.SUBJECT: 'subject'>
    """

    name: str
    data: ChartData
    role: SeriesRole = SeriesRole.SUBJECT
    chart_type: ChartType = ChartType.LINE
    axis_id: str = ""
    unit: str = ""
    baseline: float | None = None
    source_id: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a series nobody could identify in a legend.

        Raises:
            ChartSpecError: If the name is blank, or the metadata cannot be
                canonically serialised.
        """
        object.__setattr__(
            self, "name", require_text(self.name, field="name", subject="a chart series")
        )
        canonical_payload(dict(self.metadata), field="series.metadata")

    @property
    def series_id(self) -> str:
        """Return this series' deterministic identifier.

        Returns:
            The identifier under the ``cy-`` prefix, over the name, the role, the
            shape, the axis and the data fingerprint. The unit, the baseline, the
            source and the metadata are excluded: they annotate the series, and
            two callers plotting the same numbers under the same name plotted the
            same series.
        """
        return series_identity(
            name=self.name,
            role=self.role.value,
            chart_type=self.chart_type.value,
            data_digest=self.data.digest,
            axis=self.axis_id,
        )

    @property
    def point_count(self) -> int:
        """Return how many points the series holds, gaps included."""
        return len(self.data)

    def to_dict(self) -> dict[str, Any]:
        """Return the series as a canonical JSON-ready mapping."""
        return stamp(
            {
                "name": self.name,
                "data": self.data.to_dict(),
                "role": self.role.value,
                "chart_type": self.chart_type.value,
                "axis_id": self.axis_id,
                "unit": self.unit,
                "baseline": self.baseline,
                "source_id": self.source_id,
                "metadata": sorted_mapping(dict(self.metadata)),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the series as a JSON-ready mapping, derived values included.

        Returns:
            :meth:`to_dict` with the identifier, the point count and the count of
            points that actually carry a number - the last so a reader can see
            how much of a line is real.
        """
        return {
            **self.to_dict(),
            "series_id": self.series_id,
            "point_count": self.point_count,
            "defined_count": self.data.defined_count,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ChartSeries:
        """Rebuild a series from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The series, with the same identifier it had when written.

        Raises:
            ChartSpecError: If a vocabulary value names no known member, or the
                name is blank.
        """
        raw_baseline = payload.get("baseline")
        return cls(
            name=field_str(payload, "name"),
            data=ChartData.from_dict(field_mapping(payload, "data")),
            role=_member(payload, "role", SeriesRole, SeriesRole.SUBJECT),
            chart_type=_member(payload, "chart_type", ChartType, ChartType.LINE),
            axis_id=field_str(payload, "axis_id"),
            unit=field_str(payload, "unit"),
            baseline=None if raw_baseline is None else float(raw_baseline),
            source_id=field_str(payload, "source_id"),
            metadata=field_mapping(payload, "metadata"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.name} ({self.role.value}, {self.data.defined_count}/{len(self.data)})"


def _implied_status(value: float | None) -> PointStatus:
    """Return the status a point has when the caller stated none.

    Args:
        value: The y value.

    Returns:
        ``PRESENT`` for a number and ``UNDEFINED`` for ``None``. **This is the one
        inference in the package**, and it is deliberately the conservative
        direction: a caller who supplies ``None`` without saying why gets
        "could not be computed" rather than "does not apply", because the first
        is the weaker claim. A caller who means ``NOT_APPLICABLE`` says so.
    """
    return PointStatus.PRESENT if value is not None else PointStatus.UNDEFINED


def _status(value: Any) -> PointStatus:
    """Read one point status out of a serialised column.

    Args:
        value: The stored value.

    Returns:
        The member.

    Raises:
        ChartSpecError: If it names no member. Refused rather than defaulted:
            guessing ``PRESENT`` for an unreadable status is how an absent number
            becomes a plotted one.
    """
    try:
        return PointStatus(str(value))
    except ValueError as error:
        message = "a chart point status is not a known member"
        raise ChartSpecError(
            message,
            context={"found": str(value), "known": [m.value for m in PointStatus]},
        ) from error


def _member(payload: Mapping[str, Any], key: str, enum_type: type[Any], default: Any) -> Any:
    """Read one closed-vocabulary member out of a serialised series.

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
        message = "a chart series names a vocabulary member this build does not know"
        raise ChartSpecError(
            message,
            context={"field": key, "found": raw, "known": [m.value for m in enum_type]},
        ) from error


def _sequence(values: Sequence[float | None]) -> tuple[float | None, ...]:
    """Return a column of optional numbers, order and absences preserved.

    Args:
        values: The values.

    Returns:
        The tuple. Nothing is filtered or filled.
    """
    return tuple(None if value is None else float(value) for value in values)
