"""Tests for the domain model base: serialisation, schema and versioning."""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar

import pytest

from aqrp.core.errors import SerializationError, ValidationError
from aqrp.domain.base import DomainModel, SchemaVersionError, coerce_value, json_schema_for

pytestmark = pytest.mark.unit


class Colour(enum.StrEnum):
    RED = "red"
    BLUE = "blue"


@dataclass(frozen=True, slots=True)
class Inner(DomainModel):
    """A nested model."""

    label: str
    weight: float = 1.0


@dataclass(frozen=True, slots=True, kw_only=True)
class Sample(DomainModel):
    """A model exercising every supported field shape."""

    SCHEMA_VERSION: ClassVar[int] = 1

    name: str
    at: datetime
    price: Decimal
    colour: Colour
    day: date | None = None
    clock: time | None = None
    location: Path | None = None
    tags: tuple[str, ...] = ()
    # compare=False is the platform's convention for a mapping field: a dict in
    # the comparison set makes the model unhashable, and every real domain model
    # either excludes the mapping and carries a content digest beside it, or
    # holds the data as a sorted tuple of pairs instead.
    scores: dict[str, float] = field(default_factory=dict, compare=False)
    inner: Inner | None = None
    count: int = 0
    flag: bool = False

    def _validate(self) -> None:
        if not self.name:
            message = "name must not be empty"
            raise ValidationError(message)


def make_sample(**overrides: Any) -> Sample:
    fields: dict[str, Any] = {
        "name": "sample",
        "at": datetime(2026, 8, 3, 14, 15, 30, tzinfo=UTC),
        "price": Decimal("1.2345"),
        "colour": Colour.RED,
    }
    fields.update(overrides)
    return Sample(**fields)


class TestConstruction:
    def test_defaults_are_applied(self):
        assert make_sample().scores == {}

    def test_validation_runs_at_construction(self):
        with pytest.raises(ValidationError):
            make_sample(name="")

    def test_models_are_frozen(self):
        with pytest.raises(AttributeError):
            make_sample().name = "other"  # type: ignore[misc]

    def test_replace_revalidates(self):
        with pytest.raises(ValidationError):
            make_sample().replace(name="")

    def test_replace_leaves_the_original_untouched(self):
        original = make_sample()
        copy = original.replace(name="other")
        assert original.name == "sample"
        assert copy.name == "other"


class TestRoundTrip:
    def test_dict_round_trip_is_exact(self):
        sample = make_sample(
            day=date(2026, 8, 3),
            clock=time(9, 30),
            location=Path("var/reports"),
            tags=("a", "b"),
            scores={"x": 1.5},
            inner=Inner("nested", 2.0),
            count=7,
            flag=True,
        )
        assert Sample.from_dict(sample.to_dict()) == sample

    def test_json_round_trip_is_exact(self):
        sample = make_sample(inner=Inner("nested"))
        assert Sample.from_json(sample.to_json()) == sample

    def test_serialised_types_are_json_primitives(self):
        payload = make_sample(day=date(2026, 8, 3), location=Path("a/b")).to_dict()
        assert payload["at"] == "2026-08-03T14:15:30+00:00"
        assert payload["price"] == "1.2345"  # a string, never a lossy float
        assert payload["colour"] == "red"
        assert payload["day"] == "2026-08-03"
        assert payload["location"] == "a/b"

    def test_decimals_survive_without_precision_loss(self):
        sample = make_sample(price=Decimal("0.1234567890123456789"))
        assert Sample.from_dict(sample.to_dict()).price == sample.price

    def test_datetimes_come_back_aware(self):
        restored = Sample.from_dict(make_sample().to_dict())
        assert restored.at.tzinfo is UTC

    def test_equal_models_serialise_identically(self):
        # Byte-identical output is what makes fingerprinting meaningful.
        first = make_sample(scores={"b": 2.0, "a": 1.0})
        second = make_sample(scores={"a": 1.0, "b": 2.0})
        assert first.to_json() == second.to_json()

    def test_defaults_may_be_omitted_and_are_restored(self):
        sample = make_sample()
        compact = sample.to_dict(include_defaults=False)
        assert "count" not in compact
        assert Sample.from_dict(compact) == sample

    def test_unknown_fields_are_refused(self):
        # Silently dropping a key would lose data on a round trip and hide a
        # schema change that should have been versioned.
        payload = make_sample().to_dict()
        payload["invented"] = 1
        with pytest.raises(SerializationError, match="does not declare"):
            Sample.from_dict(payload)

    def test_missing_required_fields_are_refused(self):
        payload = make_sample().to_dict()
        del payload["name"]
        with pytest.raises(SerializationError, match="missing a required field"):
            Sample.from_dict(payload)

    def test_a_wrong_type_is_refused_with_the_field_path(self):
        payload = make_sample().to_dict()
        payload["count"] = "not a number"
        with pytest.raises(SerializationError) as caught:
            Sample.from_dict(payload)
        assert caught.value.context["field"] == "Sample.count"

    def test_an_unknown_enum_member_is_refused_with_the_valid_set(self):
        payload = make_sample().to_dict()
        payload["colour"] = "green"
        with pytest.raises(SerializationError) as caught:
            Sample.from_dict(payload)
        assert caught.value.context["valid"] == ["red", "blue"]

    def test_a_non_object_json_document_is_refused(self):
        with pytest.raises(SerializationError, match="not an object"):
            Sample.from_json("[1, 2, 3]")


class TestIdentity:
    def test_structural_equality(self):
        assert make_sample() == make_sample()

    def test_models_are_hashable(self):
        # `scores` is a dict field, so hashability is not free; the model keeps
        # it out of the hash deliberately.
        assert len({make_sample(), make_sample()}) == 1

    def test_fingerprints_match_for_equal_models(self):
        assert make_sample().fingerprint() == make_sample().fingerprint()

    def test_fingerprints_differ_for_different_content(self):
        assert make_sample().fingerprint() != make_sample(count=1).fingerprint()


class TestEnvelopes:
    def test_envelope_carries_model_and_version(self):
        envelope = make_sample().to_envelope()
        assert envelope["version"] == Sample.SCHEMA_VERSION
        assert envelope["model"].endswith("Sample")

    def test_envelope_round_trip(self):
        sample = make_sample()
        assert Sample.from_envelope(sample.to_envelope()) == sample

    def test_a_newer_record_is_refused(self):
        envelope = make_sample().to_envelope()
        envelope["version"] = Sample.SCHEMA_VERSION + 1
        with pytest.raises(SchemaVersionError, match="newer schema version"):
            Sample.from_envelope(envelope)

    def test_a_record_below_the_compatibility_floor_is_refused(self):
        class Strict(Sample):
            MIN_COMPATIBLE_VERSION: ClassVar[int] = 5
            SCHEMA_VERSION: ClassVar[int] = 5

        envelope = make_sample().to_envelope()
        envelope["version"] = 1
        with pytest.raises(SchemaVersionError, match="older than"):
            Strict.from_envelope(envelope)

    def test_an_older_record_without_a_migration_is_refused(self):
        # Incrementing the version without writing a migration must fail loudly
        # at the first read rather than corrupting the archive.
        class Bumped(Sample):
            SCHEMA_VERSION: ClassVar[int] = 2

        envelope = make_sample().to_envelope()
        envelope["version"] = 1
        with pytest.raises(SchemaVersionError, match="no migration"):
            Bumped.from_envelope(envelope)

    def test_a_declared_migration_is_applied(self):
        class Migrated(Sample):
            SCHEMA_VERSION: ClassVar[int] = 2

            @classmethod
            def upgrade(cls, payload, *, from_version):  # type: ignore[override]
                assert from_version == 1
                return {**dict(payload), "count": 99}

        envelope = make_sample().to_envelope()
        envelope["version"] = 1
        assert Migrated.from_envelope(envelope).count == 99

    def test_a_malformed_envelope_is_refused(self):
        with pytest.raises(SerializationError, match="malformed"):
            Sample.from_envelope({"model": "x"})


class TestSchema:
    def test_schema_lists_every_field(self):
        schema = Sample.json_schema()
        assert set(schema["properties"]) == {
            "name",
            "at",
            "price",
            "colour",
            "day",
            "clock",
            "location",
            "tags",
            "scores",
            "inner",
            "count",
            "flag",
        }

    def test_required_fields_are_the_ones_without_defaults(self):
        assert set(Sample.json_schema()["required"]) == {"name", "at", "price", "colour"}

    def test_schema_declares_formats_for_temporal_fields(self):
        properties = Sample.json_schema()["properties"]
        assert properties["at"] == {"type": "string", "format": "date-time"}

    def test_optional_fields_admit_null(self):
        assert {"type": "null"} in Sample.json_schema()["properties"]["day"]["anyOf"]

    def test_enum_fields_list_their_members(self):
        assert Sample.json_schema()["properties"]["colour"]["enum"] == ["red", "blue"]

    def test_nested_models_are_expanded(self):
        inner = Sample.json_schema()["properties"]["inner"]["anyOf"][0]
        assert set(inner["properties"]) == {"label", "weight"}

    def test_schema_records_the_version(self):
        assert Sample.json_schema()["x-schema-version"] == Sample.SCHEMA_VERSION

    def test_schema_forbids_unknown_properties(self):
        # The schema must describe exactly what from_dict accepts.
        assert Sample.json_schema()["additionalProperties"] is False


class TestCoercionHelpers:
    @pytest.mark.parametrize(
        ("annotation", "value", "expected"),
        [
            (int, 3, 3),
            (float, 3, 3.0),
            (str, "x", "x"),
            (bool, True, True),
            (tuple[str, ...], ["a", "b"], ("a", "b")),
            (dict[str, int], {"a": 1}, {"a": 1}),
        ],
    )
    def test_scalars_and_containers(self, annotation: Any, value: Any, expected: Any):
        assert coerce_value(annotation, value) == expected

    def test_optional_accepts_none(self):
        assert coerce_value(int | None, None) is None

    def test_non_optional_rejects_none(self):
        with pytest.raises(SerializationError, match="non-optional"):
            coerce_value(int, None)

    def test_any_passes_through(self):
        marker = object()
        assert coerce_value(Any, marker) is marker

    def test_a_sequence_annotation_rejects_a_scalar(self):
        with pytest.raises(SerializationError, match="sequence"):
            coerce_value(tuple[str, ...], "not a list")

    def test_schema_for_a_bare_annotation(self):
        assert json_schema_for(str) == {"type": "string"}
        assert json_schema_for(list[int]) == {"type": "array", "items": {"type": "integer"}}
