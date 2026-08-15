"""Log record formatters.

Two formats, for two readers.

:class:`JsonFormatter` writes one JSON object per line. Its reader is a query -
``jq``, a log shipper, or the platform's own analysis of a completed run. It is
the default for every file sink, because the value of a research log is
realised weeks later when someone asks "which candidates were rejected and
why?", and that question is answered by filtering fields, not by reading prose.

:class:`HumanFormatter` writes an aligned, optionally coloured line. Its reader
is a person watching a terminal. It is deliberately lossy - context is
abbreviated - because a line that wraps is a line that does not get read.

Both formatters render a :class:`~aqrp.core.errors.PlatformError` through its
``to_dict``, so the structured context an error carries survives into the log
instead of being flattened into the message.
"""

from __future__ import annotations

import json
import logging
import time
from typing import TYPE_CHECKING, Any, Final

from aqrp.core.errors import PlatformError
from aqrp.observability.logging.context import current_context

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["HumanFormatter", "JsonFormatter", "record_extras", "safe_extra"]

#: Attributes present on every :class:`logging.LogRecord`. Anything outside
#: this set was supplied by the caller through ``extra=`` and is therefore
#: structured data worth preserving.
_RESERVED_ATTRIBUTES: Final[frozenset[str]] = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "message",
        "module",
        "msecs",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "stacklevel",
        "taskName",
        "thread",
        "threadName",
    }
)

#: ANSI colours per level. Chosen to stay legible on both light and dark
#: terminals: no bright yellow on white, no dark blue on black.
_LEVEL_COLOURS: Final[dict[int, str]] = {
    logging.DEBUG: "\033[38;5;245m",
    logging.INFO: "\033[38;5;39m",
    logging.WARNING: "\033[38;5;214m",
    logging.ERROR: "\033[38;5;203m",
    logging.CRITICAL: "\033[1;38;5;197m",
}
_RESET: Final[str] = "\033[0m"
_DIM: Final[str] = "\033[38;5;244m"


def record_extras(record: logging.LogRecord) -> dict[str, Any]:
    """Extract the structured fields a caller attached to a record.

    Args:
        record: The log record.

    Returns:
        Every attribute the logging framework did not put there itself - that
        is, everything passed as ``logger.info(..., extra={...})``.
    """
    return {
        key: value
        for key, value in record.__dict__.items()
        if key not in _RESERVED_ATTRIBUTES and not key.startswith("_")
    }


def safe_extra(fields: Mapping[str, Any]) -> dict[str, Any]:
    """Rename fields that would collide with reserved record attributes.

    :meth:`logging.Logger.makeRecord` raises when ``extra`` contains a key that
    already exists on the record - ``name``, ``module``, ``args`` and so on.
    That turns a well-meaning ``extra={"module": "momentum"}`` into a crash in
    the instrumentation path, which is the worst place to have one.

    Args:
        fields: Structured fields destined for ``extra=``.

    Returns:
        The same fields, with colliding keys prefixed by ``field_``.

    Example:
        >>> sorted(safe_extra({"module": "momentum", "symbol": "EURUSD"}))
        ['field_module', 'symbol']
    """
    return {
        (f"field_{key}" if key in _RESERVED_ATTRIBUTES else key): value
        for key, value in fields.items()
    }


def _error_payload(record: logging.LogRecord) -> dict[str, Any] | None:
    """Render an attached exception, preserving platform error context.

    Args:
        record: The log record.

    Returns:
        A mapping describing the exception, or ``None`` when there is none.
    """
    if record.exc_info is None or record.exc_info[1] is None:
        return None
    exception = record.exc_info[1]
    if isinstance(exception, PlatformError):
        return exception.to_dict()
    return {
        "error": type(exception).__name__,
        "code": "UNHANDLED",
        "message": str(exception),
        "context": {},
    }


class JsonFormatter(logging.Formatter):
    """Formats records as one JSON object per line (JSON Lines).

    Field order is fixed and the most-filtered fields come first, so a
    truncated line is still useful and so files diff cleanly.
    """

    def __init__(self, *, utc: bool = True, include_source: bool = True) -> None:
        """Initialise the formatter.

        Args:
            utc: Emit timestamps in UTC. Local timestamps make logs from
                several hosts impossible to merge into one timeline.
            include_source: Include module, function and line. Useful
                everywhere except very high-volume sinks.
        """
        super().__init__()
        self._utc = utc
        self._include_source = include_source
        self.converter = time.gmtime if utc else time.localtime

    def format(self, record: logging.LogRecord) -> str:
        """Render a record as a single JSON line.

        Args:
            record: The record to render.

        Returns:
            The JSON text, with no embedded newlines - a multi-line record
            would break every line-oriented consumer, so the traceback is
            carried as a single escaped string field.
        """
        payload: dict[str, Any] = {
            "timestamp": self.formatTime(record, "%Y-%m-%dT%H:%M:%S")
            + f".{int(record.msecs):03d}"
            + ("Z" if self._utc else ""),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }

        context = current_context()
        if context:
            payload["context"] = dict(context)

        extras = record_extras(record)
        if extras:
            payload["data"] = extras

        error = _error_payload(record)
        if error is not None and record.exc_info is not None:
            payload["error"] = error
            payload["traceback"] = self.formatException(record.exc_info)

        if self._include_source:
            payload["source"] = {
                "module": record.module,
                "function": record.funcName,
                "line": record.lineno,
            }
            payload["process"] = record.process
            payload["thread"] = record.threadName

        if record.stack_info:
            payload["stack"] = self.formatStack(record.stack_info)

        return json.dumps(payload, ensure_ascii=False, default=str)


class HumanFormatter(logging.Formatter):
    """Formats records as an aligned, optionally coloured terminal line.

    Layout::

        14:15:30.482 INFO     optimization.engine  generation complete  gen=12 best=1.83
    """

    #: Widths chosen so that the message column starts at a fixed offset for
    #: every level and for the great majority of logger names.
    _LEVEL_WIDTH: Final[int] = 8
    _LOGGER_WIDTH: Final[int] = 28

    def __init__(self, *, utc: bool = True, colour: bool = True, show_context: bool = True) -> None:
        """Initialise the formatter.

        Args:
            utc: Render timestamps in UTC.
            colour: Emit ANSI colour. The caller decides - the formatter cannot
                know whether its handler's stream is a terminal.
            show_context: Append bound context and structured fields.
        """
        super().__init__()
        self._colour = colour
        self._show_context = show_context
        self.converter = time.gmtime if utc else time.localtime

    def format(self, record: logging.LogRecord) -> str:
        """Render a record as a terminal line.

        Args:
            record: The record to render.

        Returns:
            The formatted line, with the traceback appended when present.
        """
        timestamp = f"{self.formatTime(record, '%H:%M:%S')}.{int(record.msecs):03d}"
        level = record.levelname.ljust(self._LEVEL_WIDTH)
        logger_name = record.name.removeprefix("aqrp.").ljust(self._LOGGER_WIDTH)

        if self._colour:
            colour = _LEVEL_COLOURS.get(record.levelno, "")
            level = f"{colour}{level}{_RESET}"
            timestamp = f"{_DIM}{timestamp}{_RESET}"
            logger_name = f"{_DIM}{logger_name}{_RESET}"

        line = f"{timestamp} {level} {logger_name} {record.getMessage()}"

        if self._show_context:
            fields = self._render_fields({**current_context(), **record_extras(record)})
            if fields:
                line += f"  {_DIM}{fields}{_RESET}" if self._colour else f"  {fields}"

        if record.exc_info is not None:
            line += "\n" + self.formatException(record.exc_info)
        if record.stack_info:
            line += "\n" + self.formatStack(record.stack_info)
        return line

    @staticmethod
    def _render_fields(fields: Mapping[str, Any]) -> str:
        """Render structured fields as ``key=value`` pairs.

        Args:
            fields: The fields to render.

        Returns:
            Space-separated pairs in sorted key order, so the same record
            always renders identically and the eye can find a key by position.
        """
        return " ".join(f"{key}={value!r}" for key, value in sorted(fields.items()))
