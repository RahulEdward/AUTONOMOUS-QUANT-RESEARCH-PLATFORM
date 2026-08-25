"""Getting knowledge out of the platform, and back in, byte-for-byte.

§15 of the contract asks for deterministic serialisation with stable ordering, a
canonical encoding, an explicit schema version, round-trip preservation, and
provenance, relationships and version identities intact. All of that is already
true of :class:`~aqrp.knowledge.snapshot.KnowledgeSnapshot`, so the export format
**is** the snapshot format rather than a second one written alongside it. Two
serialisations of one thing drift; the second one is always the one that is
forgotten when a field is added.

What this module adds is the file-level surface and one refusal.

**The refusal: an imported document is data.** :func:`import_knowledge` accepts a
JSON object with exactly the keys a snapshot writes and refuses any other key,
rather than ignoring it. §18 requires imported text to be treated as data and never
executed, and JSON parsing already guarantees that no code runs - but a document
carrying an unexpected key is a document written by something that believed this
format meant something else, and quietly dropping the key would import a subset of
what the sender sent while reporting success.

**Nothing is deserialised into a class the document names.** Every record is
rebuilt through its own ``from_dict``, with the type fixed by which register the
document put it in. There is no ``__class__`` key, no dotted path resolved to an
import, no ``eval`` and no pickle - and there is no code path here that could
acquire one.

**Round-trip is exact.** ``import_knowledge(export_knowledge(store), other)``
leaves ``other`` holding the same identities as ``store``, and a snapshot of either
carries the same fingerprint. Identities survive because they are derived from
content and the content survives; that is the whole reason identity is derived
rather than assigned.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from aqrp.knowledge.errors import KnowledgeStorageError, SnapshotError
from aqrp.knowledge.snapshot import KnowledgeSnapshot
from aqrp.utils.serialization import dump_json, load_json

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from aqrp.knowledge.store import KnowledgeStore

__all__ = [
    "DOCUMENT_KEYS",
    "dumps_knowledge",
    "export_knowledge",
    "import_knowledge",
    "loads_knowledge",
    "read_knowledge",
    "write_knowledge",
]

#: Every key a knowledge document may carry. A document with any other key is
#: refused rather than partially read: an unexpected key means the sender believed
#: this format meant something this build does not implement, and importing the
#: part that happens to parse would report success for a partial import.
DOCUMENT_KEYS: Final[frozenset[str]] = frozenset(
    {
        "collection_ids",
        "collections",
        "document_digest",
        "engine_version",
        "fingerprint",
        "item_ids",
        "items",
        "relation_ids",
        "relations",
        "schema_version",
        "snapshot_id",
        "version_ids",
        "versions",
    }
)


def export_knowledge(
    store: KnowledgeStore, *, version_ids: Sequence[str] | None = None
) -> dict[str, Any]:
    """Return a whole knowledge base, or part of one, as a canonical document.

    Args:
        store: The base to export.
        version_ids: The statements to include; ``None`` exports everything.

    Returns:
        The document: every register in identifier order, keys sorted, the schema
        and engine versions stamped on it, and both snapshot digests carried so a
        reader can check integrity without rebuilding anything.

    Raises:
        SnapshotError: If a named statement is not held.

    Example:
        >>> from aqrp.knowledge.enums import KnowledgeType
        >>> from aqrp.knowledge.item import KnowledgeItem, KnowledgeVersion
        >>> from aqrp.knowledge.store import InMemoryKnowledgeStore
        >>> source = InMemoryKnowledgeStore()
        >>> item = KnowledgeItem(knowledge_type=KnowledgeType.FACT, label="contract size")
        >>> _ = source.put_version(KnowledgeVersion(item=item, content={"size": 100000}))
        >>> document = export_knowledge(source)
        >>> sorted(document) == sorted(DOCUMENT_KEYS)
        True
        >>> target = InMemoryKnowledgeStore()
        >>> import_knowledge(document, target)
        1
        >>> target.snapshot().fingerprint == source.snapshot().fingerprint
        True
    """
    return store.snapshot(version_ids).to_dict()


def import_knowledge(payload: Mapping[str, Any], store: KnowledgeStore) -> int:
    """Load a knowledge document into a store, preserving every identity.

    Args:
        payload: The document produced by :func:`export_knowledge`.
        store: Where to load it.

    Returns:
        How many statements were loaded.

    Raises:
        SnapshotError: If the document carries an unknown key, if a recorded digest
            disagrees with the contents, or if the documents do not match the
            identities they claim.
        DuplicateKnowledgeError: If an identifier is already held by different
            content. Refused rather than overwritten: an import that could
            overwrite would let one export silently replace knowledge somebody
            recorded here.
    """
    unknown = sorted(set(payload) - DOCUMENT_KEYS)
    if unknown:
        message = (
            "a knowledge document carries a key this build does not know; it was "
            "written by something that believed this format meant something else"
        )
        raise SnapshotError(message, context={"unknown": unknown, "known": sorted(DOCUMENT_KEYS)})
    return store.restore(KnowledgeSnapshot.from_dict(payload))


def dumps_knowledge(
    store: KnowledgeStore,
    *,
    version_ids: Sequence[str] | None = None,
    indent: int | None = 2,
) -> str:
    """Return a knowledge base as canonical JSON text.

    Args:
        store: The base to export.
        version_ids: The statements to include; ``None`` exports everything.
        indent: Indentation width; ``None`` produces compact text for a wire
            payload.

    Returns:
        The JSON text, with keys sorted at every level, so that two exports of one
        state are byte-identical and a committed export diffs cleanly.
    """
    return dump_json(export_knowledge(store, version_ids=version_ids), indent=indent)


def loads_knowledge(text: str, store: KnowledgeStore) -> int:
    """Load a knowledge base from canonical JSON text.

    Args:
        text: The document text.
        store: Where to load it.

    Returns:
        How many statements were loaded.

    Raises:
        SnapshotError: If the text is not a JSON object, or the document is
            malformed.
        SerializationError: If the text is not valid JSON.
    """
    parsed = load_json(text)
    if not isinstance(parsed, dict):
        message = "a knowledge document is a JSON object"
        raise SnapshotError(message, context={"type": type(parsed).__name__})
    return import_knowledge(parsed, store)


def write_knowledge(
    path: Path, store: KnowledgeStore, *, version_ids: Sequence[str] | None = None
) -> Path:
    """Write a knowledge base to one JSON file.

    Args:
        path: Where to write it. Parent directories are created.
        store: The base to export.
        version_ids: The statements to include; ``None`` exports everything.

    Returns:
        The path written.

    Raises:
        KnowledgeStorageError: If the file cannot be written.
    """
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(dumps_knowledge(store, version_ids=version_ids), encoding="utf-8")
    except OSError as exc:
        message = "cannot write a knowledge document"
        raise KnowledgeStorageError(message, context={"path": str(path)}, cause=exc) from exc
    return path


def read_knowledge(path: Path, store: KnowledgeStore) -> int:
    """Read a knowledge base from one JSON file.

    Args:
        path: The file.
        store: Where to load it.

    Returns:
        How many statements were loaded.

    Raises:
        KnowledgeStorageError: If the file cannot be read.
        SnapshotError: If the document is malformed.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        message = "cannot read a knowledge document"
        raise KnowledgeStorageError(message, context={"path": str(path)}, cause=exc) from exc
    return loads_knowledge(text, store)
