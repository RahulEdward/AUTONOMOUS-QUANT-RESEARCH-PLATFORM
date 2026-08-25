"""Which observation this is, derived from its content alone.

Every identifier in this package is a digest of the thing it names, and nothing
else goes in. Module 029's contract states the rule directly: *IDs must not depend
on clock, PID, hostname, randomness, or machine-specific incidental state.*

That rule is worth defending carefully here, because monitoring is the one place
in the platform where the temptation to reach for the environment is strongest.
A collector knows the hostname. It could stamp it, and then two hosts reporting
the same queue depth would produce two different identifiers, and "are these the
same observation?" would stop being answerable by comparison.

So the host is **caller-supplied** where it appears at all - a declared
``scope`` such as ``"ci-linux-x64"`` or ``"worker-3"``, which the caller chooses
and can reproduce - and never read from :func:`socket.gethostname`, the process
table, or an environment variable.

**Six registers.**

``MonitorMetricId`` - "which reading?" The name, the kind, the unit, the scope,
the value and the status. Prefix ``qm-``.

``MonitorSeriesId`` - "which sequence?" The name, the scope, and every point's
identifier in order. Prefix ``qs-``.

``MonitorEventId`` - "which occurrence?" The name, the severity, the scope, the
message and the detail. Prefix ``qe-``.

``MonitorHealthId`` - "which condition report?" The component, the state, the
scope and the detail. Prefix ``qh-``.

``MonitoringSnapshotId`` - "which state of the world?" The scope, the label, and
every contained record's identifier in order. Prefix ``qn-``.

``MonitorReportId`` - "which rendering of it?" The snapshot identifiers in order
and the title. Prefix ``qr-``.

**The clock reaches none of them.** Every record carries an ``observed_at``
because an operator needs to know how old a reading is, and no digest reads it.
Two collectors observing the same value in the same scope agree on the
identifier, which is what makes de-duplicating a merged snapshot possible at all.

**Nothing here is a new primitive.** ``canonical_json`` and ``hash_value`` are
Module 002's, and the prefixed-digest discipline is the one Modules 022, 025, 026
and 028 already use.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from aqrp.core.errors import SerializationError
from aqrp.monitoring.errors import MonitorSpecError
from aqrp.utils.hashing import canonical_json, hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = [
    "EVENT_ID_PREFIX",
    "HEALTH_ID_PREFIX",
    "METRIC_ID_PREFIX",
    "MONITORING_ENGINE_VERSION",
    "REPORT_ID_PREFIX",
    "SERIES_ID_PREFIX",
    "SNAPSHOT_ID_PREFIX",
    "canonical_payload",
    "content_digest",
    "event_identity",
    "health_identity",
    "metric_identity",
    "report_identity",
    "series_identity",
    "snapshot_identity",
]

#: The monitoring layer's own version. Bumped when a change here could alter the
#: identifier an unchanged observation derives. It is inside every identifier, so
#: a snapshot written by a different build is never silently mistaken for one
#: written by this one.
MONITORING_ENGINE_VERSION: Final[str] = "1.0.0"

#: Prefix on every metric identifier.
METRIC_ID_PREFIX: Final[str] = "qm-"

#: Prefix on every series identifier.
SERIES_ID_PREFIX: Final[str] = "qs-"

#: Prefix on every event identifier.
EVENT_ID_PREFIX: Final[str] = "qe-"

#: Prefix on every health-record identifier.
HEALTH_ID_PREFIX: Final[str] = "qh-"

#: Prefix on every snapshot identifier.
SNAPSHOT_ID_PREFIX: Final[str] = "qn-"

#: Prefix on every monitoring-report identifier.
REPORT_ID_PREFIX: Final[str] = "qr-"


def canonical_payload(value: Any, *, field: str = "payload") -> Any:
    """Return a value proven to be canonically serialisable.

    Every payload this package fingerprints passes through here first. The check
    is a real serialisation rather than a type inspection, because the failure it
    prevents is subtle: an object JSON cannot represent would otherwise be
    rendered by its ``repr``, which frequently embeds a memory address, which
    would make the identifier depend on where the object happened to live in RAM.
    That observation would look perfectly normal and would never reproduce.

    Args:
        value: The candidate payload.
        field: Name used in the error message.

    Returns:
        The value, unchanged. Nothing is coerced.

    Raises:
        MonitorSpecError: If the value cannot be canonically serialised.

    Example:
        >>> canonical_payload({"queue": "ingest"})
        {'queue': 'ingest'}
    """
    try:
        canonical_json(value)
    except (SerializationError, TypeError, ValueError) as error:
        message = "a monitoring field must be canonically serialisable data"
        raise MonitorSpecError(
            message, context={"field": field, "found": type(value).__name__}
        ) from error
    return value


def content_digest(payload: Any, *, field: str = "content") -> str:
    """Return the digest of a canonical payload.

    Args:
        payload: The value to fingerprint.
        field: Name used in the error message.

    Returns:
        The digest, unprefixed.

    Raises:
        MonitorSpecError: If the payload cannot be canonically serialised.

    Example:
        >>> content_digest({"a": 1}) == content_digest({"a": 1})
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
    return f"{prefix}{hash_value({'engine': MONITORING_ENGINE_VERSION, **payload})}"


def metric_identity(
    *,
    name: str,
    kind: str,
    unit: str,
    scope: str,
    status: str,
    value: float | None,
    text: str = "",
) -> str:
    """Return the identifier of one metric observation.

    Args:
        name: What the metric is called.
        kind: The member of :class:`~aqrp.monitoring.enums.MetricKind`, as a
            value.
        unit: The member of :class:`~aqrp.monitoring.enums.MetricUnit`, as a
            value.
        scope: The caller-declared scope - a component, a worker label, a machine
            class. **Never read from the environment.**
        status: The member of
            :class:`~aqrp.monitoring.enums.ObservationStatus`, as a value.
        value: The reading, or ``None`` when there is none.
        text: The reading, for a ``STATE`` metric.

    Returns:
        The identifier under the ``qm-`` prefix. The observation instant and the
        reason are excluded: two collectors reading the same value in the same
        scope observed the same thing, whenever each of them did it.

    Example:
        >>> metric_identity(
        ...     name="queue_depth",
        ...     kind="gauge",
        ...     unit="count",
        ...     scope="worker-3",
        ...     status="observed",
        ...     value=12.0,
        ... ).startswith("qm-")
        True
    """
    return _digest(
        METRIC_ID_PREFIX,
        {
            "name": name,
            "kind": kind,
            "unit": unit,
            "scope": scope,
            "status": status,
            "value": value,
            "text": text,
        },
    )


def series_identity(*, name: str, scope: str, point_ids: Sequence[str]) -> str:
    """Return the identifier of one ordered sequence of observations.

    Args:
        name: What the series is called.
        scope: The caller-declared scope.
        point_ids: The ``qm-`` identifiers, **in observation order**.

    Returns:
        The identifier under the ``qs-`` prefix. The order is inside it: a series
        is a history, and a reordered history is a different one.

    Example:
        >>> series_identity(name="latency", scope="api", point_ids=["qm-1"]).startswith("qs-")
        True
    """
    return _digest(SERIES_ID_PREFIX, {"name": name, "scope": scope, "points": list(point_ids)})


def event_identity(
    *, name: str, severity: str, scope: str, message: str, detail_digest: str = ""
) -> str:
    """Return the identifier of one recorded event.

    Args:
        name: A short stable slug for the kind of event.
        severity: The member of
            :class:`~aqrp.monitoring.enums.EventSeverity`, as a value.
        scope: The caller-declared scope.
        message: What happened, in the reporter's words.
        detail_digest: A digest of the structured detail.

    Returns:
        The identifier under the ``qe-`` prefix.

    Example:
        >>> event_identity(
        ...     name="probe-failed", severity="warning", scope="api", message="timeout"
        ... ).startswith("qe-")
        True
    """
    return _digest(
        EVENT_ID_PREFIX,
        {
            "name": name,
            "severity": severity,
            "scope": scope,
            "message": message,
            "detail": detail_digest,
        },
    )


def health_identity(*, component: str, state: str, scope: str, detail_digest: str = "") -> str:
    """Return the identifier of one component health report.

    Args:
        component: What reported.
        state: The member of :class:`~aqrp.monitoring.enums.HealthState`, as a
            value.
        scope: The caller-declared scope.
        detail_digest: A digest of the structured detail.

    Returns:
        The identifier under the ``qh-`` prefix.

    Example:
        >>> health_identity(component="ingest", state="healthy", scope="worker-3").startswith("qh-")
        True
    """
    return _digest(
        HEALTH_ID_PREFIX,
        {"component": component, "state": state, "scope": scope, "detail": detail_digest},
    )


def snapshot_identity(
    *,
    scope: str,
    label: str,
    metric_ids: Sequence[str],
    series_ids: Sequence[str],
    event_ids: Sequence[str],
    health_ids: Sequence[str],
) -> str:
    """Return the identifier of one snapshot of observed state.

    Args:
        scope: The caller-declared scope the snapshot was taken in.
        label: What the snapshot is called.
        metric_ids: The ``qm-`` identifiers, in order.
        series_ids: The ``qs-`` identifiers, in order.
        event_ids: The ``qe-`` identifiers, in order.
        health_ids: The ``qh-`` identifiers, in order.

    Returns:
        The identifier under the ``qn-`` prefix.

        **No clock and no host.** Two snapshots of identical observed state in the
        same declared scope share an identifier, which is exactly what an operator
        wants when asking whether anything has changed since the last one.

    Example:
        >>> snapshot_identity(
        ...     scope="ci",
        ...     label="post-run",
        ...     metric_ids=["qm-1"],
        ...     series_ids=[],
        ...     event_ids=[],
        ...     health_ids=[],
        ... ).startswith("qn-")
        True
    """
    return _digest(
        SNAPSHOT_ID_PREFIX,
        {
            "scope": scope,
            "label": label,
            "metrics": list(metric_ids),
            "series": list(series_ids),
            "events": list(event_ids),
            "health": list(health_ids),
        },
    )


def report_identity(*, title: str, snapshot_ids: Sequence[str]) -> str:
    """Return the identifier of one monitoring report.

    Args:
        title: What the report is called.
        snapshot_ids: The ``qn-`` identifiers it presents, in order.

    Returns:
        The identifier under the ``qr-`` prefix.

    Example:
        >>> report_identity(title="Nightly", snapshot_ids=["qn-1"]).startswith("qr-")
        True
    """
    return _digest(REPORT_ID_PREFIX, {"title": title, "snapshots": list(snapshot_ids)})
