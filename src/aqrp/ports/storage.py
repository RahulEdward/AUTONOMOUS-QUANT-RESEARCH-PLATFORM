"""Storage boundaries.

Two contracts, deliberately separated because their implementations differ by
orders of magnitude in size and lifetime:

* :class:`DocumentStore` - small structured records that are read back by key
  and queried by prefix: experiment metadata, run manifests, knowledge-base
  entries. Backed by JSON files today and by a relational store later.
* :class:`BlobStore` - large opaque payloads addressed by key: serialised
  models, cached feature frames, rendered charts. Backed by the filesystem
  today and by object storage later.

Both are :class:`~typing.Protocol` classes rather than abstract base classes.
An adapter satisfies the contract by having the right methods, with no import
of this module and no inheritance - so an adapter can live in a plugin, or wrap
a third-party client, without the platform's type hierarchy reaching into it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

__all__ = ["BlobStore", "DocumentStore"]


@runtime_checkable
class DocumentStore(Protocol):
    """Key-addressed storage for small structured documents.

    Keys are slash-separated paths (``experiments/exp-2026.../manifest``). The
    hierarchy is part of the contract because listing by prefix is how the
    platform enumerates an experiment's artefacts without a query language.
    """

    def put(self, key: str, document: Mapping[str, Any]) -> None:
        """Store a document, replacing any existing one at that key.

        Args:
            key: Slash-separated document key.
            document: The document. Must be JSON-serialisable.

        Raises:
            SerializationError: If the document cannot be serialised.
            ValidationError: If the key is malformed.
        """
        ...

    def get(self, key: str) -> Mapping[str, Any]:
        """Retrieve a document.

        Args:
            key: Slash-separated document key.

        Returns:
            The stored document.

        Raises:
            NotFoundError: If no document exists at that key.
        """
        ...

    def exists(self, key: str) -> bool:
        """Return whether a document exists at ``key``.

        Args:
            key: Slash-separated document key.

        Returns:
            ``True`` when a document is stored there.
        """
        ...

    def delete(self, key: str) -> bool:
        """Remove a document.

        Args:
            key: Slash-separated document key.

        Returns:
            ``True`` when a document was removed, ``False`` when there was
            nothing to remove. Deleting a missing document is not an error:
            clean-up paths run after partial failures and must be idempotent.
        """
        ...

    def list_keys(self, prefix: str = "") -> Iterator[str]:
        """Enumerate stored keys under a prefix.

        Args:
            prefix: Key prefix; empty enumerates everything.

        Yields:
            Keys in lexicographic order. Ordering is part of the contract so
            that listings are reproducible across implementations.
        """
        ...


@runtime_checkable
class BlobStore(Protocol):
    """Key-addressed storage for large opaque payloads."""

    def put_bytes(self, key: str, payload: bytes) -> str:
        """Store a payload.

        Args:
            key: Slash-separated blob key.
            payload: The bytes to store.

        Returns:
            The payload's content fingerprint, which the caller records so a
            later read can be verified against what was written.
        """
        ...

    def get_bytes(self, key: str) -> bytes:
        """Retrieve a payload.

        Args:
            key: Slash-separated blob key.

        Returns:
            The stored bytes.

        Raises:
            NotFoundError: If no blob exists at that key.
        """
        ...

    def exists(self, key: str) -> bool:
        """Return whether a blob exists at ``key``.

        Args:
            key: Slash-separated blob key.

        Returns:
            ``True`` when a blob is stored there.
        """
        ...

    def delete(self, key: str) -> bool:
        """Remove a blob.

        Args:
            key: Slash-separated blob key.

        Returns:
            ``True`` when a blob was removed.
        """
        ...
