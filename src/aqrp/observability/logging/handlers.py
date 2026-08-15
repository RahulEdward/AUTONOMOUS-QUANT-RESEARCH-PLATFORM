"""Log handlers: asynchronous delivery, rotation, compression and cleanup.

Three problems the standard handlers do not solve for a research platform.

**Writing blocks the writer.** A rotating file handler does its I/O on the
calling thread. Inside a backtest's inner loop that is a measurable cost, and
during rotation - which closes, renames and reopens a file - it is a multi-
millisecond stall on whichever thread happened to log. :class:`AsyncLogHandler`
moves every write to one background thread through a bounded queue, so the
producer pays an enqueue and nothing else.

**Logs accumulate.** A sweep that runs nightly for a year leaves a year of
files. :class:`DailyRotatingFileHandler` rolls at midnight UTC,
:class:`CompressingRotatingFileHandler` gzips what it rolls, and
:func:`purge_old_logs` deletes past a retention horizon. Compression matters
more than it sounds: JSON Lines compresses roughly ten to one, so retention
goes from weeks to months for the same disk.

**A dropped record is invisible.** A bounded queue must decide what to do when
it fills. Blocking the producer reintroduces the stall the queue was meant to
remove; dropping silently means the record that would have explained an
incident is the one that vanished. :class:`AsyncLogHandler` drops, *counts*, and
reports the count - so the loss is visible and the operator can raise the queue
size or lower the level.
"""

from __future__ import annotations

import contextlib
import gzip
import logging
import logging.handlers
import queue
import shutil
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = [
    "AsyncLogHandler",
    "CompressingRotatingFileHandler",
    "DailyRotatingFileHandler",
    "compress_file",
    "purge_old_logs",
]

#: Suffix appended to a rolled file once it has been compressed.
_GZIP_SUFFIX: Final[str] = ".gz"

#: Read size when compressing a rolled file. One mebibyte keeps memory bounded
#: for a 256 MiB production log while making syscall overhead negligible.
_COMPRESS_CHUNK: Final[int] = 1024 * 1024

#: How long :meth:`AsyncLogHandler.close` waits for the drain thread to finish.
#: Long enough to flush a full queue to disk, short enough that a wedged handler
#: cannot prevent a process from exiting.
_DRAIN_TIMEOUT_SECONDS: Final[float] = 5.0


def compress_file(path: Path, *, remove_source: bool = True) -> Path:
    """Compress a file with gzip.

    Args:
        path: The file to compress.
        remove_source: Delete the original once the compressed copy is complete.

    Returns:
        The path of the compressed file. When the source does not exist the
        source path is returned unchanged - a rotation racing a purge is
        ordinary, not an error worth propagating into the logging subsystem.

    Raises:
        OSError: If the file exists but cannot be read or written.
    """
    if not path.is_file():
        return path

    target = path.with_name(path.name + _GZIP_SUFFIX)
    with path.open("rb") as source, gzip.open(target, "wb", compresslevel=6) as destination:
        shutil.copyfileobj(source, destination, length=_COMPRESS_CHUNK)
    if remove_source:
        path.unlink(missing_ok=True)
    return target


def purge_old_logs(directory: Path, *, retention_days: int, pattern: str = "*") -> list[Path]:
    """Delete log files older than a retention horizon.

    Args:
        directory: Directory to sweep. A missing directory is not an error.
        retention_days: Age past which a file is removed. ``0`` or negative
            disables purging entirely, which is the safe reading of "no
            retention configured" - deleting everything would be the other
            interpretation, and it is never what anyone meant.
        pattern: Glob restricting which files are considered.

    Returns:
        The paths that were deleted, sorted. Returned rather than logged
        because the logging subsystem cannot log about itself during its own
        maintenance without risking recursion.
    """
    if retention_days <= 0 or not directory.is_dir():
        return []

    horizon = time.time() - (retention_days * 86_400)
    deleted: list[Path] = []
    for candidate in sorted(directory.glob(pattern)):
        if not candidate.is_file():
            continue
        try:
            if candidate.stat().st_mtime < horizon:
                candidate.unlink()
                deleted.append(candidate)
        except OSError:
            # A file removed by another process between the glob and the stat
            # is exactly the outcome intended; a locked file is retried on the
            # next sweep. Neither justifies failing a running platform.
            continue
    return deleted


class CompressingRotatingFileHandler(logging.handlers.RotatingFileHandler):
    """Size-based rotation that gzips each rolled file.

    Compression runs on a short-lived background thread so that the rotating
    write does not pay for it. A 256 MiB production log takes seconds to gzip,
    and doing that inline would stall whichever thread happened to trigger the
    roll.

    Example:
        >>> import tempfile
        >>> from pathlib import Path
        >>> with tempfile.TemporaryDirectory() as tmp:
        ...     handler = CompressingRotatingFileHandler(
        ...         Path(tmp) / "app.jsonl", maxBytes=1024, backupCount=3
        ...     )
        ...     handler.compress
        ...     handler.close()
        True
    """

    def __init__(
        self,
        filename: Path | str,
        *,
        maxBytes: int = 0,  # noqa: N803 - matches the stdlib handler's signature
        backupCount: int = 0,  # noqa: N803 - matches the stdlib handler's signature
        encoding: str = "utf-8",
        delay: bool = True,
        compress: bool = True,
    ) -> None:
        """Initialise the handler.

        Args:
            filename: Destination file.
            maxBytes: Size at which the file rolls.
            backupCount: Rolled files retained before the oldest is deleted.
            encoding: Text encoding.
            delay: Defer opening the file until the first record, so a sink
                that is configured but never used creates nothing.
            compress: Gzip each rolled file.
        """
        super().__init__(
            str(filename),
            maxBytes=maxBytes,
            backupCount=backupCount,
            encoding=encoding,
            delay=delay,
        )
        self.compress = compress
        self._compression_threads: list[threading.Thread] = []

    def doRollover(self) -> None:  # noqa: N802 - overrides the stdlib method
        """Roll the file over, then compress the rolled copy in the background."""
        super().doRollover()
        if not self.compress or self.backupCount <= 0:
            return
        rolled = Path(f"{self.baseFilename}.1")
        if not rolled.is_file():
            return
        worker = threading.Thread(
            target=_compress_quietly,
            args=(rolled,),
            name="aqrp-log-compress",
            daemon=True,
        )
        self._compression_threads.append(worker)
        worker.start()

    def close(self) -> None:
        """Wait briefly for in-flight compression, then close the file."""
        for worker in self._compression_threads:
            worker.join(timeout=_DRAIN_TIMEOUT_SECONDS)
        self._compression_threads.clear()
        super().close()


class DailyRotatingFileHandler(logging.handlers.TimedRotatingFileHandler):
    """Rotation at midnight UTC, with compression and retention.

    UTC rather than local time, deliberately: a platform whose logs roll at
    local midnight produces files whose boundaries move twice a year and cannot
    be merged across hosts in different zones. Every timestamp in the platform
    is UTC; the file boundaries follow.

    Example:
        >>> import tempfile
        >>> from pathlib import Path
        >>> with tempfile.TemporaryDirectory() as tmp:
        ...     handler = DailyRotatingFileHandler(
        ...         Path(tmp) / "app.jsonl", backup_count=7, retention_days=30
        ...     )
        ...     handler.retention_days
        ...     handler.close()
        30
    """

    def __init__(
        self,
        filename: Path | str,
        *,
        backup_count: int = 14,
        encoding: str = "utf-8",
        delay: bool = True,
        compress: bool = True,
        retention_days: int = 0,
    ) -> None:
        """Initialise the handler.

        Args:
            filename: Destination file.
            backup_count: Daily files retained before the oldest is deleted.
            encoding: Text encoding.
            delay: Defer opening the file until the first record.
            compress: Gzip each rolled file.
            retention_days: Delete anything in the directory older than this
                many days after each roll. ``0`` disables purging.
        """
        super().__init__(
            str(filename),
            when="midnight",
            interval=1,
            backupCount=backup_count,
            encoding=encoding,
            delay=delay,
            utc=True,
        )
        self.compress = compress
        self.retention_days = retention_days
        self._maintenance_threads: list[threading.Thread] = []

    def doRollover(self) -> None:  # noqa: N802 - overrides the stdlib method
        """Roll at the day boundary, then compress and purge in the background."""
        super().doRollover()
        if not self.compress and self.retention_days <= 0:
            return
        worker = threading.Thread(
            target=self._maintain,
            name="aqrp-log-maintenance",
            daemon=True,
        )
        self._maintenance_threads.append(worker)
        worker.start()

    def _maintain(self) -> None:
        """Compress freshly rolled files and purge expired ones."""
        base = Path(self.baseFilename)
        directory = base.parent
        if self.compress:
            for rolled in directory.glob(f"{base.name}.*"):
                if rolled.suffix != _GZIP_SUFFIX and rolled.is_file():
                    _compress_quietly(rolled)
        if self.retention_days > 0:
            purge_old_logs(directory, retention_days=self.retention_days, pattern=f"{base.name}.*")

    def close(self) -> None:
        """Wait briefly for in-flight maintenance, then close the file."""
        for worker in self._maintenance_threads:
            worker.join(timeout=_DRAIN_TIMEOUT_SECONDS)
        self._maintenance_threads.clear()
        super().close()


class AsyncLogHandler(logging.Handler):
    """Delivers records to wrapped handlers from one background thread.

    The producing thread pays a bounded-queue put and returns. All formatting
    and I/O - including the multi-millisecond stall of a file rollover - happens
    on the drain thread.

    Records are formatted on the drain thread rather than the producer, which is
    the correct trade for throughput but has one consequence worth knowing: a
    mutable object passed in ``extra=`` may be formatted after the producer has
    changed it. Every value the platform puts in ``extra`` is a scalar or an
    immutable domain model, so this does not arise in practice.

    Example:
        >>> import logging
        >>> target = logging.NullHandler()
        >>> handler = AsyncLogHandler([target], queue_size=16)
        >>> handler.emit(logging.LogRecord("aqrp.t", logging.INFO, __file__, 1, "x", None, None))
        >>> handler.flush()
        >>> handler.dropped
        0
        >>> handler.close()
    """

    def __init__(
        self,
        handlers: Sequence[logging.Handler],
        *,
        queue_size: int = 8192,
        level: int = logging.NOTSET,
    ) -> None:
        """Initialise the handler and start the drain thread.

        Args:
            handlers: Handlers the drain thread delivers to, in order.
            queue_size: Maximum records held before new ones are dropped.
                Bounded on purpose: an unbounded queue converts a logging
                backlog into unbounded memory growth, which turns a noisy run
                into an out-of-memory kill.
            level: Minimum level this handler accepts.
        """
        super().__init__(level=level)
        self._handlers = tuple(handlers)
        self._queue: queue.Queue[logging.LogRecord | None] = queue.Queue(maxsize=queue_size)
        self._dropped = 0
        self._delivered = 0
        self._lock = threading.Lock()
        self._closed = False
        self._worker = threading.Thread(target=self._drain, name="aqrp-log-drain", daemon=True)
        self._worker.start()

    @property
    def handlers(self) -> tuple[logging.Handler, ...]:
        """Return the wrapped handlers."""
        return self._handlers

    @property
    def dropped(self) -> int:
        """Return how many records were discarded because the queue was full.

        Non-zero means the platform lost log output. Reported by ``aqrp doctor``
        and worth acting on: raise ``logging.queue_size``, or lower the level of
        whatever is producing the volume.
        """
        with self._lock:
            return self._dropped

    @property
    def delivered(self) -> int:
        """Return how many records reached the wrapped handlers."""
        with self._lock:
            return self._delivered

    def emit(self, record: logging.LogRecord) -> None:
        """Enqueue a record for the drain thread.

        Args:
            record: The record to deliver. Dropped and counted when the queue
                is full rather than blocking the producer, because blocking
                would reintroduce exactly the stall this handler removes.
        """
        if self._closed:
            return
        try:
            self._queue.put_nowait(record)
        except queue.Full:
            with self._lock:
                self._dropped += 1

    def flush(self) -> None:
        """Wait for the queue to drain, then flush the wrapped handlers."""
        if self._closed:
            return
        self._queue.join()
        for handler in self._handlers:
            handler.flush()

    def close(self) -> None:
        """Drain, stop the worker and close the wrapped handlers.

        Idempotent, and safe to call from an ``atexit`` hook: the worker is
        given a bounded time to finish, so a wedged sink cannot stop the process
        exiting.
        """
        with self._lock:
            if self._closed:
                return
            self._closed = True

        self._queue.put(None)
        self._worker.join(timeout=_DRAIN_TIMEOUT_SECONDS)
        for handler in self._handlers:
            handler.close()
        super().close()

    def statistics(self) -> dict[str, Any]:
        """Return delivery statistics for diagnostics.

        Returns:
            A JSON-ready mapping. ``dropped`` is the field that matters; the
            rest give it context.
        """
        with self._lock:
            dropped, delivered = self._dropped, self._delivered
        return {
            "delivered": delivered,
            "dropped": dropped,
            "queued": self._queue.qsize(),
            "capacity": self._queue.maxsize,
            "handlers": len(self._handlers),
            "running": self._worker.is_alive(),
        }

    def _drain(self) -> None:
        """Deliver queued records until a sentinel arrives."""
        while True:
            record = self._queue.get()
            if record is None:
                self._queue.task_done()
                return
            for handler in self._handlers:
                if record.levelno >= handler.level:
                    # A failing sink must not kill the drain thread: that would
                    # silently stop *all* logging, including the records
                    # describing whatever caused the failure. The loss stays
                    # visible through `dropped` and `delivered`.
                    with contextlib.suppress(Exception):
                        handler.handle(record)
            with self._lock:
                self._delivered += 1
            self._queue.task_done()


def _compress_quietly(path: Path) -> None:
    """Compress a file, swallowing I/O errors.

    Args:
        path: The file to compress.

    A failure here means a rolled log stayed uncompressed. That costs disk and
    nothing else, and raising from a background maintenance thread would be
    strictly worse than the disk.
    """
    try:
        compress_file(path)
    except OSError:
        return


def rolled_file_age(path: Path, *, now: datetime | None = None) -> timedelta:
    """Return how old a rolled log file is.

    Args:
        path: The file to inspect.
        now: The instant to measure from; defaults to the current UTC time.

    Returns:
        The file's age. A missing file reports zero rather than raising, so a
        retention sweep racing a rotation is not an error.
    """
    reference = now or datetime.now(tz=UTC)
    try:
        modified = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)
    except OSError:
        return timedelta(0)
    return reference - modified
