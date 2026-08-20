"""How a record becomes a document, and a document becomes a record again.

Every public record in this module supports the same four operations, and they
mean the same thing in each of them.

``to_dict()`` - the **canonical form**. Exactly the fields needed to rebuild the
value, nothing derived, keys in sorted order, ``schema_version`` stamped on it.
This is what round-trips.

``from_dict()`` - the inverse. ``from_dict(x.to_dict()) == x`` for every record
here, which is the property that makes an archive readable by a build that is not
the one that wrote it.

``describe()`` - the **rendered form**, for reports, terminals and JSON output. It
adds the derived values a reader wants and a rebuilder does not: identifiers,
fingerprints, computed levels, counts. It is not an input to ``from_dict``, and
the asymmetry is deliberate - a document containing both the content and its own
digest, fed back in, would let a corrupted pair reconstruct itself.

``fingerprint()`` - the digest of the canonical form, minus the parts that are
metadata rather than substance.

**Three things are never serialised.** Object identity, in any form: no memory
addresses, no ``repr`` of an unknown object, no pickled state. Unordered
structures: every mapping is emitted with sorted keys and every set as a sorted
list, because ``{"b", "a"}`` and ``{"a", "b"}`` are the same set and must produce
the same bytes. And runtime-only state: open files, caches, connections, loggers.

The helpers here exist so that those rules are implemented once rather than
twenty-three times.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from aqrp.experiments.errors import ExperimentSpecError
from aqrp.experiments.identity import RECORD_SCHEMA_VERSION, SUPPORTED_SCHEMA_VERSIONS

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

__all__ = [
    "field_mapping",
    "field_str",
    "field_tuple",
    "read_schema_version",
    "sorted_mapping",
    "sorted_tuple",
    "stamp",
    "timestamp_from_text",
    "timestamp_to_text",
]


def stamp(payload: dict[str, Any]) -> dict[str, Any]:
    """Stamp a canonical payload with the schema version.

    Args:
        payload: The record's canonical fields.

    Returns:
        The same mapping with ``schema_version`` set. Applied by every
        ``to_dict`` so that no record can be written without one - a stored
        document whose shape is unknown is a document that has to be guessed at,
        and guessing is how an archive acquires records nobody can trust.
    """
    return {**payload, "schema_version": RECORD_SCHEMA_VERSION}


def read_schema_version(payload: Mapping[str, Any], *, record: str) -> str:
    """Return the schema version of a stored document, refusing unknown ones.

    Args:
        payload: The document.
        record: The record kind, for the error message.

    Returns:
        The version string.

    Raises:
        ExperimentSpecError: If the version is absent or is one this build cannot
            read. Refused rather than coerced: reading a future document under
            today's rules produces a record that is subtly wrong and looks
            perfectly normal.
    """
    version = str(payload.get("schema_version", ""))
    if version not in SUPPORTED_SCHEMA_VERSIONS:
        message = "record schema version is not supported by this build"
        raise ExperimentSpecError(
            message,
            context={
                "record": record,
                "found": version or "<absent>",
                "supported": list(SUPPORTED_SCHEMA_VERSIONS),
            },
        )
    return version


def sorted_mapping(value: Mapping[str, Any]) -> dict[str, Any]:
    """Return a mapping with its keys in sorted order.

    Args:
        value: Any string-keyed mapping.

    Returns:
        A plain ``dict`` in sorted key order, so that two structurally equal
        mappings serialise to identical bytes whatever order they were built in.
    """
    return {str(key): value[key] for key in sorted(value)}


def sorted_tuple(value: Iterable[str]) -> tuple[str, ...]:
    """Return an iterable of strings as a sorted, de-duplicated tuple.

    Args:
        value: The strings - tags, artefact identifiers, dependency names.

    Returns:
        The sorted distinct values. Order-independence is the point: a set of
        input artefacts listed in a different order is the same set of inputs, and
        an identity derived from it must not change.
    """
    return tuple(sorted(set(value)))


def timestamp_to_text(moment: datetime) -> str:
    """Render an instant as UTC ISO-8601 text.

    Args:
        moment: The instant. Naive datetimes are rejected upstream by the
            platform's own rules; one arriving here is treated as UTC.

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
        ExperimentSpecError: If the text is not a parseable instant.
    """
    try:
        parsed = datetime.fromisoformat(text)
    except (TypeError, ValueError) as exc:
        message = "stored timestamp could not be parsed"
        raise ExperimentSpecError(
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
        ExperimentSpecError: If the stored field is not a mapping.
    """
    raw = payload.get(key)
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        message = "stored field is not a mapping"
        raise ExperimentSpecError(message, context={"field": key, "type": type(raw).__name__})
    return dict(raw)
