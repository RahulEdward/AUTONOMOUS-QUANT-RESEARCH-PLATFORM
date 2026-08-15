"""Tests for the utility layer."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import Enum
from pathlib import Path

import pytest

from aqrp.core.clock import SystemClock
from aqrp.core.errors import ConfigurationError, SerializationError, ValidationError
from aqrp.utils.collections import (
    chunked,
    deep_merge,
    flatten_mapping,
    get_path,
    set_path,
    unflatten_mapping,
    unique,
)
from aqrp.utils.decorators import deprecated, retry, timed
from aqrp.utils.hashing import hash_file, hash_paths, hash_text, hash_value
from aqrp.utils.imports import import_object, iter_submodules, module_exists
from aqrp.utils.paths import (
    atomic_write_bytes,
    atomic_write_text,
    ensure_directory,
    is_within,
    resolve_under,
)
from aqrp.utils.serialization import dump_json, dump_yaml, load_yaml, read_json, write_json
from aqrp.utils.text import slugify, to_kebab_case, to_pascal_case, to_snake_case, truncate
from aqrp.utils.timeutils import format_duration, parse_duration, parse_timestamp, to_utc

pytestmark = pytest.mark.unit


class TestCollections:
    def test_deep_merge_recurses_into_mappings(self):
        merged = deep_merge({"a": {"x": 1, "y": 2}}, {"a": {"y": 9}})
        assert merged == {"a": {"x": 1, "y": 9}}

    def test_deep_merge_replaces_lists_rather_than_concatenating(self):
        # Concatenation would make it impossible for a profile to *remove* an
        # entry, which is the reason the platform chose replacement.
        merged = deep_merge({"handlers": ["a", "b"]}, {"handlers": ["c"]})
        assert merged == {"handlers": ["c"]}

    def test_deep_merge_does_not_mutate_its_inputs(self):
        base = {"a": {"x": 1}}
        deep_merge(base, {"a": {"y": 2}})
        assert base == {"a": {"x": 1}}

    def test_flatten_and_unflatten_round_trip(self):
        nested = {"logging": {"console": {"level": "INFO"}}, "seed": 1}
        assert unflatten_mapping(flatten_mapping(nested)) == nested

    def test_unflatten_rejects_conflicting_paths(self):
        with pytest.raises(ValidationError):
            unflatten_mapping({"a": 1, "a.b": 2})

    def test_get_path_returns_the_default_when_absent(self):
        assert get_path({"a": {"b": 1}}, "a.c", default="fallback") == "fallback"

    def test_set_path_creates_intermediate_branches(self):
        target: dict[str, object] = {}
        set_path(target, "logging.console.level", "DEBUG")
        assert target == {"logging": {"console": {"level": "DEBUG"}}}

    def test_set_path_refuses_to_descend_through_a_scalar(self):
        with pytest.raises(ValidationError):
            set_path({"a": 1}, "a.b", 2)

    def test_chunked_splits_and_keeps_the_remainder(self):
        assert [list(chunk) for chunk in chunked([1, 2, 3, 4, 5], 2)] == [[1, 2], [3, 4], [5]]

    def test_chunked_rejects_a_non_positive_size(self):
        with pytest.raises(ValidationError):
            list(chunked([1, 2], 0))

    def test_unique_preserves_first_seen_order(self):
        assert unique([3, 1, 3, 2, 1]) == [3, 1, 2]

    def test_unique_handles_unhashable_values(self):
        assert unique([{"a": 1}, {"a": 1}, {"b": 2}]) == [{"a": 1}, {"b": 2}]


class TestText:
    @pytest.mark.parametrize(
        ("source", "expected"),
        [
            ("WalkForwardValidator", "walk_forward_validator"),
            ("HTTPServer", "http_server"),
            ("RSI14", "rsi14"),
            ("already_snake", "already_snake"),
        ],
    )
    def test_snake_case(self, source: str, expected: str):
        assert to_snake_case(source) == expected

    def test_kebab_case_is_used_for_cli_flags(self):
        assert to_kebab_case("WalkForwardValidator") == "walk-forward-validator"

    def test_pascal_case_round_trips_from_snake(self):
        assert to_pascal_case("walk_forward_validator") == "WalkForwardValidator"

    def test_slugify_strips_accents_rather_than_dropping_characters(self):
        assert slugify("Análisis") == "analisis"

    def test_slugify_truncates_at_a_word_boundary(self):
        assert slugify("momentum mean reversion study", max_length=16) == "momentum-mean"

    def test_truncate_respects_the_total_length(self):
        assert len(truncate("annualised sharpe ratio", 12)) == 12


class TestTimeutils:
    def test_iso_with_z_is_parsed_as_utc(self):
        assert parse_timestamp("2026-08-03T14:15:30Z") == datetime(
            2026, 8, 3, 14, 15, 30, tzinfo=UTC
        )

    def test_naive_iso_strings_are_rejected(self):
        with pytest.raises(ValidationError):
            parse_timestamp("2026-08-03T14:15:30")

    def test_millisecond_epochs_are_detected_by_magnitude(self):
        seconds = parse_timestamp(1_754_230_530)
        milliseconds = parse_timestamp(1_754_230_530_000)
        assert seconds == milliseconds

    def test_to_utc_requires_an_explicit_assumption_for_naive_input(self):
        naive = datetime(2026, 8, 3, 14)  # noqa: DTZ001 - deliberately naive
        with pytest.raises(ValidationError):
            to_utc(naive)
        assert to_utc(naive, assume="UTC").tzinfo is UTC

    @pytest.mark.parametrize(
        ("text", "seconds"),
        [("15m", 900.0), ("1h30m", 5400.0), ("250ms", 0.25), ("2d", 172_800.0)],
    )
    def test_durations_parse_with_explicit_units(self, text: str, seconds: float):
        assert parse_duration(text).total_seconds() == seconds

    def test_duration_typos_are_rejected_rather_than_partially_parsed(self):
        # "15min" is fine; "15 minutes ago" is not - silently taking the first
        # term would be worse than failing.
        with pytest.raises(ValidationError):
            parse_duration("15 minutes ago")

    @pytest.mark.parametrize(
        ("duration", "rendered"),
        [(timedelta(seconds=5400), "1h30m"), (0.25, "250ms"), (timedelta(0), "0ms")],
    )
    def test_duration_rendering(self, duration: timedelta | float, rendered: str):
        assert format_duration(duration) == rendered


class TestPaths:
    def test_ensure_directory_is_idempotent(self, tmp_path: Path):
        target = tmp_path / "a" / "b"
        assert ensure_directory(target) == ensure_directory(target)

    def test_ensure_directory_refuses_to_shadow_a_file(self, tmp_path: Path):
        target = tmp_path / "file"
        target.write_text("x", encoding="utf-8")
        with pytest.raises(ConfigurationError):
            ensure_directory(target)

    def test_is_within_detects_containment(self, tmp_path: Path):
        assert is_within(tmp_path / "a" / "b", tmp_path)
        assert not is_within(tmp_path.parent, tmp_path)

    def test_resolve_under_blocks_traversal(self, tmp_path: Path):
        with pytest.raises(ValidationError):
            resolve_under(tmp_path, "..", "escaped")

    def test_atomic_write_replaces_content_completely(self, tmp_path: Path):
        target = tmp_path / "out.txt"
        atomic_write_text(target, "first")
        atomic_write_text(target, "second")
        assert target.read_text(encoding="utf-8") == "second"

    def test_atomic_write_leaves_no_temporary_files(self, tmp_path: Path):
        atomic_write_bytes(tmp_path / "out.bin", b"payload")
        assert [p.name for p in tmp_path.iterdir()] == ["out.bin"]

    def test_atomic_write_creates_missing_parents(self, tmp_path: Path):
        target = tmp_path / "deep" / "nested" / "out.txt"
        atomic_write_text(target, "x")
        assert target.is_file()


class TestHashing:
    def test_value_hashing_ignores_key_order(self):
        assert hash_value({"a": 1, "b": 2}) == hash_value({"b": 2, "a": 1})

    def test_value_hashing_is_sensitive_to_content(self):
        assert hash_value({"a": 1}) != hash_value({"a": 2})

    def test_unserialisable_values_are_refused(self):
        # Falling back to repr() would make a fingerprint depend on a memory
        # address, breaking reproducibility in the least obvious way possible.
        with pytest.raises(SerializationError):
            hash_value({"path": object()})

    def test_file_hashing_matches_text_hashing(self, tmp_path: Path):
        target = tmp_path / "data.txt"
        target.write_bytes(b"payload")
        assert hash_file(target) == hash_text("payload")

    def test_missing_files_are_reported(self, tmp_path: Path):
        with pytest.raises(SerializationError):
            hash_file(tmp_path / "absent")

    def test_path_set_hashing_reacts_to_a_rename(self, tmp_path: Path):
        first = tmp_path / "a.csv"
        first.write_bytes(b"x")
        before = hash_paths([first])

        renamed = tmp_path / "b.csv"
        first.rename(renamed)
        assert hash_paths([renamed]) != before


class Colour(Enum):
    """Enum used to check serialisation conventions."""

    RED = "red"


class TestSerialization:
    def test_datetimes_serialise_as_iso_with_offset(self):
        payload = dump_json({"at": datetime(2026, 8, 3, tzinfo=UTC)})
        assert "2026-08-03T00:00:00+00:00" in payload

    def test_decimals_serialise_as_strings(self):
        # A float round trip would lose exactly the precision a Decimal exists
        # to preserve.
        assert '"1.10"' in dump_json({"price": Decimal("1.10")})

    def test_enums_serialise_as_their_value(self):
        assert '"red"' in dump_json({"colour": Colour.RED})

    def test_sets_serialise_sorted_for_reproducibility(self):
        assert dump_json({"tags": {"b", "a"}}) == dump_json({"tags": {"a", "b"}})

    def test_unknown_types_are_refused_rather_than_repr_ed(self):
        with pytest.raises(SerializationError):
            dump_json({"obj": object()})

    def test_malformed_json_reports_its_position(self, tmp_path: Path):
        target = tmp_path / "broken.json"
        target.write_text("{not json", encoding="utf-8")
        with pytest.raises(SerializationError) as caught:
            read_json(target)
        assert "line" in caught.value.context

    def test_yaml_round_trips_through_the_json_conventions(self):
        document = dump_yaml({"at": datetime(2026, 8, 3, tzinfo=UTC)})
        assert load_yaml(document) == {"at": "2026-08-03T00:00:00+00:00"}

    def test_malformed_yaml_reports_its_position(self):
        with pytest.raises(SerializationError) as caught:
            load_yaml("a:\n  - b\n c: broken")
        assert "line" in caught.value.context

    def test_write_json_is_atomic_and_readable(self, tmp_path: Path):
        target = tmp_path / "doc.json"
        write_json(target, {"a": 1})
        assert read_json(target) == {"a": 1}


class TestImports:
    def test_object_reference_with_colon(self):
        assert import_object("aqrp.core.clock:SystemClock") is SystemClock

    def test_object_reference_with_dots(self):
        # Both spellings resolve to the same object; the colon form is preferred
        # in configuration because it is unambiguous when an attribute name
        # matches a submodule name.
        assert import_object("aqrp.core.clock.SystemClock") is SystemClock

    def test_missing_attribute_is_reported_with_context(self):
        with pytest.raises(ConfigurationError) as caught:
            import_object("aqrp.core.clock:Absent")
        assert caught.value.context["attribute"] == "Absent"

    def test_bare_name_is_rejected(self):
        with pytest.raises(ConfigurationError):
            import_object("noattribute")

    def test_module_existence_probe_does_not_raise(self):
        assert module_exists("aqrp.core.clock")
        assert not module_exists("aqrp.core.absent")

    def test_submodule_enumeration_is_sorted(self):
        found = iter_submodules("aqrp.utils")
        assert found == sorted(found)
        assert "aqrp.utils.paths" in found


class TestDecorators:
    def test_retry_returns_once_the_call_succeeds(self):
        attempts: list[int] = []

        @retry(attempts=3, delay=0, retry_on=(ValueError,))
        def flaky() -> str:
            attempts.append(1)
            if len(attempts) < 3:
                message = "not yet"
                raise ValueError(message)
            return "ok"

        assert flaky() == "ok"
        assert len(attempts) == 3

    def test_retry_reraises_after_the_last_attempt(self):
        @retry(attempts=2, delay=0, retry_on=(ValueError,))
        def always_fails() -> None:
            message = "no"
            raise ValueError(message)

        with pytest.raises(ValueError, match="no"):
            always_fails()

    def test_retry_does_not_catch_unlisted_exceptions(self):
        @retry(attempts=3, delay=0, retry_on=(OSError,))
        def wrong_kind() -> None:
            message = "logic error"
            raise ValueError(message)

        with pytest.raises(ValueError, match="logic error"):
            wrong_kind()

    def test_retry_reports_each_wait_through_the_callback(self):
        observed: list[int] = []

        @retry(
            attempts=3,
            delay=0,
            retry_on=(ValueError,),
            on_retry=lambda attempt, _exc, _delay: observed.append(attempt),
        )
        def flaky() -> str:
            if len(observed) < 2:
                message = "not yet"
                raise ValueError(message)
            return "ok"

        flaky()
        assert observed == [1, 2]

    def test_retry_rejects_a_nonsensical_policy_at_decoration_time(self):
        with pytest.raises(ValidationError):
            retry(attempts=0)

    def test_timed_reports_even_when_the_call_raises(self):
        samples: list[tuple[str, float]] = []

        @timed(lambda label, seconds: samples.append((label, seconds)), label="op")
        def boom() -> None:
            message = "failed"
            raise RuntimeError(message)

        with pytest.raises(RuntimeError):
            boom()

        assert samples[0][0] == "op"

    def test_deprecated_warns_and_still_calls_through(self):
        @deprecated(since="0.1.0", removed_in="0.3.0", replacement="new_function")
        def old() -> int:
            return 7

        with pytest.warns(DeprecationWarning, match="removed in 0.3.0"):
            assert old() == 7
