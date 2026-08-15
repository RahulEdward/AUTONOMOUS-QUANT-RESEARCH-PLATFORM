"""Log levels, including the platform's ``TRACE`` level.

The standard library stops at ``DEBUG``. A research platform needs one level
below it, because there is a real category of output that is too voluminous for
``DEBUG`` and still worth capturing occasionally: per-bar decisions, per-trial
parameter sets, per-fill order state. Emitting those at ``DEBUG`` makes ``DEBUG``
unusable for everything else; omitting them makes a subtle bug undiagnosable.

``TRACE`` is registered at level 5 - below ``DEBUG`` (10) and above ``NOTSET``
(0) - which is the conventional numeric slot and leaves room either side.

Registration is idempotent and happens on import, so ``logging.getLevelName(5)``
answers ``"TRACE"`` anywhere in the process, including inside third-party code
that formats a record the platform produced.
"""

from __future__ import annotations

import logging
from typing import Any, Final

from aqrp.core.errors import ValidationError

__all__ = ["LEVEL_NAMES", "TRACE", "level_from_name", "trace"]

#: Numeric value of the platform's ``TRACE`` level.
TRACE: Final[int] = 5

#: Name the level is registered under.
TRACE_NAME: Final[str] = "TRACE"

#: Every level the platform accepts in configuration, lowest first. Ordered so
#: that a diagnostic can render them in severity order without re-sorting.
LEVEL_NAMES: Final[tuple[str, ...]] = (
    "TRACE",
    "DEBUG",
    "INFO",
    "WARNING",
    "ERROR",
    "CRITICAL",
)

_LEVELS: Final[dict[str, int]] = {
    "TRACE": TRACE,
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
    "CRITICAL": logging.CRITICAL,
}


def _register() -> None:
    """Register ``TRACE`` with the logging module.

    Idempotent: re-registering the same name at the same value is a no-op, so
    a module reload or a second import cannot corrupt the level table.
    """
    if logging.getLevelName(TRACE) != TRACE_NAME:
        logging.addLevelName(TRACE, TRACE_NAME)


_register()


def trace(logger: logging.Logger, message: str, *args: Any, **kwargs: Any) -> None:
    """Emit a record at ``TRACE``.

    A free function rather than a method patched onto :class:`logging.Logger`.
    Monkey-patching the standard library's class would affect every logger in
    the process, including those belonging to libraries that never asked for a
    ``TRACE`` level - and would silently conflict with any other package that
    did the same thing.

    Args:
        logger: The logger to emit through.
        message: The log message, with ``%``-style placeholders.
        *args: Interpolation arguments.
        **kwargs: Passed through to :meth:`logging.Logger.log`; ``extra`` is
            the one that matters.

    Example:
        >>> import logging
        >>> logger = logging.getLogger("aqrp.example")
        >>> trace(logger, "evaluated candidate", extra={"trial": 4})
    """
    if logger.isEnabledFor(TRACE):
        logger.log(TRACE, message, *args, **kwargs)


def level_from_name(name: str) -> int:
    """Resolve a level name to its numeric value.

    Args:
        name: A level name; matched case-insensitively.

    Returns:
        The numeric level.

    Raises:
        ValidationError: If the name is not one of the six the platform
            accepts. Falling back to a default would silently change how much a
            deployment records, which is exactly the kind of quiet
            misconfiguration the platform refuses.

    Example:
        >>> level_from_name("trace") == TRACE
        True
        >>> level_from_name("WARNING") == logging.WARNING
        True
    """
    resolved = _LEVELS.get(name.strip().upper())
    if resolved is None:
        message = "unknown log level"
        raise ValidationError(message, context={"level": name, "valid": list(LEVEL_NAMES)})
    return resolved
