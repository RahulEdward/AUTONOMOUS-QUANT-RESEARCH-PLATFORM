"""What every service is, and the contract that keeps it an adapter.

**A service does four things and nothing else.**

1. Check the capability it needs is present.
2. Derive an :class:`~aqrp.sdk.identity.SDKIdentity` for the call.
3. Call into a module from Modules 001-030.
4. Wrap what came back in a :class:`~aqrp.sdk.results.Response` carrying
   provenance, translating any failure through
   :func:`~aqrp.sdk.errors.translate`.

Step 3 is the entire product. Steps 1, 2 and 4 are the envelope. **If a service
method ever does arithmetic on a result, it has stopped being a service** — and
:mod:`aqrp.sdk.guard` is written to catch that.

**Delegation is declared, not implied.** Every service names its
``DELEGATES_TO``: the ``aqrp.*`` modules it fronts. That declaration is checked
at construction (the modules must exist), published through
:meth:`Service.describe` (so the delegation map is inspectable at runtime), and
verified by the guard (so no service can front a module it did not declare, and
none can name a module owned by a later roadmap module).

**Why services are grouped by domain rather than one per file.** Sixteen files
each holding one thin class would spread a single idea — *this is how AQRP
delegates* — across sixteen places. They are grouped as the platform groups its
concerns: data, evaluation, analysis, research, observability, connectivity. Each
class is fully documented where it sits.

**No service holds mutable state.** A service holds its capability set, its
context and a reference to the session that made it. It caches nothing, retries
nothing, and starts nothing in the background. Every call is a fresh delegation.
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any, ClassVar, TypeVar

from aqrp.sdk.errors import SDKConfigurationError, SDKErrorCode, translate
from aqrp.sdk.identity import Provenance, SDKIdentity
from aqrp.sdk.results import Response
from aqrp.sdk.version import API_VERSION, PLATFORM_VERSION

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from aqrp.sdk.capabilities import Capability, CapabilitySet
    from aqrp.sdk.context import RequestContext

__all__ = ["Service"]

_T = TypeVar("_T")


class Service:
    """The base every public service extends.

    Args:
        capabilities: What this deployment permits. Checked before every call.
        context: The default request context, recorded on every provenance.

    Attributes:
        NAME: The service's public name, used in identities and in discovery.
        CAPABILITY: The capability a caller must have to use it.
        DELEGATES_TO: The ``aqrp.*`` modules this service fronts. **Declared,
            checked and published** — it is the delegation architecture made
            into data rather than left as a claim in a docstring.

    Raises:
        SDKConfigurationError: If a subclass declares no name, no capability or
            no delegation target, or names a module that does not exist.

    Example:
        >>> from aqrp.sdk.capabilities import CapabilitySet
        >>> from aqrp.sdk.services.analysis import StatisticsService
        >>> svc = StatisticsService(capabilities=CapabilitySet.discover())
        >>> svc.name
        'statistics'
        >>> svc.describe()["delegates_to"]
        ['aqrp.statistics']
    """

    NAME: ClassVar[str] = ""
    CAPABILITY: ClassVar[Capability | None] = None
    DELEGATES_TO: ClassVar[tuple[str, ...]] = ()

    def __init__(
        self,
        *,
        capabilities: CapabilitySet,
        context: RequestContext | None = None,
    ) -> None:
        """Construct a service bound to one capability set.

        Args:
            capabilities: What this deployment permits.
            context: The default request context.

        Raises:
            SDKConfigurationError: If the subclass's declaration is incomplete
                or names a module that does not exist.
        """
        self._check_declaration()
        self._capabilities = capabilities
        self._context = context

    @classmethod
    def _check_declaration(cls) -> None:
        """Refuse a service whose delegation declaration is not usable.

        Raises:
            SDKConfigurationError: If the name, capability or delegation targets
                are missing, or a named module cannot be imported. Checked here
                rather than trusted, because a service that fronts nothing is a
                service that has an implementation of its own.
        """
        if not cls.NAME or cls.CAPABILITY is None or not cls.DELEGATES_TO:
            message = "a service must declare a name, a capability and a delegation target"
            raise SDKConfigurationError(
                message,
                code=SDKErrorCode.CONFIGURATION,
                context={
                    "service": cls.__name__,
                    "name": cls.NAME,
                    "capability": str(cls.CAPABILITY),
                    "delegates_to": list(cls.DELEGATES_TO),
                },
            )
        for module_name in cls.DELEGATES_TO:
            try:
                importlib.import_module(module_name)
            except ImportError as exc:
                message = "a service declares delegation to a module that cannot be imported"
                raise SDKConfigurationError(
                    message,
                    code=SDKErrorCode.CONFIGURATION,
                    context={"service": cls.__name__, "module": module_name},
                    cause=exc,
                ) from exc

    @property
    def name(self) -> str:
        """Return this service's public name."""
        return self.NAME

    @property
    def capabilities(self) -> CapabilitySet:
        """Return the capability set this service was built with."""
        return self._capabilities

    @property
    def is_available(self) -> bool:
        """Return whether this deployment permits this service.

        Returns:
            ``True`` when the capability is present. A caller who wants to
            branch uses this; one who cannot proceed simply calls and receives
            an :class:`~aqrp.sdk.errors.SDKCapabilityError`.
        """
        return self.CAPABILITY is not None and self._capabilities.has(self.CAPABILITY)

    def describe(self) -> dict[str, Any]:
        """Return what this service is and what it fronts.

        Returns:
            A JSON-ready mapping naming the service, its capability, whether it
            is available here, and **which modules it delegates to**. The last
            is the point: an integrator can read the delegation map at runtime
            rather than inferring it from the source.
        """
        return {
            "name": self.NAME,
            "capability": str(self.CAPABILITY),
            "available": self.is_available,
            "delegates_to": list(self.DELEGATES_TO),
            "operations": self.operations(),
        }

    @classmethod
    def operations(cls) -> list[str]:
        """Return this service's public operation names.

        Returns:
            The public methods declared on the service itself, sorted. Inherited
            plumbing is excluded, so the list is what a caller can actually call
            rather than everything Python will resolve.
        """
        inherited = set(dir(Service))
        return sorted(
            name
            for name in vars(cls)
            if not name.startswith("_") and name not in inherited and callable(vars(cls)[name])
        )

    def _require(self, operation: str) -> None:
        """Refuse a call this deployment does not permit.

        Args:
            operation: The method being attempted, for the error message.

        Raises:
            SDKCapabilityError: If the capability is absent.
        """
        if self.CAPABILITY is not None:
            self._capabilities.require(self.CAPABILITY, operation=f"{self.NAME}.{operation}")

    def _identity(self, operation: str, arguments: Mapping[str, Any]) -> SDKIdentity:
        """Derive the identity of one call.

        Args:
            operation: The method name.
            arguments: The canonical arguments.

        Returns:
            The ``sk-`` identity, with the API version stamped on it.

        Raises:
            SDKSerializationError: If the arguments cannot be canonically
                serialised.
        """
        return SDKIdentity.of(
            service=self.NAME,
            operation=operation,
            arguments=arguments,
            api_version=API_VERSION,
        )

    def _delegate(
        self,
        operation: str,
        call: Callable[[], _T],
        *,
        arguments: Mapping[str, Any] | None = None,
        source_module: str = "",
        source_version: str = "",
        warnings: Sequence[str] = (),
        limitations: Sequence[str] = (),
        status: str = "ok",
    ) -> Response[_T]:
        """Run one delegated call and wrap what came back.

        The single path from an SDK method into a platform module. Every service
        method funnels through it, which is what makes the four steps in this
        module's docstring true of every call rather than of most of them.

        Args:
            operation: The method name, for identity and error context.
            call: A zero-argument callable performing the delegation. A callable
                rather than a module reference, so the *whole* delegated
                expression - construction and invocation - is inside the
                translation boundary.
            arguments: The canonical arguments, for the identity. Anything not
                JSON-representable is refused; callers pass a summary of large
                objects rather than the objects.
            source_module: Which module produced the answer. Defaults to the
                first declared delegation target.
            source_version: The producing module's engine version, where it
                publishes one.
            warnings: Caveats to record, in the order given.
            limitations: Stated limits on the answer.
            status: How the platform considers the operation to have ended.

        Returns:
            The response, carrying the platform's value **by reference and
            unmodified**, and a provenance that reads the artefact's own
            identity rather than inventing one.

        Raises:
            SDKCapabilityError: If the capability is absent.
            SDKError: Whatever :func:`~aqrp.sdk.errors.translate` maps the
                underlying failure to. Failures are never converted into
                successful responses.
        """
        self._require(operation)
        identity = self._identity(operation, dict(arguments or {}))
        module = source_module or (self.DELEGATES_TO[0] if self.DELEGATES_TO else "")
        try:
            value = call()
        except Exception as exc:
            raise translate(
                exc,
                operation=identity.describe(),
                context={
                    "request_id": identity.request_id,
                    "source_module": module,
                    "actor": "" if self._context is None else self._context.actor,
                },
            ) from exc
        provenance = Provenance.from_source(
            value,
            source_module=module,
            request=identity,
            source_version=source_version,
            warnings=warnings,
            limitations=limitations,
            status=status,
        )
        return Response(
            value=value,
            provenance=Provenance(
                source_module=provenance.source_module,
                source_identity=provenance.source_identity,
                source_version=provenance.source_version,
                request=identity,
                platform_version=PLATFORM_VERSION,
                warnings=provenance.warnings,
                limitations=provenance.limitations,
                status=provenance.status,
            ),
        )

    def __repr__(self) -> str:
        """Return a representation naming the service and its availability.

        Returns:
            The class name, the public name and whether it is usable here.
        """
        return f"{type(self).__name__}(name={self.NAME!r}, available={self.is_available})"
