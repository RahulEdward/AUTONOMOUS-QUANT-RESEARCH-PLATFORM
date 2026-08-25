"""What components reported about their own condition.

:class:`MonitorHealth` is one component's report: what it is called, what state it
said it was in, and why. :func:`worst_reported` combines several into the one an
operator should look at first.

**A health state is reported, never computed.** Nothing here reads a latency
metric and concludes a component is degraded, because that conclusion needs a
threshold, and a threshold this package chose would be applied to every component
in every deployment forever with nobody's name on it. A component that knows it
is struggling says so; a caller who has a declared threshold applies it
themselves and reports the result.

**``UNKNOWN`` is not ``HEALTHY``.** A component that has not reported has not
reported. This is the default, and it ranks *above* healthy in
:attr:`~aqrp.monitoring.enums.HealthState.attention_rank`, because silence is the
shape most outages take in their first minute.

**The one ordering in this package is declared and narrow.**
:func:`worst_reported` uses ``attention_rank`` to pick which component to look at
first. That is an ordering over *operational states*, published on the
enumeration where anybody can read it, used by one function and by nothing else.
It never orders results, measurements, configurations or benchmark runs, and no
query sorts by it. The platform's prohibition is on hidden orderings and on
orderings over research outputs; this is neither.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.monitoring.enums import HealthState
from aqrp.monitoring.errors import MonitorSpecError
from aqrp.monitoring.identity import canonical_payload, content_digest, health_identity
from aqrp.monitoring.serialization import (
    field_mapping,
    field_str,
    field_tuple,
    require_text,
    sorted_mapping,
    stamp,
    timestamp_from_text,
    timestamp_to_text,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import datetime

__all__ = ["MonitorHealth", "worst_reported"]


@dataclass(frozen=True, slots=True, kw_only=True)
class MonitorHealth:
    """One component's report about its own condition.

    Attributes:
        component: What reported. Required.
        state: What it said. Defaults to ``UNKNOWN``, which is the honest default
            for a component nobody has heard from.
        reason: Why it is in that state, in the reporter's words. **Required for
            every state except ``HEALTHY``**: "degraded" with no reason tells an
            operator that something is wrong and nothing about what.
        scope: The caller-declared scope. Part of the identity.
        reported_at: When it reported. Metadata; reaches no digest.
        detail: Structured facts - a queue depth, a retry count, a phase name.
        metric_ids: The ``qm-`` observations that accompany this report.
        metadata: Structured metadata. Not in the identity.

    Raises:
        MonitorSpecError: If the component is blank, a non-healthy state states
            no reason, or the detail or metadata is not canonically
            serialisable.

    Example:
        >>> ok = MonitorHealth(component="ingest", state=HealthState.HEALTHY)
        >>> ok.health_id.startswith("qh-")
        True
        >>> MonitorHealth(
        ...     component="api", state=HealthState.DEGRADED, reason="retry queue above 400"
        ... )
        MonitorHealth(component='api', ...)
    """

    component: str
    state: HealthState = HealthState.UNKNOWN
    reason: str = ""
    scope: str = ""
    reported_at: datetime | None = None
    detail: Mapping[str, Any] = field(default_factory=dict)
    metric_ids: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a condition report nobody could act on.

        Raises:
            MonitorSpecError: If the component is blank; if a state other than
                ``HEALTHY`` states no reason - including ``UNKNOWN``, where the
                reason is "nothing has reported since 09:14" and is exactly what
                an operator needs; or if the detail or metadata cannot be
                canonically serialised.
        """
        object.__setattr__(
            self,
            "component",
            require_text(self.component, field="component", subject="a health report"),
        )
        if self.state is not HealthState.HEALTHY and not self.reason.strip():
            message = "a health report other than healthy must state a reason"
            raise MonitorSpecError(
                message,
                context={
                    "component": self.component,
                    "state": self.state.value,
                    "remedy": "say what was observed, or why nothing was",
                },
            )
        canonical_payload(dict(self.detail), field="health.detail")
        canonical_payload(dict(self.metadata), field="health.metadata")

    @property
    def health_id(self) -> str:
        """Return this report's deterministic identifier.

        Returns:
            The identifier under the ``qh-`` prefix, over the component, the
            state, the scope and the detail. The instant, the reason and the
            metadata are excluded.
        """
        return health_identity(
            component=self.component,
            state=self.state.value,
            scope=self.scope,
            detail_digest=content_digest(sorted_mapping(dict(self.detail)), field="health.detail"),
        )

    @property
    def is_healthy(self) -> bool:
        """Return whether the component reported that it is working.

        Returns:
            ``True`` only for ``HEALTHY``. **Not** true for ``UNKNOWN``: a
            component that has not reported has not reported that it is fine.
        """
        return self.state is HealthState.HEALTHY

    def to_dict(self) -> dict[str, Any]:
        """Return the report as a canonical JSON-ready mapping."""
        return stamp(
            {
                "component": self.component,
                "state": self.state.value,
                "reason": self.reason,
                "scope": self.scope,
                "reported_at": (timestamp_to_text(self.reported_at) if self.reported_at else ""),
                "detail": sorted_mapping(dict(self.detail)),
                "metric_ids": list(self.metric_ids),
                "metadata": sorted_mapping(dict(self.metadata)),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the report as a JSON-ready mapping, identifier included."""
        return {
            **self.to_dict(),
            "health_id": self.health_id,
            "healthy": self.is_healthy,
            "attention_rank": self.state.attention_rank,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MonitorHealth:
        """Rebuild a report from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The report.

        Raises:
            MonitorSpecError: If the state names no known member, or the rebuilt
                report is invalid.
        """
        raw = field_str(payload, "state", default=HealthState.UNKNOWN.value)
        try:
            state = HealthState(raw)
        except ValueError as error:
            message = "a health report names a state this build does not know"
            raise MonitorSpecError(
                message,
                context={"found": raw, "known": [member.value for member in HealthState]},
            ) from error
        moment = field_str(payload, "reported_at")
        return cls(
            component=field_str(payload, "component"),
            state=state,
            reason=field_str(payload, "reason"),
            scope=field_str(payload, "scope"),
            reported_at=(timestamp_from_text(moment, field="reported_at") if moment else None),
            detail=field_mapping(payload, "detail"),
            metric_ids=field_tuple(payload, "metric_ids"),
            metadata=field_mapping(payload, "metadata"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        suffix = f" ({self.reason})" if self.reason else ""
        return f"{self.component}: {self.state.value}{suffix}"


def worst_reported(reports: Sequence[MonitorHealth]) -> MonitorHealth | None:
    """Return the component report an operator should look at first.

    Args:
        reports: The component reports, in any order.

    Returns:
        The report with the highest
        :attr:`~aqrp.monitoring.enums.HealthState.attention_rank`, ties broken on
        the ``qh-`` identifier so the answer is total and reproducible. ``None``
        when there are no reports - **not a synthesised healthy report**, because
        an empty deployment and a working one are different situations.

        **This is a lookup, not a verdict.** It returns one of the reports it was
        handed, unchanged, and computes no new state: there is no "overall
        health" record that could say ``DEGRADED`` when every component said
        ``HEALTHY``. If a caller wants an aggregate state they take
        ``worst_reported(...).state``, and the state is one a component actually
        reported.

        The ordering it uses is declared on the enumeration and is over
        operational states only - never over results, measurements or
        configurations.

    Example:
        >>> reports = [
        ...     MonitorHealth(component="a", state=HealthState.HEALTHY),
        ...     MonitorHealth(component="b", state=HealthState.DEGRADED, reason="slow"),
        ...     MonitorHealth(component="c", state=HealthState.UNKNOWN, reason="silent"),
        ... ]
        >>> worst_reported(reports).component
        'b'
        >>> worst_reported([]) is None
        True
    """
    if not reports:
        return None
    return max(reports, key=lambda report: (report.state.attention_rank, report.health_id))
