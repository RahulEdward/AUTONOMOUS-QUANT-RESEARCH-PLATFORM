"""How a client is configured, before anything is built.

Four records, and the reason there are four is that they answer four different
questions at four different moments.

:class:`AQRPConfig`
    *Which platform?* Profile, project root, configuration overrides. This is
    the SDK's thin declaration of what Module 003 should resolve; it holds no
    settings of its own and duplicates none of Module 003's schema, because a
    second copy of the configuration model would drift from the first and the
    disagreement would be invisible.

:class:`ClientConfig`
    *What may this client do?* The API version it was written against, the
    capabilities it is permitted, whether it may reach a broker. A deployment
    that must not trade declares no MT5 capability and the refusal becomes
    structural rather than a matter of discipline.

:class:`SessionConfig`
    *How should one session behave?* Whether it configures logging, whether it
    starts lifecycle components, the default request context.

:class:`ConnectionConfig`
    *How is an external system reached?* Today that means one system — a
    MetaTrader terminal — and this record is a thin, credential-free declaration
    that :class:`~aqrp.sdk.services.mt5.MT5Service` converts into Module 030's
    own :class:`~aqrp.mt5.terminal.MT5ConnectionConfig`.

**Credentials are not stored here.** :class:`ConnectionConfig` has no password
field. Module 030 already has :class:`~aqrp.mt5.terminal.Secret`, which does not
render in ``repr``, does not appear in ``to_dict`` and is not an input to any
digest; the SDK takes a ``Secret`` at the moment of connecting and never holds
one on a configuration object that a caller might log, pickle or serialise into
an experiment record.

**Every record here is frozen and JSON-ready.** Rule "no global mutable client
state" starts by there being no mutable configuration state to begin with.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.sdk.capabilities import Capability, CapabilitySet
from aqrp.sdk.context import RequestContext
from aqrp.sdk.errors import SDKConfigurationError, SDKErrorCode
from aqrp.sdk.version import API_VERSION

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

__all__ = ["AQRPConfig", "ClientConfig", "ConnectionConfig", "SessionConfig"]


@dataclass(frozen=True, slots=True, kw_only=True)
class AQRPConfig:
    """Which platform instance to build, declared and not discovered.

    A pass-through to Module 003's :func:`~aqrp.bootstrap.create_application`.
    It deliberately holds no settings of its own: the platform's configuration
    model lives in :mod:`aqrp.config` and is validated there, and a second copy
    of it here would drift.

    Attributes:
        profile: Which profile to run as — ``"development"``, ``"testing"``,
            ``"production"``. ``None`` defers to ``AQRP_PROFILE`` and then to
            the platform default, exactly as the CLI does.
        root: The project root. ``None`` defers to the platform's own detection.
        overrides: Highest-precedence configuration values, by dotted path. The
            same thing ``--set`` produces on the command line.
        setup_logging: Whether the SDK should configure the logging topology.
            ``False`` when embedding in a host application that owns logging —
            an SDK that reconfigured a host's logging would be the most
            surprising side effect in this package.

    Raises:
        SDKConfigurationError: If an override key is not a dotted string.

    Example:
        >>> config = AQRPConfig(profile="testing")
        >>> config.profile
        'testing'
        >>> config.to_dict()["overrides"]
        {}
    """

    profile: str | None = None
    root: Path | str | None = None
    overrides: Mapping[str, Any] = field(default_factory=dict)
    setup_logging: bool = True

    def __post_init__(self) -> None:
        """Normalise the overrides and refuse an unusable key.

        Raises:
            SDKConfigurationError: If any override key is not a string. Refused
                here rather than deep inside configuration resolution, so the
                message names the SDK argument the caller actually passed.
        """
        try:
            ordered = {key: self.overrides[key] for key in sorted(self.overrides)}
        except TypeError as exc:
            # Sorting mixed key types is where a non-string key surfaces. Refused
            # here rather than deep inside configuration resolution, so the
            # message names the SDK argument the caller actually passed.
            message = "configuration override keys must be dotted strings"
            raise SDKConfigurationError(
                message,
                code=SDKErrorCode.CONFIGURATION,
                context={"keys": [repr(key) for key in self.overrides]},
                cause=exc,
            ) from exc
        object.__setattr__(self, "overrides", ordered)

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this declaration.

        Returns:
            A JSON-ready mapping. The root is rendered as text so the mapping is
            serialisable on any platform.
        """
        return {
            "profile": self.profile,
            "root": None if self.root is None else str(self.root),
            "overrides": dict(self.overrides),
            "setup_logging": self.setup_logging,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class ClientConfig:
    """What a client is permitted to do, and which contract it was written for.

    Attributes:
        api_version: The API version the integration was written against.
            Checked at construction by :class:`~aqrp.sdk.client.AQRPClient`, so a
            mismatch surfaces at start-up rather than at the first unfamiliar
            call.
        platform: Which platform instance to build.
        capabilities: The capabilities this client may use. ``None`` means
            "whatever is available", which is discovered. A caller who names a
            set gets **exactly** that set: naming a capability the deployment
            does not have is a configuration error, and *omitting* one the
            deployment does have is a deliberate restriction the SDK honours.
        actor: The default actor recorded on every call this client makes.
        strict_capabilities: Whether requesting an unavailable capability is an
            error at construction. ``True`` by default, because discovering at
            call time that a client was never able to do the thing is the
            failure this record exists to prevent.

    Raises:
        SDKConfigurationError: If a requested capability is unavailable and
            ``strict_capabilities`` is set.

    Example:
        >>> config = ClientConfig(actor="research-notebook")
        >>> config.api_version
        '1.0'
        >>> restricted = ClientConfig(capabilities=(Capability.STATISTICS,))
        >>> restricted.resolve_capabilities().names
        ('statistics',)
    """

    api_version: str = API_VERSION
    platform: AQRPConfig = field(default_factory=AQRPConfig)
    capabilities: Sequence[Capability] | None = None
    actor: str = ""
    strict_capabilities: bool = True

    def __post_init__(self) -> None:
        """Normalise the requested capability list."""
        if self.capabilities is not None:
            object.__setattr__(self, "capabilities", tuple(self.capabilities))
        object.__setattr__(self, "actor", self.actor.strip())

    def resolve_capabilities(self) -> CapabilitySet:
        """Return the capability set this client will actually have.

        Returns:
            Everything discoverable when none was requested; otherwise exactly
            what was requested, intersected with what exists. A restriction is
            honoured downward — a client asking for less than the deployment
            offers gets less, which is how an integration that must never reach
            a broker is prevented from doing so structurally.

        Raises:
            SDKConfigurationError: If a requested capability is unavailable and
                :attr:`strict_capabilities` is set. Refused at construction so
                the failure names the configuration rather than the call.
        """
        discovered = CapabilitySet.discover()
        if self.capabilities is None:
            return discovered
        requested = set(self.capabilities)
        missing = sorted(str(item) for item in requested - discovered.available)
        if missing and self.strict_capabilities:
            message = "this client requested capabilities the deployment does not provide"
            raise SDKConfigurationError(
                message,
                code=SDKErrorCode.CONFIGURATION,
                context={
                    "requested": sorted(str(item) for item in requested),
                    "missing": missing,
                    "available": list(discovered.names),
                    "reasons": {
                        name: discovered.unavailable.get(name, "not registered") for name in missing
                    },
                },
            )
        granted = requested & discovered.available
        withheld = {
            str(item): "not requested by this client's configuration"
            for item in discovered.available - granted
        }
        return CapabilitySet.of(*granted, unavailable={**dict(discovered.unavailable), **withheld})

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this client declaration.

        Returns:
            A JSON-ready mapping.
        """
        return {
            "api_version": self.api_version,
            "platform": self.platform.to_dict(),
            "capabilities": (
                None
                if self.capabilities is None
                else sorted(str(item) for item in self.capabilities)
            ),
            "actor": self.actor,
            "strict_capabilities": self.strict_capabilities,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class SessionConfig:
    """How one session behaves for its lifetime.

    Attributes:
        start_components: Whether to start the platform's lifecycle components
            on entry. ``True`` for a session that will run work; ``False`` for
            one that only inspects configuration and capability, where starting
            a database pool would be an unwanted side effect of asking a
            question.
        default_context: The request context applied to calls that supply none.
            Frozen and shared by value, so no call can alter what a later one
            sees.

    Example:
        >>> config = SessionConfig(default_context=RequestContext(actor="cli"))
        >>> config.default_context.actor
        'cli'
        >>> SessionConfig().start_components
        True
    """

    start_components: bool = True
    default_context: RequestContext = field(default_factory=RequestContext)

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this session declaration.

        Returns:
            A JSON-ready mapping.
        """
        return {
            "start_components": self.start_components,
            "default_context": self.default_context.to_dict(),
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class ConnectionConfig:
    """How an external system is reached — declared, and credential-free.

    Today this describes a MetaTrader 5 terminal. It is deliberately thin: it
    names what to connect to, and :class:`~aqrp.sdk.services.mt5.MT5Service`
    converts it into Module 030's own
    :class:`~aqrp.mt5.terminal.MT5ConnectionConfig`, which is where the real
    validation lives.

    **There is no password field.** A credential is supplied at the moment of
    connecting, as Module 030's :class:`~aqrp.mt5.terminal.Secret`, and is never
    held on a configuration object that a caller might log, pickle or write into
    an experiment record.

    Attributes:
        label: The caller's own name for this connection. Required — it is part
            of Module 030's connection identity, so two connectors against the
            same account for different purposes stay distinguishable in every
            record they produce.
        terminal_path: The terminal to start, or ``""`` to attach to whatever
            MetaTrader's own default resolves to. **Never searched for**: a
            connector that discovered a terminal could attach to somebody
            else's.
        login: The account number, when a login is to be attempted.
        server: The broker's trade server name, exactly as the broker spells it.
        timeout_seconds: The deadline on a single terminal call.
        broker_label: The caller's name for the broker, carried onto every
            provenance record.
        symbol_aliases: Caller-declared exact symbol spellings, such as
            ``{"EURUSD": "EURUSD.r"}``. Applied exactly; there is no fuzzy
            matching, because a resolver that guessed would eventually route an
            order to an instrument nobody named.

    Raises:
        SDKConfigurationError: If the label is blank or the timeout is not
            positive.

    Example:
        >>> conn = ConnectionConfig(label="demo", server="Example-Demo")
        >>> conn.label
        'demo'
        >>> "password" in conn.to_dict()
        False
    """

    label: str
    terminal_path: str = ""
    login: int | None = None
    server: str = ""
    timeout_seconds: float = 60.0
    broker_label: str = ""
    symbol_aliases: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Normalise and validate the declaration.

        Raises:
            SDKConfigurationError: If the label is blank or the timeout is not
                positive.
        """
        label = self.label.strip()
        if not label:
            message = "a connection config requires a non-empty label"
            raise SDKConfigurationError(message, code=SDKErrorCode.CONFIGURATION)
        if self.timeout_seconds <= 0:
            message = "a connection timeout must be positive"
            raise SDKConfigurationError(
                message,
                code=SDKErrorCode.CONFIGURATION,
                context={"label": label, "timeout_seconds": self.timeout_seconds},
            )
        object.__setattr__(self, "label", label)
        object.__setattr__(self, "terminal_path", self.terminal_path.strip())
        object.__setattr__(self, "server", self.server.strip())
        object.__setattr__(self, "broker_label", self.broker_label.strip())
        object.__setattr__(
            self,
            "symbol_aliases",
            {str(key): str(self.symbol_aliases[key]) for key in sorted(self.symbol_aliases)},
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this connection declaration.

        Returns:
            A JSON-ready mapping. No credential appears, because none is held.
        """
        return {
            "label": self.label,
            "terminal_path": self.terminal_path,
            "login": self.login,
            "server": self.server,
            "timeout_seconds": self.timeout_seconds,
            "broker_label": self.broker_label,
            "symbol_aliases": dict(self.symbol_aliases),
        }
