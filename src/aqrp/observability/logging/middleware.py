"""Logging middleware.

Middleware in the sense that matters here: a wrapper that surrounds a unit of
work and makes it *observable* without the work itself containing any logging
code. An optimiser trial, a repository call, a CLI command - each one wants the
same four things recorded (started, finished, how long, what failed), and each
one would otherwise grow the same eight lines of boilerplate, drifting apart in
field names as they are copied.

The pattern this module encodes:

* one record when work starts, at ``DEBUG`` - noise most of the time, essential
  when a run hangs and the last "started" without a matching "finished" is the
  only evidence of where;
* one record when it finishes, at ``INFO``, carrying the duration;
* one record when it raises, at ``ERROR``, with the exception attached and the
  duration up to the failure - a failure's timing is as diagnostic as a
  success's;
* the exception re-raised unchanged. Middleware that swallows what it observed
  is a bug generator, and one that wraps the exception destroys the caller's
  ``except`` clauses.

Every record carries the ambient context from
:mod:`aqrp.observability.logging.context`, plus an operation-scoped correlation
identifier, so the four records above can be joined into one timeline.
"""

from __future__ import annotations

import contextlib
import functools
import logging
import time
from typing import TYPE_CHECKING, Any, ParamSpec, TypeVar

from aqrp.observability.logging.context import bind_context, new_correlation_id
from aqrp.observability.logging.levels import TRACE

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

    from aqrp.observability.logging.resources import ResourceSampler

__all__ = ["LoggingMiddleware", "log_calls", "logged_operation"]

_P = ParamSpec("_P")
_R = TypeVar("_R")

#: Field the measured duration is published under. One spelling, so a query can
#: aggregate durations across every operation in the platform.
DURATION_FIELD = "duration_ms"

#: Field the operation name is published under.
OPERATION_FIELD = "operation"

#: Field the outcome is published under: ``started``, ``ok`` or ``failed``.
OUTCOME_FIELD = "outcome"


class LoggingMiddleware:
    """Wraps units of work with start/finish/failure records.

    Args:
        logger: Where records are emitted. Injected rather than looked up
            internally so a caller can route an operation to the research or
            performance channel instead of the application one.
        sampler: Optional resource sampler; when supplied, the completion
            record also carries CPU and memory state.
        start_level: Level for the "started" record.
        success_level: Level for the "finished" record.
        failure_level: Level for the "failed" record.
        slow_threshold_ms: Duration above which a *successful* operation is
            promoted to ``WARNING``. A slow success is the failure mode nobody
            has an alert for; it is how a nightly sweep quietly becomes a
            weekly one.

    Example:
        >>> import logging
        >>> middleware = LoggingMiddleware(logging.getLogger("aqrp.example"))
        >>> with middleware.operation("load_bars", symbol="ES"):
        ...     total = 1 + 1
        >>> total
        2
    """

    __slots__ = (
        "_failure_level",
        "_logger",
        "_sampler",
        "_slow_threshold_ms",
        "_start_level",
        "_success_level",
    )

    def __init__(
        self,
        logger: logging.Logger,
        *,
        sampler: ResourceSampler | None = None,
        start_level: int = logging.DEBUG,
        success_level: int = logging.INFO,
        failure_level: int = logging.ERROR,
        slow_threshold_ms: float | None = None,
    ) -> None:
        """Initialise the middleware."""
        self._logger = logger
        self._sampler = sampler
        self._start_level = start_level
        self._success_level = success_level
        self._failure_level = failure_level
        self._slow_threshold_ms = slow_threshold_ms

    @property
    def logger(self) -> logging.Logger:
        """Return the logger records are emitted through."""
        return self._logger

    @contextlib.contextmanager
    def operation(
        self,
        name: str,
        *,
        correlation_id: str = "",
        **fields: Any,
    ) -> Iterator[Mapping[str, Any]]:
        """Surround a block of work with logging.

        Args:
            name: The operation's name, used as the ``operation`` field.
            correlation_id: Identifier tying this operation to work elsewhere;
                generated when omitted.
            **fields: Additional fields attached to every record and bound into
                the ambient context, so nested operations inherit them.

        Yields:
            The context bound for the operation.

        Raises:
            BaseException: Whatever the wrapped block raised, unchanged.
        """
        bindings = {OPERATION_FIELD: name, "correlation_id": correlation_id or new_correlation_id()}
        bindings.update(fields)

        with bind_context(**bindings) as scope:
            started = time.perf_counter()
            self._log(self._start_level, f"{name} started", {OUTCOME_FIELD: "started"})
            try:
                yield scope
            except BaseException as error:
                elapsed_ms = (time.perf_counter() - started) * 1000.0
                self._log(
                    self._failure_level,
                    f"{name} failed",
                    {
                        OUTCOME_FIELD: "failed",
                        DURATION_FIELD: round(elapsed_ms, 3),
                        "error_type": type(error).__name__,
                    },
                    exc_info=True,
                )
                raise
            else:
                elapsed_ms = (time.perf_counter() - started) * 1000.0
                self._log(
                    self._level_for(elapsed_ms),
                    f"{name} completed",
                    {OUTCOME_FIELD: "ok", DURATION_FIELD: round(elapsed_ms, 3)},
                )

    def wrap(self, name: str = "", **fields: Any) -> Callable[[Callable[_P, _R]], Callable[_P, _R]]:
        """Return a decorator applying :meth:`operation` to a function.

        Args:
            name: Operation name; defaults to the function's qualified name.
            **fields: Additional fields for every record.

        Returns:
            A decorator preserving the wrapped function's signature - so a
            decorated function stays type-checkable at its call sites, which a
            bare ``*args, **kwargs`` wrapper would not.

        Example:
            >>> import logging
            >>> middleware = LoggingMiddleware(logging.getLogger("aqrp.example"))
            >>> @middleware.wrap("double")
            ... def double(value: int) -> int:
            ...     return value * 2
            >>> double(21)
            42
        """

        def decorator(function: Callable[_P, _R]) -> Callable[_P, _R]:
            operation_name = name or function.__qualname__

            @functools.wraps(function)
            def wrapper(*args: _P.args, **kwargs: _P.kwargs) -> _R:
                with self.operation(operation_name, **fields):
                    return function(*args, **kwargs)

            return wrapper

        return decorator

    def _level_for(self, elapsed_ms: float) -> int:
        """Return the level a successful operation should be recorded at.

        Args:
            elapsed_ms: Measured duration in milliseconds.

        Returns:
            The configured success level, promoted to ``WARNING`` when the
            operation exceeded the slow threshold.
        """
        if self._slow_threshold_ms is not None and elapsed_ms >= self._slow_threshold_ms:
            return max(self._success_level, logging.WARNING)
        return self._success_level

    def _log(
        self,
        level: int,
        message: str,
        fields: dict[str, Any],
        *,
        exc_info: bool = False,
    ) -> None:
        """Emit one record, attaching resource fields when sampling is on.

        Args:
            level: Severity.
            message: The message.
            fields: Structured fields for ``extra``.
            exc_info: Whether to attach the active exception.
        """
        if not self._logger.isEnabledFor(level):
            return
        payload = dict(fields)
        if self._sampler is not None:
            payload.update(self._sampler.sample().as_fields())
        self._logger.log(level, message, extra=payload, exc_info=exc_info, stacklevel=3)


@contextlib.contextmanager
def logged_operation(
    logger: logging.Logger,
    name: str,
    **fields: Any,
) -> Iterator[Mapping[str, Any]]:
    """Wrap a block of work with default middleware.

    A convenience for the common case, so callers with no reason to configure
    levels or thresholds do not have to construct a
    :class:`LoggingMiddleware` first.

    Args:
        logger: Where records are emitted.
        name: The operation's name.
        **fields: Additional fields.

    Yields:
        The context bound for the operation.

    Example:
        >>> import logging
        >>> with logged_operation(logging.getLogger("aqrp.example"), "warmup"):
        ...     pass
    """
    with LoggingMiddleware(logger).operation(name, **fields) as scope:
        yield scope


def log_calls(
    logger: logging.Logger,
    *,
    level: int = TRACE,
) -> Callable[[Callable[_P, _R]], Callable[_P, _R]]:
    """Return a decorator recording each call at a single level.

    Lighter than :meth:`LoggingMiddleware.wrap`: one record per call rather than
    two, no context binding, no resource sampling. Intended for hot paths where
    the full middleware's overhead would distort what it is measuring, which is
    why it defaults to ``TRACE``.

    Args:
        logger: Where records are emitted.
        level: Severity for the call record.

    Returns:
        A signature-preserving decorator.

    Example:
        >>> import logging
        >>> @log_calls(logging.getLogger("aqrp.example"))
        ... def add(a: int, b: int) -> int:
        ...     return a + b
        >>> add(2, 3)
        5
    """

    def decorator(function: Callable[_P, _R]) -> Callable[_P, _R]:
        name = function.__qualname__

        @functools.wraps(function)
        def wrapper(*args: _P.args, **kwargs: _P.kwargs) -> _R:
            # Checked before doing any work: at TRACE this decorator is usually
            # disabled, and the disabled path must cost a single comparison.
            if not logger.isEnabledFor(level):
                return function(*args, **kwargs)
            started = time.perf_counter()
            try:
                return function(*args, **kwargs)
            finally:
                logger.log(
                    level,
                    "%s called",
                    name,
                    extra={
                        OPERATION_FIELD: name,
                        DURATION_FIELD: round((time.perf_counter() - started) * 1000.0, 3),
                    },
                    stacklevel=2,
                )

        return wrapper

    return decorator
