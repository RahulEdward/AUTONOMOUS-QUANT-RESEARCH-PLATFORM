"""The platform error taxonomy.

Every exception raised deliberately by AQRP derives from :class:`PlatformError`.
That single rule buys three properties the platform depends on:

* **Catchability** - an operator-facing boundary (CLI, API, agent loop) can
  distinguish "the platform said no" from "the platform is broken" with one
  ``except`` clause, and only the latter needs a stack trace in the report.
* **Structured context** - errors carry a machine-readable ``context`` mapping
  instead of formatting values into the message string. Research runs are
  analysed after the fact from JSON logs; grep-able prose is not enough.
* **Stable codes** - each error class has a ``code`` used in logs, API payloads
  and the knowledge base. Codes are derived automatically from the class name
  so they cannot drift from the taxonomy.

Design notes:

* No error class here formats a remediation hint into the message. Remediation
  belongs to the layer that has the context to suggest it (typically the CLI).
* Exceptions never carry live resources (open files, sessions). They are values.
"""

from __future__ import annotations

import re
from typing import Any, ClassVar

__all__ = [
    "ArchitectureError",
    "ConfigurationError",
    "ContainerError",
    "DataIntegrityError",
    "DatabaseError",
    "DependencyResolutionError",
    "DuplicateRegistrationError",
    "LifecycleError",
    "MigrationError",
    "NotFoundError",
    "OperationTimeoutError",
    "PlatformError",
    "PluginError",
    "ReproducibilityError",
    "SerializationError",
    "TransactionError",
    "UnsupportedOperationError",
    "ValidationError",
]

_CAMEL_BOUNDARY = re.compile(r"(?<!^)(?=[A-Z])")


def _derive_code(class_name: str) -> str:
    """Derive a stable error code from a class name.

    ``DependencyResolutionError`` becomes ``DEPENDENCY_RESOLUTION``. The
    trailing ``Error`` is dropped because every member of the taxonomy has it,
    so it carries no information.

    Args:
        class_name: The ``__name__`` of the exception class.

    Returns:
        The screaming-snake-case error code.
    """
    stem = class_name.removesuffix("Error") or class_name
    return _CAMEL_BOUNDARY.sub("_", stem).upper()


class PlatformError(Exception):
    """Base class for every error deliberately raised by AQRP.

    Attributes:
        code: Stable, machine-readable identifier for the error class. Derived
            from the class name at subclass-creation time unless a subclass
            sets it explicitly (which is only done to preserve a code across a
            class rename).
        message: The human-readable summary, without interpolated context.
        context: Structured key/value detail. Values must be JSON-serialisable
            so the error can be logged, stored and transported unchanged.

    Example:
        >>> err = ConfigurationError("unknown profile", context={"profile": "prd"})
        >>> err.code
        'CONFIGURATION'
        >>> err.to_dict()["context"]
        {'profile': 'prd'}
    """

    code: ClassVar[str] = "PLATFORM"

    def __init__(
        self,
        message: str,
        *,
        context: dict[str, Any] | None = None,
        cause: BaseException | None = None,
    ) -> None:
        """Initialise the error.

        Args:
            message: Human-readable summary of what failed.
            context: Structured detail describing *where* and *with what*.
            cause: The originating exception, when this error wraps a lower
                level failure. Setting it here is equivalent to ``raise ...
                from cause`` and additionally records the cause in
                :meth:`to_dict`, which matters for JSON-only log sinks.
        """
        super().__init__(message)
        self.message = message
        self.context: dict[str, Any] = dict(context or {})
        if cause is not None:
            self.__cause__ = cause

    def __init_subclass__(cls, **kwargs: Any) -> None:
        """Assign a derived error code to every subclass that does not set one."""
        super().__init_subclass__(**kwargs)
        if "code" not in cls.__dict__:
            cls.code = _derive_code(cls.__name__)

    def __str__(self) -> str:
        """Render the error as ``message (key=value, ...)``."""
        if not self.context:
            return self.message
        rendered = ", ".join(f"{key}={value!r}" for key, value in sorted(self.context.items()))
        return f"{self.message} ({rendered})"

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging and test output."""
        return f"{type(self).__name__}(message={self.message!r}, context={self.context!r})"

    def with_context(self, **values: Any) -> PlatformError:
        """Return a copy of this error with additional context merged in.

        Errors propagate upward through layers that each know a little more
        about the operation in flight. Rather than re-raising a new exception
        and losing the original type, a layer enriches the error it caught.

        Args:
            **values: Additional context entries; existing keys are overwritten.

        Returns:
            A new error of the same class carrying the merged context. The
            original is left untouched so it stays safe to share.
        """
        merged = {**self.context, **values}
        enriched = type(self)(self.message, context=merged)
        enriched.__cause__ = self.__cause__
        return enriched

    def to_dict(self) -> dict[str, Any]:
        """Return the JSON-serialisable representation used by logs and APIs.

        Returns:
            A mapping with ``error`` (class name), ``code``, ``message``,
            ``context`` and - when present - ``cause``.
        """
        payload: dict[str, Any] = {
            "error": type(self).__name__,
            "code": self.code,
            "message": self.message,
            "context": dict(self.context),
        }
        if self.__cause__ is not None:
            payload["cause"] = f"{type(self.__cause__).__name__}: {self.__cause__}"
        return payload


class ConfigurationError(PlatformError):
    """Configuration could not be located, parsed, merged or validated."""


class ValidationError(PlatformError):
    """A value violated a domain invariant or an explicit precondition.

    Distinct from :class:`ConfigurationError`: this is about data flowing
    through the platform at runtime, not about how the platform was set up.
    """


class NotFoundError(PlatformError):
    """A requested entity does not exist in the queried collection or store."""


class DuplicateRegistrationError(PlatformError):
    """A key was registered twice in a registry that requires uniqueness."""


class ContainerError(PlatformError):
    """The dependency-injection container was used incorrectly."""


class DependencyResolutionError(ContainerError):
    """A dependency could not be resolved: unregistered, cyclic or ambiguous."""


class LifecycleError(PlatformError):
    """A component was started, stopped or used in an invalid state."""


class PluginError(PlatformError):
    """A plugin failed to load, declared an invalid contract or errored on setup."""


class DataIntegrityError(PlatformError):
    """Stored or incoming data violated an integrity guarantee.

    Examples: a bar series that is not monotonically ordered in time, a
    checksum mismatch on a dataset partition, a gap in a supposedly continuous
    series. These are never recoverable by retrying.
    """


class SerializationError(PlatformError):
    """A value could not be serialised to, or restored from, its wire format."""


class DatabaseError(PlatformError):
    """A database operation failed.

    Covers connection, statement and pool failures. The driver's own exception
    is always attached as ``__cause__`` and its details are copied into
    ``context``, because a driver exception crossing a layer boundary would
    make every caller import the driver to handle it - the exact coupling the
    ports layer exists to prevent.

    Whether a failure is worth retrying is not encoded in the type: it is a
    property of the underlying condition, and
    :func:`aqrp.database.retry.is_transient` is the single place that decides.
    """


class TransactionError(DatabaseError):
    """A transaction was used incorrectly, or could not be committed.

    Raised for a commit on a unit of work that was already rolled back, a
    nested transaction on a backend without savepoints, and a deadlock the
    backend resolved by choosing this transaction as the victim.
    """


class MigrationError(DatabaseError):
    """A schema migration could not be applied, or the schema is unusable.

    Also raised when the stored schema version is *newer* than the code
    understands. Running old code against a migrated database is how silent
    data corruption starts, so it is refused rather than attempted.
    """


class OperationTimeoutError(PlatformError):
    """An operation exceeded its allotted wall-clock budget.

    Named to avoid shadowing the builtin :class:`TimeoutError` while keeping
    the taxonomy uniform.
    """


class UnsupportedOperationError(PlatformError):
    """The requested operation is not supported by this implementation.

    Used by adapters that implement a port only partially by design - for
    instance a read-only market-data repository rejecting a write.
    """


class ReproducibilityError(PlatformError):
    """A reproducibility guarantee was violated.

    Raised when a re-run of a recorded experiment cannot be reconstructed:
    missing seed, mutated dataset fingerprint, or a code version that no longer
    matches the recorded one.
    """


class ArchitectureError(PlatformError):
    """The codebase violated its own structural contract.

    Raised by the architecture checker rather than by production code paths;
    it is part of the taxonomy so tooling errors are reported in the same shape
    as runtime errors.
    """
