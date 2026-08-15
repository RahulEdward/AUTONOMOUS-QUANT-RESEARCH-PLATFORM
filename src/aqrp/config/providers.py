"""Secret management interface.

Module 001 shipped secret *references* (``env:``, ``file:``, ``literal:``)
resolved by one function. Module 003 turns that into an interface, because a
deployment will eventually keep its secrets somewhere the platform has never
heard of - Vault, AWS Secrets Manager, a hardware module - and it must be able
to say so without a change to platform code.

:class:`SecretProvider` is the contract. Three implementations ship:

===========================  ===============================================
:class:`EnvironmentProvider` Reads process environment variables.
:class:`FileSecretProvider`  Reads files from a mounted secrets directory.
:class:`CompositeProvider`   Tries several in order; the escape hatch that
                             lets a deployment migrate one secret at a time.
===========================  ===============================================

Two rules hold across every implementation:

* **A resolved secret is a** :class:`~pydantic.SecretStr`. Its ``repr`` is
  masked, which is what stops a value reaching a log line through an error
  context or a debug dump - the two paths by which secrets actually leak.
* **An empty secret is an error.** It comes from an unset variable rather than
  from a deliberate choice, and failing at start-up is far cheaper than failing
  on the first authenticated call.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from pydantic import SecretStr

from aqrp.core.errors import ConfigurationError, NotFoundError
from aqrp.utils.paths import resolve_under

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from aqrp.core.types import PathLike

__all__ = [
    "CompositeProvider",
    "EnvironmentProvider",
    "FileSecretProvider",
    "SecretProvider",
]


@runtime_checkable
class SecretProvider(Protocol):
    """A source of secret values."""

    @property
    def name(self) -> str:
        """Return a short name, used in diagnostics and error context."""
        ...

    def get(self, key: str) -> SecretStr:
        """Return a secret.

        Args:
            key: The secret's name in this provider's namespace.

        Returns:
            The secret, masked in its ``repr``.

        Raises:
            NotFoundError: If the provider does not hold that secret.
            ConfigurationError: If it holds it but cannot read it, or the value
                is empty.
        """
        ...

    def has(self, key: str) -> bool:
        """Return whether the provider holds a secret.

        Args:
            key: The secret's name.

        Returns:
            ``True`` when :meth:`get` would succeed. Provided so a caller can
            probe without triggering an audit log entry in providers that record
            reads.
        """
        ...


def _require_non_empty(value: str, *, key: str, provider: str) -> SecretStr:
    """Wrap a resolved value, rejecting an empty one.

    Args:
        value: The raw secret text.
        key: The secret's name, for error context.
        provider: The provider that produced it.

    Returns:
        The wrapped secret.

    Raises:
        ConfigurationError: If the value is empty.
    """
    if not value:
        message = "secret resolved to an empty value"
        raise ConfigurationError(message, context={"key": key, "provider": provider})
    return SecretStr(value)


class EnvironmentProvider:
    """Reads secrets from process environment variables.

    The default provider, and the one a container orchestrator populates.

    Example:
        >>> provider = EnvironmentProvider(environ={"AQRP_TOKEN": "abc"})
        >>> provider.get("AQRP_TOKEN").get_secret_value()
        'abc'
        >>> provider.has("ABSENT")
        False
    """

    def __init__(self, *, prefix: str = "", environ: Mapping[str, str] | None = None) -> None:
        """Initialise the provider.

        Args:
            prefix: Prepended to every key before lookup, so a deployment can
                namespace its secrets without every caller repeating it.
            environ: Environment mapping to read; defaults to the process
                environment.
        """
        self._prefix = prefix
        self._environ = environ if environ is not None else os.environ

    @property
    def name(self) -> str:
        """Return the provider name."""
        return "environment"

    def get(self, key: str) -> SecretStr:
        """Return a secret from the environment.

        Args:
            key: Variable name, after the prefix.

        Returns:
            The secret.

        Raises:
            NotFoundError: If the variable is unset.
            ConfigurationError: If it is set but empty.
        """
        variable = f"{self._prefix}{key}"
        if variable not in self._environ:
            message = "secret environment variable is not set"
            raise NotFoundError(message, context={"variable": variable, "provider": self.name})
        return _require_non_empty(self._environ[variable], key=variable, provider=self.name)

    def has(self, key: str) -> bool:
        """Return whether the variable is set and non-empty.

        Args:
            key: Variable name, after the prefix.

        Returns:
            ``True`` when the secret is available.
        """
        return bool(self._environ.get(f"{self._prefix}{key}"))


class FileSecretProvider:
    r"""Reads secrets from files in a mounted directory.

    This is the form container runtimes and orchestrators use: one file per
    secret, mounted read-only. The trailing newline that every text editor adds
    is stripped, because it is never part of the secret and produces
    authentication failures that are extremely tedious to diagnose.

    Example:
        >>> import tempfile
        >>> from pathlib import Path
        >>> with tempfile.TemporaryDirectory() as tmp:
        ...     _ = (Path(tmp) / "token").write_text("abc\n", encoding="utf-8")
        ...     provider = FileSecretProvider(tmp)
        ...     provider.get("token").get_secret_value()
        'abc'
    """

    def __init__(self, directory: PathLike) -> None:
        """Initialise the provider.

        Args:
            directory: Directory holding one file per secret. It is not
                required to exist at construction: a deployment may mount it
                later, and refusing to build the provider would make the
                platform unable to report *why* a secret is missing.
        """
        self._directory = Path(directory).expanduser()

    @property
    def name(self) -> str:
        """Return the provider name."""
        return "file"

    @property
    def directory(self) -> Path:
        """Return the directory this provider reads."""
        return self._directory

    def get(self, key: str) -> SecretStr:
        """Return a secret from a file.

        Args:
            key: File name within the secrets directory.

        Returns:
            The secret, with any trailing newline stripped.

        Raises:
            NotFoundError: If no such file exists.
            ConfigurationError: If the file cannot be read, the key would
                escape the secrets directory, or the value is empty.
        """
        path = self._path_for(key)
        if not path.is_file():
            message = "secret file not found"
            raise NotFoundError(
                message, context={"key": key, "path": str(path), "provider": self.name}
            )
        try:
            raw = path.read_text(encoding="utf-8").rstrip("\r\n")
        except OSError as exc:
            message = "cannot read secret file"
            raise ConfigurationError(
                message,
                context={"key": key, "path": str(path), "reason": str(exc)},
                cause=exc,
            ) from exc
        return _require_non_empty(raw, key=key, provider=self.name)

    def has(self, key: str) -> bool:
        """Return whether a secret file exists.

        Args:
            key: File name within the secrets directory.

        Returns:
            ``True`` when the file is present. A malformed key returns
            ``False`` rather than raising, so a probe never becomes an error.
        """
        try:
            return self._path_for(key).is_file()
        except ConfigurationError:
            return False

    def _path_for(self, key: str) -> Path:
        """Map a secret name onto a path inside the secrets directory.

        Args:
            key: The secret name.

        Returns:
            The resolved path.

        Raises:
            ConfigurationError: If the key would escape the directory. Secret
                names can arrive from configuration, so this is the choke point
                that stops a crafted name reading an arbitrary file.
        """
        try:
            return resolve_under(self._directory, key)
        except Exception as exc:
            message = "secret name is not a valid file name"
            raise ConfigurationError(
                message, context={"key": key, "directory": str(self._directory)}, cause=exc
            ) from exc


class CompositeProvider:
    """Tries several providers in order and returns the first hit.

    The mechanism that lets a deployment migrate one secret at a time: point the
    composite at the new store first and the old one second, move secrets across
    at whatever pace suits, and remove the fallback when it stops being hit.

    Example:
        >>> primary = EnvironmentProvider(environ={})
        >>> fallback = EnvironmentProvider(environ={"TOKEN": "abc"})
        >>> CompositeProvider((primary, fallback)).get("TOKEN").get_secret_value()
        'abc'
    """

    def __init__(self, providers: Sequence[SecretProvider], *, name: str = "composite") -> None:
        """Initialise the composite.

        Args:
            providers: Providers to consult, in priority order.
            name: Diagnostic name.

        Raises:
            ConfigurationError: If no providers are supplied. An empty
                composite would answer "not found" to everything, which looks
                exactly like a correctly configured store with no secrets in it.
        """
        if not providers:
            message = "a composite secret provider needs at least one provider"
            raise ConfigurationError(message, context={"name": name})
        self._providers = tuple(providers)
        self._name = name

    @property
    def name(self) -> str:
        """Return the provider name."""
        return self._name

    @property
    def providers(self) -> tuple[SecretProvider, ...]:
        """Return the providers, in priority order."""
        return self._providers

    def get(self, key: str) -> SecretStr:
        """Return a secret from the first provider that holds it.

        Args:
            key: The secret's name.

        Returns:
            The secret.

        Raises:
            NotFoundError: If no provider holds it. The error lists every
                provider consulted, so an operator can see where to put it.
        """
        for provider in self._providers:
            if provider.has(key):
                return provider.get(key)
        message = "no provider holds this secret"
        raise NotFoundError(
            message,
            context={"key": key, "consulted": [provider.name for provider in self._providers]},
        )

    def has(self, key: str) -> bool:
        """Return whether any provider holds the secret.

        Args:
            key: The secret's name.

        Returns:
            ``True`` when at least one provider has it.
        """
        return any(provider.has(key) for provider in self._providers)
