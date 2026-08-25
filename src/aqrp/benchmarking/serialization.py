"""Reading and writing the canonical form of a benchmark record.

Thin helpers over :mod:`aqrp.utils.hashing`, which does the real work. They exist
so that every record in this package stamps its schema the same way, refuses a
blank required field the same way, and renders an instant the same way.

Nothing here is a new primitive. ``canonical_json`` and ``hash_value`` are Module
002's, and the schema-version discipline is the one Modules 022, 025 and 028
already established. The helpers are near-twins of their counterparts in those
packages and are kept separate for one reason: they raise
:class:`~aqrp.benchmarking.errors.BenchmarkSpecError`, so a caller catching a
benchmarking failure does not have to also catch a monitoring one.

**Timestamps are metadata here and identity nowhere.** A run happened at a
moment, so it records one - but no digest in this package reads it, which is what
lets the same workload measured twice be recognised as the same workload.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final

from aqrp.benchmarking.errors import BenchmarkSpecError

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = [
    "BENCHMARK_SCHEMA_VERSION",
    "SUPPORTED_SCHEMA_VERSIONS",
    "field_documents",
    "field_mapping",
    "field_number",
    "field_str",
    "field_tuple",
    "read_schema_version",
    "require_text",
    "sorted_mapping",
    "stamp",
    "timestamp_from_text",
    "timestamp_to_text",
]

#: The schema version stamped on every serialised benchmark document.
BENCHMARK_SCHEMA_VERSION: Final[str] = "1.0.0"

#: Every schema version this build can read. One entry today; the tuple exists so
#: that adding a version is an edit to data rather than to logic.
SUPPORTED_SCHEMA_VERSIONS: Final[tuple[str, ...]] = (BENCHMARK_SCHEMA_VERSION,)


def stamp(payload: dict[str, Any]) -> dict[str, Any]:
    """Stamp a canonical payload with the schema version.

    Args:
        payload: The record's canonical fields.

    Returns:
        The same mapping with ``schema_version`` set, so no observation can be
        written without one.
    """
    return {**payload, "schema_version": BENCHMARK_SCHEMA_VERSION}


def read_schema_version(payload: Mapping[str, Any], *, record: str) -> str:
    """Return the schema version of a stored document, refusing unknown ones.

    Args:
        payload: The document.
        record: The record kind, for the error message.

    Returns:
        The version string.

    Raises:
        BenchmarkSpecError: If the version is absent or unsupported. Refused rather
            than coerced: reading a future document under today's rules produces
            observations that are subtly wrong and look perfectly normal.
    """
    version = str(payload.get("schema_version", ""))
    if version not in SUPPORTED_SCHEMA_VERSIONS:
        message = "benchmark schema version is not supported by this build"
        raise BenchmarkSpecError(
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
        BenchmarkSpecError: If nothing remains after stripping. An unnamed workload is a
            measurement nobody can reproduce.

    Example:
        >>> require_text("  engine-replay ", field="name", subject="a benchmark workload")
        'engine-replay'
    """
    stripped = value.strip()
    if not stripped:
        message = f"{subject} requires a non-empty {field}"
        raise BenchmarkSpecError(message, context={"field": field, "subject": subject})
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


def field_str(payload: Mapping[str, Any], key: str, *, default: str = "") -> str:
    """Read a string field out of a stored document.

    Args:
        payload: The document.
        key: The field name.
        default: Value used when the field is absent.

    Returns:
        The value as text.
    """
    return str(payload.get(key, default))


def field_number(payload: Mapping[str, Any], key: str) -> float | None:
    """Read an optional numeric field out of a stored document.

    Args:
        payload: The document.
        key: The field name.

    Returns:
        The number, or ``None`` when the key is absent or explicitly null.
        ``None`` is preserved and never becomes zero.

    Raises:
        BenchmarkSpecError: If the value is present and is not a number.
    """
    raw = payload.get(key)
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        message = "a benchmark numeric field must be a number"
        raise BenchmarkSpecError(message, context={"field": key, "found": type(raw).__name__})
    return float(raw)


def field_tuple(payload: Mapping[str, Any], key: str) -> tuple[str, ...]:
    """Read a list of strings whose order is meaningful.

    Order-preserving and not de-duplicated: everything sequential in this package
    is in an order the caller declared, and sorting it would silently reorder a
    suite.

    Args:
        payload: The document.
        key: The field name.

    Returns:
        The values in the recorded order.

    Raises:
        BenchmarkSpecError: If the value is present and is not a list of strings.
    """
    raw = payload.get(key, [])
    if not isinstance(raw, list) or not all(isinstance(entry, str) for entry in raw):
        message = "a benchmark string sequence must be a list of strings"
        raise BenchmarkSpecError(message, context={"field": key, "found": type(raw).__name__})
    return tuple(raw)


def field_mapping(payload: Mapping[str, Any], key: str) -> dict[str, Any]:
    """Read a nested mapping out of a stored document.

    Args:
        payload: The document.
        key: The field name.

    Returns:
        The mapping, or an empty one when the key is absent.

    Raises:
        BenchmarkSpecError: If the value is present and is not a mapping.
    """
    raw = payload.get(key, {})
    if not isinstance(raw, dict):
        message = "a benchmark nested field must be a mapping"
        raise BenchmarkSpecError(message, context={"field": key, "found": type(raw).__name__})
    return dict(raw)


def field_documents(payload: Mapping[str, Any], key: str) -> list[Mapping[str, Any]]:
    """Read a list of nested documents out of a stored document.

    Args:
        payload: The document.
        key: The field name.

    Returns:
        The entries in order, or an empty list when the key is absent.

    Raises:
        BenchmarkSpecError: If the value is present and is not a list of mappings.
    """
    raw = payload.get(key, [])
    if not isinstance(raw, list) or not all(isinstance(entry, dict) for entry in raw):
        message = "a benchmark record's nested entries must be a list of documents"
        raise BenchmarkSpecError(message, context={"field": key, "found": type(raw).__name__})
    return list(raw)


def timestamp_to_text(moment: datetime) -> str:
    """Render an instant as UTC ISO-8601 text.

    Args:
        moment: The instant. A naive one is read as UTC rather than refused,
            because it reaches here only from a document somebody else wrote.

    Returns:
        The ISO-8601 text. UTC always: an operator comparing two hosts' snapshots
        must not have to work out which timezone each was rendered in.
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
        BenchmarkSpecError: If the text is not ISO-8601.
    """
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as error:
        message = "a benchmark timestamp is not ISO-8601 text"
        raise BenchmarkSpecError(message, context={"field": field, "found": text}) from error
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)
