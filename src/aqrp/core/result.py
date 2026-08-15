"""A ``Result`` type for expected, recoverable failure.

Exceptions model *exceptional* conditions. Large parts of a research platform
deal with failure that is entirely expected: a data vendor has a gap, a fit
does not converge, a candidate strategy is rejected by a validation gate. When
tens of thousands of such outcomes are produced per run, exceptions are the
wrong tool - they are expensive, they unwind context that the caller wanted,
and they invite blanket ``except`` handlers.

:class:`Ok` / :class:`Err` make that failure a value: it is returned, collected,
counted and reported. The rule the platform follows:

* **Return a Result** when the caller is expected to handle failure as part of
  normal operation (per-candidate, per-symbol, per-fold outcomes).
* **Raise a PlatformError** when the failure invalidates the operation itself
  (misconfiguration, corrupt dataset, broken invariant).

Example:
    >>> def parse_ratio(text: str) -> Result[float, str]:
    ...     try:
    ...         return Ok(float(text))
    ...     except ValueError:
    ...         return Err(f"not a number: {text!r}")
    >>> parse_ratio("1.5").map(lambda v: v * 2).unwrap()
    3.0
    >>> parse_ratio("abc").unwrap_or(0.0)
    0.0
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, NoReturn, TypeGuard

from aqrp.core.errors import PlatformError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

__all__ = ["Err", "Ok", "Result", "UnwrapError", "collect", "is_ok", "partition"]


class UnwrapError(PlatformError):
    """Raised when :meth:`Ok.unwrap` is called on an :class:`Err` (or vice versa)."""


@dataclass(frozen=True, slots=True)
class Ok[T]:
    """A successful outcome carrying a value."""

    value: T

    def is_ok(self) -> bool:
        """Return ``True``. Present so callers can branch without ``isinstance``."""
        return True

    def is_err(self) -> bool:
        """Return ``False``."""
        return False

    def unwrap(self) -> T:
        """Return the contained value.

        Returns:
            The wrapped value.
        """
        return self.value

    def unwrap_or(self, default: T) -> T:  # noqa: ARG002 - symmetry with Err.unwrap_or
        """Return the contained value, ignoring ``default``.

        Args:
            default: Unused; accepted so both variants share one signature.

        Returns:
            The wrapped value.
        """
        return self.value

    def unwrap_err(self) -> NoReturn:
        """Raise :class:`UnwrapError`: a success has no error to unwrap.

        Raises:
            UnwrapError: Always.
        """
        message = "unwrap_err() called on an Ok result"
        raise UnwrapError(message, context={"value": repr(self.value)})

    def map[U](self, func: Callable[[T], U]) -> Result[U, Any]:
        """Apply ``func`` to the contained value.

        Args:
            func: Transformation applied to the success value.

        Returns:
            ``Ok(func(value))``.
        """
        return Ok(func(self.value))

    def map_err(self, func: Callable[[Any], Any]) -> Result[T, Any]:  # noqa: ARG002
        """Return ``self`` unchanged; there is no error to map.

        Args:
            func: Unused; accepted for signature symmetry with :class:`Err`.

        Returns:
            This result.
        """
        return self

    def and_then[U, F](self, func: Callable[[T], Result[U, F]]) -> Result[U, F]:
        """Chain another fallible step onto a success.

        Args:
            func: Step receiving the success value and returning a Result.

        Returns:
            Whatever ``func`` returns.
        """
        return func(self.value)


@dataclass(frozen=True, slots=True)
class Err[E]:
    """A failed outcome carrying a description of the failure.

    ``E`` is deliberately unconstrained: a string is enough for a log line, a
    :class:`~aqrp.core.errors.PlatformError` carries structured context, and a
    domain-specific rejection reason carries the most information of all.
    """

    error: E

    def is_ok(self) -> bool:
        """Return ``False``."""
        return False

    def is_err(self) -> bool:
        """Return ``True``."""
        return True

    def unwrap(self) -> NoReturn:
        """Raise :class:`UnwrapError` carrying the failure.

        Raises:
            UnwrapError: Always. The original error is attached as context, and
                as ``__cause__`` when it is itself an exception.
        """
        message = "unwrap() called on an Err result"
        cause = self.error if isinstance(self.error, BaseException) else None
        raise UnwrapError(message, context={"error": repr(self.error)}, cause=cause)

    def unwrap_or[T](self, default: T) -> T:
        """Return ``default``.

        Args:
            default: Value substituted for the missing success value.

        Returns:
            ``default``.
        """
        return default

    def unwrap_err(self) -> E:
        """Return the contained error.

        Returns:
            The wrapped error value.
        """
        return self.error

    def map(self, func: Callable[[Any], Any]) -> Result[Any, E]:  # noqa: ARG002
        """Return ``self`` unchanged; there is no value to map.

        Args:
            func: Unused; accepted for signature symmetry with :class:`Ok`.

        Returns:
            This result.
        """
        return self

    def map_err[F](self, func: Callable[[E], F]) -> Result[Any, F]:
        """Apply ``func`` to the contained error.

        Args:
            func: Transformation applied to the error value, typically to add
                context as the failure crosses a layer boundary.

        Returns:
            ``Err(func(error))``.
        """
        return Err(func(self.error))

    def and_then(self, func: Callable[[Any], Any]) -> Result[Any, E]:  # noqa: ARG002
        """Short-circuit: return ``self`` without invoking ``func``.

        Args:
            func: Unused; the chain stops at the first failure.

        Returns:
            This result.
        """
        return self


type Result[T, E] = Ok[T] | Err[E]
"""The sum type callers annotate with.

``Result[float, str]`` reads as "a float, or an explanation of why there is not
one". Declared with PEP 695 syntax so the alias is lazily evaluated and can
reference the variants defined above it.
"""


def is_ok[T, E](result: Result[T, E]) -> TypeGuard[Ok[T]]:
    """Narrow a result to :class:`Ok` for static analysis.

    Args:
        result: The result to inspect.

    Returns:
        ``True`` when ``result`` is an :class:`Ok`, narrowing its type.
    """
    return isinstance(result, Ok)


def collect[T, E](results: Iterable[Result[T, E]]) -> Result[list[T], E]:
    """Turn a sequence of results into a result of a sequence, failing fast.

    Args:
        results: Results to combine, consumed lazily.

    Returns:
        ``Ok`` with every success value in order, or the first ``Err``
        encountered. Iteration stops at that first failure, so the remaining
        (potentially expensive) results are never computed.
    """
    values: list[T] = []
    for result in results:
        if isinstance(result, Err):
            return result
        values.append(result.value)
    return Ok(values)


def partition[T, E](results: Iterable[Result[T, E]]) -> tuple[list[T], list[E]]:
    """Split results into successes and failures without short-circuiting.

    This is the counterpart of :func:`collect` for batch research work, where
    the point is to process everything and report the failure rate rather than
    abort on the first bad candidate.

    Args:
        results: Results to split.

    Returns:
        A ``(successes, failures)`` pair preserving input order within each list.
    """
    successes: list[T] = []
    failures: list[E] = []
    for result in results:
        if isinstance(result, Ok):
            successes.append(result.value)
        else:
            failures.append(result.error)
    return successes, failures
