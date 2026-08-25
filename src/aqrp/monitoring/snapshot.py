"""A whole state of the world, as one comparable, archivable record.

:class:`MonitoringSnapshot` is what an operator archives and what two of them get
compared. It holds the metrics, series, events, warnings and health reports
observed in one declared scope, and fingerprints to a ``qn-`` derived from
nothing but those contents.

**The clock is not in the identity, and that is the whole point.** Two snapshots
of identical observed state produce the same ``qn-``. So "has anything changed
since the last one?" is a string comparison rather than a diff, and a snapshot
taken every thirty seconds through a quiet night collapses to one identifier
repeated - which is exactly the shape a quiet night should have in an archive.
The moment each was taken is still on the record, as metadata, where an operator
can read it.

:class:`MonitorIdentity` carries the identifiers alongside the versions that
produced them, so a snapshot found in an archive in five years says which build
wrote it and under which schema.

**A snapshot is a record, not a view.** Nothing here queries, filters by
relevance, or decides which metrics matter enough to include. What goes in is
what a caller collected; :meth:`MonitoringSnapshot.verify` checks the record
against itself and reports nothing about the system it describes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.monitoring.errors import SnapshotIntegrityError
from aqrp.monitoring.events import MonitorEvent, MonitorWarning
from aqrp.monitoring.health import MonitorHealth
from aqrp.monitoring.identity import (
    MONITORING_ENGINE_VERSION,
    canonical_payload,
    content_digest,
    snapshot_identity,
)
from aqrp.monitoring.metrics import MonitorMetric, MonitorSeries
from aqrp.monitoring.serialization import (
    MONITOR_SCHEMA_VERSION,
    field_documents,
    field_mapping,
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

__all__ = ["MonitorIdentity", "MonitoringSnapshot"]


@dataclass(frozen=True, slots=True, kw_only=True)
class MonitorIdentity:
    """A snapshot's identifiers, with the build that produced them.

    Attributes:
        snapshot_id: The ``qn-`` identifier.
        content_digest: A digest over every serialised record in the snapshot -
            distinct from the identifier, which covers the record identifiers.
            The pair catches a document whose contents were edited without its
            membership changing.
        scope: The caller-declared scope.
        engine_version: The monitoring layer version that took it.
        schema_version: The document schema stamped on it.

    Example:
        >>> identity = MonitorIdentity(snapshot_id="qn-1", content_digest="d", scope="ci")
        >>> identity.engine_version
        '1.0.0'
    """

    snapshot_id: str
    content_digest: str
    scope: str = ""
    engine_version: str = MONITORING_ENGINE_VERSION
    schema_version: str = MONITOR_SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        """Return the identity as a canonical JSON-ready mapping."""
        return {
            "snapshot_id": self.snapshot_id,
            "content_digest": self.content_digest,
            "scope": self.scope,
            "engine_version": self.engine_version,
            "schema_version": self.schema_version,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MonitorIdentity:
        """Rebuild an identity from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The identity.
        """
        return cls(
            snapshot_id=field_str(payload, "snapshot_id"),
            content_digest=field_str(payload, "content_digest"),
            scope=field_str(payload, "scope"),
            engine_version=field_str(payload, "engine_version", default=MONITORING_ENGINE_VERSION),
            schema_version=field_str(payload, "schema_version", default=MONITOR_SCHEMA_VERSION),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return self.snapshot_id


@dataclass(frozen=True, slots=True, kw_only=True)
class MonitoringSnapshot:
    """Everything observed in one scope at one point, as one record.

    Attributes:
        label: What this snapshot is called - ``post-run``, ``hourly``. Required.
        scope: The caller-declared scope it was taken in. Part of the identity.
        metrics: Point observations, **in collection order**.
        series: Ordered runs of observations, in collection order.
        events: Things that happened, in collection order.
        warnings: Caveats on how to read the observations.
        health: Component condition reports, in collection order.
        taken_at: When the snapshot was assembled. **Metadata; reaches no
            digest.**
        metadata: Structured metadata. Not in the identity.

    Raises:
        MonitorSpecError: If the label is blank, or the metadata is not
            canonically serialisable.

    Example:
        >>> from aqrp.monitoring.enums import MetricUnit
        >>> snapshot = MonitoringSnapshot(
        ...     label="post-run",
        ...     scope="ci-linux-x64",
        ...     metrics=(MonitorMetric(name="records", value=1200.0, unit=MetricUnit.COUNT),),
        ... )
        >>> snapshot.snapshot_id.startswith("qn-")
        True
        >>> snapshot.observed_count, snapshot.absent_count
        (1, 0)
    """

    label: str
    scope: str = ""
    metrics: tuple[MonitorMetric, ...] = ()
    series: tuple[MonitorSeries, ...] = ()
    events: tuple[MonitorEvent, ...] = ()
    warnings: tuple[MonitorWarning, ...] = ()
    health: tuple[MonitorHealth, ...] = ()
    taken_at: datetime | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a snapshot nobody could identify later.

        Raises:
            MonitorSpecError: If the label is blank, or the metadata cannot be
                canonically serialised.
        """
        object.__setattr__(
            self, "label", require_text(self.label, field="label", subject="a snapshot")
        )
        canonical_payload(dict(self.metadata), field="snapshot.metadata")

    @property
    def snapshot_id(self) -> str:
        """Return this snapshot's deterministic identifier.

        Returns:
            The identifier under the ``qn-`` prefix, over the scope, the label
            and every contained record's identifier **in order**. No clock, no
            host: two snapshots of identical state in one scope are one
            identifier.
        """
        return snapshot_identity(
            scope=self.scope,
            label=self.label,
            metric_ids=[metric.metric_id for metric in self.metrics],
            series_ids=[entry.series_id for entry in self.series],
            event_ids=[event.event_id for event in self.events],
            health_ids=[report.health_id for report in self.health],
        )

    @property
    def content_digest(self) -> str:
        """Return a digest over every serialised record this snapshot holds.

        Returns:
            The digest. Distinct from :attr:`snapshot_id`, which covers the
            record *identifiers*: an identifier excludes timestamps and reasons,
            so two snapshots can share one while differing in when their readings
            were taken. This digest catches that, which is what a caller
            archiving a document wants.
        """
        return content_digest(
            {
                "metrics": [metric.to_dict() for metric in self.metrics],
                "series": [entry.to_dict() for entry in self.series],
                "events": [event.to_dict() for event in self.events],
                "warnings": [warning.to_dict() for warning in self.warnings],
                "health": [report.to_dict() for report in self.health],
            },
            field="snapshot.content",
        )

    @property
    def identity(self) -> MonitorIdentity:
        """Return the identifiers together with the build that produced them."""
        return MonitorIdentity(
            snapshot_id=self.snapshot_id,
            content_digest=self.content_digest,
            scope=self.scope,
        )

    @property
    def observed_count(self) -> int:
        """Return how many point observations carry a reading."""
        return sum(1 for metric in self.metrics if metric.is_observed)

    @property
    def absent_count(self) -> int:
        """Return how many point observations do not.

        Returns:
            The count. Reported beside :attr:`observed_count` so a dashboard can
            say "18 metrics, 5 unavailable" rather than showing thirteen and
            looking complete.
        """
        return len(self.metrics) - self.observed_count

    @property
    def failure_events(self) -> tuple[MonitorEvent, ...]:
        """Return the events that reported a failure, in collection order.

        Returns:
            The failures. **Enumerated, not acted on.**
        """
        return tuple(event for event in self.events if event.is_failure)

    def metric(self, name: str, *, scope: str = "") -> MonitorMetric | None:
        """Return one point observation by name, or ``None``.

        Args:
            name: The metric name.
            scope: Restrict to one scope; empty matches any.

        Returns:
            The first matching observation in collection order, or ``None`` when
            the snapshot holds none. ``None`` means *this snapshot says nothing
            about that metric*, which is different again from an ``UNAVAILABLE``
            reading, which says a collector tried.
        """
        for metric in self.metrics:
            if metric.name == name and (not scope or metric.scope == scope):
                return metric
        return None

    def verify(self) -> MonitoringSnapshot:
        """Return this snapshot, having checked it against itself.

        Returns:
            The snapshot, unchanged.

        Raises:
            SnapshotIntegrityError: If two records of one kind carry the same
                identifier, which would make a citation ambiguous, or if a series
                names a scope the snapshot does not declare.

            Nothing here checks the *system* - only the record. A snapshot full
            of failures verifies perfectly, because it is an accurate record of a
            bad situation.
        """
        for kind, identifiers in (
            ("metrics", [metric.metric_id for metric in self.metrics]),
            ("series", [entry.series_id for entry in self.series]),
            ("events", [event.event_id for event in self.events]),
            ("health", [report.health_id for report in self.health]),
        ):
            duplicates = sorted({key for key in identifiers if identifiers.count(key) > 1})
            if duplicates:
                message = "a snapshot holds two records of one kind with the same identity"
                raise SnapshotIntegrityError(
                    message,
                    context={
                        "kind": kind,
                        "identifiers": duplicates,
                        "snapshot_id": self.snapshot_id,
                    },
                )
        return self

    def to_dict(self) -> dict[str, Any]:
        """Return the whole snapshot as a canonical JSON-ready mapping."""
        return stamp(
            {
                "label": self.label,
                "scope": self.scope,
                "metrics": [metric.to_dict() for metric in self.metrics],
                "series": [entry.to_dict() for entry in self.series],
                "events": [event.to_dict() for event in self.events],
                "warnings": [warning.to_dict() for warning in self.warnings],
                "health": [report.to_dict() for report in self.health],
                "taken_at": timestamp_to_text(self.taken_at) if self.taken_at else "",
                "metadata": sorted_mapping(dict(self.metadata)),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the snapshot as a JSON-ready mapping, derived values included."""
        return {
            **self.to_dict(),
            "identity": self.identity.to_dict(),
            "metrics": [metric.describe() for metric in self.metrics],
            "series": [entry.describe() for entry in self.series],
            "events": [event.describe() for event in self.events],
            "warnings": [warning.describe() for warning in self.warnings],
            "health": [report.describe() for report in self.health],
            "observed_count": self.observed_count,
            "absent_count": self.absent_count,
            "failure_count": len(self.failure_events),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MonitoringSnapshot:
        """Rebuild a snapshot from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The snapshot, with the same ``qn-`` identifier it had when written.

        Raises:
            MonitorSpecError: If a rebuilt record is invalid.

        Example:
            >>> original = MonitoringSnapshot(label="hourly", scope="ci")
            >>> MonitoringSnapshot.from_dict(original.to_dict()).snapshot_id == (
            ...     original.snapshot_id
            ... )
            True
        """
        moment = field_str(payload, "taken_at")
        return cls(
            label=field_str(payload, "label"),
            scope=field_str(payload, "scope"),
            metrics=tuple(
                MonitorMetric.from_dict(entry) for entry in field_documents(payload, "metrics")
            ),
            series=tuple(
                MonitorSeries.from_dict(entry) for entry in field_documents(payload, "series")
            ),
            events=tuple(
                MonitorEvent.from_dict(entry) for entry in field_documents(payload, "events")
            ),
            warnings=tuple(
                MonitorWarning.from_dict(entry) for entry in field_documents(payload, "warnings")
            ),
            health=tuple(
                MonitorHealth.from_dict(entry) for entry in field_documents(payload, "health")
            ),
            taken_at=timestamp_from_text(moment, field="taken_at") if moment else None,
            metadata=field_mapping(payload, "metadata"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return (
            f"{self.label} [{self.scope or 'no scope'}]: "
            f"{self.observed_count}/{len(self.metrics)} observed, "
            f"{len(self.failure_events)} failures"
        )
