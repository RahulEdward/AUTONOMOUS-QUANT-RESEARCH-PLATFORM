"""Versions, compatibility, and the promise a version number carries.

Three numbers, and they are not the same number.

**The platform version** (``aqrp.__about__.__version__``) moves whenever anything
in Modules 001-030 changes. It is the version of the *implementation*.

**The SDK version** (:data:`SDK_VERSION`) moves whenever this package's own code
changes — a new service method, a bug fix in a wrapper, a corrected docstring. It
is the version of the *adapter*.

**The API version** (:data:`API_VERSION`) moves only when the *contract* changes:
a name removed, a signature narrowed, a return type altered, a guarantee
withdrawn. It is the number an external application pins against, and the only
one this package promises anything about.

Keeping them apart is the point of the module. An SDK release that fixes a typo
in an error message should not tell every consumer their integration might break;
an API release that removes a method should not be able to hide inside a patch
bump. Rule 17 — *SDK versioning must not silently break existing public
contracts* — is exactly the separation of the second number from the third.

**What the API version promises.** Within one major API version:

* No public name in :mod:`aqrp.sdk`'s ``__all__`` is removed or renamed.
* No public method loses a parameter or narrows an accepted type.
* No public method's declared exception type is replaced by an unrelated one.
* No documented guarantee is withdrawn.

Adding a name, adding an optional parameter, or widening an accepted type are
minor changes. Anything in the list above is a major change, and
:func:`check_compatibility` is how a consumer finds out before it bites.

**Deprecation, not removal.** :func:`deprecated` marks a name as scheduled for
removal and records *when* and *what to use instead*. It does not remove
anything, does not warn at import time, and does not change behaviour: it
annotates. Rule "Do not remove or rename existing public APIs merely for style"
is enforced by there being no mechanism here that removes anything at all.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, TypeVar

from aqrp import __about__
from aqrp.sdk.errors import SDKErrorCode, SDKVersionError

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

__all__ = [
    "API_VERSION",
    "API_VERSION_INFO",
    "PLATFORM_VERSION",
    "SDK_VERSION",
    "SDK_VERSION_INFO",
    "SUPPORTED_API_VERSIONS",
    "Deprecation",
    "VersionInfo",
    "check_compatibility",
    "deprecated",
    "deprecations",
]

#: The version of Modules 001-030 underneath. Re-exported rather than copied,
#: so it cannot drift from the platform's own.
PLATFORM_VERSION: Final[str] = __about__.__version__

#: This adapter's own version. Moves when code in :mod:`aqrp.sdk` changes.
SDK_VERSION: Final[str] = "1.0.0"

#: The public contract's version. Moves only when the contract changes. An
#: external application pins against this and nothing else.
API_VERSION: Final[str] = "1.0"

#: Parsed forms, for comparison without string arithmetic at the call site.
SDK_VERSION_INFO: Final[tuple[int, ...]] = tuple(int(p) for p in SDK_VERSION.split("."))
API_VERSION_INFO: Final[tuple[int, ...]] = tuple(int(p) for p in API_VERSION.split("."))

#: Every API version this build can serve. One entry today; the tuple exists so
#: that supporting a second is an edit to data rather than to logic, and so that
#: a consumer can ask rather than guess.
SUPPORTED_API_VERSIONS: Final[tuple[str, ...]] = (API_VERSION,)

_F = TypeVar("_F", bound="Callable[..., Any]")

#: Every name this build has marked deprecated, keyed by qualified name.
#: Populated by :func:`deprecated` at import time and read by
#: :func:`deprecations`; never mutated afterwards.
_DEPRECATIONS: dict[str, Deprecation] = {}


@dataclass(frozen=True, slots=True, kw_only=True)
class Deprecation:
    """A public name scheduled for removal, and what to use instead.

    Attributes:
        name: The qualified public name.
        since: The API version in which it was deprecated.
        removed_in: The API version in which it will be removed. Always a
            **major** version, because that is the only kind of release the
            contract permits a removal in.
        replacement: What a caller should use instead. Required: a deprecation
            with no alternative is a removal announced early, and this package
            does not do those.
        reason: Why, in one sentence.

    Example:
        >>> note = Deprecation(
        ...     name="AQRPClient.legacy_probe",
        ...     since="1.0",
        ...     removed_in="2.0",
        ...     replacement="AQRPClient.health",
        ...     reason="health() reports the same state with provenance",
        ... )
        >>> note.describe()
        'AQRPClient.legacy_probe is deprecated since API 1.0 and will be removed in \
API 2.0; use AQRPClient.health instead'
    """

    name: str
    since: str
    removed_in: str
    replacement: str
    reason: str = ""

    def describe(self) -> str:
        """Return a one-line human statement of the deprecation.

        Returns:
            The name, the two versions and the replacement. The replacement is
            never omitted, because it is the only part a caller can act on.
        """
        return (
            f"{self.name} is deprecated since API {self.since} and will be removed "
            f"in API {self.removed_in}; use {self.replacement} instead"
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this deprecation.

        Returns:
            A JSON-ready mapping, so a compatibility report can be machine-read.
        """
        return {
            "name": self.name,
            "since": self.since,
            "removed_in": self.removed_in,
            "replacement": self.replacement,
            "reason": self.reason,
        }


def deprecated(
    *,
    since: str,
    removed_in: str,
    replacement: str,
    reason: str = "",
) -> Callable[[_F], _F]:
    """Mark a public callable as deprecated, without changing what it does.

    Records the deprecation in this module's registry and attaches it to the
    callable as ``__aqrp_deprecation__``. It emits no warning, changes no
    behaviour and removes nothing — a decorator that altered the call would be a
    breaking change wearing a deprecation notice.

    Args:
        since: The API version in which the name was deprecated.
        removed_in: The API version in which it will be removed. Must be a major
            bump; the contract does not permit removal in a minor release.
        replacement: What to use instead. Required.
        reason: Why, in one sentence.

    Returns:
        A decorator that annotates and returns the callable unchanged.

    Raises:
        SDKVersionError: If no replacement is named, or ``removed_in`` is not a
            later major version than ``since``.

    Example:
        >>> @deprecated(since="1.0", removed_in="2.0", replacement="health()")
        ... def probe() -> str:
        ...     '''Return a fixed probe result.'''
        ...     return "ok"
        >>> probe()
        'ok'
        >>> probe.__aqrp_deprecation__.removed_in
        '2.0'
    """
    if not replacement.strip():
        message = "a deprecation must name a replacement"
        raise SDKVersionError(
            message,
            code=SDKErrorCode.VERSION,
            context={"since": since, "removed_in": removed_in},
        )
    if _major(removed_in) <= _major(since):
        message = "a public name may only be removed in a later major API version"
        raise SDKVersionError(
            message,
            code=SDKErrorCode.VERSION,
            context={"since": since, "removed_in": removed_in},
        )

    def decorate(target: _F) -> _F:
        note = Deprecation(
            name=getattr(target, "__qualname__", str(target)),
            since=since,
            removed_in=removed_in,
            replacement=replacement,
            reason=reason,
        )
        _DEPRECATIONS[note.name] = note
        target.__aqrp_deprecation__ = note  # type: ignore[attr-defined]
        return target

    return decorate


def deprecations() -> tuple[Deprecation, ...]:
    """Return every deprecation this build declares.

    Returns:
        The deprecations, sorted by name so the tuple is stable across runs.
        Empty in API 1.0: nothing has been deprecated yet, because nothing has
        been superseded yet.

    Example:
        >>> isinstance(deprecations(), tuple)
        True
    """
    return tuple(_DEPRECATIONS[name] for name in sorted(_DEPRECATIONS))


@dataclass(frozen=True, slots=True, kw_only=True)
class VersionInfo:
    """The three versions, together, as one reportable value.

    Attributes:
        sdk: This adapter's version.
        api: The public contract's version — the one to pin against.
        platform: The version of Modules 001-030 underneath.
        supported_api: Every API version this build can serve.

    Example:
        >>> info = VersionInfo.current()
        >>> info.api
        '1.0'
        >>> info.supports("1.0")
        True
        >>> info.supports("2.0")
        False
    """

    sdk: str
    api: str
    platform: str
    supported_api: tuple[str, ...] = ()

    @classmethod
    def current(cls) -> VersionInfo:
        """Return the versions this build carries.

        Returns:
            The three versions and the supported set. Read from constants, never
            from the environment or a package-metadata lookup — a version that
            depended on what happened to be installed would make two identical
            builds report differently.
        """
        return cls(
            sdk=SDK_VERSION,
            api=API_VERSION,
            platform=PLATFORM_VERSION,
            supported_api=SUPPORTED_API_VERSIONS,
        )

    def supports(self, api_version: str) -> bool:
        """Return whether this build can serve an API version.

        Args:
            api_version: The version a consumer wants, such as ``"1.0"``.

        Returns:
            ``True`` when it is in :attr:`supported_api`. Exact match, not a
            range: a build that guessed it could probably serve ``1.3`` because
            it serves ``1.0`` would be making the caller's compatibility
            decision for them.
        """
        return api_version in self.supported_api

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for these versions.

        Returns:
            A JSON-ready mapping, stamped into every :class:`~aqrp.sdk.results.Response`.
        """
        return {
            "sdk": self.sdk,
            "api": self.api,
            "platform": self.platform,
            "supported_api": list(self.supported_api),
        }


def check_compatibility(
    required_api: str,
    *,
    minimum_sdk: str = "",
    context: Mapping[str, Any] | None = None,
) -> VersionInfo:
    """Refuse to proceed unless this build serves the contract a caller needs.

    Called once at start-up by an integration that pins an API version. It is a
    *check*, not a negotiation: there is no downgrade path, no shim and no
    "closest available version", because each of those would let an application
    run against a contract it did not ask for.

    Args:
        required_api: The API version the caller was written against.
        minimum_sdk: The lowest acceptable SDK version, when the caller depends
            on a fix rather than on the contract. Compared component-wise.
        context: Anything the caller wants on the error if this fails.

    Returns:
        The current versions, so a caller can log what they got.

    Raises:
        SDKVersionError: If the API version is not served, or the SDK version is
            below the stated minimum.

    Example:
        >>> check_compatibility("1.0").api
        '1.0'
        >>> check_compatibility("9.9")
        Traceback (most recent call last):
        ...
        aqrp.sdk.errors.SDKVersionError: this build does not serve the requested API version...
    """
    info = VersionInfo.current()
    if not info.supports(required_api):
        message = "this build does not serve the requested API version"
        raise SDKVersionError(
            message,
            code=SDKErrorCode.VERSION,
            context={
                "required_api": required_api,
                "supported_api": list(info.supported_api),
                **dict(context or {}),
            },
        )
    if minimum_sdk and _parse(SDK_VERSION) < _parse(minimum_sdk):
        message = "this SDK build is older than the caller requires"
        raise SDKVersionError(
            message,
            code=SDKErrorCode.VERSION,
            context={
                "minimum_sdk": minimum_sdk,
                "sdk": SDK_VERSION,
                **dict(context or {}),
            },
        )
    return info


def _parse(version: str) -> tuple[int, ...]:
    """Parse a dotted version into comparable integers.

    Args:
        version: The version text.

    Returns:
        The components. Non-numeric components are refused rather than coerced,
        because a version that sorts unpredictably is worse than one that fails
        to parse.

    Raises:
        SDKVersionError: If any component is not an integer.
    """
    try:
        return tuple(int(part) for part in version.split("."))
    except ValueError as exc:
        message = "a version must be dotted integers"
        raise SDKVersionError(
            message, code=SDKErrorCode.VERSION, context={"version": version}
        ) from exc


def _major(version: str) -> int:
    """Return a version's major component.

    Args:
        version: The version text.

    Returns:
        The first component.

    Raises:
        SDKVersionError: If the version cannot be parsed.
    """
    return _parse(version)[0]
