"""The base every domain model is built on.

Module 002 introduces roughly forty domain models. Without a common base, each
would grow its own slightly different `to_dict`, its own idea of what a schema
is, and its own answer to the question that matters most in a research
platform: *can a record written a year ago still be read?*

:class:`DomainModel` answers that once, for all of them:

===================  =========================================================
Validation           ``_normalise`` then ``_validate`` run at construction, so
                     an instance either exists and is valid or was never built.
Serialisation        ``to_dict`` / ``to_json`` produce plain, sorted, stable
                     output; identical values always serialise identically.
Deserialisation      ``from_dict`` / ``from_json`` reconstruct through the
                     declared type hints, so a stored ``"2026-08-03T00:00:00Z"``
                     comes back as an aware ``datetime`` and not as a string.
Versioning           Every model declares ``SCHEMA_VERSION`` and
                     ``MIN_COMPATIBLE_VERSION``. ``to_envelope`` stamps them;
                     ``from_envelope`` refuses a record it cannot faithfully
                     read, rather than silently mis-reading it.
Schema               ``json_schema`` emits JSON Schema 2020-12 derived from the
                     same type hints deserialisation uses, so the schema cannot
                     drift from the code.
Identity             Frozen dataclasses give structural equality and hashing;
                     ``fingerprint`` gives a stable content digest.
===================  =========================================================

**Why frozen dataclasses rather than pydantic.** The domain layer is imported by
everything and must stay cheap: a bar series holds hundreds of thousands of
:class:`~aqrp.domain.market_data.Bar` instances, and per-instance model overhead
at that scale is a throughput problem, not a style preference. Dataclasses with
``slots=True`` cost a tuple of fields; validation happens once, in code we
control, raising the platform's own error taxonomy. Pydantic remains the right
tool for configuration - see :mod:`aqrp.config.models` - where objects are few,
inputs are untrusted and rich coercion is the whole point.

**One constraint this imposes.** Deserialisation resolves annotations at
runtime with :func:`typing.get_type_hints`, so a domain model's field types must
be imported at runtime, not under ``if TYPE_CHECKING``. Domain modules are small
and import only from the kernel and the utility layer, so this costs nothing.
"""

from __future__ import annotations

import dataclasses
import enum
import types
import typing
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar, Self, TypeGuard, get_args, get_origin

from aqrp.core.errors import SerializationError, ValidationError
from aqrp.utils.hashing import hash_value
from aqrp.utils.serialization import dump_json, load_json
from aqrp.utils.timeutils import parse_timestamp

__all__ = [
    "DomainModel",
    "SchemaVersionError",
    "coerce_value",
    "json_schema_for",
]


class SchemaVersionError(SerializationError):
    """A stored record's schema version cannot be read by this code.

    Raised by :meth:`DomainModel.from_envelope` when a record was written by a
    version outside the reading code's compatibility window. Failing here is the
    point: a research archive that is silently mis-read is worse than one that
    refuses to open.
    """


# ------------------------------------------------------------------------------
# Type-directed coercion
# ------------------------------------------------------------------------------
#: Scalars that survive a JSON round trip unchanged.
_PASSTHROUGH: frozenset[type] = frozenset({bool, int, float, str, type(None)})


def _is_domain_model(annotation: Any) -> TypeGuard[type[DomainModel]]:
    """Return whether an annotation is a domain model class.

    Args:
        annotation: The resolved type annotation.

    Returns:
        ``True`` when the annotation is a :class:`DomainModel` subclass,
        narrowing it so callers may use the classmethods.
    """
    return isinstance(annotation, type) and issubclass(annotation, DomainModel)


def _unwrap_optional(annotation: Any) -> tuple[Any, bool]:
    """Split ``X | None`` into ``(X, True)``.

    Args:
        annotation: The resolved type annotation.

    Returns:
        A ``(inner, optional)`` pair. Non-optional annotations are returned
        unchanged with ``False``.
    """
    origin = get_origin(annotation)
    if origin is not typing.Union and origin is not types.UnionType:
        return annotation, False

    args = [arg for arg in get_args(annotation) if arg is not type(None)]
    if len(args) != len(get_args(annotation)):
        return (args[0] if len(args) == 1 else typing.Union[tuple(args)]), True  # noqa: UP007
    return annotation, False


def coerce_value(annotation: Any, value: Any, *, path: str = "") -> Any:  # noqa: PLR0911
    """Reconstruct a value from its serialised form using a type annotation.

    This is the inverse of :meth:`DomainModel.to_dict`, and the reason a stored
    record round-trips exactly rather than approximately: a field annotated
    ``datetime`` comes back as an aware ``datetime``, a field annotated
    ``Decimal`` comes back as a ``Decimal`` and not as a lossy float.

    Args:
        annotation: The resolved type annotation for the field.
        value: The serialised value.
        path: Dotted field path, used in error context so a failure deep inside
            a nested model names the offending field rather than the outermost
            one.

    Returns:
        The reconstructed value.

    Raises:
        SerializationError: If the value cannot be reconstructed as the
            annotated type.
    """
    inner, optional = _unwrap_optional(annotation)
    if value is None:
        if optional or inner is Any:
            return None
        message = "null supplied for a non-optional field"
        raise SerializationError(message, context={"field": path, "expected": _type_name(inner)})

    if inner is Any:
        return value

    if _is_domain_model(inner):
        if isinstance(value, inner):
            return value
        if not isinstance(value, dict):
            message = "expected a mapping for a nested model"
            raise SerializationError(
                message, context={"field": path, "expected": _type_name(inner)}
            )
        return inner.from_dict(value)

    if isinstance(inner, type) and issubclass(inner, enum.Enum):
        try:
            return inner(value)
        except ValueError as exc:
            message = "value is not a member of the enumeration"
            raise SerializationError(
                message,
                context={
                    "field": path,
                    "value": value,
                    "valid": [member.value for member in inner],
                },
                cause=exc,
            ) from exc

    origin = get_origin(inner)
    if origin is not None:
        return _coerce_container(inner, origin, value, path=path)

    return _coerce_scalar(inner, value, path=path)


def _coerce_container(annotation: Any, origin: Any, value: Any, *, path: str) -> Any:
    """Reconstruct a generic container.

    Args:
        annotation: The full annotation, for its arguments.
        origin: The container's origin type.
        value: The serialised value.
        path: Dotted field path for error context.

    Returns:
        The reconstructed container.

    Raises:
        SerializationError: If the value is not the expected shape.
    """
    args = get_args(annotation)

    if origin in {tuple, list, set, frozenset}:
        if not isinstance(value, list | tuple):
            message = "expected a sequence"
            raise SerializationError(
                message, context={"field": path, "found": type(value).__name__}
            )
        # `tuple[X, ...]` is the platform's immutable-sequence idiom; a fixed
        # arity tuple is coerced element-wise against its own annotations.
        if origin is tuple and args and args[-1] is not Ellipsis and len(args) != 1:
            if len(args) != len(value):
                message = "fixed-length tuple has the wrong number of elements"
                raise SerializationError(
                    message, context={"field": path, "expected": len(args), "found": len(value)}
                )
            return tuple(
                coerce_value(arg, item, path=f"{path}[{index}]")
                for index, (arg, item) in enumerate(zip(args, value, strict=True))
            )
        item_type = args[0] if args else Any
        items = [
            coerce_value(item_type, item, path=f"{path}[{index}]")
            for index, item in enumerate(value)
        ]
        return origin(items)

    if origin is dict:
        if not isinstance(value, dict):
            message = "expected a mapping"
            raise SerializationError(
                message, context={"field": path, "found": type(value).__name__}
            )
        key_type, value_type = (*args, Any, Any)[:2]
        return {
            coerce_value(key_type, key, path=f"{path}.<key>"): coerce_value(
                value_type, item, path=f"{path}.{key}"
            )
            for key, item in value.items()
        }

    # Any other generic (a Union that survived unwrapping, for instance) is
    # accepted as-is: the model's own _validate is the authority on it.
    return value


def _coerce_scalar(  # noqa: C901, PLR0911 - a type dispatch table reads best flat
    annotation: Any, value: Any, *, path: str
) -> Any:
    """Reconstruct a scalar value.

    Args:
        annotation: The resolved scalar type.
        value: The serialised value.
        path: Dotted field path for error context.

    Returns:
        The reconstructed value.

    Raises:
        SerializationError: If the value cannot be reconstructed.
    """
    if annotation is datetime:
        try:
            return parse_timestamp(value)
        except ValidationError as exc:
            message = "field is not a readable timestamp"
            raise SerializationError(
                message, context={"field": path, "value": value}, cause=exc
            ) from exc

    if annotation is date:
        return value if isinstance(value, date) else date.fromisoformat(str(value))

    if annotation is time:
        return value if isinstance(value, time) else time.fromisoformat(str(value))

    if annotation is Decimal:
        try:
            return Decimal(str(value))
        except (ArithmeticError, ValueError) as exc:
            message = "field is not a readable decimal"
            raise SerializationError(
                message, context={"field": path, "value": value}, cause=exc
            ) from exc

    if annotation is Path:
        return Path(str(value))

    if annotation is float and isinstance(value, int) and not isinstance(value, bool):
        # JSON has one number type; an integral float survives as an int.
        return float(value)

    if annotation in _PASSTHROUGH:
        if isinstance(value, annotation):
            return value
        message = "field has the wrong type"
        raise SerializationError(
            message,
            context={
                "field": path,
                "expected": _type_name(annotation),
                "found": type(value).__name__,
            },
        )

    return value


def _type_name(annotation: Any) -> str:
    """Render an annotation for an error message.

    Args:
        annotation: The annotation to render.

    Returns:
        A short, readable name.
    """
    return getattr(annotation, "__name__", None) or str(annotation).replace("typing.", "")


# ------------------------------------------------------------------------------
# JSON Schema generation
# ------------------------------------------------------------------------------
_JSON_TYPES: dict[Any, str] = {
    bool: "boolean",
    int: "integer",
    float: "number",
    str: "string",
}


def json_schema_for(annotation: Any) -> dict[str, Any]:
    """Return the JSON Schema fragment describing an annotation.

    Args:
        annotation: The resolved type annotation.

    Returns:
        A JSON Schema 2020-12 fragment. Generated from the same hints
        :func:`coerce_value` reads, so the published schema and the accepted
        input cannot drift apart.
    """
    inner, optional = _unwrap_optional(annotation)
    fragment = _json_schema_inner(inner)
    if optional:
        return {"anyOf": [fragment, {"type": "null"}]}
    return fragment


def _json_schema_inner(  # noqa: C901, PLR0911 - a type dispatch table reads best flat
    annotation: Any,
) -> dict[str, Any]:
    """Return the schema fragment for a non-optional annotation.

    Args:
        annotation: The resolved type annotation.

    Returns:
        A JSON Schema fragment.
    """
    if annotation is Any:
        return {}
    if _is_domain_model(annotation):
        return annotation.json_schema()
    if isinstance(annotation, type) and issubclass(annotation, enum.Enum):
        return {
            "type": "string" if issubclass(annotation, str) else "integer",
            "enum": [member.value for member in annotation],
        }
    if annotation is datetime:
        return {"type": "string", "format": "date-time"}
    if annotation is date:
        return {"type": "string", "format": "date"}
    if annotation is time:
        return {"type": "string", "format": "time"}
    if annotation is Decimal:
        return {"type": "string", "description": "Decimal rendered as a string."}
    if annotation is Path:
        return {"type": "string"}
    if annotation in _JSON_TYPES:
        return {"type": _JSON_TYPES[annotation]}

    origin = get_origin(annotation)
    args = get_args(annotation)
    if origin in {tuple, list, set, frozenset}:
        item = args[0] if args else Any
        schema: dict[str, Any] = {"type": "array", "items": json_schema_for(item)}
        if origin in {set, frozenset}:
            schema["uniqueItems"] = True
        return schema
    if origin is dict:
        value_type = args[1] if len(args) > 1 else Any
        return {"type": "object", "additionalProperties": json_schema_for(value_type)}

    return {}


# ------------------------------------------------------------------------------
# The base model
# ------------------------------------------------------------------------------
class DomainModel:
    """Mixin giving a frozen dataclass the platform's model contract.

    Subclasses are declared as::

        @dataclass(frozen=True, slots=True)
        class Thing(DomainModel):
            SCHEMA_VERSION: ClassVar[int] = 1

            name: str

            def _validate(self) -> None:
                if not self.name:
                    message = "name must not be empty"
                    raise ValidationError(message)

    ``__slots__`` is empty here so the mixin composes with ``slots=True``
    dataclasses, which is what keeps a million-bar series affordable.

    .. warning::

       When a model subclasses another model, call the parent hook **by name** -
       ``Parent._validate(self)`` - never through zero-argument ``super()``.
       ``@dataclass(slots=True)`` returns a *new* class object, so the
       ``__class__`` cell that bare ``super()`` closes over no longer names the
       class in the instance's MRO, and the call raises ``TypeError`` at
       construction. See :class:`~aqrp.domain.signals.EntrySignal` for the
       pattern.

    Attributes:
        SCHEMA_VERSION: The version this code writes. Increment it whenever the
            serialised shape changes in a way a reader must notice.
        MIN_COMPATIBLE_VERSION: The oldest stored version this code can read
            faithfully. Raise it only when a migration is genuinely impossible.

    Example:
        >>> from dataclasses import dataclass
        >>> @dataclass(frozen=True, slots=True)
        ... class Point(DomainModel):
        ...     x: float
        ...     y: float
        >>> point = Point(1.0, 2.0)
        >>> Point.from_dict(point.to_dict()) == point
        True
        >>> Point.from_json(point.to_json()) == point
        True
        >>> sorted(Point.json_schema()["properties"])
        ['x', 'y']
    """

    __slots__ = ()

    SCHEMA_VERSION: ClassVar[int] = 1
    MIN_COMPATIBLE_VERSION: ClassVar[int] = 1

    # -- construction ---------------------------------------------------------

    def __post_init__(self) -> None:
        """Normalise then validate, so an invalid instance never exists."""
        self._normalise()
        self._validate()

    def _normalise(self) -> None:
        """Canonicalise field values in place.

        Override to upper-case a symbol, convert a timestamp to UTC or strip
        surrounding whitespace. Frozen instances are written through
        ``object.__setattr__``. The default does nothing.
        """

    def _validate(self) -> None:
        """Enforce the model's invariants.

        Override to raise :class:`~aqrp.core.errors.ValidationError` (or
        :class:`~aqrp.core.errors.DataIntegrityError` for corrupt stored data)
        when a field combination is impossible. The default does nothing.
        """

    def validate(self) -> None:
        """Re-run the invariant checks.

        Instances are validated at construction, so this is only needed after
        deserialising from a source that bypassed construction, or in a test
        asserting that an invariant still holds.

        Raises:
            ValidationError: If an invariant is violated.
        """
        self._validate()

    def replace(self, **changes: Any) -> Self:
        """Return a copy with fields replaced, re-validated.

        Args:
            **changes: Field values to override.

        Returns:
            A new instance. The original is untouched, and the copy has been
            through the same normalisation and validation as any other
            instance - which is why this exists instead of
            :func:`dataclasses.replace` being called directly.

        Raises:
            ValidationError: If the result would violate an invariant.
        """
        return dataclasses.replace(self, **changes)  # type: ignore[type-var]

    # -- serialisation --------------------------------------------------------

    def to_dict(self, *, include_defaults: bool = True) -> dict[str, Any]:
        """Render the model as a plain, JSON-ready mapping.

        Args:
            include_defaults: Include fields whose value equals their default.
                Setting this to ``False`` produces a compact record; the
                omitted fields are restored from the defaults on read, so the
                round trip is unaffected.

        Returns:
            A mapping of field name to serialised value, in declaration order.
            Nested models, enums, datetimes, decimals and paths are rendered by
            the platform's serialisation conventions.
        """
        # `Instrument(..., contract_size=100_000)` is the natural way to write
        # that literal, and it leaves an int in a field the model declares as
        # float. Equality and hashing are unaffected - Python compares the two
        # numerically - but the *serialised* forms differ (`100000` against
        # `100000.0`), so a model and the same model rebuilt from its own
        # payload would fingerprint differently. Widening is done here rather
        # than in the constructor because serialisation is rare and construction
        # is the hot path: a bar series builds hundreds of thousands of these.
        widened = _float_field_names(type(self))

        payload: dict[str, Any] = {}
        for field_info in dataclasses.fields(self):  # type: ignore[arg-type]
            value = getattr(self, field_info.name)
            if not include_defaults and _is_default(field_info, value):
                continue
            # `type(...) is int` rather than isinstance: bool subclasses int.
            if field_info.name in widened and type(value) is int:
                value = float(value)
            payload[field_info.name] = _render(value)
        return payload

    @classmethod
    def from_dict(cls, payload: typing.Mapping[str, Any]) -> Self:
        """Reconstruct a model from a mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`, or read from
                storage.

        Returns:
            The reconstructed model, validated exactly as a directly
            constructed one.

        Raises:
            SerializationError: If a field is missing, has an unreadable value,
                or the payload carries a field this model does not declare.
            ValidationError: If the reconstructed values violate an invariant.
        """
        hints = _resolved_hints(cls)
        known = {field_info.name for field_info in dataclasses.fields(cls)}  # type: ignore[arg-type]

        unexpected = set(payload) - known
        if unexpected:
            # Ignoring an unknown key would silently drop data on a round trip,
            # and quietly hide a schema change that should have been versioned.
            message = "payload carries fields the model does not declare"
            raise SerializationError(
                message,
                context={
                    "model": cls.__name__,
                    "unexpected": sorted(unexpected),
                    "declared": sorted(known),
                },
            )

        kwargs: dict[str, Any] = {}
        for field_info in dataclasses.fields(cls):  # type: ignore[arg-type]
            if field_info.name not in payload:
                if _has_default(field_info):
                    continue
                message = "payload is missing a required field"
                raise SerializationError(
                    message, context={"model": cls.__name__, "field": field_info.name}
                )
            kwargs[field_info.name] = coerce_value(
                hints.get(field_info.name, Any),
                payload[field_info.name],
                path=f"{cls.__name__}.{field_info.name}",
            )
        return cls(**kwargs)

    def to_json(self, *, indent: int | None = None) -> str:
        """Render the model as JSON text.

        Args:
            indent: Indentation width; ``None`` produces compact output.

        Returns:
            JSON text with sorted keys, so two equal models always produce
            byte-identical documents.
        """
        return dump_json(self.to_dict(), indent=indent)

    @classmethod
    def from_json(cls, text: str) -> Self:
        """Reconstruct a model from JSON text.

        Args:
            text: A document produced by :meth:`to_json`.

        Returns:
            The reconstructed model.

        Raises:
            SerializationError: If the document is malformed or does not match
                the model.
        """
        payload = load_json(text)
        if not isinstance(payload, dict):
            message = "JSON document is not an object"
            raise SerializationError(
                message, context={"model": cls.__name__, "found": type(payload).__name__}
            )
        return cls.from_dict(payload)

    # -- versioned envelopes --------------------------------------------------

    def to_envelope(self) -> dict[str, Any]:
        """Render the model wrapped in a versioned envelope.

        Anything written to durable storage uses this rather than
        :meth:`to_dict`, because a bare record cannot say which code wrote it -
        and a research archive is read years after it is written.

        Returns:
            ``{"model": ..., "version": ..., "data": {...}}``.
        """
        return {
            "model": f"{type(self).__module__}.{type(self).__qualname__}",
            "version": type(self).SCHEMA_VERSION,
            "data": self.to_dict(),
        }

    @classmethod
    def from_envelope(cls, envelope: typing.Mapping[str, Any]) -> Self:
        """Reconstruct a model from a versioned envelope.

        Args:
            envelope: A mapping produced by :meth:`to_envelope`.

        Returns:
            The reconstructed model, after any declared upgrade has been
            applied.

        Raises:
            SchemaVersionError: If the stored version is newer than this code
                understands, or older than :attr:`MIN_COMPATIBLE_VERSION`.
            SerializationError: If the envelope is malformed.
        """
        if "data" not in envelope or "version" not in envelope:
            message = "malformed model envelope"
            raise SerializationError(
                message, context={"model": cls.__name__, "keys": sorted(envelope)}
            )

        version = int(envelope["version"])
        if version > cls.SCHEMA_VERSION:
            message = "record was written by a newer schema version"
            raise SchemaVersionError(
                message,
                context={"model": cls.__name__, "stored": version, "supported": cls.SCHEMA_VERSION},
            )
        if version < cls.MIN_COMPATIBLE_VERSION:
            message = "record is older than this model can read"
            raise SchemaVersionError(
                message,
                context={
                    "model": cls.__name__,
                    "stored": version,
                    "minimum": cls.MIN_COMPATIBLE_VERSION,
                },
            )

        data = dict(envelope["data"])
        if version < cls.SCHEMA_VERSION:
            data = dict(cls.upgrade(data, from_version=version))
        return cls.from_dict(data)

    @classmethod
    def upgrade(
        cls,
        payload: typing.Mapping[str, Any],  # noqa: ARG003 - part of the contract to override
        *,
        from_version: int,
    ) -> dict[str, Any]:
        """Migrate a payload written by an older schema version.

        Override when :attr:`SCHEMA_VERSION` is incremented and older records
        must remain readable - which is the normal case, since experiment
        records outlive the code that wrote them.

        Args:
            payload: The stored field mapping.
            from_version: The version that wrote it.

        Returns:
            The payload in the current version's shape.

        Raises:
            SchemaVersionError: If no migration exists for that version. The
                default implementation raises, so incrementing the version
                without writing a migration fails loudly at the first read
                rather than corrupting the archive.
        """
        message = "no migration is defined for this schema version"
        raise SchemaVersionError(
            message,
            context={
                "model": cls.__name__,
                "from_version": from_version,
                "to_version": cls.SCHEMA_VERSION,
            },
        )

    # -- schema and identity --------------------------------------------------

    @classmethod
    def json_schema(cls) -> dict[str, Any]:
        """Return the JSON Schema describing this model.

        Returns:
            A JSON Schema 2020-12 object, generated from the declared type
            hints. Because it is derived from the same hints deserialisation
            uses, it describes exactly what :meth:`from_dict` accepts.
        """
        hints = _resolved_hints(cls)
        properties: dict[str, Any] = {}
        required: list[str] = []
        for field_info in dataclasses.fields(cls):  # type: ignore[arg-type]
            properties[field_info.name] = json_schema_for(hints.get(field_info.name, Any))
            if not _has_default(field_info):
                required.append(field_info.name)

        schema: dict[str, Any] = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "title": cls.__name__,
            "type": "object",
            "properties": properties,
            "additionalProperties": False,
            "x-schema-version": cls.SCHEMA_VERSION,
        }
        if cls.__doc__:
            schema["description"] = cls.__doc__.strip().split("\n", maxsplit=1)[0]
        if required:
            schema["required"] = required
        return schema

    def fingerprint(self) -> str:
        """Return a stable content digest of this model.

        Two structurally equal models produce the same fingerprint on any
        machine and in any process, which is what lets the platform detect that
        a parameter set, a dataset descriptor or a strategy specification has
        already been evaluated.

        Returns:
            A lowercase hex digest.
        """
        return hash_value(self.to_dict())

    def __str__(self) -> str:
        """Return a compact single-line rendering for logs and reports."""
        return f"{type(self).__name__}({self.to_json()})"


def _render(value: Any) -> Any:  # noqa: PLR0911 - a type dispatch table reads best flat
    """Render a field value into JSON-ready form.

    Args:
        value: The value to render.

    Returns:
        A plain value composed of dicts, lists and scalars.
    """
    if isinstance(value, DomainModel):
        return value.to_dict()
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, datetime | date | time):
        # datetime must be tested before date: it is a subclass of it.
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, Path):
        return value.as_posix()
    if isinstance(value, tuple | list):
        return [_render(item) for item in value]
    if isinstance(value, set | frozenset):
        # Sorted so that a set field serialises identically on every run;
        # unordered output would break fingerprinting.
        return sorted((_render(item) for item in value), key=repr)
    if isinstance(value, dict):
        return {str(key): _render(item) for key, item in value.items()}
    return value


#: Names of the ``float``-declared fields of each model, computed once per class.
_FLOAT_FIELDS: dict[type, tuple[str, ...]] = {}


def _float_field_names(cls: type) -> tuple[str, ...]:
    """Return the model's fields declared as ``float``.

    Args:
        cls: The model class.

    Returns:
        The field names, computed once and memoised - the walk over annotations
        is far too expensive to repeat per instance in a hot constructor.
    """
    cached = _FLOAT_FIELDS.get(cls)
    if cached is not None:
        return cached

    hints = _resolved_hints(cls)
    names = tuple(
        field_info.name
        for field_info in dataclasses.fields(cls)
        if _unwrap_optional(hints.get(field_info.name))[0] is float
    )
    _FLOAT_FIELDS[cls] = names
    return names


def _has_default(field_info: dataclasses.Field[Any]) -> bool:
    """Return whether a dataclass field has a default.

    Args:
        field_info: The field descriptor.

    Returns:
        ``True`` when the field may be omitted from a payload.
    """
    return (
        field_info.default is not dataclasses.MISSING
        or field_info.default_factory is not dataclasses.MISSING
    )


def _is_default(field_info: dataclasses.Field[Any], value: Any) -> bool:
    """Return whether a value equals its field's default.

    Args:
        field_info: The field descriptor.
        value: The current value.

    Returns:
        ``True`` when the field could be omitted without changing the model.
    """
    if field_info.default is not dataclasses.MISSING:
        return bool(value == field_info.default)
    if field_info.default_factory is not dataclasses.MISSING:
        return bool(value == field_info.default_factory())
    return False


def _resolved_hints(cls: type) -> dict[str, Any]:
    """Resolve a model's annotations to runtime types.

    Args:
        cls: The model class.

    Returns:
        A mapping of field name to resolved annotation.

    Raises:
        SerializationError: If an annotation names something that is not
            importable at runtime - the usual cause being a field type imported
            only under ``if TYPE_CHECKING``.
    """
    try:
        return typing.get_type_hints(cls)
    except NameError as exc:
        message = "model annotation cannot be resolved at runtime"
        raise SerializationError(
            message,
            context={
                "model": cls.__name__,
                "reason": str(exc),
                "hint": "domain field types must be imported at runtime, not under TYPE_CHECKING",
            },
            cause=exc,
        ) from exc
