"""Mapping between domain models and stored records.

The seam between the domain layer and the schema. A record is a flat mapping
matching a table's columns; a domain model is a frozen dataclass with
invariants. This module converts between them, and it is the only place that
knows both shapes.

**Why a seam at all.** Persisting domain models directly - by pickling them,
or by declaring the schema on the dataclass - couples the two so tightly that
neither can change alone. In a research platform that is fatal in a specific
way: domain models gain fields constantly as the research evolves, and every
one of those would become a migration. With a seam, a new derived property
costs nothing, and only a field that must be *queried* costs a column.

**The payload rule.** Indexed columns carry what is filtered, sorted or joined
on. Everything else goes into the ``payload`` JSON column as a whole. Reading a
record back reconstructs the model from both. The rule is recorded in ADR-0008
so that the next person to add a field knows which side it belongs on.

**Round-tripping.** :func:`record_to_model` and :func:`model_to_record` are
inverses for every model the platform stores, and the property tests assert it.
A mapping that does not round-trip loses data silently, which is the worst
failure mode a persistence layer has.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from aqrp.core.errors import SerializationError, ValidationError

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from aqrp.database.schema import Table

__all__ = [
    "extract_payload",
    "merge_payload",
    "model_to_record",
    "record_to_model",
    "utc_now",
]


#: Columns the platform manages and a domain model never carries. Excluded from
#: the payload so that a round trip does not accumulate storage bookkeeping
#: inside the domain object.
_MANAGED: frozenset[str] = frozenset({"id", "created_at", "updated_at", "payload"})


def utc_now() -> datetime:
    """Return the current instant in UTC.

    Returns:
        An aware datetime. A single helper rather than scattered
        ``datetime.now(tz=UTC)`` calls, so there is one place to intercept when
        a deterministic clock is injected for a reproducible run.
    """
    return datetime.now(tz=UTC)


def model_to_record(
    model: Any,
    table: Table,
    *,
    overrides: Mapping[str, Any] | None = None,
    payload_exclude: Sequence[str] = (),
) -> dict[str, Any]:
    """Convert a domain model into a storable record.

    Args:
        model: A domain model exposing ``to_dict`` - every
            :class:`~aqrp.domain.base.DomainModel` does.
        table: The target table, which decides what gets a column.
        overrides: Values that win over the model's own - used where the
            column name differs from the field name, or where a value is
            derived rather than stored on the model.
        payload_exclude: Fields kept out of the payload entirely. For values
            that are large, recomputable, or already fully represented by a
            column.

    Returns:
        A record: one entry per matching column, plus a ``payload`` holding
        every remaining field.

    Raises:
        SerializationError: If the model cannot be converted to a mapping.
        ValidationError: If the model has no ``to_dict``.

    Example:
        >>> from aqrp.database.schema import table_for
        >>> class Fake:
        ...     def to_dict(self):
        ...         return {"run_id": "run-1", "name": "momentum", "notes": "keep"}
        >>> record = model_to_record(Fake(), table_for("experiments"))
        >>> record["run_id"], record["payload"]["notes"]
        ('run-1', 'keep')
    """
    fields = _as_mapping(model)
    extras = dict(overrides or {})
    excluded = set(payload_exclude)

    record: dict[str, Any] = {}
    for name in table.column_names:
        if name in _MANAGED and name != "created_at":
            continue
        if name in extras:
            record[name] = extras[name]
        elif name in fields:
            record[name] = fields[name]

    # Anything the schema does not have a column for is preserved whole. The
    # alternative - dropping it - would mean a model gaining a field silently
    # loses it on the next round trip.
    payload = {
        key: value
        for key, value in fields.items()
        if key not in table.column_names and key not in excluded and key not in _MANAGED
    }
    record["payload"] = payload

    for key, value in extras.items():
        if key not in record and table.has_column(key):
            record[key] = value

    return record


def record_to_model[M](
    record: Mapping[str, Any],
    model_type: type[M],
    *,
    overrides: Mapping[str, Any] | None = None,
    drop: Sequence[str] = (),
) -> M:
    """Reconstruct a domain model from a stored record.

    Args:
        record: The stored record.
        model_type: The model class, which must expose ``from_dict``.
        overrides: Values that win over the record's.
        drop: Record keys the model does not accept - typically column names
            that exist for querying and are derived from something the model
            already holds.

    Returns:
        The reconstructed model.

    Raises:
        SerializationError: If the record cannot be turned into the model. The
            record's keys are named in the context, because "unexpected keyword
            argument" without them is unactionable.
    """
    from_dict = getattr(model_type, "from_dict", None)
    if from_dict is None:
        message = "model type does not support from_dict"
        raise ValidationError(message, context={"model": model_type.__name__})

    fields = merge_payload(record)
    for key in (*drop, *_MANAGED):
        fields.pop(key, None)
    fields.update(overrides or {})

    try:
        return from_dict(fields)  # type: ignore[no-any-return]
    except Exception as error:
        message = "stored record could not be restored to its domain model"
        raise SerializationError(
            message,
            context={"model": model_type.__name__, "fields": sorted(fields)},
        ) from error


def merge_payload(record: Mapping[str, Any]) -> dict[str, Any]:
    """Flatten a record's payload into its columns.

    Args:
        record: The stored record.

    Returns:
        A mapping with the payload's entries merged alongside the columns.
        Columns win on a collision: a column is what queries see, so it is the
        authoritative copy, and a payload that disagrees is stale.

    Example:
        >>> merge_payload({"name": "a", "payload": {"name": "b", "note": "n"}})
        {'name': 'a', 'note': 'n'}
    """
    merged = dict(record.get("payload") or {})
    merged.update({key: value for key, value in record.items() if key != "payload"})
    return merged


def extract_payload(
    fields: Mapping[str, Any], table: Table, *, exclude: Sequence[str] = ()
) -> dict[str, Any]:
    """Return the fields that belong in the payload rather than in columns.

    Args:
        fields: Every field of a model.
        table: The target table.
        exclude: Fields to drop entirely.

    Returns:
        The fields with no column of their own.
    """
    excluded = set(exclude) | _MANAGED
    return {
        key: value
        for key, value in fields.items()
        if key not in table.column_names and key not in excluded
    }


def _as_mapping(model: Any) -> dict[str, Any]:
    """Convert a domain model to a plain mapping.

    Args:
        model: The model, a mapping, or any object with ``to_dict``.

    Returns:
        A mapping of its fields.

    Raises:
        ValidationError: If the object cannot be converted.
    """
    if isinstance(model, dict):
        return dict(model)

    to_dict = getattr(model, "to_dict", None)
    if to_dict is None:
        message = "value is not a domain model and cannot be stored"
        raise ValidationError(message, context={"type": type(model).__name__})

    try:
        return dict(to_dict())
    except Exception as error:
        message = "domain model could not be converted to a record"
        raise SerializationError(message, context={"type": type(model).__name__}) from error
