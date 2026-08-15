"""Filesystem-backed document and blob stores.

These are the Module 001 implementations of :class:`~aqrp.ports.storage.DocumentStore`
and :class:`~aqrp.ports.storage.BlobStore`. A directory tree of JSON files is a
deliberate first choice, not a stopgap:

* it needs no service to be running, so a fresh clone works;
* the archive is inspectable with ``cat`` and diffable with ``git``, which is
  worth a great deal when reviewing what a run actually recorded;
* it makes the *contract* the thing under test, so the database-backed
  implementation delivered by Module 002 can be verified against exactly the
  same test suite.

Writes go through :func:`~aqrp.utils.paths.atomic_write_text`, so a process
killed mid-write leaves either the previous document or the new one, never a
truncated file that a later run would happily parse.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Final

from aqrp.core.errors import NotFoundError, ValidationError
from aqrp.utils.hashing import hash_bytes
from aqrp.utils.paths import atomic_write_bytes, atomic_write_text, ensure_directory, resolve_under
from aqrp.utils.serialization import dump_json, read_json

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from pathlib import Path

__all__ = ["FileBlobStore", "JsonDocumentStore"]

#: Keys are slash-separated path segments. The character set is restricted to
#: what is safe on every supported filesystem *and* free of the constructs -
#: ``..``, drive letters, leading slashes - that turn a key into an escape.
_KEY_SEGMENT: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _split_key(key: str) -> tuple[str, ...]:
    """Validate a storage key and split it into path segments.

    Args:
        key: Slash-separated key.

    Returns:
        The validated segments.

    Raises:
        ValidationError: If the key is empty, carries redundant separators, or
            any segment is malformed. Redundant separators are refused rather
            than normalised: ``a//b`` and ``a/b`` would map to one document
            while reading as two distinct keys, and that aliasing surfaces as a
            silent overwrite months later.
    """
    segments = tuple(key.split("/"))
    if not key or any(not segment for segment in segments):
        message = "storage key is empty or contains a redundant separator"
        raise ValidationError(message, context={"key": key})
    for segment in segments:
        if not _KEY_SEGMENT.match(segment):
            message = "malformed storage key segment"
            raise ValidationError(
                message,
                context={"key": key, "segment": segment, "pattern": _KEY_SEGMENT.pattern},
            )
    return segments


class JsonDocumentStore:
    """A :class:`~aqrp.ports.storage.DocumentStore` over a directory of JSON files.

    Example:
        >>> import tempfile
        >>> from pathlib import Path
        >>> with tempfile.TemporaryDirectory() as tmp:
        ...     store = JsonDocumentStore(Path(tmp))
        ...     store.put("experiments/exp-1/manifest", {"seed": 7})
        ...     store.get("experiments/exp-1/manifest")["seed"]
        7
    """

    #: Suffix appended to every document path.
    SUFFIX: Final[str] = ".json"

    def __init__(self, root: Path) -> None:
        """Initialise the store.

        Args:
            root: Directory owning the documents; created if missing.
        """
        self._root = ensure_directory(root)

    @property
    def root(self) -> Path:
        """Return the directory backing this store."""
        return self._root

    def put(self, key: str, document: Mapping[str, Any]) -> None:
        """Store a document, replacing any existing one.

        Args:
            key: Slash-separated document key.
            document: The document; must be JSON-serialisable.

        Raises:
            ValidationError: If the key is malformed.
            SerializationError: If the document cannot be serialised.
        """
        path = self._path_for(key)
        atomic_write_text(path, dump_json(dict(document)) + "\n")

    def get(self, key: str) -> Mapping[str, Any]:
        """Retrieve a document.

        Args:
            key: Slash-separated document key.

        Returns:
            The stored document.

        Raises:
            NotFoundError: If nothing is stored at that key.
            ValidationError: If the key is malformed.
            SerializationError: If the stored file is not readable JSON.
        """
        path = self._path_for(key)
        if not path.is_file():
            message = "document not found"
            raise NotFoundError(message, context={"key": key, "path": str(path)})
        return dict(read_json(path))

    def exists(self, key: str) -> bool:
        """Return whether a document exists at ``key``.

        Args:
            key: Slash-separated document key.

        Returns:
            ``True`` when the document is present.
        """
        return self._path_for(key).is_file()

    def delete(self, key: str) -> bool:
        """Remove a document.

        Args:
            key: Slash-separated document key.

        Returns:
            ``True`` when a document was removed, ``False`` when there was
            nothing to remove.
        """
        path = self._path_for(key)
        if not path.is_file():
            return False
        path.unlink()
        return True

    def list_keys(self, prefix: str = "") -> Iterator[str]:
        """Enumerate document keys under a prefix.

        Args:
            prefix: Key prefix; empty enumerates everything.

        Yields:
            Keys in lexicographic order, so listings are reproducible across
            filesystems whose directory order differs.
        """
        for path in sorted(self._root.rglob(f"*{self.SUFFIX}")):
            key = path.relative_to(self._root).with_suffix("").as_posix()
            if key.startswith(prefix):
                yield key

    def _path_for(self, key: str) -> Path:
        """Map a key onto a filesystem path.

        Args:
            key: Slash-separated document key.

        Returns:
            The absolute path, guaranteed to lie under the store root.

        Raises:
            ValidationError: If the key is malformed or would escape the root.
        """
        segments = _split_key(key)
        return resolve_under(self._root, *segments[:-1], segments[-1] + self.SUFFIX)


class FileBlobStore:
    """A :class:`~aqrp.ports.storage.BlobStore` over a directory tree.

    Example:
        >>> import tempfile
        >>> from pathlib import Path
        >>> with tempfile.TemporaryDirectory() as tmp:
        ...     store = FileBlobStore(Path(tmp))
        ...     digest = store.put_bytes("models/latest", b"payload")
        ...     store.get_bytes("models/latest")
        b'payload'
    """

    def __init__(self, root: Path) -> None:
        """Initialise the store.

        Args:
            root: Directory owning the blobs; created if missing.
        """
        self._root = ensure_directory(root)

    @property
    def root(self) -> Path:
        """Return the directory backing this store."""
        return self._root

    def put_bytes(self, key: str, payload: bytes) -> str:
        """Store a payload.

        Args:
            key: Slash-separated blob key.
            payload: The bytes to store.

        Returns:
            The payload's content fingerprint, recorded by the caller so a
            later read can be verified against what was written.

        Raises:
            ValidationError: If the key is malformed.
        """
        atomic_write_bytes(self._path_for(key), payload)
        return hash_bytes(payload)

    def get_bytes(self, key: str) -> bytes:
        """Retrieve a payload.

        Args:
            key: Slash-separated blob key.

        Returns:
            The stored bytes.

        Raises:
            NotFoundError: If nothing is stored at that key.
            ValidationError: If the key is malformed.
        """
        path = self._path_for(key)
        if not path.is_file():
            message = "blob not found"
            raise NotFoundError(message, context={"key": key, "path": str(path)})
        return path.read_bytes()

    def exists(self, key: str) -> bool:
        """Return whether a blob exists at ``key``.

        Args:
            key: Slash-separated blob key.

        Returns:
            ``True`` when the blob is present.
        """
        return self._path_for(key).is_file()

    def delete(self, key: str) -> bool:
        """Remove a blob.

        Args:
            key: Slash-separated blob key.

        Returns:
            ``True`` when a blob was removed.
        """
        path = self._path_for(key)
        if not path.is_file():
            return False
        path.unlink()
        return True

    def _path_for(self, key: str) -> Path:
        """Map a key onto a filesystem path.

        Args:
            key: Slash-separated blob key.

        Returns:
            The absolute path, guaranteed to lie under the store root.

        Raises:
            ValidationError: If the key is malformed or would escape the root.
        """
        return resolve_under(self._root, *_split_key(key))
