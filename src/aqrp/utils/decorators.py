"""Cross-cutting function decorators.

Only decorators with platform-wide semantics live here. A decorator that
encodes a policy specific to one subsystem belongs to that subsystem, because
policies that look alike are usually not.

Note that none of these decorators log. Logging lives in
:mod:`aqrp.observability`, which sits above this layer; decorators that need to
report take an explicit callback instead. That keeps the utility layer free of
platform services and therefore usable from anywhere.
"""

from __future__ import annotations

import functools
import time
import warnings
from typing import TYPE_CHECKING, ParamSpec, TypeVar

from aqrp.core.errors import ValidationError

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ["deprecated", "retry", "timed"]

_P = ParamSpec("_P")
_R = TypeVar("_R")


def _validate_retry_policy(
    *,
    attempts: int,
    delay: float,
    backoff: float,
    max_delay: float,
) -> None:
    """Reject a retry policy that cannot behave sensibly.

    Args:
        attempts: Total number of attempts, including the first.
        delay: Seconds before the second attempt.
        backoff: Delay multiplier applied after each failure.
        max_delay: Ceiling on the delay.

    Raises:
        ValidationError: If any parameter is out of range.
    """
    if attempts < 1:
        message = "attempts must be at least 1"
        raise ValidationError(message, context={"attempts": attempts})
    if delay < 0 or max_delay < 0:
        message = "delays must be non-negative"
        raise ValidationError(message, context={"delay": delay, "max_delay": max_delay})
    if backoff < 1:
        message = "backoff must be at least 1 to avoid shrinking delays"
        raise ValidationError(message, context={"backoff": backoff})


def retry(
    *,
    attempts: int = 3,
    delay: float = 0.5,
    backoff: float = 2.0,
    max_delay: float = 30.0,
    retry_on: tuple[type[Exception], ...] = (OSError,),
    on_retry: Callable[[int, Exception, float], None] | None = None,
) -> Callable[[Callable[_P, _R]], Callable[_P, _R]]:
    """Retry a call on transient failure with exponential backoff.

    The default ``retry_on`` is deliberately narrow. Retrying is only correct
    for failures that are *transient and idempotent*; retrying a
    ``ValidationError`` just runs the same wrong computation three times, and
    retrying a non-idempotent write can duplicate it. Callers must widen the
    tuple consciously.

    Args:
        attempts: Total number of attempts, including the first.
        delay: Seconds to wait before the second attempt.
        backoff: Multiplier applied to the delay after each failure.
        max_delay: Ceiling on the delay, so a long retry chain cannot stall a
            research run for minutes.
        retry_on: Exception types considered transient.
        on_retry: Called as ``(attempt, exception, next_delay)`` before each
            wait. This is how a caller with a logger attached reports retries
            without this module knowing what a logger is.

    Returns:
        A decorator applying the retry policy.

    Raises:
        ValidationError: If the policy parameters are not sensible. Validated
            at decoration time - that is, at import - so a bad policy fails the
            build rather than the first production incident.

    Example:
        >>> calls = []
        >>> @retry(attempts=3, delay=0, retry_on=(ValueError,))
        ... def flaky() -> str:
        ...     calls.append(1)
        ...     if len(calls) < 3:
        ...         raise ValueError("not yet")
        ...     return "ok"
        >>> flaky()
        'ok'
        >>> len(calls)
        3
    """
    _validate_retry_policy(attempts=attempts, delay=delay, backoff=backoff, max_delay=max_delay)

    def decorator(func: Callable[_P, _R]) -> Callable[_P, _R]:
        @functools.wraps(func)
        def wrapper(*args: _P.args, **kwargs: _P.kwargs) -> _R:
            current_delay = delay
            for attempt in range(1, attempts + 1):
                try:
                    return func(*args, **kwargs)
                except retry_on as exc:
                    if attempt == attempts:
                        raise
                    if on_retry is not None:
                        on_retry(attempt, exc, current_delay)
                    if current_delay > 0:
                        time.sleep(current_delay)
                    current_delay = min(current_delay * backoff, max_delay)
            # Unreachable: the final attempt either returns or re-raises.
            message = "retry loop exited without a result"
            raise AssertionError(message)

        return wrapper

    return decorator


def timed(
    sink: Callable[[str, float], None],
    *,
    label: str | None = None,
) -> Callable[[Callable[_P, _R]], Callable[_P, _R]]:
    """Measure a function's wall-clock duration and report it.

    Uses :func:`time.perf_counter`, which is monotonic and has the highest
    resolution the platform offers - the wall clock would be affected by NTP
    steps and can produce negative durations.

    Args:
        sink: Called as ``(label, seconds)`` after every call, including calls
            that raise. The measurement of a failed call is often the
            interesting one, so it is not skipped.
        label: Name reported to the sink; defaults to the qualified function
            name.

    Returns:
        A decorator applying the measurement.
    """

    def decorator(func: Callable[_P, _R]) -> Callable[_P, _R]:
        measurement_label = label or f"{func.__module__}.{func.__qualname__}"

        @functools.wraps(func)
        def wrapper(*args: _P.args, **kwargs: _P.kwargs) -> _R:
            started = time.perf_counter()
            try:
                return func(*args, **kwargs)
            finally:
                sink(measurement_label, time.perf_counter() - started)

        return wrapper

    return decorator


def deprecated(
    *,
    since: str,
    removed_in: str,
    replacement: str | None = None,
) -> Callable[[Callable[_P, _R]], Callable[_P, _R]]:
    """Mark a callable as deprecated.

    Both ``since`` and ``removed_in`` are mandatory. A deprecation without a
    removal version is not a deprecation, it is a permanent apology, and it
    accumulates until nobody dares delete anything.

    Args:
        since: Version in which the deprecation was announced.
        removed_in: Version in which the callable will be deleted.
        replacement: What to use instead, named precisely enough to act on.

    Returns:
        A decorator that emits a :class:`DeprecationWarning` on each call and
        records the deprecation in the callable's docstring, so the notice also
        reaches generated API documentation.
    """

    def decorator(func: Callable[_P, _R]) -> Callable[_P, _R]:
        target = f" Use {replacement} instead." if replacement else ""
        notice = (
            f"{func.__qualname__} is deprecated since {since} "
            f"and will be removed in {removed_in}.{target}"
        )

        @functools.wraps(func)
        def wrapper(*args: _P.args, **kwargs: _P.kwargs) -> _R:
            warnings.warn(notice, DeprecationWarning, stacklevel=2)
            return func(*args, **kwargs)

        wrapper.__doc__ = f"{func.__doc__ or ''}\n\n.. deprecated:: {since}\n   {notice}\n"
        return wrapper

    return decorator
