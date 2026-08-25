"""Module 029 - Monitoring.

**Module 029 observes; it does not act, and it does not decide.**

That sentence is the package. Everything below it is a consequence.

Scope
    Deterministic records for what a running system reported about itself:
    metrics, ordered series of them, events, caveats and component health, held
    in snapshots that fingerprint to a ``qn-`` identifier derived from nothing but
    their contents. The other half of Module 029 is :mod:`aqrp.benchmarking`,
    which measures rather than observes; the two are independent by construction.

What it does
    Keeps an unread counter unread. Every metric is ``OBSERVED`` with a reading,
    or ``UNAVAILABLE`` or ``SKIPPED`` with a stated reason - and the two absences
    stay apart, because a probe to fix and a choice somebody made are different
    situations. Derives every identifier from content, with no clock, no
    hostname, no process id and no random token in one, so two snapshots of
    identical state agree and "has anything changed?" is a comparison rather than
    a diff. Preserves the order observations arrived in. Holds a bounded buffer
    that **refuses** rather than evicting, because the readings from the start of
    an incident are the ones somebody will want. Round-trips through canonical
    JSON.

What it does not do
    It does not poll. A collector is handed values; it never reads a clock, walks
    ``/proc``, samples the GC or inspects the process table, because a poller runs
    inside the process it is measuring and perturbs exactly the timings somebody
    is trying to read. It does not restart, throttle, scale, drain, kill, alert or
    page - an observer that intervenes has stopped observing, and the intervention
    would be attributed to nobody. It does not infer a health state from a metric,
    because that needs a threshold and the threshold would be one this package
    chose. It does not average, smooth, resample, interpolate or forecast. It does
    not rank components or compute a system score.

    Those refusals are enforced by :mod:`aqrp.monitoring.guard`, which checks
    every observation against its own status, checks the health vocabulary has
    not grown a member only a threshold could produce, and walks this package's
    public surface for a name that claims a capability it must not have.

Where an action belongs
    With the operator, or with a layer that can be asked why it acted. Something
    does have to restart a stalled worker; the whole point is that it is not the
    thing whose only job is to report accurately on what happened.

Boundary
    Layer: **infrastructure**.
    It imports :mod:`aqrp.core`, :mod:`aqrp.utils` and nothing else from the
    platform - not the application layer above it, and specifically **not**
    :mod:`aqrp.benchmarking`, which Module 029 also owns but which sits in a
    different layer. The two halves of this module cannot see each other, which
    is why each has its own guard. See the ``monitoring-observes-and-does-not-act``
    boundary in ``architecture.yaml`` and
    ``docs/adr/0041-measurement-observes-and-does-not-steer.md``.

See ``docs/MONITORING.md`` for the full account and ``docs/ROADMAP.md`` for this
module's dependencies, deliverables and completion criteria.
"""

from __future__ import annotations

from aqrp.monitoring.collector import (
    InMemoryMonitorCollector,
    MonitorAggregator,
    MonitorCollector,
)
from aqrp.monitoring.enums import (
    EventSeverity,
    HealthState,
    MetricKind,
    MetricUnit,
    ObservationStatus,
)
from aqrp.monitoring.errors import (
    ForbiddenCapabilityError,
    MonitorError,
    MonitorSpecError,
    SnapshotIntegrityError,
    UnobservedValueError,
)
from aqrp.monitoring.events import MonitorEvent, MonitorWarning
from aqrp.monitoring.guard import (
    ACTION_LAYER,
    FORBIDDEN_CAPABILITIES,
    FORBIDDEN_NAME_FRAGMENTS,
    check_health_is_reported_not_computed,
    check_observation_is_not_invented,
    verify_no_action_surface,
)
from aqrp.monitoring.health import MonitorHealth, worst_reported
from aqrp.monitoring.identity import (
    MONITORING_ENGINE_VERSION,
    content_digest,
    event_identity,
    health_identity,
    metric_identity,
    report_identity,
    series_identity,
    snapshot_identity,
)
from aqrp.monitoring.metrics import MonitorMetric, MonitorSeries
from aqrp.monitoring.report import MonitorReport
from aqrp.monitoring.serialization import (
    MONITOR_SCHEMA_VERSION,
    SUPPORTED_SCHEMA_VERSIONS,
)
from aqrp.monitoring.snapshot import MonitorIdentity, MonitoringSnapshot

__all__ = [
    "ACTION_LAYER",
    "FORBIDDEN_CAPABILITIES",
    "FORBIDDEN_NAME_FRAGMENTS",
    "MONITORING_ENGINE_VERSION",
    "MONITOR_SCHEMA_VERSION",
    "SUPPORTED_SCHEMA_VERSIONS",
    "EventSeverity",
    "ForbiddenCapabilityError",
    "HealthState",
    "InMemoryMonitorCollector",
    "MetricKind",
    "MetricUnit",
    "MonitorAggregator",
    "MonitorCollector",
    "MonitorError",
    "MonitorEvent",
    "MonitorHealth",
    "MonitorIdentity",
    "MonitorMetric",
    "MonitorReport",
    "MonitorSeries",
    "MonitorSpecError",
    "MonitorWarning",
    "MonitoringSnapshot",
    "ObservationStatus",
    "SnapshotIntegrityError",
    "UnobservedValueError",
    "check_health_is_reported_not_computed",
    "check_observation_is_not_invented",
    "content_digest",
    "event_identity",
    "health_identity",
    "metric_identity",
    "report_identity",
    "series_identity",
    "snapshot_identity",
    "verify_no_action_surface",
    "worst_reported",
]
