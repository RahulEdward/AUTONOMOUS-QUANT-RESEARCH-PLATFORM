"""Logging configuration.

One function - :func:`configure_logging` - owns the entire logging topology.
Nothing else in the platform calls ``basicConfig``, adds a handler or sets a
level, because logging is global mutable state and distributed ownership of
global mutable state produces duplicated records, missing records and records
that vanish when import order changes.

The topology it builds:

* the ``aqrp`` logger is the single root of platform output; third-party
  loggers are attached to it only when explicitly enabled;
* the console sink shows an operator what is happening now;
* the application file receives everything, in JSON, minus the dedicated
  channels;
* the error file receives ``ERROR`` and above from every channel, so an
  incident review starts from one short file;
* research, experiment, performance, audit and database each have a dedicated
  file, since their contents are analysed rather than read.

Three things wrap that topology, each switched from configuration:

* **asynchronous delivery** - the file sinks are put behind one background
  drain thread, so a caller never blocks on disk I/O or on a rollover;
* **rotation policy** - size-based or daily, with optional gzip of rolled files
  and age-based purging;
* **crash reports** - exception hooks that write the context, traceback and
  resource state of any uncaught exception, on any thread, to a JSON file.

:func:`configure_logging` is idempotent: calling it twice reconfigures rather
than doubling every record, which matters in notebooks and in test suites.
"""

from __future__ import annotations

import atexit
import logging
import logging.handlers
import warnings
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.core.constants import (
    LOG_CHANNEL_AUDIT,
    LOG_CHANNEL_DATABASE,
    LOG_CHANNEL_EXPERIMENT,
    LOG_CHANNEL_PERFORMANCE,
    LOG_CHANNEL_RESEARCH,
    LOGGER_NAMESPACE,
)
from aqrp.observability.logging.crash import CrashReporter
from aqrp.observability.logging.filters import ChannelFilter, ContextFilter
from aqrp.observability.logging.formatters import HumanFormatter, JsonFormatter
from aqrp.observability.logging.handlers import (
    AsyncLogHandler,
    CompressingRotatingFileHandler,
    DailyRotatingFileHandler,
)
from aqrp.observability.logging.levels import level_from_name
from aqrp.observability.logging.manager import default_manager
from aqrp.observability.logging.resources import ResourceSampler
from aqrp.utils.paths import ensure_directory

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from aqrp.config.models import LoggingConfig, RotationConfig, SinkConfig

__all__ = [
    "LoggingRuntime",
    "active_runtime",
    "configure_logging",
    "logging_statistics",
    "shutdown_logging",
]

#: Channels that own a dedicated file and are therefore excluded from the
#: general application log.
_DEDICATED_CHANNELS: tuple[str, ...] = (
    LOG_CHANNEL_RESEARCH,
    LOG_CHANNEL_EXPERIMENT,
    LOG_CHANNEL_PERFORMANCE,
    LOG_CHANNEL_AUDIT,
    LOG_CHANNEL_DATABASE,
)

#: Module-level handle on the active configuration. This is the one piece of
#: global state the platform accepts, because Python's logging module is itself
#: global and pretending otherwise would only add a second source of truth.
_ACTIVE: LoggingRuntime | None = None

#: One sampler per process, shared by the crash reporter and by any middleware
#: the composition root builds, so ``wall_seconds`` has a single origin.
_SAMPLER = ResourceSampler()


@dataclass(frozen=True, slots=True)
class LoggingRuntime:
    """A handle on the configured logging topology.

    Attributes:
        handlers: The handlers attached to the platform logger. When
            asynchronous delivery is enabled this is the wrapper, not the file
            handlers behind it.
        log_dir: Directory holding the file sinks, or ``None`` when no file
            sink is enabled.
        files: Paths of the files being written, for diagnostics output.
        async_handler: The asynchronous wrapper, when one was installed.
        crash_reporter: The installed crash reporter, when enabled.
        sampler: The process resource sampler, offered so the composition root
            can build middleware sharing this origin.
    """

    handlers: tuple[logging.Handler, ...]
    log_dir: Path | None
    files: tuple[Path, ...] = field(default=())
    async_handler: AsyncLogHandler | None = None
    crash_reporter: CrashReporter | None = None
    sampler: ResourceSampler = field(default=_SAMPLER)

    def describe(self) -> list[str]:
        """Describe the active sinks for ``aqrp doctor`` and start-up logs.

        Returns:
            One line per handler, naming its level and destination.
        """
        described: list[str] = []
        for handler in self._effective_handlers():
            target = getattr(handler, "baseFilename", "console")
            described.append(f"{logging.getLevelName(handler.level)} -> {target}")
        if self.async_handler is not None:
            capacity = self.async_handler.statistics()["capacity"]
            described.append(f"async queue -> {capacity} records")
        if self.crash_reporter is not None:
            described.append(f"crash reports -> {self.crash_reporter.directory}")
        return described

    def statistics(self) -> dict[str, Any]:
        """Return delivery counters for the asynchronous sink.

        Returns:
            ``delivered`` and ``dropped`` counts, or an empty mapping when
            logging is synchronous. A non-zero ``dropped`` means the queue
            filled and records were discarded - reported rather than hidden,
            because silent loss makes a log untrustworthy as evidence.
        """
        if self.async_handler is None:
            return {}
        return self.async_handler.statistics()

    def _effective_handlers(self) -> tuple[logging.Handler, ...]:
        """Return the handlers that actually write, unwrapping the async one.

        Returns:
            The wrapped handlers when delivery is asynchronous, otherwise the
            attached handlers themselves.
        """
        if self.async_handler is None:
            return self.handlers
        wrapped = tuple(self.async_handler.handlers)
        others = tuple(h for h in self.handlers if h is not self.async_handler)
        return others + wrapped


def configure_logging(
    config: LoggingConfig,
    *,
    log_dir: Path | str,
    colour: bool = True,
) -> LoggingRuntime:
    """Build the platform's logging topology from configuration.

    Args:
        config: The validated logging section.
        log_dir: Directory for file sinks; created if missing.
        colour: Whether the console sink may emit ANSI colour. The caller
            decides, because only it knows whether the stream is a terminal.

    Returns:
        A handle on the configured topology.

    Raises:
        ConfigurationError: If the log directory cannot be created.
        ValidationError: If a per-logger level override names a level the
            platform does not accept.
    """
    global _ACTIVE  # noqa: PLW0603 - single owner of the logging topology

    shutdown_logging()

    platform_logger = logging.getLogger(LOGGER_NAMESPACE)
    platform_logger.setLevel(level_from_name(config.level))
    # Platform records stop here. Propagating to the root logger would deliver
    # them a second time through whatever handler an embedding application
    # installed - the classic duplicate-log-line bug.
    platform_logger.propagate = False

    console_handlers: list[logging.Handler] = []
    if config.console.enabled:
        console_handlers.append(_build_console_handler(config, colour=colour))

    directory = _log_directory(config, log_dir)
    file_handlers, files = _build_file_handlers(config, directory)

    context_filter = ContextFilter()
    for handler in (*console_handlers, *file_handlers):
        handler.addFilter(context_filter)

    async_handler: AsyncLogHandler | None = None
    if config.asynchronous and file_handlers:
        # Only the file sinks go behind the queue. The console is what an
        # operator watches to decide whether to interrupt a run, and buffering
        # it would make it lag the thing it is describing.
        async_handler = AsyncLogHandler(file_handlers, queue_size=config.queue_size)
        attached: list[logging.Handler] = [*console_handlers, async_handler]
    else:
        attached = [*console_handlers, *file_handlers]

    for handler in attached:
        platform_logger.addHandler(handler)

    if config.propagate_third_party:
        _attach_third_party(attached, level=config.level)

    if config.capture_warnings:
        # Routes `warnings.warn` through logging so that a DeprecationWarning
        # raised in a twelve-hour run is captured in the same place as
        # everything else instead of being written to a stderr nobody reads.
        logging.captureWarnings(capture=True)
        warnings.simplefilter("default", DeprecationWarning)

    if config.logger_levels:
        default_manager().set_levels(dict(config.logger_levels))

    reporter: CrashReporter | None = None
    if config.crash_reports and directory is not None:
        reporter = CrashReporter(directory / config.crash_report_dir, sampler=_SAMPLER)
        reporter.install()

    _ACTIVE = LoggingRuntime(
        handlers=tuple(attached),
        log_dir=directory,
        files=tuple(files),
        async_handler=async_handler,
        crash_reporter=reporter,
        sampler=_SAMPLER,
    )
    atexit.register(shutdown_logging)
    return _ACTIVE


def shutdown_logging() -> None:
    """Detach and close every handler this module installed.

    Idempotent. Called by :func:`configure_logging` before reconfiguring and by
    an ``atexit`` hook, so buffered records are flushed even when a run ends
    through an unhandled exception. Closing the asynchronous handler drains its
    queue first, which is the difference between an orderly shutdown and losing
    the last few thousand records of every run.
    """
    global _ACTIVE  # noqa: PLW0603 - single owner of the logging topology

    if _ACTIVE is None:
        return

    if _ACTIVE.crash_reporter is not None:
        _ACTIVE.crash_reporter.uninstall()
    default_manager().reset()

    platform_logger = logging.getLogger(LOGGER_NAMESPACE)
    root_logger = logging.getLogger()
    for handler in _ACTIVE.handlers:
        platform_logger.removeHandler(handler)
        root_logger.removeHandler(handler)
        handler.close()
    logging.captureWarnings(capture=False)
    _ACTIVE = None


def active_runtime() -> LoggingRuntime | None:
    """Return the active logging topology, if logging has been configured.

    Returns:
        The handle, or ``None`` when :func:`configure_logging` has not run.
        Used by diagnostics to report "logging is not configured" rather than
        silently showing an empty sink list.
    """
    return _ACTIVE


def logging_statistics() -> dict[str, Any]:
    """Return delivery counters for the active topology.

    Returns:
        ``delivered`` and ``dropped`` counts when asynchronous logging is
        enabled, otherwise an empty mapping.
    """
    if _ACTIVE is None:
        return {}
    return _ACTIVE.statistics()


def _file_sinks(
    config: LoggingConfig,
) -> Sequence[tuple[SinkConfig, tuple[str, ...] | None, bool]]:
    """Return the file sinks and the channel routing each one applies.

    Args:
        config: The logging section.

    Returns:
        Tuples of ``(sink, channels, exclude)``. ``channels`` of ``None`` means
        the sink accepts every channel - only the error file does, because an
        incident review must not have to know which channel failed.
    """
    return (
        (config.application_file, _DEDICATED_CHANNELS, True),
        (config.error_file, None, False),
        (config.research_file, (LOG_CHANNEL_RESEARCH,), False),
        (config.experiment_file, (LOG_CHANNEL_EXPERIMENT,), False),
        (config.performance_file, (LOG_CHANNEL_PERFORMANCE,), False),
        (config.audit_file, (LOG_CHANNEL_AUDIT,), False),
        (config.database_file, (LOG_CHANNEL_DATABASE,), False),
    )


def _log_directory(config: LoggingConfig, log_dir: Path | str) -> Path | None:
    """Create the log directory, if anything is going to write to it.

    Args:
        config: The logging section.
        log_dir: The configured directory.

    Returns:
        The created directory, or ``None`` when every file sink is disabled and
        crash reports are off. Not created speculatively: a console-only run
        should leave no directory behind.

    Raises:
        ConfigurationError: If the directory cannot be created.
    """
    needed = any(sink.enabled and sink.filename for sink, _, _ in _file_sinks(config))
    if not needed and not config.crash_reports:
        return None
    return ensure_directory(log_dir)


def _build_file_handlers(
    config: LoggingConfig,
    directory: Path | None,
) -> tuple[list[logging.Handler], list[Path]]:
    """Build every enabled file sink.

    Args:
        config: The logging section.
        directory: The log directory, or ``None`` when there is none.

    Returns:
        The handlers and the paths they write, in configuration order.
    """
    handlers: list[logging.Handler] = []
    files: list[Path] = []
    if directory is None:
        return handlers, files

    for sink, channels, exclude in _file_sinks(config):
        if not sink.enabled or not sink.filename:
            continue
        path = directory / sink.filename
        handler = _build_file_handler(sink, path, config.rotation, utc=config.utc)
        if channels is not None:
            handler.addFilter(ChannelFilter(channels, exclude=exclude))
        handlers.append(handler)
        files.append(path)
    return handlers, files


def _build_console_handler(config: LoggingConfig, *, colour: bool) -> logging.Handler:
    """Build the terminal sink.

    Args:
        config: The logging section.
        colour: Whether ANSI colour is permitted.

    Returns:
        The configured stream handler.
    """
    handler = logging.StreamHandler()
    handler.setLevel(level_from_name(config.console.level))
    if config.console.format == "json":
        handler.setFormatter(JsonFormatter(utc=config.utc))
    else:
        handler.setFormatter(HumanFormatter(utc=config.utc, colour=colour))
    # Performance and database samples are aggregated, not read. One line per
    # measured block or statement would bury the research narrative that the
    # console exists to show.
    handler.addFilter(ChannelFilter((LOG_CHANNEL_PERFORMANCE, LOG_CHANNEL_DATABASE), exclude=True))
    return handler


def _build_file_handler(
    sink: SinkConfig,
    path: Path,
    rotation: RotationConfig,
    *,
    utc: bool,
) -> logging.Handler:
    """Build a rotating file sink.

    Args:
        sink: The sink configuration.
        path: Destination file.
        rotation: Shared rotation policy.
        utc: Whether to stamp records in UTC.

    Returns:
        The configured rotating handler - daily or size-based according to
        ``rotation.when``, compressing rolled files when asked.
    """
    handler: logging.Handler
    if rotation.when == "daily":
        handler = DailyRotatingFileHandler(
            path,
            backup_count=rotation.backup_count,
            encoding=rotation.encoding,
            delay=True,
            compress=rotation.compress,
            retention_days=rotation.retention_days,
        )
    else:
        handler = CompressingRotatingFileHandler(
            path,
            maxBytes=rotation.max_bytes,
            backupCount=rotation.backup_count,
            encoding=rotation.encoding,
            delay=True,  # Do not create the file until something is actually logged.
            compress=rotation.compress,
        )
    handler.setLevel(level_from_name(sink.level))
    if sink.format == "json":
        handler.setFormatter(JsonFormatter(utc=utc))
    else:
        handler.setFormatter(HumanFormatter(utc=utc, colour=False))
    return handler


def _attach_third_party(handlers: Sequence[logging.Handler], *, level: str) -> None:
    """Route non-platform loggers through the platform's sinks.

    Args:
        handlers: The handlers to attach to the root logger.
        level: Level applied to the root logger.
    """
    root_logger = logging.getLogger()
    root_logger.setLevel(level_from_name(level))
    for handler in handlers:
        root_logger.addHandler(handler)
