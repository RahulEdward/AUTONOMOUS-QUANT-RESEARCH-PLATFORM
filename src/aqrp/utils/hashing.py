"""Content fingerprinting.

Reproducibility rests on being able to answer "is this the same input as last
time?" cheaply and exactly. The platform fingerprints datasets, configuration
trees, parameter sets and code artefacts, and records those fingerprints
alongside every result.

BLAKE2b is used throughout: it is faster than SHA-2 on the small-to-medium
payloads involved, it is a keyed-hash primitive so digest size is a parameter
rather than a choice between algorithms, and it is in the standard library, so
fingerprints never depend on an optional wheel being installed.

Fingerprints are *not* cryptographic commitments against an adversary; they
detect accidental change. Where tamper-evidence is required (signed model
artefacts) the security layer adds a signature on top.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from aqrp.core.errors import SerializationError

if TYPE_CHECKING:
    from collections.abc import Iterable

    from aqrp.core.types import PathLike

__all__ = [
    "DEFAULT_DIGEST_SIZE",
    "canonical_json",
    "hash_bytes",
    "hash_file",
    "hash_paths",
    "hash_text",
    "hash_value",
]

#: 16 bytes (32 hex characters) is the platform default: collision-free in
#: practice for any realistic number of artefacts, and short enough to appear
#: in directory names and report headers without wrapping.
DEFAULT_DIGEST_SIZE: Final[int] = 16

#: Read size for file hashing. One megabyte keeps syscall overhead negligible
#: while staying small enough to hash multi-gigabyte datasets in bounded memory.
_CHUNK_SIZE: Final[int] = 1024 * 1024


def hash_bytes(data: bytes, *, digest_size: int = DEFAULT_DIGEST_SIZE) -> str:
    """Fingerprint a byte string.

    Args:
        data: Payload to fingerprint.
        digest_size: Digest length in bytes (1-64).

    Returns:
        The lowercase hex digest.
    """
    return hashlib.blake2b(data, digest_size=digest_size).hexdigest()


def hash_text(text: str, *, digest_size: int = DEFAULT_DIGEST_SIZE) -> str:
    """Fingerprint a string.

    Args:
        text: Payload to fingerprint. Encoded as UTF-8, so the digest is
            independent of the platform's default encoding.
        digest_size: Digest length in bytes.

    Returns:
        The lowercase hex digest.
    """
    return hash_bytes(text.encode("utf-8"), digest_size=digest_size)


def canonical_json(value: Any) -> str:
    """Render a value as canonical JSON.

    Canonical means: keys sorted, no insignificant whitespace, non-ASCII kept
    as-is. Two structurally equal values therefore produce identical text
    regardless of construction order, which is the property that makes
    :func:`hash_value` stable.

    Args:
        value: Any JSON-serialisable value.

    Returns:
        The canonical JSON text.

    Raises:
        SerializationError: If the value contains something JSON cannot
            represent. Failing here is deliberate: silently stringifying an
            unknown object would make the fingerprint depend on its ``repr``,
            which often embeds a memory address and would break reproducibility
            in the least obvious way possible.
    """
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    except (TypeError, ValueError) as exc:
        message = "value is not canonically serialisable"
        raise SerializationError(
            message,
            context={"type": type(value).__name__, "reason": str(exc)},
            cause=exc,
        ) from exc


def hash_value(value: Any, *, digest_size: int = DEFAULT_DIGEST_SIZE) -> str:
    """Fingerprint a structured value.

    Args:
        value: Any JSON-serialisable value - typically a configuration subtree
            or a parameter set.
        digest_size: Digest length in bytes.

    Returns:
        The lowercase hex digest of the value's canonical JSON form.

    Example:
        >>> hash_value({"a": 1, "b": 2}) == hash_value({"b": 2, "a": 1})
        True
    """
    return hash_text(canonical_json(value), digest_size=digest_size)


def hash_file(path: PathLike, *, digest_size: int = DEFAULT_DIGEST_SIZE) -> str:
    """Fingerprint a file's contents.

    Args:
        path: File to read. Read in chunks, so memory use is bounded
            regardless of file size.
        digest_size: Digest length in bytes.

    Returns:
        The lowercase hex digest.

    Raises:
        SerializationError: If the file cannot be read.
    """
    digest = hashlib.blake2b(digest_size=digest_size)
    target = Path(path)
    try:
        with target.open("rb") as stream:
            while chunk := stream.read(_CHUNK_SIZE):
                digest.update(chunk)
    except OSError as exc:
        message = "cannot read file for hashing"
        raise SerializationError(message, context={"path": str(target)}, cause=exc) from exc
    return digest.hexdigest()


def hash_paths(paths: Iterable[PathLike], *, digest_size: int = DEFAULT_DIGEST_SIZE) -> str:
    """Fingerprint a set of files as a unit.

    Each file contributes both its relative name and its content digest, so
    renaming a file changes the fingerprint even when its bytes do not - which
    is the correct behaviour for a dataset partition set, where the name
    carries the symbol and period.

    Args:
        paths: Files to include. Sorted internally, so the result does not
            depend on directory-listing order.
        digest_size: Digest length in bytes.

    Returns:
        The lowercase hex digest of the combined manifest.
    """
    manifest = {
        Path(path).as_posix(): hash_file(path, digest_size=digest_size)
        for path in sorted(Path(p).as_posix() for p in paths)
    }
    return hash_value(manifest, digest_size=digest_size)
