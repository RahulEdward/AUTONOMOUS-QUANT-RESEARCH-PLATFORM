"""Gathering observations, and combining them without deciding anything.

:class:`MonitorCollector` is a Protocol; :class:`InMemoryMonitorCollector` is the
one implementation this package ships. :class:`MonitorAggregator` combines
snapshots and counts what is in them.

**Nothing here polls.** A collector does not read a clock, walk ``/proc``, call
``psutil``, sample the GC or inspect the process table. Values are **pushed in**
by whoever already has them. That is a deliberate and slightly inconvenient
design, and the reason is the module's second guarantee: *monitoring cannot
influence the behaviour being monitored.* A poller runs on a timer inside the
process it is measuring - it takes the GIL, it allocates, it perturbs exactly the
timings somebody is trying to read. A collector that can only be handed values
cannot do any of that, and the perturbation moves to the caller, where it is
visible.

It also keeps the identity promise honest. A collector that read the hostname
would be one edit away from putting it in a digest.

**Aggregation counts; it does not conclude.** :class:`MonitorAggregator` will
merge two snapshots, tell you how many observations of each status there are, and
group series points by name. It will not average two gauges, resample a series,
decide a component is unhealthy, or compute a "system score". Every one of those
is a judgement, and this layer has no standing to make one: it does not know
which metrics matter to this deployment, and a number that pretended to know
would be read as though it did.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

from aqrp.monitoring.enums import ObservationStatus
from aqrp.monitoring.errors import MonitorSpecError
from aqrp.monitoring.metrics import MonitorMetric, MonitorSeries
from aqrp.monitoring.snapshot import MonitoringSnapshot

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from aqrp.monitoring.events import MonitorEvent, MonitorWarning
    from aqrp.monitoring.health import MonitorHealth

__all__ = ["InMemoryMonitorCollector", "MonitorAggregator", "MonitorCollector"]


@runtime_checkable
class MonitorCollector(Protocol):
    """What every collector provides.

    A Protocol rather than a base class, so a deployment can supply its own -
    one that writes through to a store, one that forwards to a sink - without
    inheriting from anything here.

    Three rules bind any implementation, and none can be checked mechanically
    from outside, so they are the contract:

    1. **A collector is handed values; it does not go and find them.** No timer,
       no polling thread, no reading of the environment. Whatever perturbs the
       measured system should be visible in the calling code.
    2. **A collector never fabricates.** A value that could not be read is
       recorded as ``UNAVAILABLE`` with a reason, never as zero and never
       omitted.
    3. **A collector never acts on what it sees.** No retry, no restart, no
       throttle, no page.
    """

    def record(self, metric: MonitorMetric) -> None:
        """Record one point observation.

        Args:
            metric: The observation, absences included.
        """
        ...

    def record_event(self, event: MonitorEvent) -> None:
        """Record one event.

        Args:
            event: What happened.
        """
        ...

    def record_health(self, report: MonitorHealth) -> None:
        """Record one component's condition report.

        Args:
            report: What the component said about itself.
        """
        ...

    def snapshot(self, *, label: str, taken_at: datetime | None = None) -> MonitoringSnapshot:
        """Return everything collected so far, as one record.

        Args:
            label: What to call the snapshot.
            taken_at: When it was assembled, where the caller has an instant.

        Returns:
            The snapshot, in collection order.
        """
        ...


class InMemoryMonitorCollector:
    """A collector that keeps observations in a list, in the order given.

    The reference implementation, and the one a test or a batch job uses. It is
    **bounded**: past its capacity it refuses further observations rather than
    evicting them, because a monitoring buffer that silently drops the oldest
    readings loses precisely the ones from the start of an incident.

    Refusing is the honest failure here. Evicting would make the buffer's
    capacity invisible; refusing makes it a thing the caller has to notice.

    Attributes:
        capacity: The most observations of each kind this collector will hold.

    Example:
        >>> from aqrp.monitoring.enums import MetricUnit
        >>> collector = InMemoryMonitorCollector(scope="worker-3")
        >>> collector.record(MonitorMetric(name="records", value=42.0, unit=MetricUnit.COUNT))
        >>> snapshot = collector.snapshot(label="post-run")
        >>> snapshot.observed_count
        1
        >>> snapshot.scope
        'worker-3'
    """

    __slots__ = ("_capacity", "_events", "_health", "_metrics", "_scope", "_series")

    def __init__(self, *, scope: str = "", capacity: int = 10_000) -> None:
        """Create a collector.

        Args:
            scope: The caller-declared scope stamped on the snapshot, and on any
                observation that does not carry one of its own. **Declared, never
                read from the environment.**
            capacity: The most observations of each kind to hold.

        Raises:
            MonitorSpecError: If the capacity is not positive.
        """
        if capacity <= 0:
            message = "a monitor collector's capacity must be positive"
            raise MonitorSpecError(message, context={"capacity": capacity})
        self._scope = scope
        self._capacity = capacity
        self._metrics: list[MonitorMetric] = []
        self._series: list[MonitorSeries] = []
        self._events: list[MonitorEvent] = []
        self._health: list[MonitorHealth] = []

    @property
    def scope(self) -> str:
        """Return the caller-declared scope."""
        return self._scope

    @property
    def capacity(self) -> int:
        """Return the per-kind capacity."""
        return self._capacity

    def _check_room(self, held: Sequence[object], kind: str) -> None:
        """Refuse a further observation when the buffer is full.

        Args:
            held: The buffer being appended to. Read only for its length.
            kind: What is being recorded, for the error message.

        Raises:
            MonitorSpecError: If the buffer is at capacity. **Refused rather than
                evicted**: a buffer that drops its oldest entries loses the
                readings from the beginning of an incident, which are the ones
                somebody will want.
        """
        if len(held) >= self._capacity:
            message = "a monitor collector is at capacity and will not drop observations"
            raise MonitorSpecError(
                message,
                context={
                    "kind": kind,
                    "capacity": self._capacity,
                    "remedy": "take a snapshot and reset, or raise the capacity",
                },
            )

    def record(self, metric: MonitorMetric) -> None:
        """Record one point observation.

        Args:
            metric: The observation. Its scope defaults to the collector's when
                it carries none.

        Raises:
            MonitorSpecError: If the collector is at capacity.
        """
        self._check_room(self._metrics, "metric")
        self._metrics.append(self._scoped(metric))

    def record_series(self, series: MonitorSeries) -> None:
        """Record one ordered run of observations.

        Args:
            series: The series.

        Raises:
            MonitorSpecError: If the collector is at capacity.
        """
        self._check_room(self._series, "series")
        self._series.append(series)

    def record_event(self, event: MonitorEvent) -> None:
        """Record one event.

        Args:
            event: What happened. **Recorded and not acted on**, whatever its
                severity.

        Raises:
            MonitorSpecError: If the collector is at capacity.
        """
        self._check_room(self._events, "event")
        self._events.append(event)

    def record_health(self, report: MonitorHealth) -> None:
        """Record one component's condition report.

        Args:
            report: What the component said about itself.

        Raises:
            MonitorSpecError: If the collector is at capacity.
        """
        self._check_room(self._health, "health")
        self._health.append(report)

    def _scoped(self, metric: MonitorMetric) -> MonitorMetric:
        """Return a metric carrying this collector's scope where it has none.

        Args:
            metric: The observation.

        Returns:
            The observation, with the collector's scope filled in if it was
            empty. A metric that states its own scope keeps it: a collector
            gathering from several components must not relabel their readings.
        """
        if metric.scope or not self._scope:
            return metric
        return MonitorMetric(
            name=metric.name,
            kind=metric.kind,
            unit=metric.unit,
            value=metric.value,
            text=metric.text,
            status=metric.observation_status,
            reason=metric.reason,
            scope=self._scope,
            observed_at=metric.observed_at,
            labels=metric.labels,
            metadata=metric.metadata,
        )

    def snapshot(
        self,
        *,
        label: str,
        taken_at: datetime | None = None,
        warnings: Sequence[MonitorWarning] = (),
    ) -> MonitoringSnapshot:
        """Return everything collected so far, as one record.

        Args:
            label: What to call the snapshot.
            taken_at: When it was assembled. The **caller's** instant: this
                collector reads no clock, so a caller who wants one on the record
                supplies it.
            warnings: Caveats to attach.

        Returns:
            The snapshot, everything in collection order. The collector is not
            emptied - call :meth:`reset` for that, so a caller who wants both a
            running total and periodic snapshots can have them.
        """
        return MonitoringSnapshot(
            label=label,
            scope=self._scope,
            metrics=tuple(self._metrics),
            series=tuple(self._series),
            events=tuple(self._events),
            warnings=tuple(warnings),
            health=tuple(self._health),
            taken_at=taken_at,
        )

    def reset(self) -> int:
        """Discard everything collected and return how much was discarded.

        Returns:
            The total number of records dropped. Returned rather than silently
            discarded so a caller can record that it happened - the one place
            this package deletes anything, and it says how much.
        """
        dropped = len(self._metrics) + len(self._series) + len(self._events) + len(self._health)
        self._metrics.clear()
        self._series.clear()
        self._events.clear()
        self._health.clear()
        return dropped

    def __len__(self) -> int:
        """Return how many records are held in total."""
        return len(self._metrics) + len(self._series) + len(self._events) + len(self._health)

    def __repr__(self) -> str:
        """Return a compact rendering."""
        return f"InMemoryMonitorCollector(scope={self._scope!r}, held={len(self)})"


class MonitorAggregator:
    """Combines snapshots and counts what is in them.

    Every method here is a count, a grouping or a concatenation. There is no
    average, no rate, no trend, no score and no verdict - see the module
    docstring for why.

    Example:
        >>> from aqrp.monitoring.enums import MetricUnit
        >>> first = MonitoringSnapshot(
        ...     label="a",
        ...     scope="ci",
        ...     metrics=(MonitorMetric(name="records", value=1.0, unit=MetricUnit.COUNT),),
        ... )
        >>> second = MonitoringSnapshot(
        ...     label="b",
        ...     scope="ci",
        ...     metrics=(MonitorMetric.unavailable("rss", reason="no counter"),),
        ... )
        >>> merged = MonitorAggregator().merge((first, second), label="merged")
        >>> merged.observed_count, merged.absent_count
        (1, 1)
    """

    __slots__ = ()

    def merge(
        self,
        snapshots: Sequence[MonitoringSnapshot],
        *,
        label: str,
        scope: str = "",
        taken_at: datetime | None = None,
    ) -> MonitoringSnapshot:
        """Return one snapshot holding every record from several.

        Args:
            snapshots: The snapshots to combine, **in the order given**.
            label: What to call the result.
            scope: The scope to stamp on the result. Defaults to the common scope
                when every input shares one, and is otherwise left empty rather
                than guessed at.
            taken_at: The caller's instant, if any.

        Returns:
            One snapshot with every record, concatenated in the order the
            snapshots were given and, within each, in their own order.

            **Nothing is de-duplicated, reconciled or averaged.** Two collectors
            that both observed a queue depth of 12 contribute two observations,
            and they happen to share a ``qm-`` identifier, which is how a caller
            can spot the duplication if they care. Deciding that two readings are
            "the same reading" is a judgement about collection topology that this
            layer does not have the information to make.

        Raises:
            MonitorSpecError: If the label is blank.
        """
        scopes = {snapshot.scope for snapshot in snapshots}
        resolved = scope or (scopes.pop() if len(scopes) == 1 else "")
        return MonitoringSnapshot(
            label=label,
            scope=resolved,
            metrics=tuple(m for s in snapshots for m in s.metrics),
            series=tuple(e for s in snapshots for e in s.series),
            events=tuple(e for s in snapshots for e in s.events),
            warnings=tuple(w for s in snapshots for w in s.warnings),
            health=tuple(h for s in snapshots for h in s.health),
            taken_at=taken_at,
        )

    def count_by_status(self, snapshot: MonitoringSnapshot) -> dict[ObservationStatus, int]:
        """Return how many point observations carry each status.

        Args:
            snapshot: The snapshot.

        Returns:
            A count per member, **including zeros**, so a reader sees that
            ``SKIPPED`` is zero rather than having to infer it from an absent
            key.

        Example:
            >>> from aqrp.monitoring.enums import MetricUnit
            >>> snapshot = MonitoringSnapshot(
            ...     label="x",
            ...     metrics=(MonitorMetric(name="a", value=1.0, unit=MetricUnit.COUNT),),
            ... )
            >>> MonitorAggregator().count_by_status(snapshot)[ObservationStatus.OBSERVED]
            1
        """
        counts = dict.fromkeys(ObservationStatus, 0)
        for metric in snapshot.metrics:
            counts[metric.observation_status] += 1
        return counts

    def group_by_name(self, snapshot: MonitoringSnapshot) -> dict[str, tuple[MonitorMetric, ...]]:
        """Return the point observations grouped by metric name.

        Args:
            snapshot: The snapshot.

        Returns:
            A mapping from name to the observations of it, **in collection
            order** within each group, and with the names in sorted order so the
            mapping itself is deterministic. Grouping only: nothing is combined,
            because how to combine two observations depends on the metric's kind
            and, for a ratio, on numerators this layer never sees.
        """
        grouped: dict[str, list[MonitorMetric]] = {}
        for metric in snapshot.metrics:
            grouped.setdefault(metric.name, []).append(metric)
        return {name: tuple(grouped[name]) for name in sorted(grouped)}

    def collect_series(self, snapshot: MonitoringSnapshot, *, name: str) -> MonitorSeries:
        """Return the observations of one metric as an ordered series.

        Args:
            snapshot: The snapshot.
            name: The metric name.

        Returns:
            A series of every observation of that name, **in collection order**,
            absences included. An empty series when the snapshot holds none -
            which is a series with no points, not an error, because "we have no
            readings of that" is a real answer.
        """
        return MonitorSeries(
            name=name,
            scope=snapshot.scope,
            points=tuple(metric for metric in snapshot.metrics if metric.name == name),
        )
