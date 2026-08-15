"""The logging subsystem.

Design in one paragraph: logging is configured exactly once, by
:func:`configure_logging`, from validated configuration; loggers are obtained
exactly one way, through :func:`get_logger` or an injected
:class:`LoggerFactory`; identifiers that describe *where in a run* a record was
produced ride on context variables rather than on function signatures; and
records with different readers are separated into channels at the source rather
than by grepping afterwards.

Submodules:
    adapters: Logger acquisition and structured binding.
    context: Ambient run/experiment/correlation context.
    crash: Exception hooks and JSON crash reports.
    filters: Channel routing, context injection, volume sampling.
    formatters: JSON Lines and human-readable rendering.
    handlers: Asynchronous delivery, rotation, compression, retention.
    levels: The platform's ``TRACE`` level and level-name resolution.
    manager: Per-logger policy, and the factory components depend on.
    middleware: Start/finish/failure instrumentation for a unit of work.
    resources: CPU, memory and thread sampling for log records.
    setup: The single owner of the logging topology.
"""

from __future__ import annotations

from aqrp.observability.logging.adapters import (
    BoundLogger,
    get_audit_logger,
    get_channel_logger,
    get_database_logger,
    get_error_logger,
    get_experiment_logger,
    get_logger,
    get_performance_logger,
    get_research_logger,
)
from aqrp.observability.logging.context import (
    CORRELATION_ID,
    EXPERIMENT_ID,
    REQUEST_ID,
    RUN_ID,
    SESSION_ID,
    bind_context,
    clear_context,
    correlation_id,
    current_context,
    new_correlation_id,
    new_request_id,
    request_scope,
    research_scope,
    set_context,
)
from aqrp.observability.logging.crash import CrashReporter, build_crash_report
from aqrp.observability.logging.filters import ChannelFilter, ContextFilter, SamplingFilter
from aqrp.observability.logging.formatters import HumanFormatter, JsonFormatter
from aqrp.observability.logging.handlers import (
    AsyncLogHandler,
    CompressingRotatingFileHandler,
    DailyRotatingFileHandler,
    compress_file,
    purge_old_logs,
)
from aqrp.observability.logging.levels import LEVEL_NAMES, TRACE, level_from_name, trace
from aqrp.observability.logging.manager import (
    LoggerFactory,
    LoggerManager,
    default_factory,
    default_manager,
)
from aqrp.observability.logging.middleware import (
    LoggingMiddleware,
    log_calls,
    logged_operation,
)
from aqrp.observability.logging.resources import (
    ResourceSample,
    ResourceSampler,
    memory_measurement_available,
)
from aqrp.observability.logging.setup import (
    LoggingRuntime,
    active_runtime,
    configure_logging,
    logging_statistics,
    shutdown_logging,
)

__all__ = [
    "CORRELATION_ID",
    "EXPERIMENT_ID",
    "LEVEL_NAMES",
    "REQUEST_ID",
    "RUN_ID",
    "SESSION_ID",
    "TRACE",
    "AsyncLogHandler",
    "BoundLogger",
    "ChannelFilter",
    "CompressingRotatingFileHandler",
    "ContextFilter",
    "CrashReporter",
    "DailyRotatingFileHandler",
    "HumanFormatter",
    "JsonFormatter",
    "LoggerFactory",
    "LoggerManager",
    "LoggingMiddleware",
    "LoggingRuntime",
    "ResourceSample",
    "ResourceSampler",
    "SamplingFilter",
    "active_runtime",
    "bind_context",
    "build_crash_report",
    "clear_context",
    "compress_file",
    "configure_logging",
    "correlation_id",
    "current_context",
    "default_factory",
    "default_manager",
    "get_audit_logger",
    "get_channel_logger",
    "get_database_logger",
    "get_error_logger",
    "get_experiment_logger",
    "get_logger",
    "get_performance_logger",
    "get_research_logger",
    "level_from_name",
    "log_calls",
    "logged_operation",
    "logging_statistics",
    "memory_measurement_available",
    "new_correlation_id",
    "new_request_id",
    "purge_old_logs",
    "request_scope",
    "research_scope",
    "set_context",
    "shutdown_logging",
    "trace",
]
