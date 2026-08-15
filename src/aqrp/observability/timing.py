"""Timing instrumentation.

Measuring how long things take is the difference between "the sweep is slow"
and "82% of the sweep is spent re-reading the same feature frame". These tools
make that measurement cheap enough to leave in place permanently:

* :class:`Stopwatch` - manual measurement with laps.
* :func:`measure` - a context manager around a block.
* :func:`instrument` - a decorator around a function.

All three record to a :class:`~aqrp.observability.metrics.MetricsRegistry`
histogram *and* emit a record on the performance channel, so the same
measurement serves both live monitoring and after-the-fact analysis. Operations
exceeding the configured threshold are additionally logged at ``WARNING`` -
that promotion is what makes a slow path announce itself instead of waiting to
be found.

All measurement uses :func:`time.perf_counter`: it is monotonic and has the
highest resolution available, whereas the wall clock can step backwards during
an NTP adjustment and produce negative durations.
"""

from __future__ import annotations

import contextlib
import functools
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ParamSpec, TypeVar

from aqrp.core.errors import LifecycleError
from aqrp.observability.logging.adapters import get_performance_logger
from aqrp.observability.logging.formatters import safe_extra
from aqrp.utils.timeutils import format_duration

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from aqrp.observability.metrics import MetricsRegistry

__all__ = ["Stopwatch", "instrument", "measure"]

_P = ParamSpec("_P")
_R = TypeVar("_R")

#: Duration above which an operation is reported at WARNING when no explicit
#: threshold is given. Overridden from ``telemetry.slow_operation_seconds``.
DEFAULT_SLOW_SECONDS = 5.0


@dataclass(slots=True)
class Stopwatch:
    """Measures elapsed time, with optional laps.

    Attributes:
        name: Label used when the measurement is reported.
        laps: Recorded ``(label, seconds)`` pairs, in order.

    Example:
        >>> watch = Stopwatch("load")
        >>> watch.start()
        >>> _ = watch.lap("parse")
        >>> total = watch.stop()
        >>> total >= 0.0
        True
    """

    name: str
    laps: list[tuple[str, float]] = field(default_factory=list)
    _started: float | None = field(default=None, repr=False)
    _last_lap: float | None = field(default=None, repr=False)
    _elapsed: float = field(default=0.0, repr=False)

    def start(self) -> None:
        """Begin measuring.

        Raises:
            LifecycleError: If the stopwatch is already running. Restarting a
                running stopwatch silently discards the measurement in flight.
        """
        if self._started is not None:
            message = "stopwatch is already running"
            raise LifecycleError(message, context={"name": self.name})
        self._started = time.perf_counter()
        self._last_lap = self._started

    def lap(self, label: str) -> float:
        """Record the time since the previous lap.

        Args:
            label: Name of the segment that just finished.

        Returns:
            The segment's duration in seconds.

        Raises:
            LifecycleError: If the stopwatch is not running.
        """
        if self._started is None or self._last_lap is None:
            message = "stopwatch is not running"
            raise LifecycleError(message, context={"name": self.name})
        now = time.perf_counter()
        duration = now - self._last_lap
        self._last_lap = now
        self.laps.append((label, duration))
        return duration

    def stop(self) -> float:
        """Stop measuring and return the total elapsed time.

        Returns:
            Total seconds measured, accumulated across start/stop cycles.

        Raises:
            LifecycleError: If the stopwatch is not running.
        """
        if self._started is None:
            message = "stopwatch is not running"
            raise LifecycleError(message, context={"name": self.name})
        self._elapsed += time.perf_counter() - self._started
        self._started = None
        self._last_lap = None
        return self._elapsed

    @property
    def elapsed(self) -> float:
        """Return the elapsed seconds, including an in-flight measurement."""
        if self._started is None:
            return self._elapsed
        return self._elapsed + (time.perf_counter() - self._started)

    def report(self) -> dict[str, Any]:
        """Return the measurement as a structured record.

        Returns:
            A JSON-ready mapping suitable for the performance channel.
        """
        return {
            "operation": self.name,
            "duration_seconds": round(self.elapsed, 6),
            "duration_human": format_duration(self.elapsed),
            "laps": {label: round(seconds, 6) for label, seconds in self.laps},
        }


@contextlib.contextmanager
def measure(
    operation: str,
    *,
    metrics: MetricsRegistry | None = None,
    slow_seconds: float = DEFAULT_SLOW_SECONDS,
    **fields: Any,
) -> Iterator[Stopwatch]:
    """Measure a block of work and report it.

    Args:
        operation: Name of the operation, dot-separated by convention
            (``data.load_bars``).
        metrics: Registry receiving a ``duration.<operation>`` histogram
            observation. Optional so that utility code can be measured before
            the registry exists.
        slow_seconds: Durations above this are reported at ``WARNING``.
        **fields: Additional structured fields attached to the record - symbol,
            timeframe, row count. These are what turn a timing number into a
            diagnosis.

    Yields:
        The running stopwatch, so the block can record laps.

    Example:
        >>> with measure("demo.operation") as watch:
        ...     _ = watch.lap("setup")
        >>> watch.elapsed >= 0.0
        True
    """
    watch = Stopwatch(operation)
    watch.start()
    failed = False
    try:
        yield watch
    except BaseException:
        failed = True
        raise
    finally:
        elapsed = watch.stop()
        if metrics is not None:
            metrics.histogram(f"duration.{operation}").observe(elapsed)
        _emit(operation, elapsed, watch, slow_seconds=slow_seconds, failed=failed, fields=fields)


def instrument(
    operation: str | None = None,
    *,
    metrics: MetricsRegistry | None = None,
    slow_seconds: float = DEFAULT_SLOW_SECONDS,
) -> Callable[[Callable[_P, _R]], Callable[_P, _R]]:
    """Measure every call to a function.

    Args:
        operation: Operation name; defaults to the qualified function name.
        metrics: Registry receiving the observations.
        slow_seconds: Durations above this are reported at ``WARNING``.

    Returns:
        A decorator applying the measurement.
    """

    def decorator(func: Callable[_P, _R]) -> Callable[_P, _R]:
        name = operation or f"{func.__module__}.{func.__qualname__}"

        @functools.wraps(func)
        def wrapper(*args: _P.args, **kwargs: _P.kwargs) -> _R:
            with measure(name, metrics=metrics, slow_seconds=slow_seconds):
                return func(*args, **kwargs)

        return wrapper

    return decorator


def _emit(
    operation: str,
    elapsed: float,
    watch: Stopwatch,
    *,
    slow_seconds: float,
    failed: bool,
    fields: dict[str, Any],
) -> None:
    """Write one measurement to the performance channel.

    Args:
        operation: Operation name.
        elapsed: Measured seconds.
        watch: The stopwatch, for its lap detail.
        slow_seconds: Threshold above which the record is promoted to WARNING.
        failed: Whether the measured block raised.
        fields: Additional structured fields.
    """
    logger = get_performance_logger()
    payload = safe_extra({**watch.report(), **fields, "failed": failed})
    message = f"{operation} took {format_duration(elapsed)}"
    if elapsed >= slow_seconds:
        logger.warning("%s (slow)", message, extra=payload)
    else:
        logger.info(message, extra=payload)
