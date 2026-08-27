"""The entry point: one object an external application constructs and holds.

:class:`AQRPClient` is what an integration imports. It resolves a capability set
once, checks the API version once, and hands out :class:`~aqrp.sdk.session.Session`
objects.

**The client is a factory, not a connection.** Constructing one opens nothing,
starts nothing and reads no file beyond what capability discovery imports. That
is deliberate: an object that connected in its constructor cannot be built in a
module scope, cannot be built in a test, and cannot be built at all on a machine
where the thing it connects to is absent.

**Sessions are the unit of work, and there is no default one.** A caller opens a
session, uses it, closes it. The client holds no open session, caches none and
reuses none, so two parts of an application that both ask for a session get two
— which is correct, because a platform instance owns a seed scope and a run
identity that must not be silently shared.

**Health is inspected, not monitored.** :meth:`AQRPClient.health` opens nothing
and starts nothing: it reports capability availability and version compatibility,
which are the two things answerable without doing work. Component health needs a
running platform, so it is on the session — :meth:`AQRPClient.health` says so
rather than returning a plausible-looking partial answer.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.sdk.config import AQRPConfig, ClientConfig, SessionConfig
from aqrp.sdk.context import RequestContext
from aqrp.sdk.services import SERVICES
from aqrp.sdk.session import Session
from aqrp.sdk.version import VersionInfo, check_compatibility

if TYPE_CHECKING:
    from collections.abc import Sequence

    from aqrp.sdk.capabilities import Capability, CapabilitySet

__all__ = ["AQRPClient", "HealthStatus"]


@dataclass(frozen=True, slots=True, kw_only=True)
class HealthStatus:
    """What a client can say about itself without doing any work.

    Attributes:
        versions: The SDK, API and platform versions.
        capabilities: What is available here, and why anything absent is absent.
        services: Every public service and whether this client may use it.
        ready: Whether the client can open a session at all — which needs the
            API version to be served and nothing else, because everything else
            is a per-service question the capability set already answers.

    Note:
        This says nothing about *component* health — whether the database is
        reachable, whether a plugin started. Those need a running platform and
        live on the session. A client-level health check that reported them
        would have to start the platform to answer, which is a side effect
        nobody asked for when they called ``health()``.

    Example:
        >>> status = AQRPClient().health()
        >>> status.ready
        True
        >>> "statistics" in status.services
        True
    """

    versions: VersionInfo
    capabilities: CapabilitySet
    services: dict[str, bool]
    ready: bool

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-ready mapping of this status.

        Returns:
            The versions, the capability set, the per-service availability and
            the readiness flag. Deterministic: no clock, no host, no process id.
        """
        return {
            "ready": self.ready,
            "versions": self.versions.to_dict(),
            "capabilities": self.capabilities.to_dict(),
            "services": dict(sorted(self.services.items())),
        }


class AQRPClient:
    """The public entry point to AQRP.

    Args:
        config: What this client may do and which platform it addresses. A
            default :class:`~aqrp.sdk.config.ClientConfig` when omitted, which
            grants every discovered capability.

    Raises:
        SDKVersionError: If the configured API version is not one this build
            serves. Checked at construction, so a mismatch surfaces at start-up
            rather than at the first unfamiliar call.
        SDKConfigurationError: If the configuration requests a capability the
            deployment does not provide.

    Example:
        >>> from aqrp.sdk.capabilities import Capability
        >>> client = AQRPClient()
        >>> client.versions.api
        '1.0'
        >>> client.has(Capability.STATISTICS)
        True
        >>> sorted(client.service_names())[:3]
        ['agents', 'backtest', 'datasets']
    """

    def __init__(self, config: ClientConfig | None = None) -> None:
        """Construct a client, opening nothing and starting nothing.

        Args:
            config: What this client may do and which platform it addresses.

        Raises:
            SDKVersionError: If the API version is not served.
            SDKConfigurationError: If a requested capability is unavailable.
        """
        self._config = config if config is not None else ClientConfig()
        self._versions = check_compatibility(
            self._config.api_version, context={"actor": self._config.actor}
        )
        self._capabilities = self._config.resolve_capabilities()

    @classmethod
    def for_profile(
        cls,
        profile: str,
        *,
        actor: str = "",
        capabilities: Sequence[Capability] | None = None,
        setup_logging: bool = True,
    ) -> AQRPClient:
        """Build a client for one platform profile.

        The convenience an integration reaches for first. It composes the same
        configuration objects the long form uses; there is no behaviour here
        that the explicit form cannot express.

        Args:
            profile: Which profile to run as.
            actor: The default actor recorded on every call.
            capabilities: The capabilities this client may use; everything
                discoverable when omitted.
            setup_logging: Whether the SDK configures logging.

        Returns:
            The client.

        Raises:
            SDKVersionError: If the API version is not served.
            SDKConfigurationError: If a requested capability is unavailable.
        """
        return cls(
            ClientConfig(
                platform=AQRPConfig(profile=profile, setup_logging=setup_logging),
                capabilities=capabilities,
                actor=actor,
            )
        )

    @property
    def config(self) -> ClientConfig:
        """Return the configuration this client was built with."""
        return self._config

    @property
    def versions(self) -> VersionInfo:
        """Return the SDK, API and platform versions."""
        return self._versions

    @property
    def capabilities(self) -> CapabilitySet:
        """Return what this client may do, and why anything absent is absent."""
        return self._capabilities

    def has(self, capability: Capability) -> bool:
        """Return whether this client may use a capability.

        Args:
            capability: The capability to test.

        Returns:
            ``True`` when available and granted. A client configured with a
            restricted set answers ``False`` for a capability the deployment has
            but this client was not given — which is the point of the
            restriction.
        """
        return self._capabilities.has(capability)

    def service_names(self) -> tuple[str, ...]:
        """Return every public service name, whether or not it is available.

        Returns:
            The names, sorted. The full list rather than only the usable ones,
            so a caller can tell "no such service" from "that service is not
            available here" — two different problems with two different
            remedies.
        """
        return tuple(sorted(service.NAME for service in SERVICES))

    def describe_services(self) -> dict[str, dict[str, Any]]:
        """Return what every service is, what it fronts and whether it is usable.

        Returns:
            One entry per service: its capability, its availability here, the
            ``aqrp.*`` modules it **delegates to**, and its public operations.
            The delegation map is the interesting part — an integrator can read
            at runtime which module actually does the work, rather than
            inferring it from the source.

        Example:
            >>> described = AQRPClient().describe_services()
            >>> described["statistics"]["delegates_to"]
            ['aqrp.statistics']
            >>> described["mt5"]["delegates_to"]
            ['aqrp.mt5']
        """
        return {
            service.NAME: {
                "name": service.NAME,
                "capability": str(service.CAPABILITY),
                "available": (
                    service.CAPABILITY is not None and self._capabilities.has(service.CAPABILITY)
                ),
                "delegates_to": list(service.DELEGATES_TO),
                "operations": service.operations(),
            }
            for service in SERVICES
        }

    def health(self) -> HealthStatus:
        """Report what this client can say about itself, without doing work.

        Returns:
            The versions, the capability set, per-service availability and
            whether the client is ready to open a session. Opens nothing,
            starts nothing and connects to nothing: a health check with side
            effects is one nobody can call safely.

        Note:
            Component health — is the database reachable, did a plugin start —
            needs a running platform and lives on
            :meth:`~aqrp.sdk.session.Session.application`. Reporting it here
            would mean starting the platform in order to answer.
        """
        return HealthStatus(
            versions=self._versions,
            capabilities=self._capabilities,
            services={
                service.NAME: (
                    service.CAPABILITY is not None and self._capabilities.has(service.CAPABILITY)
                )
                for service in SERVICES
            },
            ready=self._versions.supports(self._config.api_version),
        )

    def session(self, config: SessionConfig | None = None) -> Session:
        """Return a new, unopened session.

        Args:
            config: How the session should behave. A default
                :class:`~aqrp.sdk.config.SessionConfig` when omitted, carrying
                this client's actor as the default request context.

        Returns:
            A fresh session, **not opened**. The caller opens it — usually as a
            context manager. Returning an unopened session keeps the side effect
            where the caller can see it, and means this method is safe to call
            in a place where starting a platform would not be.

        Example:
            >>> client = AQRPClient(
            ...     ClientConfig(platform=AQRPConfig(profile="testing", setup_logging=False))
            ... )
            >>> session = client.session(SessionConfig(start_components=False))
            >>> session.is_open
            False
        """
        session_config = config
        if session_config is None:
            session_config = SessionConfig(default_context=RequestContext(actor=self._config.actor))
        return Session(
            platform=self._config.platform,
            capabilities=self._capabilities,
            config=session_config,
        )

    def __repr__(self) -> str:
        """Return a representation naming the API version and capability count."""
        return (
            f"AQRPClient(api={self._versions.api!r}, "
            f"capabilities={len(self._capabilities.available)})"
        )
