"""The closed vocabularies a monitoring record is written in.

Five enumerations. Each names a distinction an operator has to be able to make
from the stored record alone, at three in the morning, with nobody left to ask.

**The observation vocabulary is the important one.** :class:`ObservationStatus`
carries ``OBSERVED``, ``UNAVAILABLE`` and ``SKIPPED`` - and the last two are not
the same thing. ``UNAVAILABLE`` means the collector tried and could not read the
value: the counter does not exist on this platform, the file was not readable,
the probe timed out. ``SKIPPED`` means nobody asked for it. An operator chases
the first and ignores the second, and a layer that collapsed them would send
somebody hunting for a broken probe that was never enabled.

**Three absences are deliberate.**

*There is no ``ESTIMATED`` observation.* A metric is something a collector read
or it is absent with a reason. An estimate is a calculation, calculations belong
to the layers that record their inputs, and an estimate displayed beside real
readings is indistinguishable from one.

*There is no ``CRITICAL`` that means "act now".* :class:`HealthState` grades what
was *reported about a component*, not what anybody should do about it. Monitoring
observes; deciding to restart, throttle or page somebody belongs to a layer that
can be held responsible for having decided.

*There is no ``SLOW``, ``DEGRADING`` or ``ANOMALOUS``.* Each would be this layer
comparing an observation against a threshold it chose. A caller comparing against
a threshold *they* declared is doing something else entirely, and does it with
their own numbers.
"""

from __future__ import annotations

import enum

__all__ = [
    "EventSeverity",
    "HealthState",
    "MetricKind",
    "MetricUnit",
    "ObservationStatus",
]


class ObservationStatus(enum.StrEnum):
    """Whether a metric was read, and if not, why not.

    Deliberately parallel to the three-state vocabularies in Modules 019 and 028,
    and deliberately *not* identical to them: a statistic is ``NOT_APPLICABLE``
    when the question does not arise, whereas a metric is ``SKIPPED`` when nobody
    asked. Those are different facts and the words are different on purpose.
    """

    OBSERVED = "observed"
    """A collector read a value."""

    UNAVAILABLE = "unavailable"
    """A collector tried and could not read it - no such counter on this
    platform, no permission, a probe that failed. A reason is **required**,
    because "unavailable" without one is indistinguishable from a bug in the
    collector."""

    SKIPPED = "skipped"
    """Nobody asked for it. A reason is required here too, and the two absences
    stay apart: one is a fault to chase and the other is a choice somebody
    made."""

    @property
    def is_observed(self) -> bool:
        """Return whether a number accompanies this status.

        Returns:
            ``True`` only for ``OBSERVED``. Checked at construction, so a metric
            that carries a reading while claiming to have none never gets built.

        Example:
            >>> ObservationStatus.OBSERVED.is_observed
            True
            >>> ObservationStatus.SKIPPED.is_observed
            False
        """
        return self is ObservationStatus.OBSERVED

    @property
    def needs_reason(self) -> bool:
        """Return whether this status must be accompanied by an explanation.

        Returns:
            ``True`` for both absences.

        Example:
            >>> ObservationStatus.UNAVAILABLE.needs_reason
            True
        """
        return self is not ObservationStatus.OBSERVED


class MetricKind(enum.StrEnum):
    """What sort of quantity a monitored metric is.

    The kind tells a reader how to combine two observations of it, which is the
    one thing a dashboard cannot guess: summing two gauges is meaningless and
    summing two counters is not.
    """

    COUNTER = "counter"
    """A total that only rises - records processed, errors seen. Two observations
    are combined by taking the later; the difference between them is a rate."""

    GAUGE = "gauge"
    """A level that moves in both directions - queue depth, memory in use, open
    positions. Two observations are not combined at all."""

    DURATION = "duration"
    """How long something took. Combined only as a distribution, never as a
    sum."""

    RATIO = "ratio"
    """A dimensionless fraction - cache hit rate, utilisation. **Never averaged
    across observations here**: the mean of two ratios is not the ratio of the
    combined populations, and the layer that holds the numerators and
    denominators is the one that can do it correctly."""

    STATE = "state"
    """A categorical reading held as text - a lifecycle phase, a connection
    state. Carried in the metric's text rather than its number."""


class MetricUnit(enum.StrEnum):
    """What a metric's number is measured in.

    A closed vocabulary rather than free text, because the one operation a
    dashboard must never get wrong is displaying bytes as seconds. Nothing here
    converts between units - a metric recorded in bytes stays in bytes, and a
    reader who wants megabytes divides, knowing they did.
    """

    SECONDS = "seconds"
    """Elapsed or consumed time."""

    BYTES = "bytes"
    """Memory or storage."""

    COUNT = "count"
    """A plain number of things."""

    PER_SECOND = "per_second"
    """A rate."""

    RATIO = "ratio"
    """A dimensionless fraction, conventionally in ``[0, 1]`` - **conventionally,
    and not enforced**, because a utilisation above one is a real reading on an
    oversubscribed host and refusing it would hide the interesting case."""

    PERCENT = "percent"
    """A fraction expressed per hundred. Distinct from ``RATIO`` so that a value
    of ``95`` is never mistaken for ninety-five times over."""

    NONE = "none"
    """Dimensionless, or carried as text."""


class EventSeverity(enum.StrEnum):
    """How loudly a recorded event asks to be read.

    Grades the *event*, not the system: a ``FAILURE`` event means something
    reported a failure, never that this layer concluded the platform is failing.
    """

    INFORMATION = "information"
    """Something happened that is worth having in the record - a phase started, a
    configuration was loaded."""

    WARNING = "warning"
    """Something happened that a reader should know about before interpreting the
    numbers beside it - a probe was unavailable, a sample was short."""

    FAILURE = "failure"
    """Something reported that it had failed. **Recorded, not acted on**: nothing
    here retries, restarts or escalates, because an observer that intervenes is
    no longer observing."""


class HealthState(enum.StrEnum):
    """What was reported about a component's condition.

    Every member is **supplied by whoever knows** - the component itself, or a
    caller reporting on its behalf. Nothing in this package computes one from a
    metric, because turning "latency was 4 seconds" into "this component is
    degraded" requires a threshold, and a threshold this layer chose would be a
    judgement applied to every component forever with nobody's name on it.
    """

    UNKNOWN = "unknown"
    """Nothing was reported. The default, and honest: an unreported component is
    unreported, not healthy."""

    HEALTHY = "healthy"
    """The component reported that it is working."""

    DEGRADED = "degraded"
    """The component reported that it is working with reduced capability."""

    FAILING = "failing"
    """The component reported that it is not working."""

    @property
    def attention_rank(self) -> int:
        """Return this state's position in the declared escalation order.

        Returns:
            ``0`` for ``HEALTHY``, ``1`` for ``UNKNOWN``, ``2`` for ``DEGRADED``,
            ``3`` for ``FAILING``. Used by
            :func:`~aqrp.monitoring.health.worst_reported` and by nothing else.

            **This is an ordering, and it is declared rather than hidden**, which
            is the only reason it is allowed to exist in this platform. It orders
            *operational states* so that an aggregate health line can say which
            component to look at first; it never orders results, strategies,
            configurations or measurements, and no query sorts by it.

            ``UNKNOWN`` sits above ``HEALTHY`` deliberately. A component that has
            not reported is more interesting than one that reported success,
            because silence is the shape most outages take at the start.

        Example:
            >>> HealthState.UNKNOWN.attention_rank > HealthState.HEALTHY.attention_rank
            True
            >>> HealthState.FAILING.attention_rank
            3
        """
        return {
            HealthState.HEALTHY: 0,
            HealthState.UNKNOWN: 1,
            HealthState.DEGRADED: 2,
            HealthState.FAILING: 3,
        }[self]
