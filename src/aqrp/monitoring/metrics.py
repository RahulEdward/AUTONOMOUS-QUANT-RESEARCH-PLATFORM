"""One reading, and the absence that is not a zero.

Two records. :class:`MonitorMetric` is a single observation of a named quantity;
:class:`MonitorSeries` is an ordered run of them.

**The rule.** A metric is ``OBSERVED`` and carries a number (or, for a ``STATE``
metric, a text), or it is ``UNAVAILABLE`` or ``SKIPPED`` and carries neither, plus
a reason. Anything else raises
:class:`~aqrp.monitoring.errors.UnobservedValueError` at construction.

This is the same discipline Modules 019 and 028 apply to a statistic and to a
reported value, and it matters here for a reason particular to monitoring: a
dashboard is read at speed, by somebody who is already worried. A memory probe
that failed and rendered as ``0 bytes`` does not merely lose information - it
actively reassures. An operator scanning a wall of green numbers has no way to
tell which of them nobody managed to read.

So there is no default, no ``or 0``, no "assume zero if the counter is missing",
and the two absences stay apart: ``UNAVAILABLE`` is a probe to fix and
``SKIPPED`` is a choice somebody made.

**A series is a history, and nothing here rewrites it.** Points stay in the order
they were appended; the series is never sorted, resampled, interpolated,
smoothed, downsampled or gap-filled. Each of those is a transformation with a
choice inside it, and a chart drawn from a smoothed series and one drawn from the
readings look the same afterwards.

**Nothing here reads a clock or a counter.** Both records are containers for what
a caller observed. The collection itself is
:class:`~aqrp.monitoring.collector.MonitorCollector`'s, and even there the values
are pushed in rather than polled.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.monitoring.enums import MetricKind, MetricUnit, ObservationStatus
from aqrp.monitoring.errors import MonitorSpecError
from aqrp.monitoring.guard import check_observation_is_not_invented
from aqrp.monitoring.identity import canonical_payload, metric_identity, series_identity
from aqrp.monitoring.serialization import (
    field_documents,
    field_mapping,
    field_number,
    field_str,
    require_text,
    sorted_mapping,
    stamp,
    timestamp_from_text,
    timestamp_to_text,
)

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

__all__ = ["MonitorMetric", "MonitorSeries"]


@dataclass(frozen=True, slots=True, kw_only=True)
class MonitorMetric:
    """One observation of one named quantity, or one explained absence.

    Attributes:
        name: What the metric is called. Required.
        kind: What sort of quantity it is - which tells a reader how two
            observations of it may be combined, and whether they may be at all.
        unit: What the number is measured in. **Recorded, never converted.**
        value: The reading. ``None`` when there is none, and when the metric is a
            ``STATE``.
        text: The reading, for a ``STATE`` metric.
        status: Whether it was read, and if not, why not.
        reason: Why there is no reading. **Required** for both absences.
        scope: The caller-declared scope - a component, a worker label, a machine
            class. Part of the identity. **Never read from the environment.**
        observed_at: When it was read. Metadata; reaches no digest.
        labels: Structured dimensions - queue name, endpoint, phase. In the
            identity via the metric's own fields only if the caller puts them in
            the scope; otherwise annotation.
        metadata: Structured metadata. Not in the identity.

    Raises:
        UnobservedValueError: If the reading and the status disagree, or an
            absence states no reason.
        MonitorSpecError: If the name is blank, or the labels or metadata are not
            canonically serialisable.

    Example:
        >>> depth = MonitorMetric(
        ...     name="queue_depth",
        ...     kind=MetricKind.GAUGE,
        ...     unit=MetricUnit.COUNT,
        ...     value=12.0,
        ...     scope="worker-3",
        ... )
        >>> depth.metric_id.startswith("qm-")
        True
        >>> missing = MonitorMetric.unavailable(
        ...     "resident_memory",
        ...     reason="no such counter on this platform",
        ...     unit=MetricUnit.BYTES,
        ... )
        >>> missing.value is None
        True
    """

    name: str
    kind: MetricKind = MetricKind.GAUGE
    unit: MetricUnit = MetricUnit.NONE
    value: float | None = None
    text: str = ""
    status: ObservationStatus | None = None
    reason: str = ""
    scope: str = ""
    observed_at: datetime | None = None
    labels: Mapping[str, str] = field(default_factory=dict)
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse an observation that disagrees with its own status.

        The status defaults to ``OBSERVED`` when a reading is present and the
        caller stated none. It never defaults the other way: an absence is always
        something the caller declared, because inferring ``UNAVAILABLE`` from an
        empty field would make a forgotten argument indistinguishable from a
        probe that failed.

        Raises:
            UnobservedValueError: If an absent metric carries a reading, an
                observed one carries none, or an absence has no reason.
            MonitorSpecError: If the name is blank, or the labels or metadata
                cannot be canonically serialised.
        """
        object.__setattr__(
            self, "name", require_text(self.name, field="name", subject="a monitor metric")
        )
        if self.status is None:
            object.__setattr__(
                self,
                "status",
                ObservationStatus.OBSERVED
                if self.value is not None or self.text
                else ObservationStatus.UNAVAILABLE,
            )
        canonical_payload(dict(self.labels), field="metric.labels")
        canonical_payload(dict(self.metadata), field="metric.metadata")
        self._check_agreement()

    def _check_agreement(self) -> None:
        """Refuse the three ways a reading and its status can contradict.

        Delegates to
        :func:`aqrp.monitoring.guard.check_observation_is_not_invented` rather
        than repeating the rule, so the guard is load-bearing rather than
        decorative: every observation in the package passes through it, and a
        change to the rule happens in one place.

        Raises:
            UnobservedValueError: On the first contradiction found.
        """
        check_observation_is_not_invented(
            status=self.observation_status,
            value=self.value,
            text=self.text,
            reason=self.reason,
            name=self.name,
        )

    @property
    def observation_status(self) -> ObservationStatus:
        """Return the status, resolved.

        Returns:
            The status. A property because :attr:`status` is typed optional to
            allow the constructor's one inference, and every reader afterwards
            should see a definite member.
        """
        return self.status if self.status is not None else ObservationStatus.OBSERVED

    @property
    def is_observed(self) -> bool:
        """Return whether this metric carries a reading."""
        return self.observation_status.is_observed

    @property
    def metric_id(self) -> str:
        """Return this observation's deterministic identifier.

        Returns:
            The identifier under the ``qm-`` prefix, over the name, kind, unit,
            scope, status and reading. The instant, the reason, the labels and
            the metadata are excluded: two collectors reading the same value in
            the same scope observed the same thing.
        """
        return metric_identity(
            name=self.name,
            kind=self.kind.value,
            unit=self.unit.value,
            scope=self.scope,
            status=self.observation_status.value,
            value=self.value,
            text=self.text,
        )

    @classmethod
    def unavailable(
        cls,
        name: str,
        *,
        reason: str,
        unit: MetricUnit = MetricUnit.NONE,
        kind: MetricKind = MetricKind.GAUGE,
        scope: str = "",
    ) -> MonitorMetric:
        """Build a metric a collector tried and failed to read.

        Args:
            name: What the metric is called.
            reason: Why it could not be read.
            unit: What it would have been measured in.
            kind: What sort of quantity it is.
            scope: The caller-declared scope.

        Returns:
            The metric, with no reading.

        Example:
            >>> MonitorMetric.unavailable("rss", reason="platform has no counter").is_observed
            False
        """
        return cls(
            name=name,
            kind=kind,
            unit=unit,
            status=ObservationStatus.UNAVAILABLE,
            reason=reason,
            scope=scope,
        )

    @classmethod
    def skipped(
        cls,
        name: str,
        *,
        reason: str,
        unit: MetricUnit = MetricUnit.NONE,
        kind: MetricKind = MetricKind.GAUGE,
        scope: str = "",
    ) -> MonitorMetric:
        """Build a metric nobody asked for.

        Args:
            name: What the metric is called.
            reason: Why it was not collected.
            unit: What it would have been measured in.
            kind: What sort of quantity it is.
            scope: The caller-declared scope.

        Returns:
            The metric, with no reading. Distinct from
            :meth:`unavailable`: an operator chases one and ignores the other.
        """
        return cls(
            name=name,
            kind=kind,
            unit=unit,
            status=ObservationStatus.SKIPPED,
            reason=reason,
            scope=scope,
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the observation as a canonical JSON-ready mapping.

        Returns:
            Every field, schema stamped. An absent reading is JSON ``null``,
            never ``0``, and the status beside it says which kind of absence.
        """
        return stamp(
            {
                "name": self.name,
                "kind": self.kind.value,
                "unit": self.unit.value,
                "value": self.value,
                "text": self.text,
                "status": self.observation_status.value,
                "reason": self.reason,
                "scope": self.scope,
                "observed_at": (timestamp_to_text(self.observed_at) if self.observed_at else ""),
                "labels": sorted_mapping(dict(self.labels)),
                "metadata": sorted_mapping(dict(self.metadata)),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the observation as a JSON-ready mapping, identifier included."""
        return {**self.to_dict(), "metric_id": self.metric_id, "observed": self.is_observed}

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MonitorMetric:
        """Rebuild an observation from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The metric, with the same ``qm-`` identifier it had when written.

        Raises:
            MonitorSpecError: If a vocabulary value names no known member.
            UnobservedValueError: If the stored document disagrees with itself -
                the check a hand-edited or foreign document needs, and the reason
                the refusal lives in the constructor.

        Example:
            >>> original = MonitorMetric.unavailable("rss", reason="no counter")
            >>> MonitorMetric.from_dict(original.to_dict()) == original
            True
        """
        moment = field_str(payload, "observed_at")
        return cls(
            name=field_str(payload, "name"),
            kind=_member(payload, "kind", MetricKind, MetricKind.GAUGE),
            unit=_member(payload, "unit", MetricUnit, MetricUnit.NONE),
            value=field_number(payload, "value"),
            text=field_str(payload, "text"),
            status=_member(payload, "status", ObservationStatus, ObservationStatus.OBSERVED),
            reason=field_str(payload, "reason"),
            scope=field_str(payload, "scope"),
            observed_at=(timestamp_from_text(moment, field="observed_at") if moment else None),
            labels={
                str(key): str(value) for key, value in field_mapping(payload, "labels").items()
            },
            metadata=field_mapping(payload, "metadata"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering, absences named rather than blanked."""
        if not self.is_observed:
            return f"{self.name}: {self.observation_status.value} ({self.reason})"
        shown = self.text if self.value is None else repr(self.value)
        unit = "" if self.unit is MetricUnit.NONE else f" {self.unit.value}"
        return f"{self.name}: {shown}{unit}"


@dataclass(frozen=True, slots=True, kw_only=True)
class MonitorSeries:
    """An ordered run of observations of one metric.

    Attributes:
        name: What the series is called. Required.
        points: The observations, **in the order they were appended**.
        scope: The caller-declared scope.
        unit: What the series is measured in, for a reader looking at the whole.
        metadata: Structured metadata. Not in the identity.

    Raises:
        MonitorSpecError: If the name is blank, or the metadata is not
            canonically serialisable.

    Example:
        >>> series = MonitorSeries(
        ...     name="latency",
        ...     points=(
        ...         MonitorMetric(name="latency", value=0.4, unit=MetricUnit.SECONDS),
        ...         MonitorMetric.unavailable("latency", reason="probe timed out"),
        ...     ),
        ... )
        >>> series.point_count, series.observed_count
        (2, 1)
        >>> series.has_gaps
        True
    """

    name: str
    points: tuple[MonitorMetric, ...] = ()
    scope: str = ""
    unit: MetricUnit = MetricUnit.NONE
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a series nobody could identify.

        Raises:
            MonitorSpecError: If the name is blank, or the metadata cannot be
                canonically serialised.
        """
        object.__setattr__(
            self, "name", require_text(self.name, field="name", subject="a monitor series")
        )
        canonical_payload(dict(self.metadata), field="series.metadata")

    @property
    def series_id(self) -> str:
        """Return this series' deterministic identifier.

        Returns:
            The identifier under the ``qs-`` prefix, over the name, the scope and
            every point **in order**. A series is a history; a reordered history
            is a different one.
        """
        return series_identity(
            name=self.name,
            scope=self.scope,
            point_ids=[point.metric_id for point in self.points],
        )

    @property
    def point_count(self) -> int:
        """Return how many observations the series holds, absences included."""
        return len(self.points)

    @property
    def observed_count(self) -> int:
        """Return how many of them carry a reading.

        Returns:
            The count. Reported beside :attr:`point_count` so a reader can see
            that a line of 60 samples rests on 11 readings.
        """
        return sum(1 for point in self.points if point.is_observed)

    @property
    def has_gaps(self) -> bool:
        """Return whether any observation in the series is absent."""
        return self.observed_count != self.point_count

    @property
    def readings(self) -> tuple[float, ...]:
        """Return the numbers actually observed, in order.

        Returns:
            Only the readings, absences omitted. **The omission is why this is a
            separate accessor** rather than the series' natural view: a caller
            computing over these must know they are computing over the observed
            subset, and :attr:`point_count` beside :attr:`observed_count` tells
            them how much was dropped.
        """
        return tuple(
            point.value for point in self.points if point.is_observed and point.value is not None
        )

    def append(self, point: MonitorMetric) -> MonitorSeries:
        """Return a new series with one more observation at the end.

        Args:
            point: The observation.

        Returns:
            A new series. The original is unchanged, and the point goes at the
            end - **nothing here inserts by timestamp**, because a series records
            the order a collector saw things in, and re-sorting it would invent
            a history nobody observed.
        """
        return MonitorSeries(
            name=self.name,
            points=(*self.points, point),
            scope=self.scope,
            unit=self.unit,
            metadata=self.metadata,
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the series as a canonical JSON-ready mapping."""
        return stamp(
            {
                "name": self.name,
                "scope": self.scope,
                "unit": self.unit.value,
                "points": [point.to_dict() for point in self.points],
                "metadata": sorted_mapping(dict(self.metadata)),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the series as a JSON-ready mapping, derived values included."""
        return {
            **self.to_dict(),
            "series_id": self.series_id,
            "points": [point.describe() for point in self.points],
            "point_count": self.point_count,
            "observed_count": self.observed_count,
            "has_gaps": self.has_gaps,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MonitorSeries:
        """Rebuild a series from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The series, points in their recorded order.

        Raises:
            MonitorSpecError: If a rebuilt part is invalid.
        """
        return cls(
            name=field_str(payload, "name"),
            points=tuple(
                MonitorMetric.from_dict(entry) for entry in field_documents(payload, "points")
            ),
            scope=field_str(payload, "scope"),
            unit=_member(payload, "unit", MetricUnit, MetricUnit.NONE),
            metadata=field_mapping(payload, "metadata"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.name} ({self.observed_count}/{self.point_count} observed)"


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
        MonitorSpecError: If the value names no member. Refused rather than
            defaulted: guessing ``OBSERVED`` for an unreadable status is how an
            unread counter becomes a displayed number.
    """
    raw = field_str(payload, key)
    if not raw:
        return default
    try:
        return enum_type(raw)
    except ValueError as error:
        message = "a monitoring record names a vocabulary member this build does not know"
        raise MonitorSpecError(
            message,
            context={"field": key, "found": raw, "known": [m.value for m in enum_type]},
        ) from error
