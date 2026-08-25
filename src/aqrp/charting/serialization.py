"""Reading and writing the canonical form of a chart specification.

Thin helpers over :mod:`aqrp.utils.hashing`, which does the real work. They exist
so that every record in this package stamps its schema the same way, refuses a
blank required field the same way, and renders an instant the same way - three
things that drift the moment each record does them itself.

Nothing here is a new primitive. ``canonical_json`` and ``hash_value`` are the
platform's, from Module 002, and the schema-version discipline is the one Modules
022 and 025 already established.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final

from aqrp.charting.errors import ChartSpecError

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

__all__ = [
    "CHART_SCHEMA_VERSION",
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

#: The schema version stamped on every serialised chart document. A reader five
#: years from now knows which shape they are holding, and a document written under
#: a version this build does not know is refused rather than guessed at.
CHART_SCHEMA_VERSION: Final[str] = "1.0.0"

#: Every schema version this build can read. One entry today; the tuple exists so
#: that adding a version is an edit to data rather than to logic.
SUPPORTED_SCHEMA_VERSIONS: Final[tuple[str, ...]] = (CHART_SCHEMA_VERSION,)


def stamp(payload: dict[str, Any]) -> dict[str, Any]:
    """Stamp a canonical payload with the schema version.

    Args:
        payload: The record's canonical fields.

    Returns:
        The same mapping with ``schema_version`` set. Applied by every ``to_dict``
        so that no chart can be written without one.
    """
    return {**payload, "schema_version": CHART_SCHEMA_VERSION}


def read_schema_version(payload: Mapping[str, Any], *, record: str) -> str:
    """Return the schema version of a stored document, refusing unknown ones.

    Args:
        payload: The document.
        record: The record kind, for the error message.

    Returns:
        The version string.

    Raises:
        ChartSpecError: If the version is absent or is one this build cannot read.
            Refused rather than coerced: reading a future document under today's
            rules produces a chart that is subtly wrong and looks perfectly
            normal.
    """
    version = str(payload.get("schema_version", ""))
    if version not in SUPPORTED_SCHEMA_VERSIONS:
        message = "chart schema version is not supported by this build"
        raise ChartSpecError(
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
        ChartSpecError: If nothing remains after stripping. A blank series name or
            axis label produces a chart nobody can read six months later, and the
            cheapest moment to say so is now.

    Example:
        >>> require_text("  equity ", field="name", subject="a chart series")
        'equity'
    """
    stripped = value.strip()
    if not stripped:
        message = f"{subject} requires a non-empty {field}"
        raise ChartSpecError(message, context={"field": field, "subject": subject})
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
        ``None`` is preserved rather than becoming zero: the whole point of the
        status vocabulary is that an absent number stays absent.

    Raises:
        ChartSpecError: If the value is present and is not a number.
    """
    raw = payload.get(key)
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        message = "a chart numeric field must be a number"
        raise ChartSpecError(message, context={"field": key, "found": type(raw).__name__})
    return float(raw)


def field_tuple(payload: Mapping[str, Any], key: str) -> tuple[str, ...]:
    """Read a list of strings whose order is meaningful.

    Deliberately order-preserving and not de-duplicated, unlike its counterparts
    in Modules 025 and 026. An axis's categories are a sequence a caller chose;
    sorting them would reorder the bars, and dropping a repeat would silently
    change the chart.

    Args:
        payload: The document.
        key: The field name.

    Returns:
        The values in the recorded order.

    Raises:
        ChartSpecError: If the value is present and is not a list of strings.
    """
    raw = payload.get(key, [])
    if not isinstance(raw, list) or not all(isinstance(entry, str) for entry in raw):
        message = "a chart string sequence must be a list of strings"
        raise ChartSpecError(message, context={"field": key, "found": type(raw).__name__})
    return tuple(raw)


def field_mapping(payload: Mapping[str, Any], key: str) -> dict[str, Any]:
    """Read a nested mapping out of a stored document.

    Args:
        payload: The document.
        key: The field name.

    Returns:
        The mapping, or an empty one when the key is absent.

    Raises:
        ChartSpecError: If the value is present and is not a mapping.
    """
    raw = payload.get(key, {})
    if not isinstance(raw, dict):
        message = "a chart nested field must be a mapping"
        raise ChartSpecError(message, context={"field": key, "found": type(raw).__name__})
    return dict(raw)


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
        ChartSpecError: If the text is not ISO-8601.
    """
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as error:
        message = "a chart timestamp is not ISO-8601 text"
        raise ChartSpecError(message, context={"field": field, "found": text}) from error
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def numbers(values: Iterable[float | None]) -> tuple[float | None, ...]:
    """Return a sequence of optional numbers as a tuple, order preserved.

    Args:
        values: The values, any of which may be ``None``.

    Returns:
        The tuple. Nothing is filtered, interpolated or filled: a ``None`` in the
        middle of an equity curve is a gap the reader is entitled to see.
    """
    return tuple(None if value is None else float(value) for value in values)
