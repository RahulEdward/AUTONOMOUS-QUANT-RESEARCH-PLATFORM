"""How memory becomes a document, and a document becomes memory again.

Every public record in this package supports the same four operations, and they
mean the same thing in each of them.

``to_dict()`` - the **canonical form**. Exactly the fields needed to rebuild the
value, nothing derived, keys in sorted order, ``schema_version`` stamped on it.
This is what round-trips, and §23 of the contract requires it: stable ordering,
canonical encoding, an explicit schema version, provenance preserved, references
preserved and version history preserved.

``from_dict()`` - the inverse. ``from_dict(x.to_dict()) == x`` for every record
here, which is the property that makes stored memory readable by a build that is
not the one that wrote it.

``describe()`` - the **rendered form**, for reports and JSON output. It adds the
derived values a reader wants and a rebuilder does not: identifiers, fingerprints,
counts. It is not an input to ``from_dict``, and the asymmetry is deliberate - a
document carrying both the content and its own digest, fed back in, would let a
corrupted pair reconstruct itself and verify.

``fingerprint()`` - the digest of the canonical form, minus the parts that are
metadata rather than substance.

**Three things are never serialised.** Object identity in any form: no memory
addresses, no ``repr`` of an unknown object, no pickled state, no callable - §23
forbids deserialising anything executable, and the canonical-JSON check in
:mod:`aqrp.memory.identity` is what makes the ban structural rather than advisory.
Unordered structures: every mapping is emitted with sorted keys and every set as a
sorted list, because ``{"b", "a"}`` and ``{"a", "b"}`` are the same set and must
produce the same bytes. And runtime-only state: open files, caches, connections,
loggers.

**Unknown keys are refused rather than ignored.** §23 says so, and
:func:`check_known_keys` is where it happens. A document carrying a key this build
does not know means the writer believed the format meant something else, and
reading the part that happens to parse would report success for a partial read.

The helpers here exist so those rules are implemented once rather than in each of
the module's records.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from aqrp.memory.errors import MemorySpecError
from aqrp.memory.identity import MEMORY_SCHEMA_VERSION, SUPPORTED_SCHEMA_VERSIONS

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

__all__ = [
    "check_known_keys",
    "field_bool",
    "field_int",
    "field_mapping",
    "field_str",
    "field_tuple",
    "read_schema_version",
    "require_non_negative",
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
        metadata a record carries so a reader can see how old a memory is. **It
        never reaches an identifier, a fingerprint or a snapshot digest**, which is
        what lets §6's rule - identifiers must not depend on wall-clock time - hold
        while records still say when they were written.

        Expiry does not call this either. §14 requires expiry to be deterministic,
        so the moment an expiry is evaluated against is always passed in by the
        caller: a retention sweep that read the clock for itself would give a
        different answer on every replay.
    """
    return datetime.now(tz=UTC)


def stamp(payload: dict[str, Any]) -> dict[str, Any]:
    """Stamp a canonical payload with the schema version.

    Args:
        payload: The record's canonical fields.

    Returns:
        The same mapping with ``schema_version`` set. Applied by every ``to_dict``
        so that no memory can be written without one - a stored document whose
        shape is unknown has to be guessed at, and guessing is how an archive
        acquires records nobody can trust.
    """
    return {**payload, "schema_version": MEMORY_SCHEMA_VERSION}


def read_schema_version(payload: Mapping[str, Any], *, record: str) -> str:
    """Return the schema version of a stored document, refusing unknown ones.

    Args:
        payload: The document.
        record: The record kind, for the error message.

    Returns:
        The version string.

    Raises:
        MemorySpecError: If the version is absent or is one this build cannot read.
            Refused rather than coerced: reading a future document under today's
            rules produces memory that is subtly wrong and looks perfectly normal.
    """
    version = str(payload.get("schema_version", ""))
    if version not in SUPPORTED_SCHEMA_VERSIONS:
        message = "memory schema version is not supported by this build"
        raise MemorySpecError(
            message,
            context={
                "record": record,
                "found": version or "<absent>",
                "supported": list(SUPPORTED_SCHEMA_VERSIONS),
            },
        )
    return version


def check_known_keys(payload: Mapping[str, Any], *, known: Iterable[str], record: str) -> None:
    """Refuse a stored document carrying a key this build does not know.

    Args:
        payload: The document.
        known: Every key the record's own ``to_dict`` emits, ``schema_version``
            excluded - it is added here so no caller has to remember it.
        record: The record kind, for the error message.

    Raises:
        MemorySpecError: If the document carries an unrecognised key. §23 requires
            it: an unexpected key means the writer believed the format meant
            something else, and importing the part that happens to parse would
            report success for a partial import.

    Example:
        >>> check_known_keys({"label": "x"}, known=["label"], record="item")
        >>> check_known_keys({"weight": 1.0}, known=["label"], record="item")
        Traceback (most recent call last):
        ...
        aqrp.memory.errors.MemorySpecError: a stored memory document carries a key...
    """
    permitted = {*known, "schema_version"}
    unknown = sorted(key for key in payload if key not in permitted)
    if unknown:
        message = "a stored memory document carries a key this build does not know"
        raise MemorySpecError(
            message,
            context={"record": record, "unknown": unknown, "known": sorted(permitted)},
        )


def require_text(value: str, *, field: str, subject: str) -> str:
    """Return a non-empty string, refusing one that is blank.

    Args:
        value: The candidate.
        field: The field name, for the error message.
        subject: What is being built, for the error message.

    Returns:
        The value with surrounding whitespace removed.

    Raises:
        MemorySpecError: If nothing remains after stripping. Refused where the
            value is built: a blank identifier stored now is a dangling reference
            discovered by whoever audits the store later.

    Example:
        >>> require_text("  mv-1 ", field="target_id", subject="a memory reference")
        'mv-1'
    """
    stripped = value.strip()
    if not stripped:
        message = f"{subject} requires a non-empty {field}"
        raise MemorySpecError(message, context={"field": field, "subject": subject})
    return stripped


def require_non_negative(value: int, *, field: str, subject: str) -> int:
    """Return an ordinal, refusing a negative one.

    Args:
        value: The candidate.
        field: The field name, for the error message.
        subject: What is being built, for the error message.

    Returns:
        The value.

    Raises:
        MemorySpecError: If it is negative. Revisions, sequences and ordinals all
            count upward from zero, and a negative one would sort before a record
            that does not exist.

    Example:
        >>> require_non_negative(0, field="revision", subject="a memory version")
        0
    """
    if value < 0:
        message = f"{subject} requires a non-negative {field}"
        raise MemorySpecError(message, context={"field": field, "subject": subject, "value": value})
    return value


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
        value: The strings - tags, source identifiers, members.

    Returns:
        The sorted distinct values. Order-independence is the point: the same set
        of tags listed in a different order is the same set of tags, and an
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
        MemorySpecError: If the text is not a parseable instant.
    """
    try:
        parsed = datetime.fromisoformat(text)
    except (TypeError, ValueError) as exc:
        message = "stored timestamp could not be parsed"
        raise MemorySpecError(message, context={"field": field, "value": text}, cause=exc) from exc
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
        MemorySpecError: If the stored value is not an integer.
    """
    value = payload.get(key, default)
    if value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        message = "stored field is not an integer"
        raise MemorySpecError(
            message, context={"field": key, "value": str(value)}, cause=exc
        ) from exc


def field_bool(payload: Mapping[str, Any], key: str, *, default: bool = False) -> bool:
    """Return a boolean field from a stored document.

    Args:
        payload: The document.
        key: The field name.
        default: Value used when the field is absent.

    Returns:
        The field as a boolean.

    Raises:
        MemorySpecError: If the stored value is not a boolean. Refused rather than
            coerced through truthiness: a stored ``"false"`` that read as ``True``
            would invert a policy nobody would think to check.
    """
    value = payload.get(key, default)
    if value is None:
        return default
    if not isinstance(value, bool):
        message = "stored field is not a boolean"
        raise MemorySpecError(message, context={"field": key, "value": str(value)})
    return value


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
        MemorySpecError: If the stored field is not a mapping.
    """
    raw = payload.get(key)
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        message = "stored field is not a mapping"
        raise MemorySpecError(message, context={"field": key, "type": type(raw).__name__})
    return dict(raw)
