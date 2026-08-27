"""Which request this was, and where an answer came from.

Two things, and the second is more important than the first.

:class:`SDKIdentity` — "which request is this?" A digest of the service, the
operation and the canonical arguments. Prefix ``sk-``. It exists so that two
identical calls are comparable, and so an integration can log what it asked for
without recording the arguments themselves.

:class:`Provenance` — "where did this answer come from?" And crucially: **the
SDK does not invent one.** Modules 001-030 already derive identities for
everything they produce — ``ds-`` for a dataset, ``bt-`` for a backtest,
``mb-`` for an MT5 batch, ``mr-`` for an execution receipt, and a dozen more
registers besides. A second identity system layered on top would create two
answers to "is this the same artefact?", which is worse than none.

So :meth:`Provenance.from_source` **reads** the identity the producing module
already computed and carries it forward verbatim. The SDK's own ``sk-`` digest
names the *request*, never the artefact. That is the whole of rule "Do not
create a second identity system when an existing module already provides one".

**Nothing here reads the environment.** Rule 14: no clock, no process id, no
hostname, no random token reaches any digest in this package. Two processes
issuing the same call derive the same ``sk-``, which is what makes "have I
asked this already?" a comparison rather than a guess. ``requested_at`` exists
on a :class:`~aqrp.sdk.context.RequestContext` because an operator wants to know
when — and no digest reads it.

``canonical_json`` and ``hash_value`` are Module 002's. They are not
reimplemented here.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from aqrp.core.errors import SerializationError
from aqrp.sdk.errors import SDKErrorCode, SDKSerializationError
from aqrp.utils.hashing import canonical_json, hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = [
    "REQUEST_ID_PREFIX",
    "SDK_IDENTITY_VERSION",
    "Provenance",
    "SDKIdentity",
    "canonical",
    "request_digest",
]

#: The identity scheme's own version. Inside every ``sk-`` digest, so a request
#: fingerprinted by a different build is never silently taken for one this build
#: produced.
SDK_IDENTITY_VERSION: Final[str] = "1.0.0"

#: Prefix on every SDK request identifier. Deliberately distinct from every
#: platform register (``ds-``, ``bt-``, ``mb-``, ``mr-``, ``qm-`` …) so that a
#: request identity can never be mistaken for an artefact identity.
REQUEST_ID_PREFIX: Final[str] = "sk-"

#: Attribute names the SDK will read to discover an artefact's own identity, in
#: order. Every completed module names its identity as one of these, so reading
#: them is discovery rather than guesswork - and a source naming none is
#: recorded as having none rather than being given one.
_IDENTITY_ATTRIBUTES: Final[tuple[str, ...]] = (
    "identity",
    "dataset_id",
    "batch_id",
    "receipt_id",
    "snapshot_id",
    "report_id",
    "request_id",
    "run_id",
    "fingerprint",
    "digest",
)


def canonical(value: Any, *, subject: str) -> str:
    """Render a value as canonical JSON, refusing what cannot be rendered.

    Args:
        value: Any JSON-representable structure.
        subject: What is being serialised, for the error message.

    Returns:
        The canonical text - sorted keys, no incidental whitespace - so two
        structurally equal values produce identical bytes and identical digests.

    Raises:
        SDKSerializationError: If the value contains something JSON cannot
            represent. Refused at the boundary, so an unserialisable value never
            reaches a digest or a stored document.

    Example:
        >>> canonical({"b": 1, "a": 2}, subject="a request")
        '{"a":2,"b":1}'
    """
    try:
        return canonical_json(value)
    except (SerializationError, TypeError, ValueError) as exc:
        message = "a value could not be canonically serialised"
        raise SDKSerializationError(
            message,
            code=SDKErrorCode.SERIALIZATION,
            context={"subject": subject},
            cause=exc,
        ) from exc


def request_digest(
    *,
    service: str,
    operation: str,
    arguments: Mapping[str, Any],
) -> str:
    """Return the ``sk-`` identity of one SDK call.

    Args:
        service: The service's public name, such as ``"datasets"``.
        operation: The method name, such as ``"build"``.
        arguments: The call's canonical arguments.

    Returns:
        The prefixed digest. Derived from content alone: no clock, no process
        id, no hostname, no random token. Two identical calls in two processes
        derive the same string.

    Raises:
        SDKSerializationError: If the arguments cannot be canonically
            serialised.

    Example:
        >>> a = request_digest(service="datasets", operation="build", arguments={"n": 1})
        >>> b = request_digest(service="datasets", operation="build", arguments={"n": 1})
        >>> a == b and a.startswith("sk-")
        True
    """
    payload = {
        "kind": "sdk.request",
        "identity_version": SDK_IDENTITY_VERSION,
        "service": service,
        "operation": operation,
        "arguments": dict(arguments),
    }
    canonical(payload, subject=f"{service}.{operation} arguments")
    return f"{REQUEST_ID_PREFIX}{hash_value(payload)}"


@dataclass(frozen=True, slots=True, kw_only=True)
class SDKIdentity:
    """Which call this was, derived from what was asked.

    Attributes:
        service: The service's public name.
        operation: The method that was called.
        request_id: The ``sk-`` digest of the two above plus the arguments.
        api_version: The contract version the call was served under. Part of the
            record because the same arguments under a different contract are not
            necessarily the same call.

    Example:
        >>> ident = SDKIdentity.of(service="statistics", operation="analyze", arguments={})
        >>> ident.request_id.startswith("sk-")
        True
        >>> ident.describe()
        'statistics.analyze'
    """

    service: str
    operation: str
    request_id: str
    api_version: str = ""

    @classmethod
    def of(
        cls,
        *,
        service: str,
        operation: str,
        arguments: Mapping[str, Any] | None = None,
        api_version: str = "",
    ) -> SDKIdentity:
        """Derive an identity from a call's service, operation and arguments.

        Args:
            service: The service's public name.
            operation: The method name.
            arguments: The call's canonical arguments.
            api_version: The contract version in force.

        Returns:
            The identity.

        Raises:
            SDKSerializationError: If the arguments cannot be serialised.
        """
        return cls(
            service=service,
            operation=operation,
            request_id=request_digest(
                service=service, operation=operation, arguments=dict(arguments or {})
            ),
            api_version=api_version,
        )

    def describe(self) -> str:
        """Return the call as ``service.operation``.

        Returns:
            The dotted name, for a log line.
        """
        return f"{self.service}.{self.operation}"

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this identity.

        Returns:
            A JSON-ready mapping.
        """
        return {
            "service": self.service,
            "operation": self.operation,
            "request_id": self.request_id,
            "api_version": self.api_version,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class Provenance:
    """Where an answer came from — read from the producing module, not invented.

    Attributes:
        source_module: The ``aqrp.*`` module that produced the artefact. The
            delegation made visible: a caller can always see which of Modules
            001-030 actually did the work.
        source_identity: The identity **that module** derived, verbatim. Empty
            when the artefact carries none, which is recorded as an absence
            rather than filled in.
        source_version: The producing module's own engine version, where it
            publishes one.
        request: The SDK call that asked for it.
        platform_version: The platform version underneath.
        warnings: Caveats the producing module attached, in the order it
            attached them. Never reordered, never de-duplicated.
        limitations: Stated limits on what the artefact supports.
        status: How the operation ended, as text — ``"ok"``, ``"partial"``,
            ``"unavailable"``, ``"skipped"``, ``"failed"``. Rule 16: these stay
            distinguishable, and none of them collapses into another.

    Example:
        >>> prov = Provenance(source_module="aqrp.statistics", status="ok")
        >>> prov.to_dict()["source_module"]
        'aqrp.statistics'
        >>> Provenance(source_module="aqrp.datasets", status="unavailable").is_ok
        False
    """

    source_module: str
    source_identity: str = ""
    source_version: str = ""
    request: SDKIdentity | None = None
    platform_version: str = ""
    warnings: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()
    status: str = "ok"

    @property
    def is_ok(self) -> bool:
        """Return whether the operation completed normally.

        Returns:
            ``True`` only for ``"ok"``. ``"partial"``, ``"unavailable"``,
            ``"skipped"`` and ``"failed"`` are four different situations and
            none of them is success.
        """
        return self.status == "ok"

    @classmethod
    def from_source(
        cls,
        source: object,
        *,
        source_module: str,
        request: SDKIdentity | None = None,
        source_version: str = "",
        warnings: Sequence[str] = (),
        limitations: Sequence[str] = (),
        status: str = "ok",
    ) -> Provenance:
        """Read an artefact's own identity and carry it forward.

        Looks for the identity attributes the completed modules already publish
        — ``identity``, ``dataset_id``, ``batch_id``, ``receipt_id``,
        ``snapshot_id``, ``report_id``, ``request_id``, ``run_id``,
        ``fingerprint``, ``digest`` — and takes the first one present.

        Args:
            source: The artefact a platform module returned.
            source_module: Which module returned it.
            request: The SDK call that asked for it.
            source_version: The producing module's engine version.
            warnings: Caveats to record, in order.
            limitations: Stated limits.
            status: How the operation ended.

        Returns:
            The provenance. **An artefact carrying no identity gets an empty
            one**, not a freshly minted digest: inventing an identity for
            something the platform did not identify would create a second
            answer to "is this the same artefact?", and the two would disagree.

        Example:
            >>> class Fake:
            ...     dataset_id = "ds-abc"
            >>> Provenance.from_source(Fake(), source_module="aqrp.datasets").source_identity
            'ds-abc'
        """
        found = ""
        for attribute in _IDENTITY_ATTRIBUTES:
            value = getattr(source, attribute, None)
            if value is None:
                continue
            text = str(getattr(value, "digest", value) if not isinstance(value, str) else value)
            if text and text != "None":
                found = text
                break
        return cls(
            source_module=source_module,
            source_identity=found,
            source_version=source_version,
            request=request,
            warnings=tuple(warnings),
            limitations=tuple(limitations),
            status=status,
        )

    def with_warning(self, warning: str) -> Provenance:
        """Return a new provenance with one more warning appended.

        Args:
            warning: The caveat to record.

        Returns:
            A new value. This record is immutable, so a caller holding one
            cannot have it change underneath them - rule 11.
        """
        return Provenance(
            source_module=self.source_module,
            source_identity=self.source_identity,
            source_version=self.source_version,
            request=self.request,
            platform_version=self.platform_version,
            warnings=(*self.warnings, warning),
            limitations=self.limitations,
            status=self.status,
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this provenance.

        Returns:
            A JSON-ready mapping. An absent source identity is the empty string
            rather than a placeholder, so a reader can tell "the module
            published none" from "the SDK failed to read one".
        """
        return {
            "source_module": self.source_module,
            "source_identity": self.source_identity,
            "source_version": self.source_version,
            "request": None if self.request is None else self.request.to_dict(),
            "platform_version": self.platform_version,
            "warnings": list(self.warnings),
            "limitations": list(self.limitations),
            "status": self.status,
        }
