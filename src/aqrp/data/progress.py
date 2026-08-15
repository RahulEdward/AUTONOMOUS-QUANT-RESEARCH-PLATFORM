"""Progress reporting and cancellation.

A load of a hundred million candles takes minutes. Two things follow: an
operator needs to see that it is progressing, and needs to be able to stop it
without killing the process and losing what has been done.

Both are **protocols and injected**, not concrete widgets. The loader lives in
the infrastructure layer and must not know that a terminal exists - a load
driven by the CLI renders a bar, one driven by a scheduler writes a log line,
and one driven by a test records calls. A loader that imported a progress-bar
library would make all three the same.

Cancellation is **cooperative**. There is no way to interrupt a thread safely
in Python, and killing one mid-write leaves a half-flushed file. Instead the
loader checks the token at every chunk boundary, which bounds the response time
to one chunk and leaves the data consistent.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from aqrp.core.errors import PlatformError

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = [
    "CancellationToken",
    "LoadCancelled",
    "NullProgress",
    "ProgressReporter",
    "ProgressSnapshot",
    "RecordingProgress",
    "ThrottledProgress",
]


class LoadCancelled(PlatformError):  # noqa: N818 - see the docstring
    """A load was stopped by its caller.

    Named without an ``Error`` suffix deliberately, against the platform's own
    convention: cancellation is an outcome the caller *asked for*, and calling
    it an error would make every log line about a deliberate stop read as a
    fault. The one exception is documented here rather than left to be
    rediscovered.

    A distinct type rather than a returned flag: cancellation unwinds through
    several layers of iterator, and a sentinel value would have to be checked
    and propagated at each one. It derives from
    :class:`~aqrp.core.errors.PlatformError` so a caller catching platform
    errors handles it, and carries the progress reached so a resume can start
    from there.
    """


@dataclass(frozen=True, slots=True)
class ProgressSnapshot:
    """Where a long operation has got to.

    Attributes:
        completed: Units done - rows, bytes or chunks, whichever the operation
            counts.
        total: Units expected, or ``None`` when it cannot be known in advance.
            A streaming read of a compressed file genuinely does not know, and
            reporting a fabricated total would produce a bar that jumps.
        unit: What is being counted.
        elapsed_seconds: Wall time since the operation started.
        stage: Which phase is running, for an operation with several.

    Example:
        >>> snapshot = ProgressSnapshot(completed=250, total=1000, elapsed_seconds=5.0)
        >>> snapshot.fraction, round(snapshot.rate)
        (0.25, 50)
        >>> round(snapshot.eta_seconds or 0)
        15
    """

    completed: int
    total: int | None = None
    unit: str = "rows"
    elapsed_seconds: float = 0.0
    stage: str = ""

    @property
    def fraction(self) -> float | None:
        """Return the completed fraction, or ``None`` when the total is unknown."""
        if not self.total:
            return None
        return min(1.0, self.completed / self.total)

    @property
    def rate(self) -> float:
        """Return units per second, or ``0.0`` before any time has elapsed."""
        if self.elapsed_seconds <= 0:
            return 0.0
        return self.completed / self.elapsed_seconds

    @property
    def eta_seconds(self) -> float | None:
        """Return the estimated seconds remaining.

        Returns:
            The estimate, or ``None`` when the total or the rate is unknown.
            ``None`` rather than a placeholder: an operator reads an ETA as a
            commitment, and a fabricated one is worse than none.
        """
        if self.total is None or self.rate <= 0:
            return None
        return max(0.0, (self.total - self.completed) / self.rate)

    def describe(self) -> str:
        """Return a one-line human summary.

        Returns:
            For example ``loading: 250,000/1,000,000 rows (25%) at 50,000/s``.
        """
        parts = [self.stage or "progress", f"{self.completed:,}"]
        if self.total:
            parts[-1] += f"/{self.total:,}"
        parts.append(self.unit)
        if (fraction := self.fraction) is not None:
            parts.append(f"({fraction:.0%})")
        if self.rate:
            parts.append(f"at {self.rate:,.0f}/s")
        return " ".join(parts)


@runtime_checkable
class ProgressReporter(Protocol):
    """Something that can be told how far along an operation is."""

    def start(self, stage: str, total: int | None = None, unit: str = "rows") -> None:
        """Announce the beginning of a stage.

        Args:
            stage: What is starting.
            total: Expected units, or ``None`` when unknown.
            unit: What is being counted.
        """
        ...

    def advance(self, snapshot: ProgressSnapshot) -> None:
        """Report progress within the current stage.

        Args:
            snapshot: Where the operation has got to.
        """
        ...

    def finish(self, snapshot: ProgressSnapshot) -> None:
        """Announce that a stage is complete.

        Args:
            snapshot: The final state.
        """
        ...


class NullProgress:
    """A reporter that discards everything.

    The default. A loader called from a library, a test or a background job has
    nobody to report to, and making the parameter optional-with-``None`` would
    put a conditional at every call site.

    Example:
        >>> reporter = NullProgress()
        >>> reporter.start("loading", total=10)
        >>> reporter.advance(ProgressSnapshot(completed=5, total=10))
        >>> reporter.finish(ProgressSnapshot(completed=10, total=10))
    """

    __slots__ = ()

    def start(self, stage: str, total: int | None = None, unit: str = "rows") -> None:
        """Ignore the start of a stage."""

    def advance(self, snapshot: ProgressSnapshot) -> None:
        """Ignore progress."""

    def finish(self, snapshot: ProgressSnapshot) -> None:
        """Ignore the end of a stage."""


class RecordingProgress:
    """A reporter that keeps every snapshot.

    For tests, and for a job that wants a progress *history* rather than a live
    display - the shape of the rate curve over a load is how an operator
    discovers that a source slows down halfway through.

    Example:
        >>> reporter = RecordingProgress()
        >>> reporter.start("loading", total=2)
        >>> reporter.advance(ProgressSnapshot(completed=1, total=2))
        >>> reporter.finish(ProgressSnapshot(completed=2, total=2))
        >>> len(reporter.snapshots), reporter.stages
        (2, ['loading'])
    """

    __slots__ = ("snapshots", "stages")

    def __init__(self) -> None:
        """Initialise an empty recorder."""
        self.snapshots: list[ProgressSnapshot] = []
        self.stages: list[str] = []

    def start(self, stage: str, total: int | None = None, unit: str = "rows") -> None:  # noqa: ARG002 - protocol signature
        """Record the start of a stage.

        ``total`` and ``unit`` are part of the protocol and are ignored here:
        this recorder keeps snapshots, which already carry both.
        """
        self.stages.append(stage)

    def advance(self, snapshot: ProgressSnapshot) -> None:
        """Record a progress snapshot."""
        self.snapshots.append(snapshot)

    def finish(self, snapshot: ProgressSnapshot) -> None:
        """Record the final snapshot of a stage."""
        self.snapshots.append(snapshot)

    @property
    def last(self) -> ProgressSnapshot | None:
        """Return the most recent snapshot, or ``None``."""
        return self.snapshots[-1] if self.snapshots else None


class ThrottledProgress:
    """A reporter that forwards at most one update per interval.

    A chunked load of a hundred million rows produces a hundred thousand
    updates. Rendering each one costs more than the load, and a terminal
    repainting a thousand times a second is unreadable. Throttling belongs
    here rather than in each concrete reporter, so every one gets it.

    ``start`` and ``finish`` are **never** throttled: those are state
    transitions, and dropping one leaves a display permanently wrong.

    Args:
        inner: The reporter to forward to.
        interval_seconds: Minimum gap between forwarded updates.
        clock: Time source, injected so a test does not have to sleep.

    Example:
        >>> now = [0.0]
        >>> inner = RecordingProgress()
        >>> reporter = ThrottledProgress(inner, interval_seconds=1.0, clock=lambda: now[0])
        >>> reporter.start("loading")
        >>> for _ in range(5):
        ...     reporter.advance(ProgressSnapshot(completed=1))
        >>> len(inner.snapshots)
        1
        >>> now[0] = 2.0
        >>> reporter.advance(ProgressSnapshot(completed=2))
        >>> len(inner.snapshots)
        2
    """

    __slots__ = ("_clock", "_inner", "_interval", "_last")

    def __init__(
        self,
        inner: ProgressReporter,
        *,
        interval_seconds: float = 0.25,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Initialise the throttle."""
        self._inner = inner
        self._interval = max(0.0, interval_seconds)
        self._clock = clock
        self._last = float("-inf")

    def start(self, stage: str, total: int | None = None, unit: str = "rows") -> None:
        """Forward the start of a stage unthrottled."""
        self._last = float("-inf")
        self._inner.start(stage, total, unit)

    def advance(self, snapshot: ProgressSnapshot) -> None:
        """Forward progress, at most once per interval."""
        now = self._clock()
        if now - self._last < self._interval:
            return
        self._last = now
        self._inner.advance(snapshot)

    def finish(self, snapshot: ProgressSnapshot) -> None:
        """Forward the end of a stage unthrottled."""
        self._inner.finish(snapshot)


class CancellationToken:
    """A cooperative stop signal.

    One token is shared between the caller and the work. The caller calls
    :meth:`cancel`; the work calls :meth:`raise_if_cancelled` at each chunk
    boundary. Response time is therefore bounded by one chunk, and the data is
    always left consistent - which is the property that separates this from
    killing a thread.

    Thread-safe: :class:`threading.Event` is the primitive, so a token can be
    cancelled from a signal handler, a UI thread or another worker.

    Example:
        >>> token = CancellationToken()
        >>> token.cancelled
        False
        >>> token.cancel("operator pressed Ctrl-C")
        >>> token.cancelled
        True
        >>> try:
        ...     token.raise_if_cancelled(completed=1000)
        ... except LoadCancelled as error:
        ...     error.context["completed"]
        1000
    """

    __slots__ = ("_event", "_reason")

    def __init__(self) -> None:
        """Create an uncancelled token."""
        self._event = threading.Event()
        self._reason = ""

    @property
    def cancelled(self) -> bool:
        """Return whether cancellation has been requested."""
        return self._event.is_set()

    @property
    def reason(self) -> str:
        """Return why cancellation was requested, or an empty string."""
        return self._reason

    def cancel(self, reason: str = "cancelled by caller") -> None:
        """Request cancellation.

        Args:
            reason: Why, recorded in the raised error and in the log so an
                aborted load in a report is explicable months later.

        Idempotent; the first reason wins, because it is the one that describes
        what actually happened.
        """
        if not self._event.is_set():
            self._reason = reason
            self._event.set()

    def raise_if_cancelled(self, *, completed: int = 0, stage: str = "") -> None:
        """Stop the operation if cancellation was requested.

        Args:
            completed: Units finished so far, carried into the error so a
                resume can start from there rather than from the beginning.
            stage: Which phase was running.

        Raises:
            LoadCancelled: If :meth:`cancel` has been called.
        """
        if not self._event.is_set():
            return
        message = "operation cancelled"
        raise LoadCancelled(
            message,
            context={"reason": self._reason, "completed": completed, "stage": stage},
        )

    def wait(self, timeout: float | None = None) -> bool:
        """Block until cancelled.

        Args:
            timeout: Seconds to wait, or ``None`` for indefinitely.

        Returns:
            ``True`` if cancellation occurred within the timeout.
        """
        return self._event.wait(timeout)
