"""Tests for the kernel: result, clock, identifiers, determinism, registry, events."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from aqrp.core.clock import FrozenClock, SimulationClock, SystemClock, ensure_utc
from aqrp.core.determinism import MAX_SEED, SeedScope, derive_seed, seed_all, validate_seed
from aqrp.core.errors import (
    DuplicateRegistrationError,
    LifecycleError,
    NotFoundError,
    ValidationError,
)
from aqrp.core.events import Event, EventBus
from aqrp.core.identifiers import (
    content_id,
    is_valid_identifier,
    new_run_id,
    validate_identifier,
)
from aqrp.core.registry import Registry
from aqrp.core.result import Err, Ok, UnwrapError, collect, is_ok, partition

pytestmark = pytest.mark.unit


class TestResult:
    def test_ok_carries_and_unwraps_its_value(self):
        assert Ok(3).unwrap() == 3
        assert Ok(3).is_ok() is True
        assert Ok(3).is_err() is False

    def test_err_short_circuits_and_then(self):
        called = []

        def step(_: int) -> Ok[int]:
            called.append(1)
            return Ok(1)

        assert Err("boom").and_then(step).is_err()
        assert called == []

    def test_unwrap_on_err_raises_with_the_error_in_context(self):
        with pytest.raises(UnwrapError) as caught:
            Err("no data").unwrap()
        assert "no data" in caught.value.context["error"]

    def test_unwrap_err_on_ok_raises(self):
        with pytest.raises(UnwrapError):
            Ok(1).unwrap_err()

    def test_map_transforms_only_the_success_branch(self):
        assert Ok(2).map(lambda v: v * 5).unwrap() == 10
        assert Err("e").map(lambda v: v * 5).unwrap_err() == "e"

    def test_map_err_transforms_only_the_failure_branch(self):
        assert Err("e").map_err(str.upper).unwrap_err() == "E"
        assert Ok(2).map_err(str.upper).unwrap() == 2

    def test_collect_fails_fast_on_the_first_error(self):
        results = [Ok(1), Err("bad"), Ok(3)]
        assert collect(results).unwrap_err() == "bad"

    def test_collect_returns_every_value_when_all_succeed(self):
        assert collect([Ok(1), Ok(2)]).unwrap() == [1, 2]

    def test_collect_does_not_consume_past_the_failure(self):
        # Batch research work is expensive per item; short-circuiting must be
        # real, not cosmetic.
        seen: list[int] = []

        def generate():
            for index, result in enumerate([Ok(1), Err("bad"), Ok(3)]):
                seen.append(index)
                yield result

        collect(generate())
        assert seen == [0, 1]

    def test_partition_keeps_going_and_preserves_order(self):
        successes, failures = partition([Ok(1), Err("a"), Ok(2), Err("b")])
        assert successes == [1, 2]
        assert failures == ["a", "b"]

    def test_is_ok_narrows(self):
        assert is_ok(Ok(1)) is True
        assert is_ok(Err("x")) is False


class TestClocks:
    def test_ensure_utc_rejects_naive_datetimes(self):
        with pytest.raises(ValidationError):
            ensure_utc(datetime(2026, 1, 1))  # noqa: DTZ001 - deliberately naive

    def test_ensure_utc_converts_other_zones(self):
        moment = datetime(2026, 1, 1, 12, tzinfo=UTC)
        assert ensure_utc(moment) == moment

    def test_system_clock_is_timezone_aware(self):
        assert SystemClock().now().tzinfo is UTC

    def test_frozen_clock_does_not_move_by_itself(self, frozen_clock: FrozenClock):
        first = frozen_clock.now()
        assert frozen_clock.now() == first

    def test_frozen_clock_advances_wall_and_monotonic_together(self, frozen_clock: FrozenClock):
        before = frozen_clock.monotonic()
        frozen_clock.advance(timedelta(minutes=5))
        assert frozen_clock.monotonic() - before == pytest.approx(300.0)

    def test_frozen_clock_refuses_to_move_backwards(self, frozen_clock: FrozenClock):
        with pytest.raises(ValidationError):
            frozen_clock.advance(timedelta(seconds=-1))

    def test_simulation_clock_rejects_out_of_order_bars(self):
        clock = SimulationClock(datetime(2026, 8, 3, 12, tzinfo=UTC))
        clock.tick(datetime(2026, 8, 3, 13, tzinfo=UTC))
        with pytest.raises(ValidationError):
            clock.tick(datetime(2026, 8, 3, 12, 30, tzinfo=UTC))

    def test_simulation_clock_accepts_a_repeated_timestamp(self):
        # Two events inside one bar share the bar's timestamp; that is ordinary,
        # not a violation.
        moment = datetime(2026, 8, 3, 12, tzinfo=UTC)
        clock = SimulationClock(moment)
        clock.tick(moment)
        assert clock.now() == moment


class TestIdentifiers:
    def test_run_ids_are_unique(self):
        assert new_run_id() != new_run_id()

    def test_run_ids_sort_by_time(self):
        earlier = new_run_id(datetime(2026, 8, 3, 10, tzinfo=UTC))
        later = new_run_id(datetime(2026, 8, 3, 11, tzinfo=UTC))
        assert earlier < later

    def test_generated_ids_are_valid(self):
        assert is_valid_identifier(new_run_id())

    def test_content_ids_ignore_key_order(self):
        assert content_id({"a": 1, "b": 2}) == content_id({"b": 2, "a": 1})

    def test_content_ids_differ_for_different_content(self):
        assert content_id({"a": 1}) != content_id({"a": 2})

    @pytest.mark.parametrize(
        "value",
        ["../escape", "with space", "UPPER", "", "ab", "x" * 129],
    )
    def test_malformed_identifiers_are_rejected(self, value: str):
        with pytest.raises(ValidationError):
            validate_identifier(value)

    def test_valid_identifier_passes_through(self):
        assert validate_identifier("run-20260803t141530z-9f2c41ab") == (
            "run-20260803t141530z-9f2c41ab"
        )


class TestDeterminism:
    def test_derivation_is_stable(self):
        assert derive_seed(42, "fold", 1) == derive_seed(42, "fold", 1)

    def test_different_namespaces_give_different_streams(self):
        assert derive_seed(42, "a") != derive_seed(42, "b")

    def test_different_roots_give_different_streams(self):
        assert derive_seed(1, "a") != derive_seed(2, "a")

    def test_derived_seeds_are_in_range(self):
        assert 0 <= derive_seed(42, "x") < MAX_SEED

    def test_scopes_with_the_same_root_reproduce_each_other(self, seed_scope: SeedScope):
        twin = SeedScope(seed_scope.root)
        assert seed_scope.generator("bootstrap").random() == twin.generator("bootstrap").random()

    def test_generators_for_different_consumers_diverge(self, seed_scope: SeedScope):
        assert seed_scope.generator("a").random() != seed_scope.generator("b").random()

    def test_out_of_range_seeds_are_rejected(self):
        with pytest.raises(ValidationError):
            validate_seed(-1)
        with pytest.raises(ValidationError):
            validate_seed(MAX_SEED)

    def test_metadata_records_what_determinism_was_achieved(self, seed_scope: SeedScope):
        metadata = seed_scope.as_metadata()
        assert metadata["root_seed"] == seed_scope.root
        assert "python_hash_seed" in metadata

    def test_seed_all_reports_per_generator_outcome(self):
        report = seed_all(7)
        assert report["stdlib_random"] is True


class TestRegistry:
    def test_register_and_get(self):
        registry: Registry[str] = Registry("indicator")
        registry.register("sma", "implementation")
        assert registry.get("sma") == "implementation"

    def test_decorator_form_returns_the_target_unchanged(self):
        registry: Registry[type] = Registry("indicator")

        @registry.register("sma")
        class Sma:
            pass

        assert registry.get("sma") is Sma

    def test_duplicate_registration_is_refused(self):
        registry: Registry[str] = Registry("indicator")
        registry.register("sma", "a")
        with pytest.raises(DuplicateRegistrationError):
            registry.register("sma", "b")

    def test_replace_is_the_explicit_way_to_overwrite(self):
        registry: Registry[str] = Registry("indicator")
        registry.register("sma", "a")
        registry.replace("sma", "b")
        assert registry.get("sma") == "b"

    def test_missing_lookup_lists_what_is_available(self):
        registry: Registry[str] = Registry("indicator")
        registry.register("sma", "a")
        with pytest.raises(NotFoundError) as caught:
            registry.get("ema")
        assert caught.value.context["available"] == ["sma"]

    def test_freezing_blocks_further_registration(self):
        registry: Registry[str] = Registry("indicator")
        registry.freeze()
        with pytest.raises(LifecycleError):
            registry.register("sma", "a")

    def test_names_are_sorted_for_reproducible_output(self):
        registry: Registry[str] = Registry("indicator")
        for name in ("rsi", "atr", "sma"):
            registry.register(name, name)
        assert registry.names() == ("atr", "rsi", "sma")

    def test_get_or_none_does_not_raise(self):
        registry: Registry[str] = Registry("indicator")
        assert registry.get_or_none("absent") is None


class _GenerationFinished(Event):
    """Test event carrying a generation index."""


class TestEventBus:
    def test_publish_delivers_to_subscribers(self):
        bus = EventBus()
        seen: list[str] = []
        bus.subscribe(_GenerationFinished, lambda event: seen.append(event.source))

        delivered = bus.publish(_GenerationFinished(source="optimizer"))

        assert delivered == 1
        assert seen == ["optimizer"]

    def test_subscribing_to_a_base_class_receives_subclasses(self):
        bus = EventBus()
        seen: list[type] = []
        bus.subscribe(Event, lambda event: seen.append(type(event)))

        bus.publish(_GenerationFinished())

        assert seen == [_GenerationFinished]

    def test_unsubscribe_stops_delivery(self):
        bus = EventBus()
        seen: list[int] = []
        subscription = bus.subscribe(Event, lambda _: seen.append(1))
        subscription.unsubscribe()

        assert bus.publish(Event()) == 0
        assert seen == []

    def test_subscription_works_as_a_context_manager(self):
        bus = EventBus()
        with bus.subscribe(Event, lambda _: None):
            assert bus.subscriber_count() == 1
        assert bus.subscriber_count() == 0

    def test_handler_errors_propagate_when_no_reporter_is_installed(self):
        bus = EventBus()

        def boom(_: Event) -> None:
            message = "handler failed"
            raise RuntimeError(message)

        bus.subscribe(Event, boom)
        with pytest.raises(RuntimeError):
            bus.publish(Event())

    def test_handler_errors_are_reported_and_delivery_continues(self):
        reported: list[tuple[str, str]] = []
        bus = EventBus(
            on_error=lambda event, exc: reported.append((type(event).__name__, str(exc)))
        )
        seen: list[int] = []

        def boom(_: Event) -> None:
            message = "handler failed"
            raise RuntimeError(message)

        bus.subscribe(Event, boom)
        bus.subscribe(Event, lambda _: seen.append(1))

        bus.publish(Event())

        assert reported == [("Event", "handler failed")]
        assert seen == [1]

    def test_events_default_to_an_aware_timestamp(self):
        assert Event().occurred_at.tzinfo is UTC
