"""Reading and writing the canonical form of a report.

Thin helpers over :mod:`aqrp.utils.hashing`, which does the real work. They exist
so that every record in this package stamps its schema the same way, refuses a
blank required field the same way, and renders an instant the same way.

Nothing here is a new primitive. ``canonical_json`` and ``hash_value`` are Module
002's. The helpers are near-twins of :mod:`aqrp.charting.serialization` and are
kept separate for one reason: they raise :class:`ReportSpecError`, so a caller
catching a reporting failure does not have to also catch a charting one to
discover that a report title was blank.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final

from aqrp.reporting.errors import ReportSpecError

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = [
    "REPORT_SCHEMA_VERSION",
    "SUPPORTED_SCHEMA_VERSIONS",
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

#: The schema version stamped on every serialised report document.
REPORT_SCHEMA_VERSION: Final[str] = "1.0.0"

#: Every schema version this build can read. One entry today; the tuple exists so
#: adding a version is an edit to data rather than to logic.
SUPPORTED_SCHEMA_VERSIONS: Final[tuple[str, ...]] = (REPORT_SCHEMA_VERSION,)


def stamp(payload: dict[str, Any]) -> dict[str, Any]:
    """Stamp a canonical payload with the schema version.

    Args:
        payload: The record's canonical fields.

    Returns:
        The same mapping with ``schema_version`` set, so no report can be written
        without one - a stored document whose shape is unknown has to be guessed
        at, and guessing is how an archive acquires records nobody can trust.
    """
    return {**payload, "schema_version": REPORT_SCHEMA_VERSION}


def read_schema_version(payload: Mapping[str, Any], *, record: str) -> str:
    """Return the schema version of a stored document, refusing unknown ones.

    Args:
        payload: The document.
        record: The record kind, for the error message.

    Returns:
        The version string.

    Raises:
        ReportSpecError: If the version is absent or unsupported. Refused rather
            than coerced: reading a future document under today's rules produces
            a report that is subtly wrong and looks perfectly normal.
    """
    version = str(payload.get("schema_version", ""))
    if version not in SUPPORTED_SCHEMA_VERSIONS:
        message = "report schema version is not supported by this build"
        raise ReportSpecError(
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
        ReportSpecError: If nothing remains after stripping.

    Example:
        >>> require_text("  Overview ", field="title", subject="a report section")
        'Overview'
    """
    stripped = value.strip()
    if not stripped:
        message = f"{subject} requires a non-empty {field}"
        raise ReportSpecError(message, context={"field": field, "subject": subject})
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
        ``None`` is preserved and never becomes zero - the whole status
        vocabulary exists so that an absent number stays absent.

    Raises:
        ReportSpecError: If the value is present and is not a number.
    """
    raw = payload.get(key)
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        message = "a report numeric field must be a number"
        raise ReportSpecError(message, context={"field": key, "found": type(raw).__name__})
    return float(raw)


def field_tuple(payload: Mapping[str, Any], key: str) -> tuple[str, ...]:
    """Read a list of strings whose order is meaningful.

    Deliberately order-preserving and not de-duplicated, unlike its counterparts
    in Modules 025 and 026. Everything sequential in a report - sections, rows,
    columns, sources - is in an order the caller chose, and sorting it here would
    be this layer re-ordering somebody's results.

    Args:
        payload: The document.
        key: The field name.

    Returns:
        The values in the recorded order.

    Raises:
        ReportSpecError: If the value is present and is not a list of strings.
    """
    raw = payload.get(key, [])
    if not isinstance(raw, list) or not all(isinstance(entry, str) for entry in raw):
        message = "a report string sequence must be a list of strings"
        raise ReportSpecError(message, context={"field": key, "found": type(raw).__name__})
    return tuple(raw)


def field_mapping(payload: Mapping[str, Any], key: str) -> dict[str, Any]:
    """Read a nested mapping out of a stored document.

    Args:
        payload: The document.
        key: The field name.

    Returns:
        The mapping, or an empty one when the key is absent.

    Raises:
        ReportSpecError: If the value is present and is not a mapping.
    """
    raw = payload.get(key, {})
    if not isinstance(raw, dict):
        message = "a report nested field must be a mapping"
        raise ReportSpecError(message, context={"field": key, "found": type(raw).__name__})
    return dict(raw)


def field_documents(payload: Mapping[str, Any], key: str) -> list[Mapping[str, Any]]:
    """Read a list of nested documents out of a stored document.

    Args:
        payload: The document.
        key: The field name.

    Returns:
        The entries in order, or an empty list when the key is absent.

    Raises:
        ReportSpecError: If the value is present and is not a list of mappings.
    """
    raw = payload.get(key, [])
    if not isinstance(raw, list) or not all(isinstance(entry, dict) for entry in raw):
        message = "a report's nested records must be a list of documents"
        raise ReportSpecError(message, context={"field": key, "found": type(raw).__name__})
    return list(raw)


def timestamp_to_text(moment: datetime) -> str:
    """Render an instant as UTC ISO-8601 text.

    Args:
        moment: The instant. A naive one is read as UTC rather than refused,
            because it reaches here only from a document somebody else wrote.

    Returns:
        The ISO-8601 text. UTC always: a report rendered in two timezones would
        otherwise carry two different-looking dates for one instant.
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
        ReportSpecError: If the text is not ISO-8601.
    """
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as error:
        message = "a report timestamp is not ISO-8601 text"
        raise ReportSpecError(message, context={"field": field, "found": text}) from error
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)
