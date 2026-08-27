"""The stable error contract, and the translation that keeps the original.

**The problem this module solves.** Modules 001-030 raise about forty distinct
exception types, spread across twenty packages. An external application cannot
be asked to import and catch all of them: doing so would make every internal
refactor a breaking change for every consumer, which is precisely what an SDK
exists to prevent.

**What it does not do.** It does not replace those exceptions with vaguer ones.
Every :class:`SDKError` carries the original — its type name, its message, its
module and its ``context`` mapping — on :attr:`SDKError.cause`, and the original
exception itself is chained with ``raise ... from``. A caller who wants the
detail has it; a caller who wants stability catches :class:`SDKError`. Rule 12
(*errors must be explicit and typed*) and the requirement to *map underlying
module errors into stable SDK errors without losing the original error
identity/details* are the same requirement, and this is where both live.

**The code is the stable part.** :class:`SDKErrorCode` is a closed ``StrEnum``.
A consumer branching on behaviour should branch on the code, not on the class
name and never on the message text — messages are written for humans and are not
part of the contract.

**Ten kinds, because ten remedies differ.**

``CONFIGURATION`` — the client was built wrong. Fix the config; retrying will not
help.

``CONNECTION`` — a session or a terminal is not reachable. A lifecycle problem.

``REQUEST`` — the call was malformed. Fix the arguments.

``VALIDATION`` — the *inputs were well-formed and the platform refused them*.
Distinct from ``REQUEST`` because the remedy is different: the request was
legal, the data or the specification was not.

``CAPABILITY`` — the platform cannot do this here. Not a bug, not a fix: an
honest statement that a feature is unavailable in this deployment.

``NOT_FOUND`` — the named thing does not exist. Kept apart from ``REQUEST``
because "no such dataset" and "malformed dataset id" send somebody looking in
two different places.

``EXECUTION`` — the underlying module ran and failed. The one code that means
*the platform tried*.

``SERIALIZATION`` — a value could not be rendered or read back.

``TIMEOUT`` — a deadline expired. Its own code, and never folded into
``EXECUTION``, because a deadline that expired tells you nothing about whether
the work completed.

``VERSION`` — a compatibility check failed.

**Failures never become successes.** There is no error-to-empty-response path
anywhere in this package. A failed call raises; a
:class:`~aqrp.sdk.results.Response` is only ever constructed from work that
completed.
"""

from __future__ import annotations

import enum
from typing import TYPE_CHECKING, Any, Final

from aqrp.core.errors import (
    ConfigurationError as PlatformConfigurationError,
    DataIntegrityError,
    NotFoundError,
    OperationTimeoutError,
    PlatformError,
    SerializationError,
    UnsupportedOperationError,
    ValidationError,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = [
    "SDKCapabilityError",
    "SDKConfigurationError",
    "SDKConnectionError",
    "SDKError",
    "SDKErrorCode",
    "SDKExecutionError",
    "SDKNotFoundError",
    "SDKRequestError",
    "SDKSerializationError",
    "SDKTimeoutError",
    "SDKValidationError",
    "SDKVersionError",
    "translate",
]


class SDKErrorCode(enum.StrEnum):
    """The stable, machine-readable classification of an SDK failure.

    Branch on this. The exception class mirrors it one-for-one and is convenient
    for ``except`` clauses; the message is written for a human and is explicitly
    **not** part of the contract.
    """

    #: The client or session was configured wrongly.
    CONFIGURATION = "configuration"
    #: A session or an external terminal is not reachable.
    CONNECTION = "connection"
    #: The call itself was malformed.
    REQUEST = "request"
    #: The call was well-formed and the platform refused its content.
    VALIDATION = "validation"
    #: The platform cannot do this in this deployment.
    CAPABILITY = "capability"
    #: The named thing does not exist.
    NOT_FOUND = "not_found"
    #: The underlying module ran and failed.
    EXECUTION = "execution"
    #: A value could not be rendered or read back.
    SERIALIZATION = "serialization"
    #: A deadline expired. The outcome may be unknown.
    TIMEOUT = "timeout"
    #: A compatibility check failed.
    VERSION = "version"
    #: Something this build cannot classify. Recorded as itself rather than
    #: forced into the nearest familiar code.
    UNKNOWN = "unknown"


class SDKError(Exception):
    """Base class for every failure the SDK raises.

    An external application catches this and nothing else. Everything below it
    is a convenience for callers who want to be more specific.

    Args:
        message: What went wrong, for a human. **Not part of the contract.**
        code: The stable classification. Branch on this.
        context: Structured detail about the failure.
        cause: The original platform exception, when one was translated.

    Attributes:
        code: The stable classification.
        context: Structured detail, JSON-ready.
        cause: The original exception, or ``None`` when the SDK raised directly.

    Example:
        >>> err = SDKError("something failed", code=SDKErrorCode.EXECUTION)
        >>> err.code
        <SDKErrorCode.EXECUTION: 'execution'>
        >>> err.to_dict()["code"]
        'execution'
    """

    def __init__(
        self,
        message: str,
        *,
        code: SDKErrorCode = SDKErrorCode.UNKNOWN,
        context: Mapping[str, Any] | None = None,
        cause: BaseException | None = None,
    ) -> None:
        """Construct an SDK error carrying its code, context and origin."""
        super().__init__(message)
        self.code = code
        self.context: dict[str, Any] = dict(context or {})
        self.cause = cause

    @property
    def origin(self) -> dict[str, Any]:
        """Return what is known about the original platform exception.

        Returns:
            The original type name, module, message and platform ``context``
            mapping, or an empty mapping when the SDK raised directly. **This is
            the guarantee that translation loses nothing**: a caller who needs
            the internal detail reads it here, and the exception itself is also
            chained, so a traceback shows both.
        """
        if self.cause is None:
            return {}
        cause_context = getattr(self.cause, "context", None)
        return {
            "type": type(self.cause).__name__,
            "module": type(self.cause).__module__,
            "message": str(self.cause),
            "context": dict(cause_context) if isinstance(cause_context, dict) else {},
        }

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-ready mapping describing this failure.

        Returns:
            The code, the message, the context and the origin. Deterministic:
            no clock, no traceback text, no memory address, so two identical
            failures render identically and can be compared.
        """
        return {
            "error": type(self).__name__,
            "code": str(self.code),
            "message": str(self),
            "context": dict(sorted(self.context.items())),
            "origin": self.origin,
        }


class SDKConfigurationError(SDKError):
    """The client or session was configured wrongly.

    A missing profile, an unusable root, a capability requested that the
    deployment does not enable. Retrying will not help; the configuration has to
    change.
    """


class SDKConnectionError(SDKError):
    """A session or an external terminal is not reachable.

    Raised for a client used before ``open()``, a session used after ``close()``,
    and for a broker terminal that refused. A lifecycle problem rather than a
    call problem.
    """


class SDKRequestError(SDKError):
    """The call itself was malformed.

    A blank identifier, a negative page size, an argument of the wrong shape.
    Distinct from :class:`SDKValidationError`: this one means the request could
    not be understood, not that its content was refused.
    """


class SDKValidationError(SDKError):
    """The call was well-formed and the platform refused its content.

    A dataset that fails its quality rules, a strategy specification that
    violates its own contract, a portfolio order that breaches a limit. The
    platform ran and said no, which is a different event from a malformed call
    and has a different remedy.
    """


class SDKCapabilityError(SDKError):
    """The platform cannot do this in this deployment.

    A service that was not enabled, an optional dependency that is not
    installed, a broker feature the terminal does not have. Not a defect: an
    honest statement of what is unavailable, so a caller can branch rather than
    discover it through an empty result.
    """


class SDKNotFoundError(SDKError):
    """The named thing does not exist.

    Kept apart from :class:`SDKRequestError` because "no such dataset" and
    "malformed dataset identifier" send somebody looking in two different
    places.
    """


class SDKExecutionError(SDKError):
    """The underlying module ran and failed.

    The one code that means the platform genuinely attempted the work. The
    original exception is always on :attr:`SDKError.cause`, because for this
    code in particular the internal detail is the whole diagnosis.
    """


class SDKSerializationError(SDKError):
    """A value could not be rendered to, or read back from, its canonical form.

    Raised at the boundary rather than at write time, so a value that cannot be
    serialised never reaches a fingerprint or a stored document.
    """


class SDKTimeoutError(SDKError):
    """A deadline expired.

    Its own type and its own code, never folded into
    :class:`SDKExecutionError`. A deadline that expired says nothing about
    whether the work completed — and for anything that reached a broker, the
    honest answer is that the outcome is unknown.
    """


class SDKVersionError(SDKError):
    """A compatibility check failed.

    Raised by :func:`~aqrp.sdk.version.check_compatibility` and by the
    deprecation machinery. Never raised as a side effect of a normal call.
    """


#: How a platform exception maps onto an SDK error class and code. Ordered most
#: specific first: :func:`translate` walks it in order and takes the first
#: subclass match, so a ``TransactionError`` maps as a ``DatabaseError`` rather
#: than falling through to ``PlatformError``.
#:
#: A type absent from this table maps to :class:`SDKExecutionError` with code
#: ``EXECUTION`` — not to ``UNKNOWN``. An exception raised by a platform module
#: means the platform ran and failed, and that is a fact worth stating even when
#: this build has never seen the specific type.
_TRANSLATIONS: Final[tuple[tuple[type[BaseException], type[SDKError], SDKErrorCode], ...]] = (
    (OperationTimeoutError, SDKTimeoutError, SDKErrorCode.TIMEOUT),
    (UnsupportedOperationError, SDKCapabilityError, SDKErrorCode.CAPABILITY),
    (NotFoundError, SDKNotFoundError, SDKErrorCode.NOT_FOUND),
    (SerializationError, SDKSerializationError, SDKErrorCode.SERIALIZATION),
    (PlatformConfigurationError, SDKConfigurationError, SDKErrorCode.CONFIGURATION),
    (ValidationError, SDKValidationError, SDKErrorCode.VALIDATION),
    (DataIntegrityError, SDKValidationError, SDKErrorCode.VALIDATION),
)


def translate(
    exc: BaseException,
    *,
    operation: str = "",
    context: Mapping[str, Any] | None = None,
) -> SDKError:
    """Map a platform exception onto a stable SDK error, keeping the original.

    The single translation point. Every service method funnels its failures
    through this, so there is one table to read when asking "what will my caller
    see?"

    Args:
        exc: The exception a platform module raised.
        operation: The SDK operation that was in flight, for the context.
        context: Anything else worth recording.

    Returns:
        The SDK error, carrying the original on :attr:`SDKError.cause`. An
        exception that is already an :class:`SDKError` is returned unchanged
        rather than double-wrapped — nesting a translation inside a translation
        buries the origin one level deeper each time it crosses a boundary.

    Note:
        This function **returns** rather than raises, so a caller writes
        ``raise translate(exc, ...) from exc`` and the chain is explicit at the
        call site. A function that raised would hide which line the failure
        actually left through.

    Example:
        >>> from aqrp.core.errors import NotFoundError
        >>> err = translate(NotFoundError("no such thing"), operation="datasets.get")
        >>> err.code
        <SDKErrorCode.NOT_FOUND: 'not_found'>
        >>> err.origin["type"]
        'NotFoundError'
        >>> translate(SDKError("already ours")) is not None
        True
    """
    if isinstance(exc, SDKError):
        return exc
    detail: dict[str, Any] = {"operation": operation, **dict(context or {})}
    for platform_type, sdk_type, code in _TRANSLATIONS:
        if isinstance(exc, platform_type):
            return sdk_type(str(exc), code=code, context=detail, cause=exc)
    if isinstance(exc, PlatformError):
        return SDKExecutionError(str(exc), code=SDKErrorCode.EXECUTION, context=detail, cause=exc)
    # Not a platform exception at all - a TypeError from a bad argument, say.
    # Classified REQUEST rather than UNKNOWN, because the overwhelmingly common
    # cause is the caller having passed something the platform could not use.
    if isinstance(exc, (TypeError, ValueError, KeyError, AttributeError)):
        return SDKRequestError(str(exc), code=SDKErrorCode.REQUEST, context=detail, cause=exc)
    return SDKExecutionError(str(exc), code=SDKErrorCode.EXECUTION, context=detail, cause=exc)
