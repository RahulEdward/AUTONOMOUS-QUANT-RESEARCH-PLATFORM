"""Process resource sampling for log records.

"Why did this run take nine hours?" is usually answered by resource pressure
rather than by any single slow function: a sweep that swapped, a worker that
saturated one core, a feature cache that grew until the machine started
thrashing. Attaching resource state to log records makes that visible in the
same place the timing already is.

**What this module does not do.** It does not add a dependency. Cross-platform
resident-set measurement in Python needs ``psutil``, and a research platform
that pulls in a native extension to decorate a log line has made a bad trade.
Instead the sampler reports what the standard library can establish on the
platform it is running on, and reports ``None`` for the rest:

=====================  ====================================================
CPU time               Everywhere. ``time.process_time`` is portable.
Peak resident memory   Unix only, via :func:`resource.getrusage`.
Traced Python memory   Everywhere, but only while :mod:`tracemalloc` is on.
Thread and process id  Everywhere.
=====================  ====================================================

Reporting ``None`` is deliberate. A fabricated zero would be read as "this run
used no memory", which is worse than an honest absence - and the monitoring
module can decide what to do about a gap.
"""

from __future__ import annotations

import importlib
import os
import sys
import threading
import time
import tracemalloc
from dataclasses import dataclass
from typing import Any, ClassVar, Final

__all__ = ["ResourceSample", "ResourceSampler", "memory_measurement_available"]

#: Bytes in a mebibyte, so reported figures are readable without conversion.
_BYTES_PER_MIB: Final[float] = 1024.0 * 1024.0


def _load_unix_resource() -> Any:
    """Import the Unix-only :mod:`resource` module, if this platform has one.

    Returns:
        The module, or ``None`` on Windows.

    Imported dynamically rather than with a ``try: import resource`` statement
    for one reason: a static checker knows ``sys.platform`` and, when checking
    on Windows, proves the import always fails and marks every line that uses
    the module unreachable. The platform is developed on Windows and deployed
    on Linux, so the checker must be prevented from resolving a question that
    only the running host can answer.
    """
    try:
        return importlib.import_module("resource")
    except ImportError:  # pragma: no cover - Windows
        return None


#: The ``resource`` module, or ``None``. Probed once at import.
_unix_resource: Any = _load_unix_resource()

#: ``getrusage`` reports ``ru_maxrss`` in kilobytes on Linux and in *bytes* on
#: macOS. Getting this wrong misreports memory by a factor of 1024, which is
#: exactly the kind of quiet error that makes an operator distrust the whole
#: instrument.
_MAXRSS_IS_BYTES: Final[bool] = sys.platform == "darwin"


def memory_measurement_available() -> bool:
    """Return whether any memory figure can be produced on this platform.

    Returns:
        ``True`` when either :mod:`resource` is importable or
        :mod:`tracemalloc` is currently tracing. Reported by ``aqrp doctor`` so
        an operator knows why a log record carries no memory field, rather than
        assuming the platform failed to record it.
    """
    return _unix_resource is not None or tracemalloc.is_tracing()


@dataclass(frozen=True, slots=True)
class ResourceSample:
    """A point-in-time reading of process resource state.

    Attributes:
        process_id: Operating-system process identifier.
        thread_id: Identifier of the thread that took the sample.
        thread_name: Human-readable thread name.
        cpu_seconds: CPU time consumed by the process since it started.
        wall_seconds: Wall-clock seconds since the sampler was created.
        peak_memory_mib: Peak resident set size, where the platform reports it.
        traced_memory_mib: Python-allocated memory, where :mod:`tracemalloc` is
            tracing.
        thread_count: Live threads in the process.

    Example:
        >>> sample = ResourceSampler().sample()
        >>> sample.process_id == __import__("os").getpid()
        True
        >>> sample.cpu_seconds >= 0.0
        True
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    process_id: int
    thread_id: int
    thread_name: str
    cpu_seconds: float
    wall_seconds: float
    peak_memory_mib: float | None = None
    traced_memory_mib: float | None = None
    thread_count: int = 1

    @property
    def cpu_utilisation(self) -> float:
        """Return CPU seconds per wall second since the sampler started.

        Returns:
            A ratio. Above ``1.0`` means more than one core was busy; ``0.0``
            when no wall time has elapsed, which is the honest answer rather
            than a division by zero.
        """
        if self.wall_seconds <= 0:
            return 0.0
        return self.cpu_seconds / self.wall_seconds

    def as_fields(self) -> dict[str, Any]:
        """Return the sample as log-record fields.

        Returns:
            A flat mapping suitable for ``extra=``. Fields the platform could
            not measure are omitted rather than sent as ``None``, so a query
            over the logs distinguishes "not measured" from "measured as zero".
        """
        fields: dict[str, Any] = {
            "process_id": self.process_id,
            "thread_id": self.thread_id,
            "thread_name": self.thread_name,
            "cpu_seconds": round(self.cpu_seconds, 6),
            "cpu_utilisation": round(self.cpu_utilisation, 4),
            "thread_count": self.thread_count,
        }
        if self.peak_memory_mib is not None:
            fields["peak_memory_mib"] = round(self.peak_memory_mib, 3)
        if self.traced_memory_mib is not None:
            fields["traced_memory_mib"] = round(self.traced_memory_mib, 3)
        return fields


class ResourceSampler:
    """Produces :class:`ResourceSample` readings.

    One instance per process is enough; the composition root builds it and the
    logging subsystem uses it. Holding an instance rather than calling module
    functions is what gives ``wall_seconds`` a meaningful origin - the moment
    the platform started, not the moment the process did.

    Sampling is cheap: a handful of syscall-free counter reads. It is safe to
    call per log record at ``INFO`` and above, and should not be called per
    record in a ``TRACE`` loop.

    Example:
        >>> sampler = ResourceSampler()
        >>> fields = sampler.sample().as_fields()
        >>> "cpu_seconds" in fields and "thread_id" in fields
        True
    """

    __slots__ = ("_started_monotonic", "_started_process")

    def __init__(self) -> None:
        """Start the sampler, fixing the origin for elapsed measurements."""
        self._started_monotonic = time.monotonic()
        self._started_process = time.process_time()

    def sample(self) -> ResourceSample:
        """Take a reading.

        Returns:
            The current resource state. Values the platform cannot measure are
            ``None``.
        """
        current_thread = threading.current_thread()
        return ResourceSample(
            process_id=os.getpid(),
            thread_id=threading.get_ident(),
            thread_name=current_thread.name,
            cpu_seconds=time.process_time() - self._started_process,
            wall_seconds=time.monotonic() - self._started_monotonic,
            peak_memory_mib=_peak_memory_mib(),
            traced_memory_mib=_traced_memory_mib(),
            thread_count=threading.active_count(),
        )

    def elapsed(self) -> float:
        """Return wall-clock seconds since the sampler was created.

        Returns:
            Seconds, measured with a monotonic counter so an NTP step cannot
            produce a negative duration.
        """
        return time.monotonic() - self._started_monotonic


def _peak_memory_mib() -> float | None:
    """Return peak resident set size in MiB, where the platform reports it.

    Returns:
        The peak, or ``None`` on a platform without :mod:`resource`.
    """
    if _unix_resource is None:
        return None
    usage = _unix_resource.getrusage(_unix_resource.RUSAGE_SELF)
    raw = float(usage.ru_maxrss)
    if _MAXRSS_IS_BYTES:
        return raw / _BYTES_PER_MIB
    return raw / 1024.0


def _traced_memory_mib() -> float | None:
    """Return currently traced Python memory in MiB.

    Returns:
        The traced total, or ``None`` when :mod:`tracemalloc` is not running.
        The platform never starts tracing on its own: it roughly doubles
        allocation cost, which is not a price to pay for a log field.
    """
    if not tracemalloc.is_tracing():
        return None
    current, _peak = tracemalloc.get_traced_memory()
    return current / _BYTES_PER_MIB
