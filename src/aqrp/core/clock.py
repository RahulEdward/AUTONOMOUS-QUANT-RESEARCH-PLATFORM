"""Time as an injected dependency.

A backtesting platform that reads the wall clock directly is untestable and
subtly wrong: "now" during a simulation is the timestamp of the bar being
processed, not the time on the machine. Every component that needs the current
time therefore receives a :class:`Clock` rather than calling
``datetime.now()``.

Three implementations cover every need:

* :class:`SystemClock` - production; UTC, monotonic-safe elapsed measurement.
* :class:`FrozenClock` - deterministic tests; time never advances by itself.
* :class:`SimulationClock` - backtests; time advances only when the engine
  says a bar was consumed, which makes "now" identical on every replay.

All clocks return timezone-aware UTC datetimes. Naive datetimes are treated as
a bug throughout the platform.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from typing import Protocol, runtime_checkable

from aqrp.core.errors import ValidationError

__all__ = ["Clock", "FrozenClock", "SimulationClock", "SystemClock", "ensure_utc"]


def ensure_utc(moment: datetime) -> datetime:
    """Return ``moment`` as an aware UTC datetime.

    Args:
        moment: The datetime to normalise.

    Returns:
        The same instant expressed in UTC.

    Raises:
        ValidationError: If ``moment`` is naive. Guessing a timezone at this
            boundary is how off-by-one-session bugs enter a research platform,
            so the platform refuses rather than assumes.
    """
    if moment.tzinfo is None or moment.tzinfo.utcoffset(moment) is None:
        message = "naive datetime rejected; timestamps must carry a timezone"
        raise ValidationError(message, context={"value": moment.isoformat()})
    return moment.astimezone(UTC)


@runtime_checkable
class Clock(Protocol):
    """Source of the current time and of elapsed durations."""

    def now(self) -> datetime:
        """Return the current instant as an aware UTC datetime."""
        ...

    def monotonic(self) -> float:
        """Return a monotonically non-decreasing seconds counter.

        The value has no meaning in absolute terms; only differences do. It is
        used for measuring durations, where wall-clock adjustments (NTP steps,
        DST) would otherwise produce negative or wildly wrong elapsed times.
        """
        ...


class SystemClock:
    """Production clock backed by the operating system.

    Example:
        >>> clock = SystemClock()
        >>> clock.now().tzinfo is UTC
        True
    """

    __slots__ = ()

    def now(self) -> datetime:
        """Return the current UTC instant from the system clock."""
        return datetime.now(tz=UTC)

    def monotonic(self) -> float:
        """Return the system's high-resolution monotonic counter, in seconds."""
        return time.monotonic()


class FrozenClock:
    """Clock pinned to a fixed instant, advanced only on request.

    Used by tests that assert on timestamps and by any code path that must
    produce byte-identical output across runs.

    Example:
        >>> clock = FrozenClock(datetime(2026, 1, 1, tzinfo=UTC))
        >>> clock.advance(timedelta(minutes=5))
        >>> clock.now().isoformat()
        '2026-01-01T00:05:00+00:00'
    """

    __slots__ = ("_instant", "_monotonic")

    def __init__(self, instant: datetime, *, monotonic_start: float = 0.0) -> None:
        """Initialise the clock.

        Args:
            instant: The instant the clock reports until advanced.
            monotonic_start: Initial value of the monotonic counter.

        Raises:
            ValidationError: If ``instant`` is naive.
        """
        self._instant = ensure_utc(instant)
        self._monotonic = monotonic_start

    def now(self) -> datetime:
        """Return the pinned instant."""
        return self._instant

    def monotonic(self) -> float:
        """Return the simulated monotonic counter."""
        return self._monotonic

    def advance(self, delta: timedelta) -> None:
        """Move the clock forward.

        Args:
            delta: Non-negative duration to advance by. Both the wall-clock
                instant and the monotonic counter move together.

        Raises:
            ValidationError: If ``delta`` is negative. A monotonic counter that
                can go backwards is not monotonic, and silently permitting it
                would hide the very bug the clock abstraction exists to expose.
        """
        if delta < timedelta(0):
            message = "clock cannot move backwards"
            raise ValidationError(message, context={"delta_seconds": delta.total_seconds()})
        self._instant += delta
        self._monotonic += delta.total_seconds()

    def set_to(self, instant: datetime) -> None:
        """Jump the clock to an explicit instant.

        Args:
            instant: The new instant. May be earlier than the current one; this
                is a deliberate reset (for example between test cases) and does
                not move the monotonic counter backwards.

        Raises:
            ValidationError: If ``instant`` is naive.
        """
        self._instant = ensure_utc(instant)


class SimulationClock:
    """Clock driven by simulated market time.

    A backtest engine calls :meth:`tick` with the timestamp of each bar it
    processes; every component that asks the clock for "now" then sees exactly
    the instant the strategy sees. This is what makes look-ahead bias
    structurally impossible rather than merely discouraged: a component cannot
    read a time the engine has not yet reached.

    The monotonic counter tracks *real* elapsed time so that performance
    measurements taken during a backtest remain meaningful.
    """

    __slots__ = ("_current", "_real_start")

    def __init__(self, start: datetime) -> None:
        """Initialise the clock at the first simulated instant.

        Args:
            start: Timestamp of the first bar to be processed.

        Raises:
            ValidationError: If ``start`` is naive.
        """
        self._current = ensure_utc(start)
        self._real_start = time.monotonic()

    def now(self) -> datetime:
        """Return the current simulated instant."""
        return self._current

    def monotonic(self) -> float:
        """Return real seconds elapsed since the simulation started."""
        return time.monotonic() - self._real_start

    def tick(self, moment: datetime) -> None:
        """Advance simulated time to ``moment``.

        Args:
            moment: Timestamp of the bar now being processed.

        Raises:
            ValidationError: If ``moment`` precedes the current simulated
                instant. Out-of-order bars corrupt every downstream statistic,
                so they are rejected at the clock rather than diagnosed later.
        """
        candidate = ensure_utc(moment)
        if candidate < self._current:
            message = "simulated time cannot move backwards"
            raise ValidationError(
                message,
                context={"current": self._current.isoformat(), "requested": candidate.isoformat()},
            )
        self._current = candidate
