"""In-process metrics.

The platform measures itself: bars processed per second, cache hit rate,
candidates evaluated, time spent in each pipeline stage. Those numbers answer
"why did this run take nine hours?", which is a question that gets asked about
every long study and that logs alone answer poorly.

Three instrument types cover every measurement the platform takes:

* :class:`Counter` - monotonically increasing totals (bars processed, errors).
* :class:`Gauge` - a value that moves in both directions (queue depth, memory).
* :class:`Histogram` - a distribution (stage latency, candidate fitness).

The registry is in-process and has no exporter. That is deliberate for Module
001: an exporter is a deployment concern and belongs to the monitoring module,
which will read :meth:`MetricsRegistry.snapshot` rather than reimplement
collection.
"""

from __future__ import annotations

import math
import threading
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.core.errors import ValidationError

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = ["Counter", "Gauge", "Histogram", "HistogramSnapshot", "MetricsRegistry"]


class Counter:
    """A monotonically increasing total."""

    __slots__ = ("_lock", "_name", "_value")

    def __init__(self, name: str) -> None:
        """Initialise the counter at zero.

        Args:
            name: Metric name.
        """
        self._name = name
        self._value = 0.0
        self._lock = threading.Lock()

    @property
    def name(self) -> str:
        """Return the metric name."""
        return self._name

    @property
    def value(self) -> float:
        """Return the current total."""
        return self._value

    def increment(self, amount: float = 1.0) -> None:
        """Add to the total.

        Args:
            amount: Non-negative increment.

        Raises:
            ValidationError: If the increment is negative. A counter that can
                decrease breaks every rate calculation derived from it, so the
                error surfaces at the call site rather than in a dashboard.
        """
        if amount < 0:
            message = "counters cannot decrease"
            raise ValidationError(message, context={"metric": self._name, "amount": amount})
        with self._lock:
            self._value += amount


class Gauge:
    """A value that can move in either direction."""

    __slots__ = ("_lock", "_name", "_value")

    def __init__(self, name: str) -> None:
        """Initialise the gauge at zero.

        Args:
            name: Metric name.
        """
        self._name = name
        self._value = 0.0
        self._lock = threading.Lock()

    @property
    def name(self) -> str:
        """Return the metric name."""
        return self._name

    @property
    def value(self) -> float:
        """Return the current value."""
        return self._value

    def set(self, value: float) -> None:
        """Replace the current value.

        Args:
            value: The new value.
        """
        with self._lock:
            self._value = value

    def adjust(self, delta: float) -> None:
        """Add a signed delta to the current value.

        Args:
            delta: The change to apply.
        """
        with self._lock:
            self._value += delta


@dataclass(frozen=True, slots=True)
class HistogramSnapshot:
    """A histogram's summary statistics at one instant.

    Attributes:
        count: Number of recorded observations.
        total: Sum of observations.
        minimum: Smallest observation.
        maximum: Largest observation.
        mean: Arithmetic mean.
        percentiles: Selected percentiles of the retained sample.
    """

    count: int
    total: float
    minimum: float
    maximum: float
    mean: float
    percentiles: dict[str, float] = field(default_factory=dict)


class Histogram:
    """A distribution of observations with bounded memory.

    The full sample is not retained. Beyond ``capacity`` observations the
    histogram keeps a uniformly spaced subsample, so a stage that runs ten
    million times costs the same memory as one that runs a thousand times.
    Count, total, minimum and maximum remain exact - only the percentiles are
    estimated.
    """

    __slots__ = (
        "_capacity",
        "_count",
        "_lock",
        "_maximum",
        "_minimum",
        "_name",
        "_samples",
        "_total",
    )

    def __init__(self, name: str, *, capacity: int = 4096) -> None:
        """Initialise an empty histogram.

        Args:
            name: Metric name.
            capacity: Maximum retained samples.

        Raises:
            ValidationError: If the capacity is not positive.
        """
        if capacity < 1:
            message = "histogram capacity must be positive"
            raise ValidationError(message, context={"metric": name, "capacity": capacity})
        self._name = name
        self._capacity = capacity
        self._samples: list[float] = []
        self._count = 0
        self._total = 0.0
        self._minimum = math.inf
        self._maximum = -math.inf
        self._lock = threading.Lock()

    @property
    def name(self) -> str:
        """Return the metric name."""
        return self._name

    def observe(self, value: float) -> None:
        """Record one observation.

        Args:
            value: The observed value.
        """
        with self._lock:
            self._count += 1
            self._total += value
            self._minimum = min(self._minimum, value)
            self._maximum = max(self._maximum, value)
            if len(self._samples) < self._capacity:
                self._samples.append(value)
            elif self._count % max(1, self._count // self._capacity) == 0:
                # Replace a slot deterministically rather than at random, so a
                # replayed run produces identical percentile estimates.
                self._samples[self._count % self._capacity] = value

    def snapshot(self) -> HistogramSnapshot:
        """Return the current summary statistics.

        Returns:
            The snapshot. An empty histogram reports zeros rather than NaNs, so
            report rendering never has to special-case it.
        """
        with self._lock:
            if self._count == 0:
                return HistogramSnapshot(0, 0.0, 0.0, 0.0, 0.0, {})
            ordered = sorted(self._samples)
            return HistogramSnapshot(
                count=self._count,
                total=self._total,
                minimum=self._minimum,
                maximum=self._maximum,
                mean=self._total / self._count,
                percentiles={
                    "p50": _percentile(ordered, 0.50),
                    "p90": _percentile(ordered, 0.90),
                    "p99": _percentile(ordered, 0.99),
                },
            )


def _percentile(ordered: Sequence[float], fraction: float) -> float:
    """Return a percentile of an already-sorted sample.

    Args:
        ordered: Ascending sample.
        fraction: Percentile as a fraction in ``[0, 1]``.

    Returns:
        The nearest-rank percentile. Nearest-rank is used rather than linear
        interpolation because it always returns an observed value, which keeps
        latency figures honest.
    """
    if not ordered:
        return 0.0
    index = max(0, math.ceil(fraction * len(ordered)) - 1)
    return ordered[index]


class MetricsRegistry:
    """The set of instruments a platform instance is collecting.

    One registry is built by the composition root and injected wherever
    measurement is needed. Instruments are created on first use, so a component
    does not have to declare its metrics up front.
    """

    def __init__(self, *, enabled: bool = True) -> None:
        """Initialise an empty registry.

        Args:
            enabled: When ``False`` the registry still hands out instruments,
                but they are never read - the collection cost is a handful of
                float additions, and a disabled registry that returned ``None``
                would force a null check at every call site.
        """
        self._enabled = enabled
        self._counters: dict[str, Counter] = {}
        self._gauges: dict[str, Gauge] = {}
        self._histograms: dict[str, Histogram] = {}
        self._lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        """Return whether collected values are reported."""
        return self._enabled

    def counter(self, name: str) -> Counter:
        """Return the named counter, creating it on first use.

        Args:
            name: Metric name, dot-separated by convention
                (``engine.bars_processed``).

        Returns:
            The counter.
        """
        with self._lock:
            return self._counters.setdefault(name, Counter(name))

    def gauge(self, name: str) -> Gauge:
        """Return the named gauge, creating it on first use.

        Args:
            name: Metric name.

        Returns:
            The gauge.
        """
        with self._lock:
            return self._gauges.setdefault(name, Gauge(name))

    def histogram(self, name: str, *, capacity: int = 4096) -> Histogram:
        """Return the named histogram, creating it on first use.

        Args:
            name: Metric name.
            capacity: Retained sample size for a newly created histogram.

        Returns:
            The histogram.
        """
        with self._lock:
            existing = self._histograms.get(name)
            if existing is None:
                existing = Histogram(name, capacity=capacity)
                self._histograms[name] = existing
            return existing

    def snapshot(self) -> dict[str, Any]:
        """Return every instrument's current value.

        Returns:
            A JSON-ready mapping with ``counters``, ``gauges`` and
            ``histograms`` sections, each sorted by name so that two snapshots
            can be diffed directly.
        """
        if not self._enabled:
            return {"enabled": False, "counters": {}, "gauges": {}, "histograms": {}}
        with self._lock:
            counters = {name: metric.value for name, metric in sorted(self._counters.items())}
            gauges = {name: metric.value for name, metric in sorted(self._gauges.items())}
            histograms = {
                name: _histogram_to_dict(metric.snapshot())
                for name, metric in sorted(self._histograms.items())
            }
        return {
            "enabled": True,
            "counters": counters,
            "gauges": gauges,
            "histograms": histograms,
        }

    def reset(self) -> None:
        """Discard every instrument.

        Used between test cases and between runs in a long-lived worker, where
        carried-over totals would misattribute work to the wrong run.
        """
        with self._lock:
            self._counters.clear()
            self._gauges.clear()
            self._histograms.clear()


def _histogram_to_dict(snapshot: HistogramSnapshot) -> Mapping[str, Any]:
    """Render a histogram snapshot as a plain mapping.

    Args:
        snapshot: The snapshot to render.

    Returns:
        A JSON-ready mapping.
    """
    return {
        "count": snapshot.count,
        "total": snapshot.total,
        "min": snapshot.minimum,
        "max": snapshot.maximum,
        "mean": snapshot.mean,
        **snapshot.percentiles,
    }
