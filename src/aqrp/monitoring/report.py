"""Snapshots arranged for a reader, with nothing added.

:class:`MonitorReport` presents one or more snapshots under a title. It is
deliberately thin: a title, the snapshots in the order given, and the caveats
that came with them.

**It does not summarise.** There is no headline figure, no "overall status", no
sparkline of the last hour and no sentence describing the situation. Module 028
made the same choice for research reports and the argument is the same here, but
sharper: an operations summary is read at speed by somebody who is worried, and a
line saying "system nominal" that was computed from three of eighteen metrics
will be believed.

So what this record adds to a bare list of snapshots is exactly two things: a
title, and counts. The counts are sums over what is already there - how many
observations, how many absent, how many reported failures - and each is a fact
rather than an assessment.

**Rendering is the caller's.** This package emits canonical JSON and a plain-text
rendering, and stops there. Charts belong to :mod:`aqrp.charting`, which sits in
a different layer and which this package cannot import - so a caller wanting a
dashboard passes :meth:`MonitorReport.to_dict` upward rather than this package
reaching for a renderer.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.monitoring.events import MonitorWarning
from aqrp.monitoring.identity import canonical_payload, report_identity
from aqrp.monitoring.serialization import (
    field_documents,
    field_mapping,
    field_str,
    require_text,
    sorted_mapping,
    stamp,
)
from aqrp.monitoring.snapshot import MonitoringSnapshot

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["MonitorReport"]


@dataclass(frozen=True, slots=True, kw_only=True)
class MonitorReport:
    """One or more snapshots, titled and counted.

    Attributes:
        title: What the report is called. Required.
        snapshots: The snapshots, **in the order given**. Never reordered.
        warnings: Caveats attached to the report as a whole, beyond whatever the
            snapshots carry.
        description: What this report is for, in the caller's words. **Never
            generated.**
        metadata: Structured metadata. Not in the identity.

    Raises:
        MonitorSpecError: If the title is blank, or the metadata is not
            canonically serialisable.

    Example:
        >>> from aqrp.monitoring.enums import MetricUnit
        >>> from aqrp.monitoring.metrics import MonitorMetric
        >>> snapshot = MonitoringSnapshot(
        ...     label="post-run",
        ...     scope="ci",
        ...     metrics=(MonitorMetric(name="records", value=9.0, unit=MetricUnit.COUNT),),
        ... )
        >>> report = MonitorReport(title="Nightly", snapshots=(snapshot,))
        >>> report.report_id.startswith("qr-")
        True
        >>> report.observed_count, report.absent_count, report.failure_count
        (1, 0, 0)
    """

    title: str
    snapshots: tuple[MonitoringSnapshot, ...] = ()
    warnings: tuple[MonitorWarning, ...] = ()
    description: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a report nobody could identify.

        Raises:
            MonitorSpecError: If the title is blank, or the metadata cannot be
                canonically serialised.
        """
        object.__setattr__(
            self, "title", require_text(self.title, field="title", subject="a monitor report")
        )
        canonical_payload(dict(self.metadata), field="report.metadata")

    @property
    def report_id(self) -> str:
        """Return this report's deterministic identifier.

        Returns:
            The identifier under the ``qr-`` prefix, over the title and every
            snapshot identifier **in order**. Reordering the snapshots produces a
            different report, because a sequence of states read in a different
            order tells a different story.
        """
        return report_identity(
            title=self.title,
            snapshot_ids=[snapshot.snapshot_id for snapshot in self.snapshots],
        )

    @property
    def observed_count(self) -> int:
        """Return how many point observations across every snapshot carry a reading."""
        return sum(snapshot.observed_count for snapshot in self.snapshots)

    @property
    def absent_count(self) -> int:
        """Return how many do not.

        Returns:
            The count. Reported beside :attr:`observed_count` so a report of
            forty metrics that rests on nine readings says so.
        """
        return sum(snapshot.absent_count for snapshot in self.snapshots)

    @property
    def failure_count(self) -> int:
        """Return how many failure events were recorded across every snapshot.

        Returns:
            The count. **A count, not an assessment**: three failures in a
            snapshot may be one component retrying, and this layer does not know
            which.
        """
        return sum(len(snapshot.failure_events) for snapshot in self.snapshots)

    def to_dict(self) -> dict[str, Any]:
        """Return the report as a canonical JSON-ready mapping."""
        return stamp(
            {
                "title": self.title,
                "description": self.description,
                "snapshots": [snapshot.to_dict() for snapshot in self.snapshots],
                "warnings": [warning.to_dict() for warning in self.warnings],
                "metadata": sorted_mapping(dict(self.metadata)),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the report as a JSON-ready mapping, derived values included."""
        return {
            **self.to_dict(),
            "report_id": self.report_id,
            "snapshots": [snapshot.describe() for snapshot in self.snapshots],
            "warnings": [warning.describe() for warning in self.warnings],
            "observed_count": self.observed_count,
            "absent_count": self.absent_count,
            "failure_count": self.failure_count,
        }

    def render_text(self) -> str:
        """Return a plain-text rendering, deterministic and locale-free.

        Returns:
            The title, then one block per snapshot in the order given, then the
            caveats. Absences render as their status and reason, **never as a
            blank and never as zero** - the same rule Modules 019 and 028 apply,
            for the same reason.

            Numbers are rendered by ``repr`` rather than formatted to a
            precision: this is an operational dump, not a document, and rounding
            a memory reading in a diagnostic is how a leak gets missed.

        Example:
            >>> from aqrp.monitoring.enums import MetricUnit
            >>> from aqrp.monitoring.metrics import MonitorMetric
            >>> snapshot = MonitoringSnapshot(
            ...     label="post-run",
            ...     metrics=(MonitorMetric.unavailable("rss", reason="no counter"),),
            ... )
            >>> print(MonitorReport(title="N", snapshots=(snapshot,)).render_text())
            N
            =
            <BLANKLINE>
            ## post-run
            observed 0 of 1, failures 0
            - rss: unavailable (no counter)
            <BLANKLINE>
        """
        lines = [self.title, "=" * len(self.title)]
        if self.description:
            lines.extend(["", self.description])
        for snapshot in self.snapshots:
            lines.extend(["", f"## {snapshot.label}"])
            lines.append(
                f"observed {snapshot.observed_count} of {len(snapshot.metrics)}, "
                f"failures {len(snapshot.failure_events)}"
            )
            lines.extend(f"- {metric}" for metric in snapshot.metrics)
            lines.extend(f"! {event}" for event in snapshot.events)
            lines.extend(f"~ {report}" for report in snapshot.health)
        if self.warnings:
            lines.extend(["", "## Warnings"])
            lines.extend(f"- {warning}" for warning in self.warnings)
        return "\n".join(lines) + "\n"

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MonitorReport:
        """Rebuild a report from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The report, with the same ``qr-`` identifier it had when written.

        Raises:
            MonitorSpecError: If a rebuilt part is invalid.
        """
        return cls(
            title=field_str(payload, "title"),
            description=field_str(payload, "description"),
            snapshots=tuple(
                MonitoringSnapshot.from_dict(entry)
                for entry in field_documents(payload, "snapshots")
            ),
            warnings=tuple(
                MonitorWarning.from_dict(entry) for entry in field_documents(payload, "warnings")
            ),
            metadata=field_mapping(payload, "metadata"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return (
            f"{self.title} ({len(self.snapshots)} snapshots, "
            f"{self.observed_count} observed, {self.absent_count} absent)"
        )
