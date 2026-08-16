"""Module 016's own surface: declaration, signal, intent, state, context.

Organised by the boundary each group defends rather than by module, because the
module layout is an implementation detail and the boundaries are the contract:
what a rule may declare, what it may read, what it may ask for, and what it may
remember.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import ClassVar

import pytest

from aqrp.domain.enums import ExitReason, OrderType, Side, TimeInForce
from aqrp.domain.positions import Position
from aqrp.engine.orders import OrderPurpose
from aqrp.engine.positions import TrailingStop
from aqrp.engine.specs import TradingSpec
from aqrp.indicators import INDICATORS
from aqrp.strategies import (
    STRATEGIES,
    BuyAndHold,
    Constraint,
    Dependencies,
    IntentError,
    MomentumRoc,
    MovingAverageCrossover,
    OrderIntent,
    Parameter,
    ParameterSchema,
    PositionUpdate,
    RsiMeanReversion,
    SessionEvent,
    Signal,
    SignalStrategy,
    SizingInstruction,
    SizingMethod,
    StrategyDefinitionError,
    StrategyIdentity,
    StrategyJournal,
    StrategyParameterError,
    StrategyParameters,
    StrategyRegistry,
    StrategyRunner,
    StrategySignal,
    StrategySpec,
    StrategyState,
    StrategyStateError,
    TargetPositionTranslator,
    UniverseError,
    WarmupError,
    describe_strategy,
    normalise_universe,
    resolve_sizing,
    sizer_for,
    validate_identifier,
    validate_strategy,
)
from aqrp.strategies.session import SessionTracker
from tests.fixtures.engine import ramp, wave
from tests.fixtures.strategies import (
    CountingRule,
    PriceCrossRule,
    StrategyHarness,
    UndeclaredColumnRule,
)

pytestmark = pytest.mark.unit

MOMENT = datetime(2026, 1, 5, tzinfo=UTC)


def _signal(signal: Signal = Signal.LONG, **changes) -> StrategySignal:
    """Build a signal with the fields a test does not care about filled in."""
    return StrategySignal.create(
        strategy_id=changes.pop("strategy_id", "demo"),
        strategy_version="1.0.0",
        timestamp=changes.pop("timestamp", MOMENT),
        instrument=changes.pop("instrument", "X"),
        signal=signal,
        reference_price=changes.pop("reference_price", 100.0),
        **changes,
    )


def _intent(**changes) -> OrderIntent:
    """Build an intent with the fields a test does not care about filled in."""
    return OrderIntent.create(
        strategy_id=changes.pop("strategy_id", "demo"),
        strategy_version="1.0.0",
        timestamp=changes.pop("timestamp", MOMENT),
        instrument=changes.pop("instrument", "X"),
        side=changes.pop("side", Side.BUY),
        **changes,
    )


# ==============================================================================
# What a rule may declare
# ==============================================================================


class TestSignalsAreTargetsExceptOne:
    @pytest.mark.parametrize(
        ("signal", "sign"),
        [(Signal.LONG, 1), (Signal.SHORT, -1), (Signal.FLAT, 0), (Signal.EXIT, 0)],
    )
    def test_every_signal_but_hold_names_a_target(self, signal, sign):
        assert signal.target_sign == sign

    def test_hold_names_no_target_at_all(self):
        # None rather than zero: "no opinion" and "be flat" are different, and a
        # rule conflating them would close its position every quiet bar.
        assert Signal.HOLD.target_sign is None
        assert not Signal.HOLD.is_actionable

    def test_only_exit_is_terminal(self):
        terminal = [signal for signal in Signal if signal.is_terminal]

        assert terminal == [Signal.EXIT]

    def test_only_directional_signals_name_a_side(self):
        assert Signal.LONG.side is Side.BUY
        assert Signal.SHORT.side is Side.SELL
        assert Signal.FLAT.side is None


class TestSizingMethods:
    def test_only_risk_per_trade_needs_a_stop(self):
        needing = [method for method in SizingMethod if method.requires_stop]

        assert needing == [SizingMethod.RISK_PER_TRADE]

    def test_deferred_is_the_only_method_without_a_value(self):
        valueless = [method for method in SizingMethod if not method.requires_value]

        assert valueless == [SizingMethod.DEFERRED]

    def test_every_method_but_deferred_maps_to_a_module_015_sizer(self):
        for method in SizingMethod:
            if method is SizingMethod.DEFERRED:
                continue
            instruction = SizingInstruction(method, 0.5 if method.is_fraction else 100.0)
            assert sizer_for(instruction) is not None


class TestParametersAreExact:
    SCHEMA = ParameterSchema(
        parameters=(
            Parameter.integer("fast", 10, "Fast length.", minimum=2),
            Parameter.integer("slow", 30, "Slow length.", minimum=2),
        ),
        constraints=(Constraint.ordered("fast", "slow", reason="fast must be shorter"),),
    )

    def test_omitted_parameters_take_their_published_default(self):
        assert StrategyParameters.of(self.SCHEMA, {}).as_dict() == {"fast": 10, "slow": 30}

    def test_a_value_outside_its_bounds_is_refused_not_clamped(self):
        with pytest.raises(StrategyParameterError):
            StrategyParameters.of(self.SCHEMA, {"fast": 1})

    def test_an_undeclared_parameter_is_refused_not_ignored(self):
        with pytest.raises(StrategyParameterError):
            StrategyParameters.of(self.SCHEMA, {"nonsense": 3})

    def test_a_violated_constraint_is_refused(self):
        with pytest.raises(StrategyParameterError):
            StrategyParameters.of(self.SCHEMA, {"fast": 40})

    def test_order_of_naming_does_not_change_the_fingerprint(self):
        first = StrategyParameters.of(self.SCHEMA, {"fast": 5, "slow": 40})
        second = StrategyParameters.of(self.SCHEMA, {"slow": 40, "fast": 5})

        assert first.fingerprint() == second.fingerprint()

    def test_one_different_value_changes_the_fingerprint(self):
        base = StrategyParameters.of(self.SCHEMA, {"slow": 40})

        assert base.fingerprint() != StrategyParameters.of(self.SCHEMA, {"slow": 41}).fingerprint()

    def test_asking_for_an_undeclared_parameter_raises(self):
        with pytest.raises(StrategyParameterError, match="does not declare"):
            StrategyParameters.of(self.SCHEMA, {})["nonsense"]

    def test_nothing_returns_a_different_parameterisation(self):
        # The property ADR-0023 rests on: a parameter object cannot enumerate,
        # perturb or neighbour itself. A method that did would be a search.
        surface = {name for name in dir(StrategyParameters) if not name.startswith("_")}

        assert surface == {
            "as_dict",
            "describe",
            "fingerprint",
            "flag",
            "integer",
            "lines",
            "of",
            "real",
            "schema",
            "text",
            "values",
        }


class TestIdentity:
    BASE: ClassVar[dict[str, object]] = {
        "strategy_id": "demo",
        "version": "1.0.0",
        "parameters": "aaaa",
        "universe": ("X",),
        "dependencies": "bbbb",
    }

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("version", "1.0.1"),
            ("parameters", "cccc"),
            ("universe", ("Y",)),
            ("dependencies", "dddd"),
        ],
    )
    def test_any_difference_changes_the_fingerprint(self, field, value):
        base = StrategyIdentity(**self.BASE)
        other = StrategyIdentity(**{**self.BASE, field: value})

        assert base.fingerprint() != other.fingerprint()

    def test_identical_configurations_agree(self):
        assert (
            StrategyIdentity(**self.BASE).fingerprint()
            == StrategyIdentity(**self.BASE).fingerprint()
        )

    @pytest.mark.parametrize("bad", ["MA Crossover", "1_rule", "", "ma-crossover"])
    def test_a_malformed_identifier_is_refused(self, bad):
        with pytest.raises(StrategyDefinitionError):
            validate_identifier(bad, field="strategy_id")

    def test_a_universe_is_normalised_and_sorted(self):
        assert normalise_universe([" gbpusd", "eurusd "]) == ("EURUSD", "GBPUSD")

    @pytest.mark.parametrize("bad", [[], ["X", "X"], ["X", " "]])
    def test_an_unusable_universe_is_refused(self, bad):
        with pytest.raises(StrategyDefinitionError):
            normalise_universe(bad)


class TestWarmupIsComposedNotWritten:
    def test_it_is_the_longest_declared_dependency(self):
        deps = Dependencies(
            indicators=(INDICATORS.bind("sma", period=10), INDICATORS.bind("rsi", period=50))
        )

        assert deps.warmup == 50

    def test_a_rules_own_history_counts_too(self):
        deps = Dependencies(indicators=(INDICATORS.bind("sma", period=10),), history=100)

        assert deps.warmup == 100

    def test_a_rule_with_no_dependencies_is_warm_immediately(self):
        assert Dependencies().warmup == 0

    def test_two_dependencies_producing_one_column_are_refused(self):
        with pytest.raises(StrategyDefinitionError, match="same column"):
            Dependencies(
                indicators=(INDICATORS.bind("sma", period=10), INDICATORS.bind("sma", period=10))
            )

    def test_an_indicator_that_is_not_bound_is_refused(self):
        with pytest.raises(StrategyDefinitionError, match="bound through"):
            Dependencies(indicators=("sma",))

    def test_the_indicator_version_is_inside_the_dependency_fingerprint(self):
        # A change to what "RSI(14)" means must change the strategy's identity.
        deps = Dependencies(indicators=(INDICATORS.bind("rsi", period=14),))

        assert INDICATORS.bind("rsi", period=14).version in str(deps.describe())
        assert (
            deps.fingerprint()
            != Dependencies(indicators=(INDICATORS.bind("rsi", period=15),)).fingerprint()
        )


class TestTheSpecification:
    def test_a_run_missing_a_declared_instrument_is_refused_before_it_starts(self):
        spec = StrategySpec.of(
            strategy_id="pair", version="1.0.0", universe=("A", "B"), schema=ParameterSchema()
        )

        with pytest.raises(StrategyDefinitionError, match="every instrument"):
            spec.validate_data(["A"])

    def test_extra_instruments_in_the_run_are_permitted(self):
        spec = StrategySpec.of(
            strategy_id="one", version="1.0.0", universe=("A",), schema=ParameterSchema()
        )

        spec.validate_data(["A", "B"])

    def test_an_undeclared_instrument_is_refused_by_name(self):
        spec = StrategySpec.of(
            strategy_id="one", version="1.0.0", universe=("A",), schema=ParameterSchema()
        )

        with pytest.raises(UniverseError, match="did not declare"):
            spec.require("B")


# ==============================================================================
# What a rule may say
# ==============================================================================


class TestSignalsAreContentIdentified:
    def test_the_same_conclusion_produces_the_same_identifier(self):
        assert _signal().signal_id == _signal().signal_id

    @pytest.mark.parametrize(
        "changes",
        [
            {"instrument": "Y"},
            {"timestamp": MOMENT + timedelta(days=1)},
            {"strategy_id": "other"},
        ],
    )
    def test_any_difference_produces_a_different_identifier(self, changes):
        assert _signal().signal_id != _signal(**changes).signal_id

    def test_a_second_conclusion_at_one_instant_needs_a_sequence(self):
        assert _signal(sequence=0).signal_id != _signal(sequence=1).signal_id

    def test_a_naive_timestamp_is_refused_rather_than_assumed_utc(self):
        with pytest.raises(StrategyDefinitionError, match="timezone-aware"):
            StrategySignal(
                signal_id="sig-1",
                strategy_id="demo",
                strategy_version="1.0.0",
                timestamp=datetime(2026, 1, 5),  # noqa: DTZ001 - the point of the test
                instrument="X",
                signal=Signal.LONG,
            )

    @pytest.mark.parametrize("price", [float("nan"), float("inf"), 0.0, -1.0])
    def test_an_unusable_reference_price_is_refused(self, price):
        with pytest.raises(StrategyDefinitionError, match="positive, finite"):
            _signal(reference_price=price)

    def test_a_signal_carries_no_size(self):
        # The signal/intent split as a type: a signal that carried a quantity
        # would be an order intent under a friendlier name.
        fields = set(StrategySignal.__dataclass_fields__)

        assert fields.isdisjoint({"quantity", "size", "sizing", "notional", "order_type"})


# ==============================================================================
# What a rule may ask for
# ==============================================================================


class TestSizingInstructions:
    @pytest.mark.parametrize("value", [float("nan"), float("inf"), 0.0, -1.0])
    def test_an_unusable_magnitude_is_refused(self, value):
        with pytest.raises(IntentError, match="positive, finite"):
            SizingInstruction.fixed_quantity(value)

    @pytest.mark.parametrize("value", [1.5, 2.0])
    def test_a_fraction_above_one_is_refused(self, value):
        with pytest.raises(IntentError, match=r"\(0, 1\]"):
            SizingInstruction.percent_equity(value)

    def test_a_deferred_instruction_cannot_carry_a_value(self):
        with pytest.raises(IntentError, match="cannot carry a value"):
            SizingInstruction(SizingMethod.DEFERRED, 1.0)


class TestIntentsAreRefusedRatherThanRepaired:
    def test_a_valid_intent_is_content_identified(self):
        assert _intent().intent_id == _intent().intent_id
        assert _intent().intent_id != _intent(side=Side.SELL).intent_id

    def test_two_intents_on_one_bar_are_distinguished_by_purpose(self):
        close = _intent(purpose=OrderPurpose.EXIT, reduce_only=True, exit_reason=ExitReason.SIGNAL)

        assert close.intent_id != _intent().intent_id

    @pytest.mark.parametrize("price", [float("nan"), float("inf"), 0.0, -5.0])
    def test_a_non_finite_or_non_positive_price_is_refused(self, price):
        with pytest.raises(IntentError, match="positive, finite"):
            _intent(stop_loss=price)

    def test_a_limit_price_on_a_market_order_is_refused(self):
        with pytest.raises(IntentError, match="does not use a limit price"):
            _intent(limit_price=100.0)

    def test_a_limit_order_without_a_limit_price_is_refused(self):
        with pytest.raises(IntentError, match="needs a limit price"):
            _intent(order_type=OrderType.LIMIT)

    def test_an_inverted_bracket_is_refused_for_a_long(self):
        with pytest.raises(IntentError, match="above its stop loss"):
            _intent(stop_loss=110.0, take_profit=90.0)

    def test_an_inverted_bracket_is_refused_for_a_short(self):
        with pytest.raises(IntentError, match="below its stop loss"):
            _intent(side=Side.SELL, stop_loss=90.0, take_profit=110.0)

    def test_a_stop_on_the_wrong_side_of_a_stated_entry_is_refused(self):
        with pytest.raises(IntentError, match="wrong side of the order's entry"):
            _intent(order_type=OrderType.LIMIT, limit_price=100.0, stop_loss=105.0)

    def test_a_target_on_the_wrong_side_of_a_stated_entry_is_refused(self):
        with pytest.raises(IntentError, match="wrong side of the order's entry"):
            _intent(order_type=OrderType.LIMIT, limit_price=100.0, take_profit=95.0)

    def test_protection_on_a_reduce_only_close_is_refused(self):
        with pytest.raises(IntentError, match="reduce-only order cannot carry"):
            _intent(reduce_only=True, purpose=OrderPurpose.EXIT, stop_loss=90.0)

    def test_risk_per_trade_sizing_without_a_stop_is_refused(self):
        with pytest.raises(IntentError, match="needs a stop loss"):
            _intent(sizing=SizingInstruction.risk_per_trade(0.01))

    def test_an_entry_declaring_an_exit_reason_is_refused(self):
        with pytest.raises(IntentError, match="entry cannot declare an exit reason"):
            _intent(exit_reason=ExitReason.SIGNAL)

    def test_a_purpose_the_engine_owns_is_refused(self):
        with pytest.raises(IntentError, match="only declare an entry or an exit"):
            _intent(purpose="protective")

    def test_a_trailing_stop_with_no_distance_is_refused(self):
        with pytest.raises(IntentError, match="trailing stop distance"):
            _intent(trailing=TrailingStop(distance=0.0))

    def test_metadata_is_frozen_and_sorted(self):
        intent = _intent(metadata={"b": "2", "a": "1"})

        assert intent.metadata == (("a", "1"), ("b", "2"))
        assert isinstance(intent.metadata, tuple)


class TestIntentsBecomeModule013Submissions:
    def test_a_resolved_quantity_is_a_proposal_the_sizer_must_not_override(self):
        engine_intent = _intent(sizing=SizingInstruction.fixed_quantity(2.0)).to_engine_intent(
            quantity=2.0
        )

        assert engine_intent.request.quantity == 2.0
        assert engine_intent.use_suggested_quantity is True

    def test_a_deferred_intent_leaves_the_quantity_to_the_runs_sizer(self):
        assert _intent().to_engine_intent(quantity=None).use_suggested_quantity is False

    @pytest.mark.parametrize("quantity", [0.0, -1.0, float("nan")])
    def test_an_unusable_resolved_quantity_is_refused(self, quantity):
        with pytest.raises(IntentError, match="positive, finite"):
            _intent().to_engine_intent(quantity=quantity)

    def test_the_intent_identifier_is_carried_to_the_ledger(self):
        intent = _intent()

        assert intent.to_engine_intent(quantity=1.0).tag == intent.intent_id

    def test_the_bracket_and_the_terms_survive_the_translation(self):
        intent = _intent(
            stop_loss=90.0,
            take_profit=120.0,
            time_in_force=TimeInForce.DAY,
            trailing=TrailingStop(distance=2.0),
        )
        engine_intent = intent.to_engine_intent(quantity=1.0)

        assert engine_intent.stop_loss == 90.0
        assert engine_intent.take_profit == 120.0
        assert engine_intent.trailing.distance == 2.0
        assert engine_intent.request.time_in_force is TimeInForce.DAY


class TestSizingIsResolvedThroughModule015:
    SPEC = TradingSpec.equity("X")

    def _resolve(self, instruction, **changes):
        return resolve_sizing(
            instruction,
            symbol="X",
            side=Side.BUY,
            price=changes.pop("price", 200.0),
            spec=changes.pop("spec", self.SPEC),
            equity=changes.pop("equity", 100_000.0),
            free_margin=changes.pop("free_margin", 100_000.0),
            **changes,
        )

    def test_percent_of_equity_matches_the_hand_computation(self):
        # 100,000 x 0.5 / (200 x 1) = 250
        assert self._resolve(SizingInstruction.percent_equity(0.5)).quantity == 250.0

    def test_fixed_notional_matches_the_hand_computation(self):
        assert self._resolve(SizingInstruction.fixed_notional(50_000.0)).quantity == 250.0

    def test_risk_per_trade_matches_the_hand_computation(self):
        # 100,000 x 0.01 / (|200 - 190| x 1) = 100
        result = self._resolve(SizingInstruction.risk_per_trade(0.01), stop_loss=190.0)

        assert result.quantity == 100.0

    def test_no_equity_produces_an_unavailable_result_with_a_reason(self):
        result = self._resolve(SizingInstruction.percent_equity(0.1), equity=0.0)

        assert not result.available
        assert "equity" in result.reason

    def test_a_deferred_instruction_cannot_be_resolved_at_all(self):
        with pytest.raises(ValueError, match="no basis to resolve"):
            self._resolve(SizingInstruction.deferred())


# ==============================================================================
# Translation: a conclusion becomes a request
# ==============================================================================


class TestTheTranslationTable:
    TRANSLATOR = TargetPositionTranslator()

    def _translate(self, signal, held):
        harness = StrategyHarness(PriceCrossRule(universe=("X",)), {"X": ramp(5)})
        harness.step()
        if held:
            harness._book["X"] = held
            harness.engine_context.refresh(
                state=harness.engine_context.account, positions=harness._positions(MOMENT)
            )
        return self.TRANSLATOR.translate([_signal(signal)], harness.context)

    def test_hold_emits_nothing(self):
        assert self._translate(Signal.HOLD, 0.0) == ()

    def test_a_target_already_held_emits_nothing(self):
        assert self._translate(Signal.LONG, 1.0) == ()

    def test_flat_while_flat_emits_nothing(self):
        assert self._translate(Signal.FLAT, 0.0) == ()

    def test_long_while_flat_emits_one_entry(self):
        intents = self._translate(Signal.LONG, 0.0)

        assert len(intents) == 1
        assert intents[0].side is Side.BUY
        assert intents[0].is_entry

    def test_flat_while_long_emits_one_reduce_only_close(self):
        intents = self._translate(Signal.FLAT, 2.0)

        assert len(intents) == 1
        assert intents[0].reduce_only
        assert intents[0].is_exit
        assert intents[0].side is Side.SELL
        assert intents[0].sizing.value == 2.0

    def test_a_reversal_emits_a_close_then_an_entry(self):
        intents = self._translate(Signal.LONG, -3.0)

        assert [intent.purpose for intent in intents] == [OrderPurpose.EXIT, OrderPurpose.ENTRY]
        assert intents[0].reduce_only
        assert intents[0].sizing.value == 3.0
        assert intents[1].is_entry
        assert intents[1].side is Side.BUY

    def test_the_close_is_sized_at_exactly_what_is_held(self):
        # Not at the entry's size: a close that shrank would leave a residue the
        # rule did not ask to keep.
        intents = self._translate(Signal.SHORT, 7.5)

        assert intents[0].sizing.value == 7.5

    def test_exit_ends_the_bar_for_its_instrument(self):
        harness = StrategyHarness(PriceCrossRule(universe=("X",)), {"X": ramp(5)})
        harness.step()
        harness._book["X"] = 1.0
        harness.engine_context.refresh(
            state=harness.engine_context.account, positions=harness._positions(MOMENT)
        )

        intents = self.TRANSLATOR.translate(
            [_signal(Signal.EXIT), _signal(Signal.LONG, sequence=1)], harness.context
        )

        assert len(intents) == 1
        assert intents[0].is_exit


class TestTheBracketPolicy:
    def test_the_fractions_are_taken_from_the_signals_reference_price(self):
        translator = TargetPositionTranslator(stop_loss_fraction=0.02, take_profit_fraction=0.04)
        harness = StrategyHarness(PriceCrossRule(universe=("X",)), {"X": ramp(5)})
        harness.step()

        entry = translator.translate([_signal(Signal.LONG, reference_price=100.0)], harness.context)

        assert entry[0].stop_loss == pytest.approx(98.0)
        assert entry[0].take_profit == pytest.approx(104.0)

    def test_a_short_bracket_is_the_mirror_image(self):
        translator = TargetPositionTranslator(stop_loss_fraction=0.02, take_profit_fraction=0.04)
        harness = StrategyHarness(PriceCrossRule(universe=("X",)), {"X": ramp(5)})
        harness.step()

        entry = translator.translate(
            [_signal(Signal.SHORT, reference_price=100.0)], harness.context
        )

        assert entry[0].stop_loss == pytest.approx(102.0)
        assert entry[0].take_profit == pytest.approx(96.0)

    @pytest.mark.parametrize("fraction", [0.0, 1.0, -0.1, 1.5])
    def test_a_distance_outside_the_open_unit_interval_is_refused(self, fraction):
        with pytest.raises(StrategyDefinitionError, match=r"fraction in \(0, 1\)"):
            TargetPositionTranslator(stop_loss_fraction=fraction)

    def test_risk_per_trade_sizing_without_a_stop_distance_is_refused(self):
        with pytest.raises(StrategyDefinitionError, match="stop distance"):
            TargetPositionTranslator(sizing=SizingInstruction.risk_per_trade(0.01))

    def test_the_translator_holds_no_re_entry_policy(self):
        # A translator that suppressed entries would make two rules with
        # identical signals produce different trades for a reason neither stated.
        fields = set(TargetPositionTranslator.__dataclass_fields__)

        assert fields.isdisjoint({"cooldown_bars", "min_holding", "max_trades", "re_entry"})


# ==============================================================================
# What a rule may remember
# ==============================================================================


class TestStateIsExplicitAndVerifiable:
    def test_a_snapshot_round_trips_exactly(self):
        state = StrategyState()
        state.observe()
        state.record_signal("X", Signal.SHORT)
        state.start_cooldown("X", 4)
        state.increment("entries", 3)
        state.set_value("anchor", 101.5)
        state.set_flag("armed", True)
        state.set_regime("trend")

        snapshot = state.snapshot(
            strategy_id="demo", strategy_version="1.0.0", identity="abc", index=7
        )
        restored = StrategyState()
        restored.restore(snapshot, strategy_id="demo", identity="abc")

        assert restored == state
        assert restored.digest() == state.digest()

    def test_an_edited_snapshot_is_refused(self):
        state = StrategyState()
        snapshot = state.snapshot(
            strategy_id="demo", strategy_version="1.0.0", identity="abc", index=0
        )
        tampered = type(snapshot)(
            strategy_id=snapshot.strategy_id,
            strategy_version=snapshot.strategy_version,
            identity=snapshot.identity,
            index=snapshot.index,
            payload='{"bars_seen": 999, "regime": "", "signals": {}, "cooldowns": {}, '
            '"counters": {}, "values": {}, "flags": {}}',
            digest=snapshot.digest,
        )

        with pytest.raises(StrategyStateError, match="does not match its digest"):
            tampered.verify()

    def test_a_snapshot_from_another_configuration_is_refused(self):
        state = StrategyState()
        snapshot = state.snapshot(
            strategy_id="demo", strategy_version="1.0.0", identity="abc", index=0
        )

        with pytest.raises(StrategyStateError, match="different strategy configuration"):
            StrategyState().restore(snapshot, strategy_id="demo", identity="different")

    def test_a_cooldown_expires_by_ticking_and_leaves_no_trace(self):
        state = StrategyState()
        state.start_cooldown("X", 2)
        state.tick()
        state.tick()

        assert not state.is_cooling("X")
        assert state.to_dict()["cooldowns"] == {}

    def test_a_negative_cooldown_is_refused(self):
        with pytest.raises(StrategyStateError, match="cannot be negative"):
            StrategyState().start_cooldown("X", -1)

    @pytest.mark.parametrize("value", [float("nan"), float("inf")])
    def test_a_non_finite_value_is_refused_where_it_is_set(self, value):
        with pytest.raises(StrategyStateError, match="finite number"):
            StrategyState().set_value("anchor", value)

    def test_a_malformed_payload_is_refused(self):
        with pytest.raises(StrategyStateError, match="not readable"):
            StrategyState().load({"bars_seen": 0})

    def test_reset_returns_it_to_a_fresh_state(self):
        state = StrategyState()
        state.observe()
        state.increment("entries")
        state.reset()

        assert state == StrategyState()


# ==============================================================================
# What a rule may read
# ==============================================================================


class TestTheContextIsBounded:
    def test_an_undeclared_instrument_is_refused(self):
        harness = StrategyHarness(PriceCrossRule(universe=("X",)), {"X": ramp(5)})
        harness.step()

        with pytest.raises(UniverseError, match="did not declare"):
            harness.context.price("Y")

    def test_an_undeclared_column_is_refused_by_name(self):
        harness = StrategyHarness(UndeclaredColumnRule(universe=("X",)), {"X": ramp(5)})

        with pytest.raises(StrategyDefinitionError, match="did not declare that indicator"):
            harness.run()

    def test_a_multi_instrument_rule_must_name_its_instrument(self):
        harness = StrategyHarness(PriceCrossRule(universe=("X", "Y")), {"X": ramp(5), "Y": ramp(5)})
        harness.step()

        with pytest.raises(UniverseError, match="declares several instruments"):
            harness.context.market()

    def test_the_engine_context_is_reachable_through_no_public_member(self):
        from aqrp.strategies.context import DecisionContext  # noqa: PLC0415

        public = [name for name in dir(DecisionContext) if not name.startswith("_")]

        assert "engine" not in public
        assert "engine_context" not in public
        assert not any("submit" in name for name in public)

    def test_the_context_exposes_no_way_to_reach_the_order_book(self):
        from aqrp.strategies.context import DecisionContext  # noqa: PLC0415

        public = {name for name in dir(DecisionContext) if not name.startswith("_")}

        assert public.isdisjoint({"book", "orders", "fill", "cancel", "close", "buy", "sell"})

    def test_positions_handed_to_a_rule_are_frozen_domain_records(self):
        harness = StrategyHarness(PriceCrossRule(universe=("X",)), {"X": ramp(5)})
        harness.run(until=2)
        position = harness.context.position("X")

        assert position is not None
        with pytest.raises(Exception, match=r"frozen|immutable|cannot assign|read-only"):
            position.quantity = 99.0

    def test_the_account_snapshot_is_frozen(self):
        harness = StrategyHarness(PriceCrossRule(universe=("X",)), {"X": ramp(5)})
        harness.step()

        with pytest.raises(Exception, match=r"frozen|immutable|cannot assign|read-only"):
            harness.context.account.equity = 1.0


class TestWarmupIsEnforced:
    def test_a_rule_is_not_called_before_its_warmup_bar(self):
        rule = MovingAverageCrossover(universe=("X",))
        steps = StrategyHarness(rule, {"X": wave(60)}).run()
        called = [step.index for step in steps if step.warm]

        assert min(called) == rule.spec.warmup == 29

    def test_the_first_valid_decision_is_exactly_at_the_warmup_bar(self):
        rule = MovingAverageCrossover(universe=("X",))
        steps = StrategyHarness(rule, {"X": wave(60)}).run()
        decided = [step.index for step in steps if step.signals]

        assert decided[0] == rule.spec.warmup

    def test_a_series_shorter_than_the_warmup_produces_no_decision(self):
        rule = MovingAverageCrossover(universe=("X",))
        steps = StrategyHarness(rule, {"X": wave(20)}).run()

        assert all(not step.signals for step in steps)

    def test_a_series_exactly_one_bar_short_produces_no_decision(self):
        rule = MovingAverageCrossover(universe=("X",))
        steps = StrategyHarness(rule, {"X": wave(29)}).run()

        assert all(not step.signals for step in steps)

    def test_emitting_before_warm_up_raises_rather_than_being_absorbed(self):
        rule = MovingAverageCrossover(universe=("X",))
        harness = StrategyHarness(rule, {"X": wave(60)})
        harness.step()

        with pytest.raises(WarmupError, match="before the strategy's warm-up"):
            harness.context.emit(_intent(strategy_id="ma_crossover", timestamp=harness.context.now))


class TestEmissionIsChecked:
    def _warm_harness(self):
        harness = StrategyHarness(PriceCrossRule(universe=("X",)), {"X": ramp(5)})
        harness.step()
        return harness

    def test_an_intent_from_another_strategy_is_refused(self):
        harness = self._warm_harness()

        with pytest.raises(IntentError, match="different strategy's identity"):
            harness.context.emit(_intent(strategy_id="other", timestamp=harness.context.now))

    def test_an_intent_stamped_with_another_instant_is_refused(self):
        harness = self._warm_harness()

        with pytest.raises(IntentError, match="different instant"):
            harness.context.emit(_intent(strategy_id="price_cross", timestamp=MOMENT))

    def test_a_duplicate_identifier_is_refused(self):
        harness = self._warm_harness()
        intent = _intent(strategy_id="price_cross", timestamp=harness.context.now)
        harness.context.emit(intent)

        with pytest.raises(IntentError, match="used twice"):
            harness.context.emit(intent)

    def test_an_intent_outside_the_universe_is_refused(self):
        harness = self._warm_harness()

        with pytest.raises(UniverseError):
            harness.context.emit(
                _intent(strategy_id="price_cross", instrument="Y", timestamp=harness.context.now)
            )


# ==============================================================================
# The audit trail, the registry and the protocol
# ==============================================================================


class TestTheJournalIsBoundedAndExact:
    def test_counts_stay_exact_when_storage_is_truncated(self):
        journal = StrategyJournal(capacity=2)
        for index in range(5):
            journal.record_intent(_intent(instrument="X", sequence=index))

        assert journal.counts()["intents"] == 5
        assert len(journal.intents) == 2
        assert journal.is_truncated

    def test_a_capacity_of_zero_counts_without_storing(self):
        journal = StrategyJournal(capacity=0)
        journal.record_signal(_signal())

        assert journal.counts()["signals"] == 1
        assert journal.signals == ()
        assert not journal.is_truncated

    def test_declines_are_tallied_by_reason(self):
        journal = StrategyJournal()
        journal.record_declined(_intent(sequence=1), "no equity")
        journal.record_declined(_intent(sequence=2), "no equity")
        journal.record_declined(_intent(sequence=3), "no stop")

        assert journal.reasons() == {"no equity": 2, "no stop": 1}

    def test_a_negative_capacity_is_refused(self):
        with pytest.raises(ValueError, match="cannot be negative"):
            StrategyJournal(capacity=-1)

    def test_requests_can_be_read_back_per_instrument(self):
        journal = StrategyJournal()
        journal.record_intent(_intent(instrument="X"))
        journal.record_intent(_intent(instrument="Y"))

        assert len(journal.for_symbol("X")) == 1


class TestTheRegistryIsALookup:
    def test_the_four_reference_rules_are_registered(self):
        assert set(STRATEGIES.list()) >= {
            "buy_and_hold",
            "ma_crossover",
            "momentum_roc",
            "rsi_mean_reversion",
        }

    def test_a_registered_family_builds_at_the_callers_parameters(self):
        rule = STRATEGIES.create("ma_crossover", universe=("X",), fast=5, slow=20)

        assert rule.parameters.integer("fast") == 5

    def test_a_duplicate_identifier_is_refused_rather_than_silently_replacing(self):
        registry = StrategyRegistry()
        registry.register(BuyAndHold)

        with pytest.raises(StrategyDefinitionError, match="already registered"):
            registry.register(BuyAndHold)

    def test_replacement_must_be_deliberate(self):
        registry = StrategyRegistry()
        registry.register(BuyAndHold)
        registry.register(BuyAndHold, replace=True)

        assert len(registry) == 1

    def test_an_unknown_identifier_names_what_is_registered(self):
        with pytest.raises(StrategyDefinitionError, match="no strategy is registered"):
            STRATEGIES.get("nonsense")

    def test_it_iterates_in_name_order_and_no_other(self):
        # An order is the first half of a selection.
        names = [entry.strategy_id for entry in STRATEGIES]

        assert names == sorted(names)

    def test_a_class_without_a_schema_is_refused(self):
        class Bare:
            STRATEGY_ID = "bare"
            VERSION = "1.0.0"

        with pytest.raises(StrategyDefinitionError, match="ParameterSchema"):
            StrategyRegistry().register(Bare)


class TestTheProtocol:
    def test_the_required_surface_is_two_members(self):
        from aqrp.strategies.protocol import REQUIRED_MEMBERS  # noqa: PLC0415

        assert REQUIRED_MEMBERS == ("spec", "on_bar")

    def test_an_object_missing_the_contract_is_refused_naming_everything(self):
        with pytest.raises(StrategyDefinitionError) as failure:
            validate_strategy(object())

        assert failure.value.context["missing"] == ["spec", "on_bar"]

    def test_a_spec_of_the_wrong_type_is_refused(self):
        class Wrong:
            spec = "not a spec"

            def on_bar(self, context): ...

        with pytest.raises(StrategyDefinitionError, match="must be a StrategySpec"):
            validate_strategy(Wrong())

    def test_the_manifest_records_which_hooks_were_found(self):
        class Hooked(SignalStrategy):
            STRATEGY_ID = "hooked"
            VERSION = "1.0.0"

            def decide(self, context, symbol):
                return Signal.HOLD

            def initialize(self, context): ...

            def finalize(self, context): ...

        described = describe_strategy(Hooked(universe=("X",)))

        assert described["hooks"] == ["initialize", "finalize"]
        assert described["spec"]["identity"]["strategy_id"] == "hooked"

    def test_a_reference_rule_satisfies_it(self):
        for factory in (BuyAndHold, MovingAverageCrossover, MomentumRoc, RsiMeanReversion):
            validate_strategy(factory(universe=("X",)))


class TestTheRunnerSurface:
    def test_it_presents_module_013s_required_members(self):
        runner = StrategyRunner(BuyAndHold(universe=("X",)))

        assert runner.strategy_id == "buy_and_hold"
        assert runner.version == "1.0.0"
        assert callable(runner.on_bar)

    def test_it_carries_the_rules_state_rather_than_a_copy(self):
        rule = CountingRule(universe=("X",))

        assert StrategyRunner(rule).state is rule.state

    def test_its_fingerprint_names_the_whole_configuration(self):
        fingerprint = StrategyRunner(MovingAverageCrossover(universe=("X",))).fingerprint()

        assert fingerprint["identity"]["strategy_id"] == "ma_crossover"
        assert fingerprint["identity"]["fingerprint"]

    def test_a_session_calendar_that_cannot_be_built_is_refused_at_construction(self):
        class Sessioned(SignalStrategy):
            STRATEGY_ID = "sessioned"
            VERSION = "1.0.0"
            SESSION_CALENDAR = "nonsense"

            def decide(self, context, symbol):
                return Signal.HOLD

        with pytest.raises(StrategyDefinitionError, match="not an asset class"):
            StrategyRunner(Sessioned(universe=("X",)))


class TestSessionsComeFromModule008:
    def test_a_boundary_is_reported_once_and_not_repeated(self):
        tracker = SessionTracker.for_calendar("fx")
        first = tracker.observe(datetime(2026, 1, 5, 9, tzinfo=UTC))
        second = tracker.observe(datetime(2026, 1, 5, 9, 1, tzinfo=UTC))

        assert first is not None
        assert second is None

    def test_a_weekend_is_reported_as_module_008_sees_it(self):
        tracker = SessionTracker.for_calendar("fx")
        event = tracker.observe(datetime(2026, 1, 4, 12, tzinfo=UTC))

        assert event is not None
        assert not event.is_open

    def test_crossing_into_a_session_names_what_opened(self):
        tracker = SessionTracker.for_calendar("fx")
        tracker.observe(datetime(2026, 1, 5, 6, tzinfo=UTC))
        event = tracker.observe(datetime(2026, 1, 5, 9, tzinfo=UTC))

        assert event is not None
        assert event.opened or event.closed

    def test_a_tracker_can_adopt_a_snapshotted_position(self):
        tracker = SessionTracker.for_calendar("fx")
        tracker.observe(datetime(2026, 1, 5, 9, tzinfo=UTC))
        label, active = tracker.label, tracker.active

        resumed = SessionTracker.for_calendar("fx")
        resumed.adopt(label, active)

        assert resumed.observe(datetime(2026, 1, 5, 9, 1, tzinfo=UTC)) is None


# ==============================================================================
# What the lifecycle hooks are told
# ==============================================================================


def _position(quantity: float, *, price: float = 100.0) -> Position:
    """Return a frozen position record of a stated signed size."""
    return Position(
        symbol="X",
        side=Side.BUY if quantity > 0 else Side.SELL,
        quantity=abs(quantity),
        average_entry_price=price,
        opened_at=MOMENT,
    )


class TestPositionUpdatesDescribeWhatMoved:
    def _update(self, previous: float, current: float) -> PositionUpdate:
        return PositionUpdate(
            symbol="X",
            timestamp=MOMENT,
            previous=_position(previous) if previous else None,
            current=_position(current) if current else None,
        )

    def test_exposure_appearing_is_an_open(self):
        update = self._update(0.0, 2.0)

        assert update.was_opened
        assert not update.was_closed
        assert update.quantity_change == 2.0

    def test_exposure_disappearing_is_a_close(self):
        update = self._update(2.0, 0.0)

        assert update.was_closed
        assert not update.was_opened
        assert update.quantity_change == -2.0

    def test_changing_direction_is_a_reversal_rather_than_two_events(self):
        # A rule that treated a reversal as an open plus a close would
        # double-count its entries.
        update = self._update(2.0, -3.0)

        assert update.was_reversed
        assert not update.was_opened
        assert not update.was_closed

    def test_growing_in_the_same_direction_is_an_increase(self):
        update = self._update(2.0, 5.0)

        assert update.was_increased
        assert not update.was_reduced
        assert not update.was_reversed

    def test_shrinking_without_closing_is_a_reduction(self):
        update = self._update(5.0, 2.0)

        assert update.was_reduced
        assert not update.was_increased
        assert not update.was_closed

    def test_it_describes_itself_for_a_record(self):
        described = self._update(0.0, 2.0).describe()

        assert described["symbol"] == "X"
        assert described["opened"] is True
        assert described["current_quantity"] == 2.0
        assert described["fill_id"] is None


class TestSessionEventsCopyModule008sAnswer:
    def test_a_boundary_names_what_opened_and_closed(self):
        event = SessionEvent(
            timestamp=MOMENT,
            label="london",
            previous="asia",
            opened=("london",),
            closed=("asia",),
            is_open=True,
        )

        assert event.is_boundary
        assert event.is_tradeable

    def test_an_unchanged_set_is_not_a_boundary(self):
        event = SessionEvent(timestamp=MOMENT, label="london", previous="london", is_open=True)

        assert not event.is_boundary

    def test_a_holiday_is_not_tradeable_even_when_a_window_contains_it(self):
        event = SessionEvent(timestamp=MOMENT, label="xnys", is_open=True, is_holiday=True)

        assert not event.is_tradeable

    def test_a_weekend_is_not_tradeable(self):
        event = SessionEvent(timestamp=MOMENT, label="closed", is_weekend=True)

        assert not event.is_tradeable

    def test_it_describes_itself_for_a_record(self):
        described = SessionEvent(
            timestamp=MOMENT, label="london", opened=("london",), is_half_day=True
        ).describe()

        assert described["label"] == "london"
        assert described["opened"] == ["london"]
        assert described["is_half_day"] is True


class TestTheCooldownIsTheRulesOwnState:
    def test_an_exit_starts_the_cooldown_and_it_suppresses_re_entry(self):
        rule = RsiMeanReversion(universe=("X",), period=3, oversold=45.0, cooldown=5)
        harness = StrategyHarness(rule, {"X": wave(60, period=7.0)})
        harness.run()
        exits = [
            step.index
            for step in harness.steps
            for signal in step.signals
            if signal.signal is Signal.EXIT
        ]

        assert exits, "the fixture never produced an exit; the test proves nothing"
        for index in exits:
            following = [step for step in harness.steps if step.index == index + 1]
            if following and following[0].signals:
                assert following[0].signals[0].signal is not Signal.LONG

    def test_the_cooldown_survives_a_snapshot(self):
        rule = RsiMeanReversion(universe=("X",), period=3, oversold=45.0, cooldown=5)
        StrategyHarness(rule, {"X": wave(60, period=7.0)}).run(until=40)
        snapshot = StrategyRunner(rule).snapshot()

        resumed = RsiMeanReversion(universe=("X",), period=3, oversold=45.0, cooldown=5)
        StrategyRunner(resumed).restore(snapshot)

        assert resumed.state.to_dict()["cooldowns"] == rule.state.to_dict()["cooldowns"]

    def test_a_rule_with_no_cooldown_may_re_enter_immediately(self):
        rule = RsiMeanReversion(universe=("X",), period=3, oversold=45.0, cooldown=0)
        harness = StrategyHarness(rule, {"X": wave(60, period=7.0)})
        harness.run()

        assert rule.state.to_dict()["cooldowns"] == {}
