"""Typed failures the monitoring layer raises.

Four kinds, separated because the correct response to each differs.

**A monitoring record cannot be built.** :class:`MonitorSpecError`, raised at
construction: a metric with no name, a series whose points run backwards in time,
a health record naming no component, metadata JSON cannot represent. Raised where
the value is built rather than where it is read, because a malformed observation
discovered later has already been fingerprinted and possibly shipped.

**An observation claims something it has not got.** :class:`UnobservedValueError`.
A metric declaring itself observed while carrying no number, or declaring itself
unavailable while carrying one. Its own type because it is the failure this layer
exists to prevent: an unavailable memory reading displayed as ``0 bytes`` is a
measurement nobody took, and a reader watching a dashboard cannot tell.

**A snapshot disagrees with itself.** :class:`SnapshotIntegrityError`. A snapshot
whose declared identifiers do not match the records it holds, or whose digest was
computed over a different set. Its own type because a snapshot is the unit an
operator archives and compares, and one that drifted from its own fingerprint is
worse than no snapshot at all.

**Something asked this layer to act.** :class:`ForbiddenCapabilityError`. Raised
by :mod:`aqrp.monitoring.guard` when a public name claims a capability Module 029
must not have - restarting a component, throttling a run, deciding a strategy is
unhealthy. Monitoring observes; anything that acts on what it sees belongs to a
layer that can be held responsible for having acted.
"""

from __future__ import annotations

from aqrp.core.errors import PlatformError

__all__ = [
    "ForbiddenCapabilityError",
    "MonitorError",
    "MonitorSpecError",
    "SnapshotIntegrityError",
    "UnobservedValueError",
]


class MonitorError(PlatformError):
    """Base class for every failure originating in the monitoring layer."""


class MonitorSpecError(MonitorError):
    """A monitoring record cannot be built from what was supplied.

    A blank metric name, a series whose observations are not in time order, a
    health record naming no component, a negative sample count, metadata
    containing something JSON cannot represent. Raised at construction so that a
    malformed observation never reaches a digest.
    """


class UnobservedValueError(MonitorError):
    """An observation and its status contradict each other.

    Three situations reach here and they share a remedy - say what was actually
    seen:

    * A metric whose status is ``UNAVAILABLE`` or ``SKIPPED`` carrying a number
      anyway. The status is the claim; the number contradicts it.
    * A metric whose status is ``OBSERVED`` carrying no number.
    * An unobserved metric with no reason. "Unavailable" without one is
      indistinguishable from a collector that silently failed.

    This is the failure the layer exists to prevent. Every other error here is a
    malformed record; this one is a record that would look entirely normal on a
    dashboard and assert something nobody measured.
    """


class SnapshotIntegrityError(MonitorError):
    """A snapshot's contents disagree with what it says it holds.

    Raised by :meth:`~aqrp.monitoring.snapshot.MonitoringSnapshot.verify` when the
    declared identifiers, the records or the digest do not agree. Kept apart from
    :class:`MonitorSpecError` because the remedy is different: the record is
    well-formed and its self-description is not, which means something between
    writing it and reading it changed one of them.
    """


class ForbiddenCapabilityError(MonitorError):
    """A public name claims a capability Module 029 must not have.

    Restarting, throttling, scaling, killing, alerting-by-acting, or deciding
    that a result is bad. An architecture violation rather than a programming
    mistake, which is why it has its own type and why the message names the layer
    the action belongs to.
    """
