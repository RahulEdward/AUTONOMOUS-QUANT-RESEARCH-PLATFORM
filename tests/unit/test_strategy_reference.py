"""Reference fixtures: figures derived by hand, and cross-checks written twice.

Two kinds of evidence, and the module needs both.

**A hand-derived table.** :data:`FIXTURE_CLOSES` is twelve bars whose two moving
averages are simple enough to compute on paper, and the table in
:class:`TestTheHandDerivedFixture` states every one of them. Every claim the
module makes about first signals, no-signal periods, entries, reversals and
brackets is checked against that table rather than against the module's own
output.

**Independent re-implementations.** For the longer series, the expected signals
are computed by explicit loops written from the published formulas - a second
implementation of a mean and of Wilder's average, in the test, deliberately not
sharing a line with `aqrp.features` or `aqrp.indicators`. Two implementations
that agree are evidence; one implementation compared with itself is a tautology.
"""

from __future__ import annotations

from typing import ClassVar

import numpy as np
import pytest

from aqrp.domain.enums import Side
from aqrp.engine.orders import OrderPurpose
from aqrp.strategies import (
    MomentumRoc,
    MovingAverageCrossover,
    RsiMeanReversion,
    SizingInstruction,
    StrategyRunner,
    TargetPositionTranslator,
)
from tests.fixtures.engine import bars, wave
from tests.fixtures.strategies import CountingRule, PriceCrossRule, StrategyHarness, steps_through

pytestmark = pytest.mark.unit

#: Twelve closes that rise, fall and rise again, chosen so that a two-bar and a
#: four-bar mean are exact halves and quarters of small integers.
FIXTURE_CLOSES = [10.0, 11.0, 12.0, 13.0, 12.0, 11.0, 10.0, 9.0, 10.0, 11.0, 12.0, 13.0]

#: The fixture as flat bars: open, high, low and close are the same price, so
#: nothing about a bar's shape can influence a decision.
FIXTURE = bars(FIXTURE_CLOSES, FIXTURE_CLOSES, FIXTURE_CLOSES, FIXTURE_CLOSES)


def _rule(**parameters) -> MovingAverageCrossover:
    """Return the fixture's crossover: a two-bar mean against a four-bar one."""
    return MovingAverageCrossover(universe=("X",), fast=2, slow=4, **parameters)


def _signals(steps) -> dict[int, str]:
    """Return the conclusion drawn at each decided bar."""
    return {step.index: str(step.signals[0].signal) for step in steps if step.signals}


def _simple_mean(values: list[float], period: int) -> list[float]:
    """Return a simple moving average, written as an explicit loop.

    Args:
        values: The series.
        period: The window.

    Returns:
        One value per bar, ``nan`` until the window is full. Deliberately not
        vectorised and deliberately not importing anything: this is the
        independent implementation the catalogue is checked against.
    """
    out: list[float] = []
    for index in range(len(values)):
        if index + 1 < period:
            out.append(float("nan"))
            continue
        window = values[index + 1 - period : index + 1]
        out.append(sum(window) / period)
    return out


def _rate_of_change(values: list[float], period: int) -> list[float]:
    """Return the percentage change over a window, as an explicit loop."""
    out: list[float] = []
    for index in range(len(values)):
        if index < period:
            out.append(float("nan"))
            continue
        past = values[index - period]
        out.append((values[index] - past) / past * 100.0)
    return out


def _wilder_rsi(values: list[float], period: int) -> list[float]:
    """Return relative strength, written from the published formula.

    Args:
        values: The series.
        period: The averaging length.

    Returns:
        One value per bar, ``nan`` until the seeded average exists. Wilder's
        smoothing seeded from a simple mean of the first ``period`` changes,
        which is the convention Module 012 publishes - written out here rather
        than imported, so agreement is evidence.
    """
    out = [float("nan")] * len(values)
    if len(values) <= period:
        return out
    gains = [max(values[i] - values[i - 1], 0.0) for i in range(1, len(values))]
    losses = [max(values[i - 1] - values[i], 0.0) for i in range(1, len(values))]
    average_gain = sum(gains[:period]) / period
    average_loss = sum(losses[:period]) / period
    out[period] = _relative_strength(average_gain, average_loss)
    for index in range(period + 1, len(values)):
        average_gain = (average_gain * (period - 1) + gains[index - 1]) / period
        average_loss = (average_loss * (period - 1) + losses[index - 1]) / period
        out[index] = _relative_strength(average_gain, average_loss)
    return out


def _relative_strength(average_gain: float, average_loss: float) -> float:
    """Return the RSI value implied by two averages."""
    if average_loss == 0:
        return 100.0
    return 100.0 - 100.0 / (1.0 + average_gain / average_loss)


class TestTheHandDerivedFixture:
    """Every figure below was computed on paper from :data:`FIXTURE_CLOSES`.

    ====  =====  ======  ======  ========
    Bar   Close  SMA(2)  SMA(4)  Signal
    ====  =====  ======  ======  ========
    0     10     --      --      warm-up
    1     11     10.5    --      warm-up
    2     12     11.5    --      warm-up
    3     13     12.5    11.5    LONG
    4     12     12.5    12.0    LONG
    5     11     11.5    12.0    SHORT
    6     10     10.5    11.5    SHORT
    7     9      9.5     10.5    SHORT
    8     10     9.5     10.0    SHORT
    9     11     10.5    10.0    LONG
    10    12     11.5    10.5    LONG
    11    13     12.5    11.5    LONG
    ====  =====  ======  ======  ========
    """

    EXPECTED: ClassVar[dict[int, str]] = {
        3: "long",
        4: "long",
        5: "short",
        6: "short",
        7: "short",
        8: "short",
        9: "long",
        10: "long",
        11: "long",
    }

    def test_the_warmup_is_the_slow_averages(self):
        assert _rule().spec.warmup == 3

    def test_no_conclusion_is_drawn_before_the_warmup_bar(self):
        drawn = _signals(steps_through(_rule(), {"X": FIXTURE}))

        assert min(drawn) == 3
        assert set(range(3)).isdisjoint(drawn)

    def test_every_conclusion_matches_the_table(self):
        assert _signals(steps_through(_rule(), {"X": FIXTURE})) == self.EXPECTED

    def test_the_two_averages_match_the_table(self):
        harness = StrategyHarness(_rule(), {"X": FIXTURE})
        harness.run(until=3)

        assert harness.context.indicator_value("indicator_sma_2", "X") == pytest.approx(12.5)
        assert harness.context.indicator_value("indicator_sma_4", "X") == pytest.approx(11.5)

    def test_requests_are_emitted_on_exactly_three_bars(self):
        emitted = StrategyHarness(_rule(), {"X": FIXTURE})
        emitted.run()

        assert [index for index, _ in emitted.emitted()] == [3, 5, 9]

    def test_the_first_request_is_a_single_long_entry(self):
        harness = StrategyHarness(_rule(), {"X": FIXTURE})
        harness.run()
        first = harness.steps[3].intents

        assert len(first) == 1
        assert first[0].side is Side.BUY
        assert first[0].purpose == OrderPurpose.ENTRY

    def test_the_reversal_at_bar_five_is_a_close_then_a_short_entry(self):
        harness = StrategyHarness(_rule(), {"X": FIXTURE})
        harness.run()
        reversal = harness.steps[5].intents

        assert [intent.purpose for intent in reversal] == [OrderPurpose.EXIT, OrderPurpose.ENTRY]
        assert reversal[0].side is Side.SELL
        assert reversal[0].reduce_only
        assert reversal[0].sizing.value == 1.0
        assert reversal[1].side is Side.SELL
        assert reversal[1].is_entry

    def test_the_reversal_at_bar_nine_is_the_mirror_image(self):
        harness = StrategyHarness(_rule(), {"X": FIXTURE})
        harness.run()
        reversal = harness.steps[9].intents

        assert [intent.side for intent in reversal] == [Side.BUY, Side.BUY]
        assert reversal[0].reduce_only
        assert not reversal[1].reduce_only

    def test_a_held_target_emits_nothing_on_the_bars_between(self):
        harness = StrategyHarness(_rule(), {"X": FIXTURE})
        harness.run()

        assert all(not harness.steps[index].intents for index in (4, 6, 7, 8, 10, 11))

    def test_the_bracket_is_a_stated_fraction_of_the_close_the_rule_saw(self):
        # Bar 3 closes at 13.0; ten per cent below is 11.7, twenty above is 15.6.
        harness = StrategyHarness(
            _rule(
                translator=TargetPositionTranslator(
                    stop_loss_fraction=0.1, take_profit_fraction=0.2
                )
            ),
            {"X": FIXTURE},
        )
        harness.run()
        entry = harness.steps[3].intents[0]

        assert entry.stop_loss == pytest.approx(11.7)
        assert entry.take_profit == pytest.approx(15.6)

    def test_a_close_carries_no_bracket(self):
        harness = StrategyHarness(
            _rule(
                translator=TargetPositionTranslator(
                    stop_loss_fraction=0.1, take_profit_fraction=0.2
                )
            ),
            {"X": FIXTURE},
        )
        harness.run()
        close = harness.steps[5].intents[0]

        assert close.stop_loss is None
        assert close.take_profit is None


class TestAgainstIndependentImplementations:
    """The catalogue's conclusions, recomputed by explicit loops."""

    LENGTH = 120

    @property
    def closes(self) -> list[float]:
        return [float(value) for value in wave(self.LENGTH).close]

    def test_the_crossover_agrees_with_two_explicit_means(self):
        fast = _simple_mean(self.closes, 10)
        slow = _simple_mean(self.closes, 30)
        expected = {
            index: (
                "long"
                if fast[index] > slow[index]
                else "short"
                if fast[index] < slow[index]
                else "hold"
            )
            for index in range(29, self.LENGTH)
        }

        drawn = _signals(
            steps_through(MovingAverageCrossover(universe=("X",)), {"X": wave(self.LENGTH)})
        )

        assert drawn == expected

    def test_momentum_agrees_with_an_explicit_rate_of_change(self):
        momentum = _rate_of_change(self.closes, 10)
        expected = {
            index: (
                "long" if momentum[index] > 1.0 else "short" if momentum[index] < -1.0 else "flat"
            )
            for index in range(10, self.LENGTH)
        }

        drawn = _signals(
            steps_through(
                MomentumRoc(universe=("X",), period=10, threshold=1.0), {"X": wave(self.LENGTH)}
            )
        )

        assert drawn == expected

    def test_mean_reversion_agrees_with_an_explicit_wilder_average(self):
        strength = _wilder_rsi(self.closes, 14)
        harness = StrategyHarness(
            RsiMeanReversion(universe=("X",)), {"X": wave(self.LENGTH)}, track_positions=False
        )
        harness.run()

        for step in harness.steps:
            if not step.signals:
                continue
            reading = strength[step.index]
            expected = "long" if reading <= 30.0 else "short" if reading >= 70.0 else "hold"
            assert str(step.signals[0].signal) == expected, f"bar {step.index}"

    def test_the_platforms_columns_agree_with_the_explicit_means(self):
        # The bridge between the two halves: if this failed, the signal
        # agreement above would be two implementations of the wrong thing.
        expected = _simple_mean(self.closes, 10)
        harness = StrategyHarness(MovingAverageCrossover(universe=("X",)), {"X": wave(self.LENGTH)})
        harness.run()

        assert harness.context.indicator_value("indicator_sma_10", "X") == pytest.approx(
            expected[-1]
        )


class TestDeterministicReplay:
    def test_two_runs_of_one_configuration_produce_identical_requests(self):
        first = steps_through(MovingAverageCrossover(universe=("X",)), {"X": wave(80)})
        second = steps_through(MovingAverageCrossover(universe=("X",)), {"X": wave(80)})

        assert [step.keys() for step in first] == [step.keys() for step in second]

    def test_identifiers_are_identical_too_rather_than_merely_the_decisions(self):
        first = steps_through(MomentumRoc(universe=("X",)), {"X": wave(80)})
        second = steps_through(MomentumRoc(universe=("X",)), {"X": wave(80)})

        assert [[intent.intent_id for intent in step.intents] for step in first] == [
            [intent.intent_id for intent in step.intents] for step in second
        ]

    def test_signal_identifiers_are_identical(self):
        first = steps_through(MomentumRoc(universe=("X",)), {"X": wave(40)})
        second = steps_through(MomentumRoc(universe=("X",)), {"X": wave(40)})

        assert [[signal.signal_id for signal in step.signals] for step in first] == [
            [signal.signal_id for signal in step.signals] for step in second
        ]

    def test_the_final_state_digest_is_identical(self):
        first, second = CountingRule(universe=("X",)), CountingRule(universe=("X",))
        steps_through(first, {"X": wave(50)})
        steps_through(second, {"X": wave(50)})

        assert first.state.digest() == second.state.digest()

    def test_a_different_parameterisation_is_a_different_identity(self):
        assert (
            MovingAverageCrossover(universe=("X",), fast=10).spec.identity.fingerprint()
            != MovingAverageCrossover(universe=("X",), fast=11).spec.identity.fingerprint()
        )

    def test_the_package_uses_no_global_randomness(self):
        # Two instances run side by side must not see each other, and neither
        # may consult the global random state.
        np.random.seed(1)
        first = steps_through(RsiMeanReversion(universe=("X",)), {"X": wave(60)})
        np.random.seed(999)
        second = steps_through(RsiMeanReversion(universe=("X",)), {"X": wave(60)})

        assert [step.keys() for step in first] == [step.keys() for step in second]


class TestSnapshotAndRestore:
    """A rule resumed from a snapshot decides what a continuous run decided."""

    LENGTH = 60
    CUT = 29

    def _continuous(self, rule):
        harness = StrategyHarness(rule, {"X": wave(self.LENGTH)}, track_positions=False)
        harness.run()
        return harness.steps

    def _resumed(self, first, second):
        # Run the first rule to the cut, snapshot it, restore into the second,
        # and drop the second into a harness positioned at the cut.
        head = StrategyHarness(first, {"X": wave(self.LENGTH)}, track_positions=False)
        head.run(until=self.CUT)
        snapshot = StrategyRunner(first).snapshot()

        runner = StrategyRunner(second)
        runner.restore(snapshot)
        tail = StrategyHarness(second, {"X": wave(self.LENGTH)}, track_positions=False)
        tail.fast_forward(self.CUT)
        tail.run()
        return tail.steps

    def test_the_resumed_run_draws_the_same_conclusions(self):
        continuous = self._continuous(CountingRule(universe=("X",)))
        resumed = self._resumed(CountingRule(universe=("X",)), CountingRule(universe=("X",)))

        expected = {step.index: step.keys() for step in continuous if step.index > self.CUT}
        actual = {step.index: step.keys() for step in resumed if step.index > self.CUT}

        assert actual == expected
        assert actual, "the resumed run decided nothing; the test proves nothing"

    def test_it_emits_the_same_requests_with_the_same_identifiers(self):
        continuous = self._continuous(PriceCrossRule(universe=("X",)))
        resumed = self._resumed(PriceCrossRule(universe=("X",)), PriceCrossRule(universe=("X",)))

        expected = {
            step.index: [intent.intent_id for intent in step.intents]
            for step in continuous
            if step.index > self.CUT and step.intents
        }
        actual = {
            step.index: [intent.intent_id for intent in step.intents]
            for step in resumed
            if step.index > self.CUT and step.intents
        }

        assert actual == expected

    def test_the_state_carried_across_is_the_state_that_was_running(self):
        first = CountingRule(universe=("X",))
        head = StrategyHarness(first, {"X": wave(self.LENGTH)}, track_positions=False)
        head.run(until=self.CUT)
        snapshot = StrategyRunner(first).snapshot()

        second = CountingRule(universe=("X",))
        StrategyRunner(second).restore(snapshot)

        assert second.state == first.state
        assert second.state.counter("decisions_X") == first.state.counter("decisions_X")


class TestMultiInstrument:
    def test_instruments_are_visited_in_sorted_order_every_bar(self):
        rule = MovingAverageCrossover(universe=("B", "A"))
        steps = steps_through(rule, {"A": wave(60), "B": wave(60, base=50.0)})
        decided = [step for step in steps if len(step.signals) == 2]

        assert decided
        for step in decided:
            assert [signal.instrument for signal in step.signals] == ["A", "B"]

    def test_each_instrument_gets_its_own_columns(self):
        harness = StrategyHarness(
            MovingAverageCrossover(universe=("A", "B")),
            {"A": wave(60), "B": wave(60, base=50.0, amplitude=1.0)},
        )
        harness.run()

        assert harness.context.indicator_value(
            "indicator_sma_10", "A"
        ) != harness.context.indicator_value("indicator_sma_10", "B")

    def test_one_instruments_requests_do_not_name_another(self):
        rule = MovingAverageCrossover(universe=("A", "B"))
        steps = steps_through(rule, {"A": wave(60), "B": wave(60, base=50.0)})

        for step in steps:
            for intent in step.intents:
                assert intent.instrument in {"A", "B"}

    def test_a_declared_instrument_missing_from_the_run_is_refused(self):
        from aqrp.strategies import StrategyDefinitionError  # noqa: PLC0415

        rule = MovingAverageCrossover(universe=("A", "B"))

        with pytest.raises(StrategyDefinitionError, match="every instrument"):
            rule.spec.validate_data(["A"])


class TestSizingRequests:
    def test_a_deferred_instruction_leaves_the_size_to_the_run(self):
        harness = StrategyHarness(_rule(), {"X": FIXTURE})
        harness.run()

        assert harness.steps[3].intents[0].defers_sizing

    def test_a_stated_basis_is_carried_on_the_intent(self):
        harness = StrategyHarness(
            _rule(
                translator=TargetPositionTranslator(sizing=SizingInstruction.percent_equity(0.25))
            ),
            {"X": FIXTURE},
        )
        harness.run()
        entry = harness.steps[3].intents[0]

        assert entry.sizing.method is not None
        assert entry.sizing.value == 0.25
        assert not entry.defers_sizing

    def test_a_close_is_always_sized_at_what_is_held(self):
        harness = StrategyHarness(
            _rule(
                translator=TargetPositionTranslator(sizing=SizingInstruction.percent_equity(0.25))
            ),
            {"X": FIXTURE},
        )
        harness.run()
        close = harness.steps[5].intents[0]

        assert close.sizing.value == 1.0
        assert str(close.sizing.method) == "fixed_quantity"

    def test_a_signal_carries_the_close_the_rule_saw(self):
        harness = StrategyHarness(_rule(), {"X": FIXTURE})
        harness.run()

        assert harness.steps[3].signals[0].reference_price == pytest.approx(13.0)
