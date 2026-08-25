"""Memory as a file, and a file as memory.

§23 of this module's contract asks for deterministic JSON with stable ordering, a
canonical encoding, an explicit schema version, a round trip that preserves
provenance, references, version history and the ledger, and unknown fields refused.

**The export format *is* the snapshot format.** Not a second one written alongside
it. Two serialisations of one thing drift, and the second is always the one
forgotten when a field is added - so :func:`export_memory` returns exactly what
:meth:`~aqrp.memory.snapshot.MemorySnapshot.to_dict` produces, and
:func:`import_memory` is a restore.

That has a consequence worth stating: **an import restores history, not just
records**. The ledger travels with the documents, so a store loaded from a file
knows not only what was remembered but what happened to it - §17's events, in order,
with their positions intact. An export that dropped the ledger would produce a store
that looked complete and could not say where anything came from.

**An unknown key is refused, not skipped.** §23 requires it and
:func:`~aqrp.memory.serialization.check_known_keys` performs it on every record.
An unexpected key means the writer believed the format meant something else, and
reading the part that happens to parse would report success for a partial import.

**Nothing executable is ever deserialised.** Every record is rebuilt through its own
``from_dict``, with the type fixed by which register the document put it in. There is
no ``__class__`` key, no dotted path resolved to an import, no ``eval`` and no
pickle - and :func:`~aqrp.memory.guard.check_content_is_data` walks the content on
the way back in.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from aqrp.memory.errors import MemorySpecError, MemoryStorageError
from aqrp.memory.snapshot import MemorySnapshot
from aqrp.utils.serialization import dump_json, load_json

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from aqrp.memory.store import MemoryStore

__all__ = [
    "dumps_memory",
    "export_memory",
    "import_memory",
    "loads_memory",
    "read_memory",
    "write_memory",
]


def export_memory(
    store: MemoryStore, *, version_ids: Sequence[str] | None = None
) -> dict[str, Any]:
    """Return a store's state as a canonical document.

    Args:
        store: The store to export.
        version_ids: The recordings to include; ``None`` exports everything held,
            with every episode and the whole ledger.

    Returns:
        The document - the snapshot format, schema version stamped on it, both
        digests included, every register sorted. Byte-stable across repeats of the
        same state.

    Raises:
        MemorySnapshotError: If a named recording is not held.

    Example:
        >>> from aqrp.memory.enums import MemoryType
        >>> from aqrp.memory.item import MemoryItem, MemoryVersion
        >>> from aqrp.memory.store import InProcessMemoryStore
        >>> store = InProcessMemoryStore()
        >>> item = MemoryItem(memory_type=MemoryType.LESSON, label="embargo matters")
        >>> _ = store.put_version(MemoryVersion(item=item))
        >>> document = export_memory(store)
        >>> document["schema_version"]
        '1.0.0'
        >>> export_memory(store) == document
        True
    """
    return store.snapshot(version_ids).to_dict()


def import_memory(payload: Mapping[str, Any], store: MemoryStore) -> int:
    """Load a canonical document into a store.

    Args:
        payload: The document produced by :func:`export_memory`.
        store: The store to load into.

    Returns:
        How many recordings were loaded.

    Raises:
        MemorySpecError: If the document is not a mapping, its schema version is
            unsupported, or it carries a key this build does not know.
        MemorySnapshotError: If either recorded digest disagrees with the contents.
        DuplicateMemoryError: If an identifier is already held by different content.

    Example:
        >>> from aqrp.memory.enums import MemoryType
        >>> from aqrp.memory.item import MemoryItem, MemoryVersion
        >>> from aqrp.memory.store import InProcessMemoryStore
        >>> source = InProcessMemoryStore()
        >>> item = MemoryItem(memory_type=MemoryType.STATE, label="queue depth")
        >>> _ = source.put_version(MemoryVersion(item=item, content={"depth": 3}))
        >>> target = InProcessMemoryStore()
        >>> import_memory(export_memory(source), target)
        1
        >>> target.snapshot().fingerprint == source.snapshot().fingerprint
        True
    """
    if not isinstance(payload, dict):
        message = "a memory document is a JSON object"
        raise MemorySpecError(message, context={"type": type(payload).__name__})
    return store.restore(MemorySnapshot.from_dict(payload))


def dumps_memory(
    store: MemoryStore,
    *,
    version_ids: Sequence[str] | None = None,
    indent: int | None = 2,
) -> str:
    """Return a store's state as JSON text.

    Args:
        store: The store to export.
        version_ids: The recordings to include; ``None`` exports everything.
        indent: Indentation, or ``None`` for the compact form.

    Returns:
        The JSON text, with keys sorted at every level.

    Raises:
        MemorySnapshotError: If a named recording is not held.
    """
    return dump_json(export_memory(store, version_ids=version_ids), indent=indent)


def loads_memory(text: str, store: MemoryStore) -> int:
    """Load JSON text into a store.

    Args:
        text: The JSON text.
        store: The store to load into.

    Returns:
        How many recordings were loaded.

    Raises:
        MemorySpecError: If the text is not a JSON object or the document is
            malformed.
        MemorySnapshotError: If either recorded digest disagrees with the contents.
    """
    parsed = load_json(text)
    if not isinstance(parsed, dict):
        message = "a memory document is a JSON object"
        raise MemorySpecError(message, context={"type": type(parsed).__name__})
    return import_memory(parsed, store)


def write_memory(
    path: Path, store: MemoryStore, *, version_ids: Sequence[str] | None = None
) -> Path:
    """Write a store's state to a file.

    Args:
        path: Where to write it. Parent directories are created.
        store: The store to export.
        version_ids: The recordings to include; ``None`` exports everything.

    Returns:
        The path written.

    Raises:
        MemoryStorageError: If the file cannot be written.
        MemorySnapshotError: If a named recording is not held.
    """
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(dumps_memory(store, version_ids=version_ids), encoding="utf-8")
    except OSError as exc:
        message = "cannot write a memory document"
        raise MemoryStorageError(message, context={"path": str(path)}, cause=exc) from exc
    return path


def read_memory(path: Path, store: MemoryStore) -> int:
    """Read a memory document from a file into a store.

    Args:
        path: The file.
        store: The store to load into.

    Returns:
        How many recordings were loaded.

    Raises:
        MemoryStorageError: If the file cannot be read.
        MemorySpecError: If the document is malformed.
        MemorySnapshotError: If either recorded digest disagrees with the contents.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        message = "cannot read a memory document"
        raise MemoryStorageError(message, context={"path": str(path)}, cause=exc) from exc
    return loads_memory(text, store)
