"""Crash reports.

When a research run dies, the traceback on stderr is usually the least useful
part of what was available. What an operator actually needs is the state around
it: which run, which experiment, which configuration, how far in, on what
machine, with what resource pressure. By the time anyone reads the terminal, the
process is gone and none of that is recoverable.

A crash report captures it at the moment of the failure and writes it to a file
next to the logs, as JSON, so it can be attached to a ticket or parsed by the
monitoring module.

Two hooks are installed:

* :func:`sys.excepthook` - the main thread's uncaught exceptions;
* :func:`threading.excepthook` - worker threads, which the first hook never
  sees. A sweep's workers dying silently while the main thread waits forever is
  a real failure mode, and without the second hook it leaves no trace at all.

``KeyboardInterrupt`` is deliberately passed through untouched. An operator
pressing Ctrl-C has not experienced a crash, and writing a report for it would
train everyone to ignore the reports.
"""

from __future__ import annotations

import contextlib
import sys
import threading
import traceback
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aqrp.core.errors import PlatformError
from aqrp.observability.logging.context import current_context
from aqrp.utils.paths import atomic_write_text
from aqrp.utils.serialization import dump_json

if TYPE_CHECKING:
    from types import TracebackType

    from aqrp.observability.logging.resources import ResourceSampler

__all__ = ["CrashReporter", "build_crash_report"]

#: Frames retained from the traceback. Deep enough to cross the platform's
#: layers, shallow enough that a runaway recursion does not produce a
#: hundred-megabyte report.
_MAX_FRAMES = 50


def build_crash_report(
    exception: BaseException,
    *,
    thread_name: str = "",
    sampler: ResourceSampler | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble the crash report payload.

    Args:
        exception: The uncaught exception.
        thread_name: Which thread died; empty for the main thread.
        sampler: Resource sampler, so the report records what the process was
            consuming when it failed.
        extra: Additional context supplied by the caller.

    Returns:
        A JSON-ready mapping. A :class:`~aqrp.core.errors.PlatformError`
        contributes its structured context, which is usually the part that
        identifies the cause without reading the traceback at all.
    """
    payload: dict[str, Any] = {
        "occurred_at": datetime.now(tz=UTC).isoformat(),
        "exception": type(exception).__name__,
        "module": type(exception).__module__,
        "message": str(exception),
        "thread": thread_name or threading.current_thread().name,
        # The ambient log context is the most valuable field here: it carries
        # the run id, the profile and whatever scope was in flight.
        "context": dict(current_context()),
        "traceback": _format_traceback(exception),
    }

    if isinstance(exception, PlatformError):
        payload["platform_error"] = exception.to_dict()

    cause = exception.__cause__ or exception.__context__
    if cause is not None:
        payload["cause"] = {
            "exception": type(cause).__name__,
            "message": str(cause),
        }

    if sampler is not None:
        payload["resources"] = sampler.sample().as_fields()
    if extra:
        payload["extra"] = dict(extra)
    return payload


class CrashReporter:
    """Installs exception hooks and writes crash reports.

    Example:
        >>> import tempfile
        >>> from pathlib import Path
        >>> with tempfile.TemporaryDirectory() as tmp:
        ...     reporter = CrashReporter(Path(tmp))
        ...     path = reporter.report(ValueError("boom"))
        ...     path.is_file()
        True
    """

    def __init__(
        self,
        directory: Path,
        *,
        sampler: ResourceSampler | None = None,
        max_reports: int = 50,
    ) -> None:
        """Initialise the reporter.

        Args:
            directory: Where reports are written; created on first use.
            sampler: Resource sampler included in each report.
            max_reports: Reports retained before the oldest is deleted. Bounded
                so that a process crash-looping cannot fill the disk with
                identical reports.
        """
        self._directory = Path(directory)
        self._sampler = sampler
        self._max_reports = max(1, max_reports)
        self._previous_excepthook: Any = None
        self._previous_thread_hook: Any = None
        self._installed = False
        self._lock = threading.Lock()

    @property
    def directory(self) -> Path:
        """Return the directory reports are written to."""
        return self._directory

    @property
    def installed(self) -> bool:
        """Return whether the exception hooks are currently installed."""
        return self._installed

    def install(self) -> None:
        """Install the process and thread exception hooks.

        Idempotent. The previous hooks are retained and chained, so a host
        application's own reporter still runs - replacing someone else's hook
        outright is how a platform silently disables an operator's tooling.
        """
        with self._lock:
            if self._installed:
                return
            self._previous_excepthook = sys.excepthook
            self._previous_thread_hook = threading.excepthook
            sys.excepthook = self._handle_exception
            threading.excepthook = self._handle_thread_exception
            self._installed = True

    def uninstall(self) -> None:
        """Restore the previous exception hooks. Idempotent."""
        with self._lock:
            if not self._installed:
                return
            if self._previous_excepthook is not None:
                sys.excepthook = self._previous_excepthook
            if self._previous_thread_hook is not None:
                threading.excepthook = self._previous_thread_hook
            self._installed = False

    def report(
        self,
        exception: BaseException,
        *,
        thread_name: str = "",
        extra: dict[str, Any] | None = None,
    ) -> Path:
        """Write a crash report.

        Args:
            exception: The exception to report.
            thread_name: Which thread died.
            extra: Additional context.

        Returns:
            The path written.

        Raises:
            SerializationError: If the report cannot be written. Callers on the
                exception path should catch this: failing to write a crash
                report must not mask the crash it was describing.
        """
        payload = build_crash_report(
            exception, thread_name=thread_name, sampler=self._sampler, extra=extra
        )
        stamp = datetime.now(tz=UTC).strftime("%Y%m%dt%H%M%S")
        target = self._directory / f"crash-{stamp}-{type(exception).__name__}.json"
        written = atomic_write_text(target, dump_json(payload) + "\n")
        self._prune()
        return written

    def _handle_exception(
        self,
        exc_type: type[BaseException],
        exc_value: BaseException,
        exc_traceback: TracebackType | None,
    ) -> None:
        """Write a report for a main-thread exception, then chain."""
        if not issubclass(exc_type, KeyboardInterrupt):
            self._report_quietly(exc_value)
        if self._previous_excepthook is not None:
            self._previous_excepthook(exc_type, exc_value, exc_traceback)

    def _handle_thread_exception(self, args: threading.ExceptHookArgs) -> None:
        """Write a report for a worker-thread exception, then chain."""
        if args.exc_value is not None and not issubclass(args.exc_type, SystemExit):
            self._report_quietly(
                args.exc_value, thread_name=args.thread.name if args.thread else ""
            )
        if self._previous_thread_hook is not None:
            self._previous_thread_hook(args)

    def _report_quietly(self, exception: BaseException, *, thread_name: str = "") -> None:
        """Write a report, swallowing any failure.

        Args:
            exception: The exception to report.
            thread_name: Which thread died.

        Raising from inside an exception hook replaces the original traceback
        with the reporter's own, which destroys exactly the information the
        operator needed.
        """
        with contextlib.suppress(Exception):
            self.report(exception, thread_name=thread_name)

    def _prune(self) -> None:
        """Delete the oldest reports beyond the retention limit."""
        try:
            reports = sorted(
                self._directory.glob("crash-*.json"), key=lambda path: path.stat().st_mtime
            )
        except OSError:
            return
        for stale in reports[: max(0, len(reports) - self._max_reports)]:
            stale.unlink(missing_ok=True)


def _format_traceback(exception: BaseException) -> list[str]:
    """Render a traceback as a bounded list of lines.

    Args:
        exception: The exception to render.

    Returns:
        At most :data:`_MAX_FRAMES` frames' worth of lines, with a marker when
        frames were elided. Bounded so a recursion error does not produce a
        report too large to open.
    """
    all_frames = traceback.extract_tb(exception.__traceback__)
    elided = len(all_frames) - _MAX_FRAMES
    kept = list(all_frames[-_MAX_FRAMES:]) if elided > 0 else list(all_frames)
    lines = [line.rstrip() for line in traceback.format_list(kept)]
    if elided > 0:
        lines.insert(0, f"... {elided} earlier frame(s) elided ...")
    return lines
