"""How knowledge becomes a document, and a document becomes knowledge again.

Every public record in this package supports the same four operations, and they
mean the same thing in each of them.

``to_dict()`` - the **canonical form**. Exactly the fields needed to rebuild the
value, nothing derived, keys in sorted order, ``schema_version`` stamped on it.
This is what round-trips, and §15 of the contract requires it: stable ordering,
canonical encoding, an explicit schema version, provenance preserved,
relationships preserved and version identities preserved.

``from_dict()`` - the inverse. ``from_dict(x.to_dict()) == x`` for every record
here, which is the property that makes a knowledge base readable by a build that
is not the one that wrote it.

``describe()`` - the **rendered form**, for reports and JSON output. It adds the
derived values a reader wants and a rebuilder does not: identifiers, fingerprints,
counts. It is not an input to ``from_dict``, and the asymmetry is deliberate - a
document carrying both the content and its own digest, fed back in, would let a
corrupted pair reconstruct itself and verify.

``fingerprint()`` - the digest of the canonical form, minus the parts that are
metadata rather than substance.

**Three things are never serialised.** Object identity in any form: no memory
addresses, no ``repr`` of an unknown object, no pickled state, no callable - §18
of the contract forbids storing anything that could later be executed, and the
canonical-JSON check in :mod:`aqrp.knowledge.identity` is what makes the ban
structural rather than advisory. Unordered structures: every mapping is emitted
with sorted keys and every set as a sorted list, because ``{"b", "a"}`` and
``{"a", "b"}`` are the same set and must produce the same bytes. And runtime-only
state: open files, caches, connections, loggers.

The helpers here exist so those rules are implemented once rather than in each of
the module's records.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from aqrp.knowledge.errors import KnowledgeSpecError
from aqrp.knowledge.identity import KNOWLEDGE_SCHEMA_VERSION, SUPPORTED_SCHEMA_VERSIONS

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

__all__ = [
    "field_int",
    "field_mapping",
    "field_str",
    "field_tuple",
    "read_schema_version",
    "require_text",
    "sorted_mapping",
    "sorted_tuple",
    "stamp",
    "timestamp_from_text",
    "timestamp_to_text",
    "utc_now",
]


def utc_now() -> datetime:
    """Return the current instant, in UTC.

    Returns:
        A timezone-aware instant. Used only as the default for the ``created_at``
        metadata a record carries so a reader can see how old a claim is. **It
        never reaches an identifier, a fingerprint or a snapshot digest**, which is
        what lets §3's rule - identifiers must not depend on wall-clock time - hold
        while records still say when they were written.
    """
    return datetime.now(tz=UTC)


def stamp(payload: dict[str, Any]) -> dict[str, Any]:
    """Stamp a canonical payload with the schema version.

    Args:
        payload: The record's canonical fields.

    Returns:
        The same mapping with ``schema_version`` set. Applied by every ``to_dict``
        so that no knowledge can be written without one - a stored document whose
        shape is unknown has to be guessed at, and guessing is how an archive
        acquires records nobody can trust.
    """
    return {**payload, "schema_version": KNOWLEDGE_SCHEMA_VERSION}


def read_schema_version(payload: Mapping[str, Any], *, record: str) -> str:
    """Return the schema version of a stored document, refusing unknown ones.

    Args:
        payload: The document.
        record: The record kind, for the error message.

    Returns:
        The version string.

    Raises:
        KnowledgeSpecError: If the version is absent or is one this build cannot
            read. Refused rather than coerced: reading a future document under
            today's rules produces knowledge that is subtly wrong and looks
            perfectly normal.
    """
    version = str(payload.get("schema_version", ""))
    if version not in SUPPORTED_SCHEMA_VERSIONS:
        message = "knowledge schema version is not supported by this build"
        raise KnowledgeSpecError(
            message,
            context={
                "record": record,
                "found": version or "<absent>",
                "supported": list(SUPPORTED_SCHEMA_VERSIONS),
            },
        )
    return version


def require_text(value: str, *, field: str, subject: str) -> str:
    """Return a non-empty string, refusing one that is blank.

    Args:
        value: The candidate.
        field: The field name, for the error message.
        subject: What is being built, for the error message.

    Returns:
        The value with surrounding whitespace removed.

    Raises:
        KnowledgeSpecError: If nothing remains after stripping. Refused where the
            value is built: a blank identifier stored now is a dangling reference
            discovered by whoever audits the base later.

    Example:
        >>> require_text("  ks-1 ", field="source_id", subject="evidence")
        'ks-1'
    """
    stripped = value.strip()
    if not stripped:
        message = f"{subject} requires a non-empty {field}"
        raise KnowledgeSpecError(message, context={"field": field, "subject": subject})
    return stripped


def sorted_mapping(value: Mapping[str, Any]) -> dict[str, Any]:
    """Return a mapping with its keys in sorted order.

    Args:
        value: Any string-keyed mapping.

    Returns:
        A plain ``dict`` in sorted key order, so two structurally equal mappings
        serialise to identical bytes whatever order they were built in.
    """
    return {str(key): value[key] for key in sorted(value)}


def sorted_tuple(value: Iterable[str]) -> tuple[str, ...]:
    """Return an iterable of strings as a sorted, de-duplicated tuple.

    Args:
        value: The strings - tags, categories, source identifiers, members.

    Returns:
        The sorted distinct values. Order-independence is the point: the same set
        of sources listed in a different order is the same set of sources, and an
        identity derived from it must not change.

    Example:
        >>> sorted_tuple(["b", "a", "b"])
        ('a', 'b')
    """
    return tuple(sorted(set(value)))


def timestamp_to_text(moment: datetime) -> str:
    """Render an instant as UTC ISO-8601 text.

    Args:
        moment: The instant. A naive one is read as UTC rather than refused,
            because it reaches here only from a document somebody else wrote.

    Returns:
        The ISO-8601 text.
    """
    aware = moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)
    return aware.astimezone(UTC).isoformat()


def timestamp_from_text(text: str, *, field: str = "timestamp") -> datetime:
    """Parse UTC ISO-8601 text back into an instant.

    Args:
        text: The ISO-8601 text.
        field: The field name, for the error message.

    Returns:
        The instant, in UTC.

    Raises:
        KnowledgeSpecError: If the text is not a parseable instant.
    """
    try:
        parsed = datetime.fromisoformat(text)
    except (TypeError, ValueError) as exc:
        message = "stored timestamp could not be parsed"
        raise KnowledgeSpecError(
            message, context={"field": field, "value": text}, cause=exc
        ) from exc
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def field_str(payload: Mapping[str, Any], key: str, *, default: str = "") -> str:
    """Return a string field from a stored document.

    Args:
        payload: The document.
        key: The field name.
        default: Value used when the field is absent.

    Returns:
        The field as a string.
    """
    value = payload.get(key, default)
    return default if value is None else str(value)


def field_int(payload: Mapping[str, Any], key: str, *, default: int = 0) -> int:
    """Return an integer field from a stored document.

    Args:
        payload: The document.
        key: The field name.
        default: Value used when the field is absent.

    Returns:
        The field as an integer.

    Raises:
        KnowledgeSpecError: If the stored value is not an integer.
    """
    value = payload.get(key, default)
    if value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        message = "stored field is not an integer"
        raise KnowledgeSpecError(
            message, context={"field": key, "value": str(value)}, cause=exc
        ) from exc


def field_tuple(payload: Mapping[str, Any], key: str) -> tuple[str, ...]:
    """Return a string-sequence field from a stored document.

    Args:
        payload: The document.
        key: The field name.

    Returns:
        The values as a tuple, in the order stored. Not re-sorted here: a stored
        document was written by a ``to_dict`` that already sorted what needed
        sorting, and re-sorting on read would hide a document that had not been.
    """
    raw = payload.get(key) or ()
    return tuple(str(item) for item in raw)


def field_mapping(payload: Mapping[str, Any], key: str) -> dict[str, Any]:
    """Return a mapping field from a stored document.

    Args:
        payload: The document.
        key: The field name.

    Returns:
        The mapping, or an empty one when absent.

    Raises:
        KnowledgeSpecError: If the stored field is not a mapping.
    """
    raw = payload.get(key)
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        message = "stored field is not a mapping"
        raise KnowledgeSpecError(message, context={"field": key, "type": type(raw).__name__})
    return dict(raw)
