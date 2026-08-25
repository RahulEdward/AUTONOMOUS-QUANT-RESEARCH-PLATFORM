"""Things that happened, and things a reader should know before trusting a number.

Two records. A :class:`MonitorEvent` is something that occurred and was recorded.
A :class:`MonitorWarning` is a caveat attached to the observations themselves -
a probe that was unavailable, a sample that was short, a counter that reset
mid-window.

The distinction matters because the remedies differ. An event is history: it
happened, it is written down, and nothing about the numbers beside it is in
doubt. A warning says **read the numbers differently** - a throughput figure
measured over four seconds instead of sixty is not wrong, it is fragile, and an
operator who does not know that will treat it as solid.

**Nothing here acts.** A ``FAILURE`` event is recorded and that is the end of
this layer's authority: no retry, no restart, no escalation, no page. An observer
that intervenes has stopped observing, and the intervention would be attributed
to nobody. Whatever acts on a failure is a layer that can be asked why it did.

**Nothing here is generated.** No event is synthesised from a metric crossing a
line, because the line would be one this package chose. A caller who has a
threshold - theirs, declared, recorded somewhere they are answerable for -
records the event themselves.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.monitoring.enums import EventSeverity
from aqrp.monitoring.errors import MonitorSpecError
from aqrp.monitoring.identity import canonical_payload, content_digest, event_identity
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
    from collections.abc import Mapping
    from datetime import datetime

__all__ = ["MonitorEvent", "MonitorWarning"]


@dataclass(frozen=True, slots=True, kw_only=True)
class MonitorEvent:
    """Something that happened, recorded and not acted upon.

    Attributes:
        name: A short stable slug for the kind of event - ``probe-failed``,
            ``phase-started``. Required, and stable so a caller can filter
            programmatically. This package defines no vocabulary of its own,
            because the events worth recording belong to the layers that emit
            them.
        message: What happened, in the reporter's words. Required.
        severity: How loudly it asks to be read. **A grading of the event, not of
            the system.**
        scope: The caller-declared scope. Part of the identity.
        component: What reported it, where that is narrower than the scope.
        occurred_at: When it happened. Metadata; reaches no digest.
        detail: Structured facts about the occurrence - counts, names, durations.
        metric_ids: The ``qm-`` observations this event bears on.
        metadata: Structured metadata. Not in the identity.

    Raises:
        MonitorSpecError: If the name or the message is blank, or the detail or
            metadata is not canonically serialisable.

    Example:
        >>> event = MonitorEvent(
        ...     name="probe-failed",
        ...     message="The memory probe timed out after 2s.",
        ...     severity=EventSeverity.WARNING,
        ...     scope="worker-3",
        ... )
        >>> event.event_id.startswith("qe-")
        True
        >>> event.is_failure
        False
    """

    name: str
    message: str
    severity: EventSeverity = EventSeverity.INFORMATION
    scope: str = ""
    component: str = ""
    occurred_at: datetime | None = None
    detail: Mapping[str, Any] = field(default_factory=dict)
    metric_ids: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse an event that records nothing.

        Raises:
            MonitorSpecError: If the name or message is blank, or the detail or
                metadata cannot be canonically serialised.
        """
        for name in ("name", "message"):
            object.__setattr__(
                self,
                name,
                require_text(getattr(self, name), field=name, subject="a monitor event"),
            )
        canonical_payload(dict(self.detail), field="event.detail")
        canonical_payload(dict(self.metadata), field="event.metadata")

    @property
    def event_id(self) -> str:
        """Return this occurrence's deterministic identifier.

        Returns:
            The identifier under the ``qe-`` prefix, over the name, severity,
            scope, message and detail. The instant, the component and the
            metadata are excluded, so the same failure reported twice in one
            scope is one event - which is what makes de-duplicating a merged
            snapshot possible.
        """
        return event_identity(
            name=self.name,
            severity=self.severity.value,
            scope=self.scope,
            message=self.message,
            detail_digest=content_digest(sorted_mapping(dict(self.detail)), field="event.detail"),
        )

    @property
    def is_failure(self) -> bool:
        """Return whether something reported that it had failed.

        Returns:
            Whether the severity is ``FAILURE``. Surfaced so a caller can decide
            what to do; **nothing here does anything**, because acting on a
            failure is the job of a layer that can be asked why it acted.
        """
        return self.severity is EventSeverity.FAILURE

    def to_dict(self) -> dict[str, Any]:
        """Return the event as a canonical JSON-ready mapping."""
        return stamp(
            {
                "name": self.name,
                "message": self.message,
                "severity": self.severity.value,
                "scope": self.scope,
                "component": self.component,
                "occurred_at": (timestamp_to_text(self.occurred_at) if self.occurred_at else ""),
                "detail": sorted_mapping(dict(self.detail)),
                "metric_ids": list(self.metric_ids),
                "metadata": sorted_mapping(dict(self.metadata)),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the event as a JSON-ready mapping, identifier included."""
        return {**self.to_dict(), "event_id": self.event_id, "failure": self.is_failure}

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MonitorEvent:
        """Rebuild an event from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The event.

        Raises:
            MonitorSpecError: If the severity names no known member.
        """
        moment = field_str(payload, "occurred_at")
        return cls(
            name=field_str(payload, "name"),
            message=field_str(payload, "message"),
            severity=_severity(payload),
            scope=field_str(payload, "scope"),
            component=field_str(payload, "component"),
            occurred_at=(timestamp_from_text(moment, field="occurred_at") if moment else None),
            detail=field_mapping(payload, "detail"),
            metric_ids=field_tuple(payload, "metric_ids"),
            metadata=field_mapping(payload, "metadata"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"[{self.severity.value}] {self.name}: {self.message}"


@dataclass(frozen=True, slots=True, kw_only=True)
class MonitorWarning:
    """A caveat on how the observations beside it should be read.

    Distinct from a :class:`MonitorEvent` because it is not history - it is a
    qualification. "Throughput was measured over four seconds" does not describe
    something that happened; it describes how much weight the number next to it
    can carry.

    Attributes:
        message: The caveat, in the reporter's words. Required.
        code: A short stable slug so a caller can filter - ``short-window``,
            ``counter-reset``, ``probe-unavailable``. Free text.
        scope: The caller-declared scope.
        metric_ids: The ``qm-`` observations this caveat applies to.
        detail: Structured facts.
        metadata: Structured metadata. Not in the digest.

    Raises:
        MonitorSpecError: If the message is blank, or the detail or metadata is
            not canonically serialisable.

    Example:
        >>> caveat = MonitorWarning(
        ...     message="Throughput measured over 4s of a 60s window.",
        ...     code="short-window",
        ... )
        >>> caveat.digest == caveat.digest
        True
    """

    message: str
    code: str = ""
    scope: str = ""
    metric_ids: tuple[str, ...] = ()
    detail: Mapping[str, Any] = field(default_factory=dict)
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a caveat that says nothing.

        Raises:
            MonitorSpecError: If the message is blank, or the detail or metadata
                cannot be canonically serialised.
        """
        object.__setattr__(
            self,
            "message",
            require_text(self.message, field="message", subject="a monitor warning"),
        )
        canonical_payload(dict(self.detail), field="warning.detail")
        canonical_payload(dict(self.metadata), field="warning.metadata")

    @property
    def digest(self) -> str:
        """Return this caveat's content fingerprint.

        Returns:
            A digest over the message, the code, the scope, the observations it
            applies to and the detail. Carried into a snapshot's identity, so a
            snapshot that lost a caveat is a different snapshot.
        """
        return content_digest(
            {
                "message": self.message,
                "code": self.code,
                "scope": self.scope,
                "metric_ids": list(self.metric_ids),
                "detail": sorted_mapping(dict(self.detail)),
            },
            field="warning",
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the caveat as a canonical JSON-ready mapping."""
        return stamp(
            {
                "message": self.message,
                "code": self.code,
                "scope": self.scope,
                "metric_ids": list(self.metric_ids),
                "detail": sorted_mapping(dict(self.detail)),
                "metadata": sorted_mapping(dict(self.metadata)),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the caveat as a JSON-ready mapping, digest included."""
        return {**self.to_dict(), "digest": self.digest}

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MonitorWarning:
        """Rebuild a caveat from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The caveat.

        Raises:
            MonitorSpecError: If the message is blank.
        """
        return cls(
            message=field_str(payload, "message"),
            code=field_str(payload, "code"),
            scope=field_str(payload, "scope"),
            metric_ids=field_tuple(payload, "metric_ids"),
            detail=field_mapping(payload, "detail"),
            metadata=field_mapping(payload, "metadata"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.code}: {self.message}" if self.code else self.message


def _severity(payload: Mapping[str, Any]) -> EventSeverity:
    """Read an event severity out of a serialised event.

    Args:
        payload: The document.

    Returns:
        The member, or ``INFORMATION`` when the field is absent.

    Raises:
        MonitorSpecError: If the value names no member. Refused rather than
            defaulted downwards: quietly reading an unknown severity as
            ``INFORMATION`` would demote a reported failure.
    """
    raw = field_str(payload, "severity", default=EventSeverity.INFORMATION.value)
    try:
        return EventSeverity(raw)
    except ValueError as error:
        message = "a monitor event names a severity this build does not know"
        raise MonitorSpecError(
            message,
            context={"found": raw, "known": [member.value for member in EventSeverity]},
        ) from error
