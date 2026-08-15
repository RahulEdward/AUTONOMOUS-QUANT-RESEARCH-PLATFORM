"""Retry policy for transient database failures.

Some database failures are worth retrying and most are not. A locked SQLite
database, a dropped TCP connection, a PostgreSQL deadlock victim - all of these
succeed on a second attempt. A constraint violation, a syntax error or a
missing table will fail identically forever, and retrying them turns a clear
error into a slow, confusing one.

:func:`is_transient` is the single place that decision is made. Everything else
- the engine, the unit of work, the repositories - asks it rather than
inspecting driver exceptions itself, so the classification cannot drift between
call sites.

**Jittered backoff.** Delays grow geometrically and carry random jitter. Without
jitter, several workers that collide once collide again on every subsequent
attempt, in lockstep, which is how a brief lock contention becomes a sustained
stall. The jitter is drawn from :mod:`random`, not from the platform's seeded
generators: retry timing must never influence a reproducible result, and
binding it to the run seed would make it look as though it could.
"""

from __future__ import annotations

import random
import sqlite3
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from aqrp.core.errors import DatabaseError, ValidationError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

__all__ = ["RetryPolicy", "is_transient", "retry_call"]


#: Substrings that identify a retryable condition in a driver's message. Matched
#: on text because the two supported drivers expose these conditions through
#: different exception hierarchies, and normalising on the message is honest
#: about the fact that there is no portable error code.
_TRANSIENT_MARKERS: Final[tuple[str, ...]] = (
    "database is locked",
    "database table is locked",
    "deadlock detected",
    "could not serialize access",
    "connection reset",
    "connection refused",
    "server closed the connection",
    "terminating connection",
    "too many clients",
    "cannot start a transaction within a transaction",
)

#: Conditions that are never transient, checked first. A constraint violation
#: retried is a constraint violation reported N times later than it should have
#: been, with the original stack lost.
_PERMANENT_MARKERS: Final[tuple[str, ...]] = (
    "unique constraint",
    "foreign key constraint",
    "check constraint",
    "not null constraint",
    "syntax error",
    "no such table",
    "no such column",
    "readonly database",
    "attempt to write a readonly database",
)


def is_transient(error: BaseException) -> bool:
    """Return whether a failure is worth retrying.

    Args:
        error: The exception raised by a driver, or a
            :class:`~aqrp.core.errors.DatabaseError` wrapping one.

    Returns:
        ``True`` when a further attempt could plausibly succeed.

    The permanent list is consulted first: SQLite reports a unique-constraint
    violation as :class:`sqlite3.IntegrityError`, whose message can contain the
    word "locked" in unrelated contexts, and getting the precedence backwards
    would retry a violation forever.

    Example:
        >>> is_transient(sqlite3.OperationalError("database is locked"))
        True
        >>> is_transient(sqlite3.IntegrityError("UNIQUE constraint failed: x.y"))
        False
        >>> is_transient(ValueError("not a database error"))
        False
    """
    # A wrapped driver error is classified by what it wrapped, not by the
    # wrapper: the engine wraps everything in DatabaseError, so classifying the
    # wrapper would make every failure look alike.
    candidate = error.__cause__ if isinstance(error, DatabaseError) and error.__cause__ else error

    text = str(candidate).lower()
    if any(marker in text for marker in _PERMANENT_MARKERS):
        return False
    if isinstance(candidate, (sqlite3.IntegrityError, sqlite3.ProgrammingError)):
        return False
    if any(marker in text for marker in _TRANSIENT_MARKERS):
        return True
    return isinstance(candidate, sqlite3.OperationalError)


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """How many times to retry, and how long to wait between attempts.

    Attributes:
        attempts: Total attempts, including the first. ``1`` disables retrying.
        base_delay: Delay before the second attempt, in seconds.
        max_delay: Ceiling on any single delay, so a long attempt chain cannot
            end up sleeping for minutes.
        multiplier: Growth factor between attempts.
        jitter: Fraction of each delay drawn at random, in ``[0, 1]``.

    Example:
        >>> policy = RetryPolicy(attempts=4, base_delay=0.01)
        >>> len(list(policy.delays()))
        3
        >>> RetryPolicy(attempts=1).delays()
        []
    """

    attempts: int = 3
    base_delay: float = 0.05
    max_delay: float = 2.0
    multiplier: float = 2.0
    jitter: float = 0.25

    def __post_init__(self) -> None:
        """Validate the policy.

        Raises:
            ValidationError: If any field is outside its permitted range. A
                policy of zero attempts would silently perform no work at all.
        """
        if self.attempts < 1:
            message = "a retry policy must allow at least one attempt"
            raise ValidationError(message, context={"attempts": self.attempts})
        if self.base_delay < 0 or self.max_delay < 0:
            message = "retry delays must not be negative"
            raise ValidationError(
                message, context={"base_delay": self.base_delay, "max_delay": self.max_delay}
            )
        if self.multiplier < 1.0:
            message = "retry multiplier must be at least 1.0"
            raise ValidationError(message, context={"multiplier": self.multiplier})
        if not 0.0 <= self.jitter <= 1.0:
            message = "retry jitter must be a fraction between 0 and 1"
            raise ValidationError(message, context={"jitter": self.jitter})

    @property
    def enabled(self) -> bool:
        """Return whether this policy retries at all."""
        return self.attempts > 1

    def delays(self) -> list[float]:
        """Return the delay before each retry.

        Returns:
            One delay per retry - so ``attempts - 1`` entries, since the first
            attempt is not preceded by a wait.
        """
        return list(self._iter_delays())

    def _iter_delays(self) -> Iterator[float]:
        """Yield jittered, capped delays.

        Yields:
            Seconds to wait before each successive retry.
        """
        delay = self.base_delay
        for _ in range(self.attempts - 1):
            capped = min(delay, self.max_delay)
            # `random` rather than the platform's seeded generators: retry
            # timing must not be reproducible, because if it were, a caller
            # could come to depend on it.
            spread = capped * self.jitter * random.random()  # noqa: S311 - not cryptographic
            yield max(0.0, capped - (capped * self.jitter / 2) + spread)
            delay *= self.multiplier


#: The policy used when a caller does not supply one.
DEFAULT_POLICY: Final[RetryPolicy] = RetryPolicy()


def retry_call[T](
    operation: Callable[[], T],
    *,
    policy: RetryPolicy = DEFAULT_POLICY,
    description: str = "database operation",
    on_retry: Callable[[int, float, BaseException], None] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    """Call ``operation``, retrying transient failures.

    Args:
        operation: The zero-argument callable to attempt. It must be safe to
            run more than once - which is why this wraps whole statements and
            whole transactions, never a half-applied sequence of writes.
        policy: How many attempts and how long to wait.
        description: Included in the error context for diagnosis.
        on_retry: Called with ``(attempt, delay, error)`` before each wait, so
            the engine can log the retry without this module importing logging.
        sleep: Injected so tests can run the full backoff schedule instantly.

    Returns:
        Whatever ``operation`` returned.

    Raises:
        DatabaseError: If every attempt failed with a transient error. The last
            failure is attached as ``__cause__``, and the context records how
            many attempts were made - "it failed once" and "it failed five
            times over two seconds" call for different responses.
        BaseException: Immediately, unchanged, if the failure was not
            transient. Retrying a constraint violation only delays the report.

    Example:
        >>> calls = []
        >>> def flaky():
        ...     calls.append(1)
        ...     if len(calls) < 3:
        ...         raise sqlite3.OperationalError("database is locked")
        ...     return "done"
        >>> retry_call(flaky, policy=RetryPolicy(attempts=5, base_delay=0.0), sleep=lambda _: None)
        'done'
    """
    delays = policy.delays()
    last: BaseException | None = None

    for attempt in range(policy.attempts):
        try:
            return operation()
        except Exception as error:
            if not is_transient(error):
                raise
            last = error
            if attempt >= len(delays):
                break
            delay = delays[attempt]
            if on_retry is not None:
                on_retry(attempt + 1, delay, error)
            sleep(delay)

    message = "database operation failed after retrying"
    raise DatabaseError(
        message,
        context={"operation": description, "attempts": policy.attempts},
    ) from last


def describe_error(error: BaseException) -> dict[str, Any]:
    """Summarise a driver exception for an error context.

    Args:
        error: The exception.

    Returns:
        A small mapping naming the exception type, its message and whether the
        condition is retryable. Used when wrapping a driver error, so the
        caller can act on it without importing the driver.

    Example:
        >>> summary = describe_error(sqlite3.OperationalError("database is locked"))
        >>> summary["transient"]
        True
    """
    return {
        "driver_error": type(error).__name__,
        "driver_message": str(error),
        "transient": is_transient(error),
    }
