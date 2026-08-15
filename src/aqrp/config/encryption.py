"""Encryption hooks for configuration values.

This module deliberately ships **no cryptography**. It ships the *seam* where a
deployment plugs its own in.

That is the honest design. Bundling a hand-rolled cipher, or a dependency chosen
for convenience, would give the appearance of protection while binding every
future deployment to whichever primitive happened to be fashionable when this
module was written. Key management, rotation, algorithm choice and compliance
are properties of a deployment, not of a research platform.

What the platform does provide:

* :class:`ConfigCipher` - the contract an implementation satisfies;
* :class:`NullCipher` - the explicit no-op, which reports ``encrypts = False``
  so nothing can mistake it for protection;
* a marker convention (``enc:<payload>``) so an encrypted value is recognisable
  in a committed file at a glance;
* :func:`decrypt_value`, the one place a marked value is unwrapped.

To use encryption, implement :class:`ConfigCipher` and register the instance
with the configuration manager. See ``docs/CONFIGURATION.md``.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from aqrp.core.errors import ConfigurationError

__all__ = [
    "ENCRYPTED_PREFIX",
    "ConfigCipher",
    "NullCipher",
    "decrypt_value",
    "is_encrypted",
]

#: Marks a configuration value as ciphertext. Chosen to match the ``scheme:``
#: shape the secret references already use, so one glance at a committed file
#: distinguishes a plain value, a reference and ciphertext.
ENCRYPTED_PREFIX = "enc:"


@runtime_checkable
class ConfigCipher(Protocol):
    """Encrypts and decrypts configuration values.

    Implementations are supplied by a deployment. The platform never chooses an
    algorithm, generates a key, or persists one.
    """

    @property
    def name(self) -> str:
        """Return a short identifier, recorded in diagnostics.

        The name is written into the run manifest so a stored result can state
        which cipher its configuration was protected with - relevant when a key
        is rotated and old material must be re-read.
        """
        ...

    @property
    def encrypts(self) -> bool:
        """Return whether this implementation actually protects anything.

        :class:`NullCipher` returns ``False``. Production start-up checks this,
        so a deployment cannot believe it has encryption when it has a
        placeholder.
        """
        ...

    def encrypt(self, plaintext: str) -> str:
        """Return the ciphertext payload for a value.

        Args:
            plaintext: The value to protect.

        Returns:
            The payload, *without* the ``enc:`` prefix - wrapping is the
            platform's job, so an implementation cannot get the marker wrong.
        """
        ...

    def decrypt(self, payload: str) -> str:
        """Return the plaintext for a ciphertext payload.

        Args:
            payload: The payload, without the ``enc:`` prefix.

        Returns:
            The recovered value.

        Raises:
            ConfigurationError: If the payload cannot be decrypted - a wrong
                key, a corrupt value, or material encrypted under a rotated key.
        """
        ...


class NullCipher:
    """The explicit no-op cipher.

    Exists so that the seam is always populated and callers never branch on
    ``None``. It reports ``encrypts = False``, and the production start-up check
    refuses to proceed with encrypted values while it is installed - which is
    what stops "we configured encryption" from meaning "we configured nothing".

    Example:
        >>> cipher = NullCipher()
        >>> cipher.encrypts
        False
        >>> cipher.decrypt(cipher.encrypt("value"))
        'value'
    """

    __slots__ = ()

    @property
    def name(self) -> str:
        """Return the cipher name."""
        return "null"

    @property
    def encrypts(self) -> bool:
        """Return ``False``: this implementation protects nothing."""
        return False

    def encrypt(self, plaintext: str) -> str:
        """Return the value unchanged.

        Args:
            plaintext: The value.

        Returns:
            The same value. Marked with the ``enc:`` prefix by the caller, which
            makes it obvious in a committed file that something is meant to be
            encrypted here and is not.
        """
        return plaintext

    def decrypt(self, payload: str) -> str:
        """Return the payload unchanged.

        Args:
            payload: The payload.

        Returns:
            The same value.
        """
        return payload


def is_encrypted(value: str) -> bool:
    """Return whether a configuration value is marked as ciphertext.

    Args:
        value: The configured value.

    Returns:
        ``True`` when the value carries the ``enc:`` marker.

    Example:
        >>> is_encrypted("enc:AAAA"), is_encrypted("plain")
        (True, False)
    """
    return value.startswith(ENCRYPTED_PREFIX)


def decrypt_value(value: str, cipher: ConfigCipher) -> str:
    """Decrypt a value if it is marked, otherwise return it unchanged.

    The single point at which ciphertext becomes plaintext, so that adding a
    cipher does not require every consumer of configuration to learn about one.

    Args:
        value: The configured value, possibly marked.
        cipher: The installed cipher.

    Returns:
        The plaintext.

    Raises:
        ConfigurationError: If the value is marked but the installed cipher
            cannot decrypt it, or if it is marked while the null cipher is
            installed - which means the deployment believes it has encryption
            and does not.
    """
    if not is_encrypted(value):
        return value

    payload = value[len(ENCRYPTED_PREFIX) :]
    if not cipher.encrypts:
        message = "configuration holds an encrypted value but no cipher is installed"
        raise ConfigurationError(
            message,
            context={
                "cipher": cipher.name,
                "hint": "register a ConfigCipher implementation with the configuration manager",
            },
        )
    try:
        return cipher.decrypt(payload)
    except ConfigurationError:
        raise
    except Exception as exc:
        message = "configuration value could not be decrypted"
        raise ConfigurationError(
            message,
            context={"cipher": cipher.name, "reason": str(exc)},
            cause=exc,
        ) from exc
