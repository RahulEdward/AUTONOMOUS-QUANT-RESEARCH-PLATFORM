"""Secret resolution.

Secrets never appear in committed configuration. What appears is a *reference*
to where the secret lives, resolved at load time:

===================  ========================================================
``env:NAME``         Read from the environment variable ``NAME``.
``file:/path``       Read from a file; trailing newline stripped. This is the
                     form used by container secret mounts and by systemd
                     credentials.
``literal:VALUE``    An inline value. Permitted only outside production, for
                     local development against a throwaway service.
===================  ========================================================

Anything else is treated as a literal, which keeps existing plain values
working, but :func:`assert_no_literal_secrets` refuses that in production so
the leniency cannot ship.

Resolved secrets are held as :class:`~pydantic.SecretStr`, whose ``repr`` masks
the value. That is what stops a secret from reaching a log line through an
error context or a debug dump - the two paths by which secrets actually leak.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Final

from pydantic import SecretStr

from aqrp.core.errors import ConfigurationError

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = [
    "SECRET_SCHEMES",
    "assert_no_literal_secrets",
    "is_secret_reference",
    "resolve_secret",
]

#: Recognised reference schemes, in the form ``scheme:payload``.
SECRET_SCHEMES: Final[frozenset[str]] = frozenset({"env", "file", "literal"})


def is_secret_reference(value: str) -> bool:
    """Return whether a string is a scheme-qualified secret reference.

    Args:
        value: The configured value.

    Returns:
        ``True`` when the value begins with a recognised scheme.

    Example:
        >>> is_secret_reference("env:DATABASE_URL"), is_secret_reference("hunter2")
        (True, False)
    """
    scheme, separator, _ = value.partition(":")
    return bool(separator) and scheme in SECRET_SCHEMES


def resolve_secret(
    value: str,
    *,
    environ: Mapping[str, str] | None = None,
) -> SecretStr:
    """Resolve a secret reference to its value.

    Args:
        value: A reference (``env:NAME``, ``file:/path``, ``literal:VALUE``) or
            a bare literal.
        environ: Environment mapping to read; defaults to the process
            environment.

    Returns:
        The resolved secret, wrapped so it cannot be printed accidentally.

    Raises:
        ConfigurationError: If the reference names a variable or file that does
            not exist, or resolves to an empty value. An empty secret is always
            a mistake - it comes from an unset variable rather than a
            deliberate choice - and failing here is far cheaper than failing on
            the first authenticated call.

    Example:
        >>> resolve_secret("literal:hunter2").get_secret_value()
        'hunter2'
        >>> resolve_secret("env:HOME", environ={"HOME": "/root"}).get_secret_value()
        '/root'
    """
    source = environ if environ is not None else os.environ
    scheme, separator, payload = value.partition(":")

    if not separator or scheme not in SECRET_SCHEMES:
        resolved = value
    elif scheme == "literal":
        resolved = payload
    elif scheme == "env":
        variable = payload.strip()
        if variable not in source:
            message = "secret environment variable is not set"
            raise ConfigurationError(message, context={"variable": variable})
        resolved = source[variable]
    else:
        path = Path(payload.strip()).expanduser()
        try:
            resolved = path.read_text(encoding="utf-8").rstrip("\r\n")
        except OSError as exc:
            message = "cannot read secret file"
            raise ConfigurationError(
                message, context={"path": str(path), "reason": str(exc)}, cause=exc
            ) from exc

    if not resolved:
        message = "secret resolved to an empty value"
        raise ConfigurationError(message, context={"reference": _describe(value)})
    return SecretStr(resolved)


def assert_no_literal_secrets(values: Mapping[str, str]) -> None:
    """Verify that production secrets are references, not inline values.

    Args:
        values: Mapping of setting path to the configured raw value.

    Raises:
        ConfigurationError: If any value is a bare literal or uses the
            ``literal:`` scheme. Called by the production start-up path, which
            is where a secret committed "just for now" is caught before it
            reaches a shared deployment.
    """
    offenders = [
        path
        for path, raw in values.items()
        if not is_secret_reference(raw) or raw.startswith("literal:")
    ]
    if offenders:
        message = "inline secrets are not permitted in production"
        raise ConfigurationError(
            message,
            context={"settings": sorted(offenders), "use": sorted(SECRET_SCHEMES - {"literal"})},
        )


def _describe(reference: str) -> str:
    """Describe a reference without disclosing a literal value.

    Args:
        reference: The configured reference.

    Returns:
        The reference when it is a scheme-qualified pointer, or a redaction
        marker when it is a bare value - the point being that error messages
        about secrets must not print secrets.
    """
    return reference if is_secret_reference(reference) else "<literal>"
