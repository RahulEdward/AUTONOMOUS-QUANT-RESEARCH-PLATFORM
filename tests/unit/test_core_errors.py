"""Tests for the error taxonomy."""

from __future__ import annotations

import pytest

from aqrp.core.errors import (
    ConfigurationError,
    DependencyResolutionError,
    NotFoundError,
    PlatformError,
    ValidationError,
)

pytestmark = pytest.mark.unit


class TestErrorCodes:
    def test_code_is_derived_from_class_name(self):
        assert ConfigurationError.code == "CONFIGURATION"
        assert NotFoundError.code == "NOT_FOUND"
        assert DependencyResolutionError.code == "DEPENDENCY_RESOLUTION"

    def test_base_class_keeps_its_explicit_code(self):
        assert PlatformError.code == "PLATFORM"

    def test_subclass_inherits_taxonomy_membership(self):
        # A single `except PlatformError` at a boundary must catch everything
        # the platform raises deliberately; that is the whole point of the
        # taxonomy.
        assert issubclass(DependencyResolutionError, PlatformError)


class TestErrorContext:
    def test_context_is_copied_not_aliased(self):
        supplied = {"symbol": "EURUSD"}
        error = ValidationError("bad", context=supplied)
        supplied["symbol"] = "GBPUSD"
        assert error.context["symbol"] == "EURUSD"

    def test_str_renders_context_in_sorted_order(self):
        error = ValidationError("bad bar", context={"low": 2, "high": 1})
        assert str(error) == "bad bar (high=1, low=2)"

    def test_str_without_context_is_just_the_message(self):
        assert str(ValidationError("bad bar")) == "bad bar"

    def test_with_context_returns_a_new_error(self):
        original = ValidationError("bad", context={"a": 1})
        enriched = original.with_context(b=2)

        assert enriched is not original
        assert original.context == {"a": 1}
        assert enriched.context == {"a": 1, "b": 2}
        assert type(enriched) is ValidationError

    def test_with_context_overwrites_existing_keys(self):
        enriched = ValidationError("bad", context={"a": 1}).with_context(a=2)
        assert enriched.context["a"] == 2


class TestSerialisation:
    def test_to_dict_carries_the_full_taxonomy_entry(self):
        payload = ConfigurationError("nope", context={"profile": "prd"}).to_dict()

        assert payload == {
            "error": "ConfigurationError",
            "code": "CONFIGURATION",
            "message": "nope",
            "context": {"profile": "prd"},
        }

    def test_to_dict_records_the_cause(self):
        cause = ValueError("underlying")
        payload = ConfigurationError("wrapped", cause=cause).to_dict()

        assert payload["cause"] == "ValueError: underlying"

    def test_cause_is_also_set_as_dunder_cause(self):
        cause = ValueError("underlying")
        error = ConfigurationError("wrapped", cause=cause)
        assert error.__cause__ is cause


def test_raising_preserves_the_chain():
    with pytest.raises(ConfigurationError) as caught:
        try:
            message = "inner"
            raise ValueError(message)
        except ValueError as exc:
            message = "outer"
            raise ConfigurationError(message, cause=exc) from exc

    assert isinstance(caught.value.__cause__, ValueError)
