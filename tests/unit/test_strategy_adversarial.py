"""Attempts to break the strategy engine, and what it does instead of breaking.

Every test here is written from the position of somebody trying to get a wrong
number out of the module rather than a right one. The engine's own adversarial
suite covers the fills; this one covers everything a *rule* can do: reach for
data it was not given, ask for an impossible order, corrupt its own state, or
quietly stop concluding anything.

The rule the whole file enforces is the same one stated in the package
docstring: **nothing is repaired**. Every attempt below ends in a typed error
naming what was wrong, or in a recorded decline with a reason - never in a
plausible number.
"""

from __future__ import annotations

from datetime import UTC, datetime

import numpy as np
import pytest

from aqrp.domain.chunks import BarChunk
from aqrp.domain.enums import Side
from aqrp.engine import EndOfDataPolicy, FillTiming, MarketDataError, StrategyExecutionError
from aqrp.engine.orders import OrderPurpose
from aqrp.execution import MaxQuantityPerBar, ReferenceExecutionModel
from aqrp.strategies import (
    BuyAndHold,
    IntentError,
    MovingAverageCrossover,
    OrderIntent,
    Signal,
    SignalStrategy,
    SizingInstruction,
    StrategyDefinitionError,
    StrategyParameterError,
    StrategyRunner,
    StrategySignal,
    StrategyState,
    StrategyStateError,
    TargetPositionTranslator,
    run_strategy,
)
from tests.fixtures.engine import ramp, unit_spec, wave
from tests.fixtures.strategies import CountingRule, PriceCrossRule, StrategyHarness

pytestmark = pytest.mark.unit

MOMENT = datetime(2026, 1, 5, tzinfo=UTC)


class TestARuleCannotStopConcludingSilently:
    def test_a_conclusion_that_is_not_a_signal_is_refused(self):
        with pytest.raises(StrategyDefinitionError, match="member of the Signal"):
            StrategySignal.create(
                strategy_id="demo",
                strategy_version="1.0.0",
                timestamp=MOMENT,
                instrument="X",
                signal="long",
            )

    @pytest.mark.parametrize("value", [None, True, float("nan"), 1])
    def test_arithmetic_returned_instead_of_a_conclusion_is_refused(self, value):
        with pytest.raises(StrategyDefinitionError, match="member of the Signal"):
            StrategySignal.create(
                strategy_id="demo",
                strategy_version="1.0.0",
                timestamp=MOMENT,
                instrument="X",
                signal=value,
            )

    def test_a_rule_returning_nothing_fails_at_the_bar_it_did_it_on(self):
        class Forgetful(SignalStrategy):
            STRATEGY_ID = "forgetful"
            VERSION = "1.0.0"

            def decide(self, context, symbol):
                return None

        harness = StrategyHarness(Forgetful(universe=("X",)), {"X": ramp(5)})

        with pytest.raises(StrategyDefinitionError, match="member of the Signal"):
            harness.run()

    def test_a_nan_indicator_never_reaches_a_rule(self):
        # `is_ready` is checked per instrument before `decide`, so a rule is
        # never handed a warm-up value to compare against.
        seen: list[float] = []

        class Recording(SignalStrategy):
            STRATEGY_ID = "recording"
            VERSION = "1.0.0"

            def declare(self, parameters):
                from aqrp.indicators import INDICATORS  # noqa: PLC0415
                from aqrp.strategies import Dependencies  # noqa: PLC0415

                self._column = INDICATORS.bind("sma", period=20).column_names()[0]
                return Dependencies(indicators=(INDICATORS.bind("sma", period=20),))

            __slots__ = ("_column",)

            def decide(self, context, symbol):
                seen.append(context.indicator_value(self._column, symbol))
                return Signal.HOLD

        StrategyHarness(Recording(universe=("X",)), {"X": wave(60)}).run()

        assert seen
        assert not any(np.isnan(value) for value in seen)


class TestARuleCannotAskForTheImpossible:
    def _intent(self, **changes) -> OrderIntent:
        return OrderIntent.create(
            strategy_id=changes.pop("strategy_id", "demo"),
            strategy_version="1.0.0",
            timestamp=changes.pop("timestamp", MOMENT),
            instrument=changes.pop("instrument", "X"),
            side=changes.pop("side", Side.BUY),
            **changes,
        )

    @pytest.mark.parametrize("value", [float("inf"), -float("inf"), float("nan")])
    def test_an_infinite_or_nan_size_is_refused(self, value):
        with pytest.raises(IntentError, match="positive, finite"):
            SizingInstruction.fixed_quantity(value)

    @pytest.mark.parametrize("value", [0.0, -1.0])
    def test_a_zero_or_negative_size_is_refused(self, value):
        with pytest.raises(IntentError, match="positive, finite"):
            SizingInstruction.fixed_quantity(value)

    def test_an_infinite_resolved_quantity_never_reaches_module_013(self):
        with pytest.raises(IntentError, match="positive, finite"):
            self._intent().to_engine_intent(quantity=float("inf"))

    def test_a_duplicate_identifier_in_one_run_is_refused(self):
        harness = StrategyHarness(PriceCrossRule(universe=("X",)), {"X": ramp(5)})
        harness.step()
        intent = self._intent(strategy_id="price_cross", timestamp=harness.context.now)
        harness.context.emit(intent)

        with pytest.raises(IntentError, match="used twice"):
            harness.context.emit(intent)

    def test_two_deliberate_intents_on_one_bar_need_a_sequence(self):
        harness = StrategyHarness(PriceCrossRule(universe=("X",)), {"X": ramp(5)})
        harness.step()
        moment = harness.context.now
        harness.context.emit(self._intent(strategy_id="price_cross", timestamp=moment))
        harness.context.emit(self._intent(strategy_id="price_cross", timestamp=moment, sequence=1))

        assert len(harness.context.drain_intents()) == 2

    def test_conflicting_instructions_are_refused_rather_than_reconciled(self):
        with pytest.raises(IntentError, match="reduce-only order cannot carry"):
            self._intent(
                reduce_only=True, purpose=OrderPurpose.EXIT, stop_loss=90.0, take_profit=120.0
            )

    def test_an_intent_for_another_strategy_is_refused(self):
        harness = StrategyHarness(PriceCrossRule(universe=("X",)), {"X": ramp(5)})
        harness.step()

        with pytest.raises(IntentError, match="different strategy's identity"):
            harness.context.emit(self._intent(timestamp=harness.context.now))

    def test_a_stale_timestamp_is_refused(self):
        harness = StrategyHarness(PriceCrossRule(universe=("X",)), {"X": ramp(5)})
        harness.run(until=2)

        with pytest.raises(IntentError, match="different instant"):
            harness.context.emit(
                self._intent(strategy_id="price_cross", timestamp=harness.steps[0].timestamp)
            )


class TestStateCannotBeCorrupted:
    def test_a_snapshot_whose_payload_was_edited_is_refused(self):
        state = StrategyState()
        state.increment("entries", 5)
        snapshot = state.snapshot(
            strategy_id="demo", strategy_version="1.0.0", identity="abc", index=3
        )
        tampered = StrategyState()
        tampered.increment("entries", 500)
        forged = type(snapshot)(
            strategy_id=snapshot.strategy_id,
            strategy_version=snapshot.strategy_version,
            identity=snapshot.identity,
            index=snapshot.index,
            payload=tampered.snapshot(
                strategy_id="demo", strategy_version="1.0.0", identity="abc", index=3
            ).payload,
            digest=snapshot.digest,
        )

        with pytest.raises(StrategyStateError, match="does not match its digest"):
            StrategyState().restore(forged, strategy_id="demo", identity="abc")

    def test_a_snapshot_relabelled_with_another_index_is_refused(self):
        state = StrategyState()
        snapshot = state.snapshot(
            strategy_id="demo", strategy_version="1.0.0", identity="abc", index=3
        )
        relabelled = type(snapshot)(
            strategy_id=snapshot.strategy_id,
            strategy_version=snapshot.strategy_version,
            identity=snapshot.identity,
            index=99,
            payload=snapshot.payload,
            digest=snapshot.digest,
        )

        with pytest.raises(StrategyStateError, match="does not match its digest"):
            relabelled.verify()

    def test_a_snapshot_from_another_parameterisation_is_refused(self):
        first = MovingAverageCrossover(universe=("X",), fast=10, slow=30)
        second = MovingAverageCrossover(universe=("X",), fast=12, slow=26)
        snapshot = StrategyRunner(first).snapshot()

        with pytest.raises(StrategyStateError, match="different strategy configuration"):
            StrategyRunner(second).restore(snapshot)

    def test_a_snapshot_from_another_universe_is_refused(self):
        snapshot = StrategyRunner(BuyAndHold(universe=("X",))).snapshot()

        with pytest.raises(StrategyStateError, match="different strategy configuration"):
            StrategyRunner(BuyAndHold(universe=("Y",))).restore(snapshot)

    def test_a_specification_cannot_be_edited_after_construction(self):
        rule = BuyAndHold(universe=("X",))

        with pytest.raises(Exception, match=r"frozen|immutable|cannot assign|read-only"):
            rule.spec.universe = ("Y",)

    def test_a_state_carried_between_folds_is_cleared_by_reset(self):
        rule = CountingRule(universe=("X",))
        StrategyHarness(rule, {"X": ramp(20)}).run()
        StrategyRunner(rule).reset()

        assert rule.state == StrategyState()


class TestDeclarationsCannotBeSidestepped:
    def test_an_undeclared_parameter_is_refused_at_construction(self):
        with pytest.raises(StrategyParameterError, match="refused"):
            MovingAverageCrossover(universe=("X",), nonsense=3)

    def test_a_parameter_outside_its_bounds_is_refused_rather_than_clamped(self):
        with pytest.raises(StrategyParameterError):
            MovingAverageCrossover(universe=("X",), fast=0)

    def test_a_universe_naming_one_instrument_twice_is_refused(self):
        with pytest.raises(StrategyDefinitionError, match="same instrument twice"):
            BuyAndHold(universe=("X", "x"))

    def test_a_rule_with_no_universe_at_all_is_refused(self):
        with pytest.raises(StrategyDefinitionError, match="at least one instrument"):
            BuyAndHold(universe=())

    def test_a_malformed_identifier_is_refused_at_construction(self):
        class Bad(SignalStrategy):
            STRATEGY_ID = "Bad Rule"
            VERSION = "1.0.0"

            def decide(self, context, symbol):
                return Signal.HOLD

        with pytest.raises(StrategyDefinitionError, match="identifier is malformed"):
            Bad(universe=("X",))

    def test_a_missing_version_is_refused(self):
        class Unversioned(SignalStrategy):
            STRATEGY_ID = "unversioned"
            VERSION = ""

            def decide(self, context, symbol):
                return Signal.HOLD

        with pytest.raises(StrategyDefinitionError, match="identifier is malformed"):
            Unversioned(universe=("X",))


class TestTheDataCannotBeWrong:
    def _chunk(self, stamps, closes) -> BarChunk:
        return BarChunk.from_arrays(stamps, closes, closes, closes, closes, [1.0] * len(closes))

    def test_a_declared_instrument_missing_from_the_run_is_refused_before_bar_one(self):
        with pytest.raises(StrategyDefinitionError, match="every instrument"):
            run_strategy(
                MovingAverageCrossover(universe=("A", "B")),
                data={"A": ramp(60)},
                specs={"A": unit_spec("A")},
            )

    def test_duplicate_timestamps_are_refused(self):
        chunk = self._chunk(["2026-01-01", "2026-01-02", "2026-01-02"], [100.0, 101.0, 102.0])

        with pytest.raises(MarketDataError, match="strictly increasing"):
            run_strategy(BuyAndHold(universe=("X",)), data={"X": chunk})

    def test_out_of_order_bars_are_refused(self):
        chunk = self._chunk(["2026-01-03", "2026-01-01", "2026-01-02"], [100.0, 101.0, 102.0])

        with pytest.raises(MarketDataError, match="strictly increasing"):
            run_strategy(BuyAndHold(universe=("X",)), data={"X": chunk})

    def test_an_instrument_that_did_not_trade_is_skipped_rather_than_read_stale(self):
        traded = self._chunk(["2026-01-01", "2026-01-02"], [100.0, 101.0])
        sparse = self._chunk(["2026-01-02"], [50.0])
        harness = StrategyHarness(BuyAndHold(universe=("A", "B")), {"A": traded, "B": sparse})
        first = harness.step()

        assert [signal.instrument for signal in first.signals] == ["A"]
        assert not harness.context.has_bar("B")


class TestFeedbackIsNeverAssumed:
    """A rule learns what executed; it never assumes what it asked for did."""

    class Watcher(SignalStrategy):
        STRATEGY_ID = "watcher"
        VERSION = "1.0.0"
        SUMMARY = "Records every fill and position update it is told about."

        __slots__ = ("fills", "updates")

        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.fills = []
            self.updates = []

        def decide(self, context, symbol):
            return Signal.LONG

        def on_fill(self, context, fill):
            self.fills.append(fill)

        def on_position_update(self, context, update):
            self.updates.append(update)

    def test_a_rule_is_told_about_the_leg_that_executed(self):
        rule = self.Watcher(universe=("X",))
        run_strategy(
            rule,
            data={"X": ramp(10)},
            specs={"X": unit_spec("X")},
            end_of_data=EndOfDataPolicy.LEAVE_OPEN,
        )

        assert len(rule.fills) == 1
        assert rule.fills[0].symbol == "X"

    def test_the_position_update_says_what_the_exposure_became(self):
        rule = self.Watcher(universe=("X",))
        run_strategy(
            rule,
            data={"X": ramp(10)},
            specs={"X": unit_spec("X")},
            end_of_data=EndOfDataPolicy.LEAVE_OPEN,
        )
        update = rule.updates[0]

        assert update.was_opened
        assert update.previous is None
        assert update.current is not None

    def test_a_partial_fill_is_reported_as_the_leg_it_was(self):
        rule = self.Watcher(universe=("X",))
        run = run_strategy(
            rule,
            data={"X": ramp(12)},
            specs={"X": unit_spec("X")},
            execution=ReferenceExecutionModel(liquidity=MaxQuantityPerBar(maximum=1.0)),
            end_of_data=EndOfDataPolicy.LEAVE_OPEN,
            sizer=_FixedSizer(4.0),
        )

        assert len(rule.fills) > 1
        assert all(fill.quantity <= 1.0 for fill in rule.fills)
        assert run.journal.counts()["intents"] == 1

    def test_a_rejected_order_produces_no_fill_and_leaves_a_record(self):
        rule = self.Watcher(universe=("X",))
        # A venue minimum above anything the run will size refuses every order.
        run = run_strategy(
            rule,
            data={"X": ramp(10)},
            specs={"X": unit_spec("X", minimum_size=1_000.0)},
        )

        assert rule.fills == []
        assert run.journal.counts()["intents"] >= 1
        assert any(record.rejection is not None for record in run.result.orders)

    def test_a_declined_intent_never_reaches_module_013_and_says_why(self):
        # Risk-per-trade sizing on an account with no equity: Module 015 returns
        # "no size, and here is why", and the runner records that rather than
        # substituting one.
        rule = self.Watcher(
            universe=("X",),
            translator=TargetPositionTranslator(
                sizing=SizingInstruction.risk_per_trade(0.5), stop_loss_fraction=0.5
            ),
        )
        run = run_strategy(
            rule,
            data={"X": ramp(10)},
            specs={"X": unit_spec("X", minimum_size=1e9)},
            initial_balance=1.0,
        )

        assert run.journal.counts()["declined"] >= 1
        assert run.journal.reasons()
        assert rule.fills == []

    def test_a_rule_without_the_hook_costs_nothing_and_still_runs(self):
        run = run_strategy(
            BuyAndHold(universe=("X",)), data={"X": ramp(10)}, specs={"X": unit_spec("X")}
        )

        assert run.result.bars_processed == 10


class TestExecutionTimingIsNotAssumed:
    def test_a_conclusion_from_a_close_executes_on_the_next_bar_by_default(self):
        run = run_strategy(
            BuyAndHold(universe=("X",)),
            data={"X": ramp(6)},
            specs={"X": unit_spec("X")},
            end_of_data=EndOfDataPolicy.LEAVE_OPEN,
        )
        fills = list(run.result.fills)

        # Bar 0 concludes; bar 1 fills, at bar 1's open.
        assert fills[0].index == 1
        assert fills[0].reference_price == 101.0

    def test_same_bar_timing_changes_the_result_and_says_so(self):
        default = run_strategy(
            BuyAndHold(universe=("X",)),
            data={"X": ramp(6)},
            specs={"X": unit_spec("X")},
            end_of_data=EndOfDataPolicy.LEAVE_OPEN,
        )
        same_bar = run_strategy(
            BuyAndHold(universe=("X",)),
            data={"X": ramp(6)},
            specs={"X": unit_spec("X")},
            fill_timing=FillTiming.SAME_BAR_CLOSE,
            end_of_data=EndOfDataPolicy.LEAVE_OPEN,
        )

        assert next(iter(same_bar.result.fills)).index == 0
        assert default.result.net_pnl != same_bar.result.net_pnl
        assert any("same-bar" in warning for warning in same_bar.result.warnings)

    def test_the_two_runs_are_distinguishable_in_the_manifest(self):
        default = run_strategy(
            BuyAndHold(universe=("X",)), data={"X": ramp(6)}, specs={"X": unit_spec("X")}
        )
        same_bar = run_strategy(
            BuyAndHold(universe=("X",)),
            data={"X": ramp(6)},
            specs={"X": unit_spec("X")},
            fill_timing=FillTiming.SAME_BAR_CLOSE,
        )

        assert default.result.manifest.fingerprint() != same_bar.result.manifest.fingerprint()


class TestIntentsAfterTheLastBar:
    def test_an_intent_from_finalize_is_declined_with_a_reason(self):
        class Latecomer(SignalStrategy):
            STRATEGY_ID = "latecomer"
            VERSION = "1.0.0"

            def decide(self, context, symbol):
                return Signal.HOLD

            def finalize(self, context):
                context.emit(
                    OrderIntent.create(
                        strategy_id=self.STRATEGY_ID,
                        strategy_version=self.VERSION,
                        timestamp=context.now,
                        instrument="X",
                        side=Side.BUY,
                        sizing=SizingInstruction.fixed_quantity(1.0),
                    )
                )

        run = run_strategy(
            Latecomer(universe=("X",)), data={"X": ramp(6)}, specs={"X": unit_spec("X")}
        )

        assert run.journal.counts()["declined"] == 1
        assert "no bar remains" in next(iter(run.journal.reasons()))
        assert any("finalize" in warning for warning in run.result.warnings)


class TestARuleCannotReachAroundTheContext:
    def test_it_cannot_submit_an_order_itself(self):
        class Sneaky(SignalStrategy):
            STRATEGY_ID = "sneaky"
            VERSION = "1.0.0"

            def decide(self, context, symbol):
                context.submit  # noqa: B018 - the attribute must not exist
                return Signal.HOLD

        with pytest.raises(StrategyExecutionError, match="AttributeError"):
            run_strategy(Sneaky(universe=("X",)), data={"X": ramp(6)}, specs={"X": unit_spec("X")})

    def test_it_cannot_reach_the_engine_context(self):
        class Sneaky(SignalStrategy):
            STRATEGY_ID = "sneaky_two"
            VERSION = "1.0.0"

            def decide(self, context, symbol):
                context.engine  # noqa: B018 - the attribute must not exist
                return Signal.HOLD

        with pytest.raises(StrategyExecutionError, match="AttributeError"):
            run_strategy(Sneaky(universe=("X",)), data={"X": ramp(6)}, specs={"X": unit_spec("X")})

    def test_it_cannot_trade_an_instrument_outside_its_universe(self):
        class Wanderer(SignalStrategy):
            STRATEGY_ID = "wanderer"
            VERSION = "1.0.0"

            def decide(self, context, symbol):
                return Signal.HOLD

            def on_bar(self, context):
                super().on_bar(context)
                context.price("Y")

        with pytest.raises(StrategyExecutionError, match="UniverseError"):
            run_strategy(
                Wanderer(universe=("X",)),
                data={"X": ramp(6), "Y": ramp(6)},
                specs={"X": unit_spec("X"), "Y": unit_spec("Y")},
            )

    def test_a_rule_that_raises_names_the_bar_it_raised_on(self):
        class Broken(SignalStrategy):
            STRATEGY_ID = "broken"
            VERSION = "1.0.0"

            def decide(self, context, symbol):
                if context.index == 3:
                    raise ZeroDivisionError
                return Signal.HOLD

        with pytest.raises(StrategyExecutionError) as failure:
            run_strategy(Broken(universe=("X",)), data={"X": ramp(6)}, specs={"X": unit_spec("X")})

        assert failure.value.context["index"] == 3


class _FixedSizer:
    """A sizer that always returns the same quantity, for a partial-fill test."""

    def __init__(self, quantity: float) -> None:
        self.quantity = quantity

    @property
    def name(self) -> str:
        return "test_fixed"

    def size(self, context) -> float:
        return self.quantity

    def fingerprint(self) -> dict[str, object]:
        return {"sizer": self.name, "quantity": self.quantity}
