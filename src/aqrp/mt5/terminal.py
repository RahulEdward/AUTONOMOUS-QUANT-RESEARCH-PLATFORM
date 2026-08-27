"""Which terminal, which account, which server - declared, never discovered.

Three records.

:class:`MT5TerminalIdentity`
    What the terminal *says about itself* once it is running: build number, path,
    company, the name it gives its own data directory. Read from the terminal and
    recorded verbatim; nothing here is derived and nothing is normalised, because
    a build number written down differently from how the terminal spells it is a
    build number that cannot be matched against a broker's release notes.

:class:`MT5ConnectionConfig`
    What a caller supplies *before* anything is running: which terminal to start,
    which account to log in as, which server, how long to wait. Immutable and
    fingerprintable, with one field deliberately excluded from both.

:class:`MT5Terminal`
    The two together, plus the capabilities that terminal was declared to have.

**The password.** :class:`MT5ConnectionConfig` holds it as a
:class:`~aqrp.mt5.terminal.Secret`, which is not a string: it does not render in
``repr``, does not appear in ``to_dict``, and is not an input to any digest. This
is not decoration. A connection config is exactly the sort of value that ends up
in a log line, an experiment record or an error context, and the platform's error
type carries a ``context`` mapping that is rendered on failure. A credential
kept in a plain field reaches all three eventually.

**Terminal discovery is a caller's job, not this module's.** There is no search
of ``Program Files``, no registry read and no "find the running terminal". A
connector that discovered a terminal could attach to somebody else's - the exact
failure guarantee 4 forbids - and on a machine with a demo and a live terminal
installed side by side, it would do so about half the time. The path is declared,
or the platform default is used and *recorded as* the platform default.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

from aqrp.mt5.capabilities import MT5Capabilities
from aqrp.mt5.errors import MT5SpecError
from aqrp.mt5.identity import connection_identity
from aqrp.mt5.serialization import (
    field_int,
    field_mapping,
    field_number,
    field_str,
    read_schema_version,
    require_text,
    sorted_mapping,
    stamp,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = [
    "DEFAULT_TIMEOUT_SECONDS",
    "MT5ConnectionConfig",
    "MT5Terminal",
    "MT5TerminalIdentity",
    "Secret",
]

#: The default deadline on a single transport call, in seconds. Sixty because
#: MetaTrader's own initialise timeout is 60,000 milliseconds; matching it means
#: this layer's deadline does not silently pre-empt the terminal's own.
DEFAULT_TIMEOUT_SECONDS: Final[float] = 60.0

#: What a secret renders as, everywhere a secret might be rendered.
_REDACTED: Final[str] = "<redacted>"


@dataclass(frozen=True, slots=True)
class Secret:
    """A credential that does not render.

    Attributes:
        _value: The credential. Private, and reachable only through
            :meth:`reveal`, which is a name that shows up in a code review.

    Example:
        >>> secret = Secret("hunter2")
        >>> repr(secret)
        'Secret(<redacted>)'
        >>> str(secret)
        '<redacted>'
        >>> secret.reveal()
        'hunter2'
        >>> secret.is_empty
        False
    """

    _value: str = ""

    def __repr__(self) -> str:
        """Return a representation with the credential removed.

        Returns:
            The redacted form. ``repr`` is what a debugger, a traceback and a
            structured log line all reach for, which is why this is overridden
            rather than trusted not to be called.
        """
        return f"Secret({_REDACTED})"

    def __str__(self) -> str:
        """Return the redacted form.

        Returns:
            ``"<redacted>"``, so an f-string cannot leak the credential either.
        """
        return _REDACTED

    @property
    def is_empty(self) -> bool:
        """Return whether any credential was supplied.

        Returns:
            ``True`` when nothing was supplied - which is normal, since a
            terminal already logged in needs no password from this layer.
        """
        return not self._value

    def reveal(self) -> str:
        """Return the credential itself.

        Returns:
            The stored text. The only way out, and named so that every place the
            credential is used is greppable.
        """
        return self._value


@dataclass(frozen=True, slots=True, kw_only=True)
class MT5TerminalIdentity:
    """What a running terminal says about itself.

    Every field is recorded exactly as the terminal reported it. Nothing is
    normalised, corrected or defaulted, because this record's whole purpose is to
    be the thing a later reader compares against a broker's own documentation.

    Attributes:
        name: The terminal's product name.
        company: The broker or vendor the terminal is branded for.
        path: The terminal's installation path, as it reported it.
        data_path: The terminal's data directory.
        build: The terminal build number. ``None`` when the terminal did not
            report one, which is different from build zero.
        version: The version text, when one was reported.
        connected: Whether the terminal reported itself connected to its trade
            server at the moment it was asked. A reading, not a live property:
            it was true when it was read and this record does not re-check it.
        trade_allowed: Whether the terminal reported that algorithmic trading is
            permitted. Frequently ``False`` on a fresh install, and the cause of
            an order-send failure that looks like a broker rejection.
        extra: Anything else the terminal reported, kept rather than discarded.

    Raises:
        MT5SpecError: If ``extra`` is not canonically serialisable.

    Example:
        >>> identity = MT5TerminalIdentity(
        ...     name="MetaTrader 5", company="Example Broker Ltd", build=4260
        ... )
        >>> identity.describe()
        'MetaTrader 5 build 4260 (Example Broker Ltd)'
    """

    name: str = ""
    company: str = ""
    path: str = ""
    data_path: str = ""
    build: int | None = None
    version: str = ""
    connected: bool | None = None
    trade_allowed: bool | None = None
    extra: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Sort the extra mapping so the record serialises deterministically.

        Raises:
            MT5SpecError: If ``extra`` is not a mapping.
        """
        try:
            extra = dict(self.extra)
        except (TypeError, ValueError) as exc:
            message = "an MT5 terminal identity's extra fields must be a mapping"
            raise MT5SpecError(message, context={"found": type(self.extra).__name__}) from exc
        object.__setattr__(self, "extra", sorted_mapping(extra))

    def describe(self) -> str:
        """Return a one-line human description of the terminal.

        Returns:
            The product name, the build where one was reported, and the company.
            Fields the terminal did not report are omitted rather than rendered
            as blanks, so the line never asserts a build of nothing.
        """
        parts = [self.name or "unidentified MetaTrader terminal"]
        if self.build is not None:
            parts.append(f"build {self.build}")
        text = " ".join(parts)
        return f"{text} ({self.company})" if self.company else text

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this identity.

        Returns:
            The identity, schema-stamped.
        """
        return stamp(
            {
                "name": self.name,
                "company": self.company,
                "path": self.path,
                "data_path": self.data_path,
                "build": self.build,
                "version": self.version,
                "connected": self.connected,
                "trade_allowed": self.trade_allowed,
                "extra": dict(self.extra),
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MT5TerminalIdentity:
        """Rebuild an identity from its canonical mapping.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The identity.

        Raises:
            MT5SpecError: If the schema version is unsupported or a field has
                the wrong type.
        """
        read_schema_version(payload, record="mt5 terminal identity")
        connected = payload.get("connected")
        trade_allowed = payload.get("trade_allowed")
        return cls(
            name=field_str(payload, "name"),
            company=field_str(payload, "company"),
            path=field_str(payload, "path"),
            data_path=field_str(payload, "data_path"),
            build=field_int(payload, "build"),
            version=field_str(payload, "version"),
            connected=None if connected is None else bool(connected),
            trade_allowed=None if trade_allowed is None else bool(trade_allowed),
            extra=field_mapping(payload, "extra"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class MT5ConnectionConfig:
    """Everything needed to open one terminal session, declared by the caller.

    Attributes:
        label: The caller's own name for this connection - ``"live-eu"``,
            ``"demo"``, ``"research"``. Part of the connection identity, so two
            connectors against the same account for different purposes are
            distinguishable in every record they produce.
        terminal_path: The terminal executable to start, or ``""`` to attach to
            whichever terminal MetaTrader's own default resolves to. **Never
            searched for**: see this module's docstring.
        login: The account number. ``None`` when the terminal is already logged
            in and this layer should not attempt one.
        password: The credential, held as a :class:`Secret`. Excluded from
            ``to_dict`` and from every digest.
        server: The broker's trade server name, exactly as the broker spells it.
        timeout_seconds: The deadline on a single transport call. A deadline that
            expires produces an *unknown* outcome, never a failed one.
        portable: Whether to start the terminal in portable mode.
        broker_label: The caller's name for the broker, carried onto every data
            source this connection produces.
        metadata: Free-form annotations - a ticket number, an environment name.

    Raises:
        MT5SpecError: If the label is blank, the timeout is not positive, the
            login is not positive, or the metadata is not serialisable.

    Example:
        >>> config = MT5ConnectionConfig(label="demo", login=123456, server="Example-Demo")
        >>> config.connection_id.startswith("mc-")
        True
        >>> "password" in config.to_dict()
        False
        >>> twin = MT5ConnectionConfig(label="demo", login=123456, server="Example-Demo")
        >>> twin.connection_id == config.connection_id
        True
    """

    label: str
    terminal_path: str = ""
    login: int | None = None
    password: Secret = field(default_factory=Secret, repr=False, compare=False)
    server: str = ""
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    portable: bool = False
    broker_label: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Normalise and validate the declaration.

        Raises:
            MT5SpecError: If the label is blank, the timeout is not positive, the
                login is not a positive account number, or the metadata cannot be
                canonically serialised.
        """
        object.__setattr__(
            self,
            "label",
            require_text(self.label, field="label", subject="an MT5 connection config"),
        )
        object.__setattr__(self, "terminal_path", self.terminal_path.strip())
        object.__setattr__(self, "server", self.server.strip())
        object.__setattr__(self, "broker_label", self.broker_label.strip())
        if self.timeout_seconds <= 0:
            message = "an MT5 connection timeout must be positive"
            raise MT5SpecError(
                message, context={"label": self.label, "timeout_seconds": self.timeout_seconds}
            )
        if self.login is not None and self.login <= 0:
            message = "an MT5 login must be a positive account number"
            raise MT5SpecError(message, context={"label": self.label, "login": self.login})
        object.__setattr__(self, "metadata", sorted_mapping(dict(self.metadata)))

    @property
    def connection_id(self) -> str:
        """Return the identity of the terminal session this config describes.

        Returns:
            The ``mc-`` identifier, derived from the terminal path, the login,
            the server and the label - and from nothing else. The credential is
            not an input, and neither is any clock. Two processes opening the
            same session agree on this string, which is what lets a record
            written by one be matched against a record written by the other.

        Raises:
            MT5SpecError: If the identity payload cannot be serialised.
        """
        return connection_identity(
            terminal_path=self.terminal_path,
            login=self.login,
            server=self.server,
            label=self.label,
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this config, **without the secret**.

        Returns:
            The declaration, schema-stamped. The password is absent - not
            redacted, not empty-stringed, absent - because a key that is present
            with a placeholder value is a key somebody will one day populate.
        """
        return stamp(
            {
                "label": self.label,
                "terminal_path": self.terminal_path,
                "login": self.login,
                "server": self.server,
                "timeout_seconds": self.timeout_seconds,
                "portable": self.portable,
                "broker_label": self.broker_label,
                "metadata": dict(self.metadata),
                "connection_id": self.connection_id,
            }
        )

    @classmethod
    def from_dict(
        cls, payload: Mapping[str, Any], *, password: Secret | None = None
    ) -> MT5ConnectionConfig:
        """Rebuild a config from its canonical mapping.

        Args:
            payload: The mapping produced by :meth:`to_dict`.
            password: The credential, which the mapping never contains and which
                the caller must therefore supply from wherever they keep it.

        Returns:
            The config.

        Raises:
            MT5SpecError: If the schema version is unsupported or a field is
                malformed.
        """
        read_schema_version(payload, record="mt5 connection config")
        timeout = field_number(payload, "timeout_seconds")
        return cls(
            label=field_str(payload, "label"),
            terminal_path=field_str(payload, "terminal_path"),
            login=field_int(payload, "login"),
            password=password if password is not None else Secret(),
            server=field_str(payload, "server"),
            timeout_seconds=DEFAULT_TIMEOUT_SECONDS if timeout is None else timeout,
            portable=bool(payload.get("portable", False)),
            broker_label=field_str(payload, "broker_label"),
            metadata=field_mapping(payload, "metadata"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class MT5Terminal:
    """A configured terminal, what it reported about itself, and what it can do.

    The value an adapter is built from. It pairs the caller's declaration with
    the terminal's own account of itself, and keeps them apart: ``config`` is
    what somebody asked for and ``identity`` is what turned up, and the two are
    not always the same terminal.

    Attributes:
        config: The caller's declaration.
        identity: What the terminal reported once running. Empty until a
            connection has actually read it.
        capabilities: What this terminal, broker and transport were declared to
            support.

    Example:
        >>> terminal = MT5Terminal(config=MT5ConnectionConfig(label="demo"))
        >>> terminal.connection_id.startswith("mc-")
        True
        >>> terminal.is_identified
        False
    """

    config: MT5ConnectionConfig
    identity: MT5TerminalIdentity = field(default_factory=MT5TerminalIdentity)
    capabilities: MT5Capabilities = field(default_factory=MT5Capabilities)

    @property
    def connection_id(self) -> str:
        """Return the session identity, from the config.

        Returns:
            The ``mc-`` identifier. Taken from the declaration rather than from
            what the terminal reported, so that the identity of a request does
            not change when the terminal answers.
        """
        return self.config.connection_id

    @property
    def is_identified(self) -> bool:
        """Return whether the terminal has reported anything about itself.

        Returns:
            ``True`` once a running terminal supplied a name or a build.
        """
        return bool(self.identity.name or self.identity.build is not None)

    def with_identity(self, identity: MT5TerminalIdentity) -> MT5Terminal:
        """Return a new terminal record carrying what the terminal reported.

        Args:
            identity: What the running terminal said about itself.

        Returns:
            A new record. Immutable, so a connection that learns the build number
            hands back a new value rather than mutating one a caller is holding -
            which is what keeps two connectors from sharing terminal state.
        """
        return MT5Terminal(config=self.config, identity=identity, capabilities=self.capabilities)

    def with_capabilities(self, capabilities: MT5Capabilities) -> MT5Terminal:
        """Return a new terminal record carrying a different capability set.

        Args:
            capabilities: The declaration to carry.

        Returns:
            A new record.
        """
        return MT5Terminal(config=self.config, identity=self.identity, capabilities=capabilities)

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this terminal.

        Returns:
            The record, schema-stamped, with the credential absent throughout.
        """
        return stamp(
            {
                "config": self.config.to_dict(),
                "identity": self.identity.to_dict(),
                "capabilities": self.capabilities.to_dict(),
            }
        )
