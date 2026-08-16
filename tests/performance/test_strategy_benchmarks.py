"""Measured throughput and scaling for the strategy engine.

Every assertion is a **floor an order of magnitude below** what the machine
actually does, for the reason the rest of the performance tier gives: a tight
budget asserted on shared CI hardware fails for reasons that have nothing to do
with the code, and a suite that fails for unrelated reasons stops being read.
The numbers that matter are the ones printed and recorded in
``PROJECT_STATUS.md``; the assertions exist to catch a regression of the kind
that turns a linear loop quadratic.

The tests with real teeth are in :class:`TestScaling`. Two costs in this module
would be quadratic if written the obvious way and are not: the journal is
bounded rather than unbounded, and the decision context is built once per run
rather than once per bar. Both are asserted here, because neither would show up
in a correctness test.

Two paths are measured separately because they answer different questions.
**Decisions per second** is the rule and the context alone, driven by the
fixtures' harness - what Module 016 costs. **Bars per second** is the whole
replay through Module 013 - what a study waits for.
"""

from __future__ import annotations

import time
import tracemalloc

import numpy as np
import pytest

from aqrp.engine import CostModel, EndOfDataPolicy
from aqrp.strategies import (
    MomentumRoc,
    MovingAverageCrossover,
    Signal,
    SignalStrategy,
    SizingInstruction,
    StrategyJournal,
    TargetPositionTranslator,
    run_strategy,
)
from tests.fixtures.engine import bars, unit_spec
from tests.fixtures.strategies import StrategyHarness

pytestmark = pytest.mark.performance

#: Floors, an order of magnitude below the measured rates on an idle
#: development workstation. See the module docstring.
MINIMUM_DECISIONS_PER_SECOND = 10_000
MINIMUM_BARS_PER_SECOND = 1_500

#: How much worse than linear the loop may scale before the check fails. A
#: quadratic path over ten times the bars is a hundred times slower; three is
#: comfortably clear of measurement noise and nowhere near that.
LINEARITY_ALLOWANCE = 3.0

#: Ceiling on what a bounded journal may retain, whatever the run's length.
MAXIMUM_JOURNAL_RECORDS = 3 * StrategyJournal().capacity


def _series(count: int, *, seed: int = 20260815):
    """Build a random-walk minute series of a given length.

    Geometric rather than additive: over five million minutes an additive walk
    reaches zero and then goes below it, and a negative price is refused by the
    signal record - correctly, but for a reason that has nothing to do with what
    is being measured.
    """
    generator = np.random.default_rng(seed)
    closes = 100.0 * np.exp(np.cumsum(generator.normal(0.0, 0.0005, size=count)))
    opens = np.concatenate(([100.0], closes[:-1]))
    spread = np.abs(generator.normal(0.0, 0.0002, size=count)) * closes
    return bars(
        opens.tolist(),
        (np.maximum(opens, closes) + spread).tolist(),
        (np.minimum(opens, closes) - spread).tolist(),
        closes.tolist(),
        np.full(count, 100.0).tolist(),
        start="2026-01-05T00:00",
        freq="m",
    )


def _decide(strategy, chunk) -> tuple[float, int, int]:
    """Drive a rule through the harness and return elapsed, decisions, intents."""
    harness = StrategyHarness(strategy, {"X": chunk}, track_positions=False)
    started = time.perf_counter()
    harness.run()
    elapsed = time.perf_counter() - started
    decisions = sum(len(step.signals) for step in harness.steps)
    intents = sum(len(step.intents) for step in harness.steps)
    return elapsed, decisions, intents


def _replay(strategy, chunk, **changes):
    """Run a whole backtest and return the run and how long it took."""
    started = time.perf_counter()
    run = run_strategy(
        strategy,
        data={"X": chunk},
        specs={"X": unit_spec("X", leverage=100.0)},
        costs=CostModel.frictionless(),
        end_of_data=EndOfDataPolicy.LEAVE_OPEN,
        **changes,
    )
    return run, time.perf_counter() - started


class _Flat(SignalStrategy):
    """A rule that concludes without reading an indicator, for a floor measure."""

    STRATEGY_ID = "benchmark_flat"
    VERSION = "1.0.0"
    SUMMARY = "Concludes HOLD on every bar."

    __slots__ = ()

    def decide(self, context, symbol):
        return Signal.HOLD


class TestDecisionThroughput:
    def test_a_rule_with_no_dependencies(self, capsys):
        count = 100_000
        elapsed, decisions, _ = _decide(_Flat(universe=("X",)), _series(count))
        rate = decisions / elapsed

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"\n  no dependencies: {rate:,.0f} decisions/s ({decisions:,} over {elapsed:.2f}s)"
            )

        assert decisions == count
        assert rate > MINIMUM_DECISIONS_PER_SECOND

    def test_a_rule_reading_two_indicators(self, capsys):
        count = 100_000
        chunk = _series(count)
        elapsed, decisions, intents = _decide(MovingAverageCrossover(universe=("X",)), chunk)
        rate = decisions / elapsed

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"  two indicators: {rate:,.0f} decisions/s, "
                f"{intents / elapsed:,.0f} intents/s ({intents:,} intents)"
            )

        assert rate > MINIMUM_DECISIONS_PER_SECOND

    def test_intent_generation(self, capsys):
        # Momentum with no dead band takes a side on every bar, so it emits far
        # more intents than a crossover and isolates the translation cost.
        count = 50_000
        elapsed, _, intents = _decide(
            MomentumRoc(
                universe=("X",),
                period=10,
                translator=TargetPositionTranslator(
                    sizing=SizingInstruction.percent_equity(0.1),
                    stop_loss_fraction=0.01,
                    take_profit_fraction=0.02,
                ),
            ),
            _series(count),
        )

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"  intent generation: {intents / elapsed:,.0f} intents/s ({intents:,} intents)"
            )

        assert intents > 0
        assert intents / elapsed > MINIMUM_DECISIONS_PER_SECOND / 10

    def test_the_indicator_integration_overhead_is_stated(self, capsys):
        count = 100_000
        chunk = _series(count)
        bare, _, _ = _decide(_Flat(universe=("X",)), chunk)
        with_indicators, _, _ = _decide(MovingAverageCrossover(universe=("X",)), chunk)

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"  indicator overhead: {with_indicators / bare:.2f}x "
                f"({bare:.2f}s bare, {with_indicators:.2f}s with two averages)"
            )

        # Reading two declared columns per bar is a slot lookup and a float
        # read; anything approaching an order of magnitude means a column is
        # being rebuilt rather than read.
        assert with_indicators < bare * 10


class TestReplayThroughput:
    def test_a_hundred_thousand_bar_replay(self, capsys):
        count = 100_000
        run, elapsed = _replay(MovingAverageCrossover(universe=("X",)), _series(count))
        rate = count / elapsed

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"\n  100k replay: {rate:,.0f} bars/s in {elapsed:.2f}s, "
                f"{run.journal.counts()['intents']:,} intents, "
                f"{len(run.result.trades.trades()):,} trades"
            )

        assert run.result.bars_processed == count
        assert rate > MINIMUM_BARS_PER_SECOND

    def test_a_million_bar_replay_completes(self, capsys):
        count = 1_000_000
        run, elapsed = _replay(MovingAverageCrossover(universe=("X",)), _series(count))
        rate = count / elapsed

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"  1M replay: {rate:,.0f} bars/s in {elapsed:.1f}s, "
                f"{run.journal.counts()['intents']:,} intents"
            )

        assert run.result.bars_processed == count
        assert rate > MINIMUM_BARS_PER_SECOND / 2

    def test_the_multi_instrument_overhead_is_stated(self, capsys):
        count = 50_000
        one = _series(count)
        two = _series(count, seed=99)

        started = time.perf_counter()
        run_strategy(
            MovingAverageCrossover(universe=("X",)),
            data={"X": one},
            specs={"X": unit_spec("X", leverage=100.0)},
            end_of_data=EndOfDataPolicy.LEAVE_OPEN,
        )
        single = time.perf_counter() - started

        started = time.perf_counter()
        run_strategy(
            MovingAverageCrossover(universe=("X", "Y")),
            data={"X": one, "Y": two},
            specs={"X": unit_spec("X", leverage=100.0), "Y": unit_spec("Y", leverage=100.0)},
            end_of_data=EndOfDataPolicy.LEAVE_OPEN,
        )
        double = time.perf_counter() - started

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"  multi-instrument: {double / single:.2f}x for two instruments "
                f"({single:.2f}s -> {double:.2f}s)"
            )

        # Two instruments do twice the work plus the aligned timeline. Four
        # times would mean something is being redone per instrument per bar.
        assert double < single * 4


class TestScaling:
    def test_the_decision_path_is_linear_in_the_series(self, capsys):
        small, _, _ = _decide(MovingAverageCrossover(universe=("X",)), _series(20_000))
        large, _, _ = _decide(MovingAverageCrossover(universe=("X",)), _series(200_000))
        ratio = large / small

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"\n  decision scaling: 10x the bars cost {ratio:.2f}x the time"
            )

        assert ratio < 10 * LINEARITY_ALLOWANCE

    def test_the_whole_replay_is_linear_in_the_series(self, capsys):
        _, small = _replay(MovingAverageCrossover(universe=("X",)), _series(20_000))
        _, large = _replay(MovingAverageCrossover(universe=("X",)), _series(200_000))
        ratio = large / small

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"  replay scaling: 10x the bars cost {ratio:.2f}x the time"
            )

        assert ratio < 10 * LINEARITY_ALLOWANCE

    def test_it_is_linear_in_the_number_of_intents(self, capsys):
        # A rule that takes a side on every bar emits an order of magnitude more
        # intents than a crossover over the same series.
        quiet, _, quiet_intents = _decide(MovingAverageCrossover(universe=("X",)), _series(50_000))
        busy, _, busy_intents = _decide(MomentumRoc(universe=("X",), period=5), _series(50_000))

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"  intent scaling: {busy_intents / max(quiet_intents, 1):.1f}x the intents "
                f"cost {busy / quiet:.2f}x the time"
            )

        assert busy < quiet * LINEARITY_ALLOWANCE * (busy_intents / max(quiet_intents, 1))


class TestMemory:
    def test_the_journal_is_bounded_whatever_the_run_length(self, capsys):
        count = 300_000
        rule = MomentumRoc(universe=("X",), period=5)
        run, _ = _replay(rule, _series(count))
        stored = len(run.journal.signals) + len(run.journal.intents) + len(run.journal.declined)

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"\n  journal: {run.journal.counts()['signals']:,} signals counted, "
                f"{stored:,} records stored"
            )

        assert run.journal.counts()["signals"] == count - rule.spec.warmup
        assert stored <= MAXIMUM_JOURNAL_RECORDS
        assert run.journal.is_truncated

    def test_a_zero_capacity_journal_stores_nothing_at_all(self, capsys):
        count = 200_000
        rule = MomentumRoc(universe=("X",), period=5)
        started = time.perf_counter()
        run = run_strategy(
            rule,
            data={"X": _series(count)},
            specs={"X": unit_spec("X", leverage=100.0)},
            journal_capacity=0,
            end_of_data=EndOfDataPolicy.LEAVE_OPEN,
        )
        elapsed = time.perf_counter() - started

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"  zero-capacity journal: {count / elapsed:,.0f} bars/s, "
                f"{run.journal.counts()['signals']:,} counted, 0 stored"
            )

        assert run.journal.signals == ()
        assert run.journal.counts()["signals"] == count - rule.spec.warmup

    def test_the_decision_path_allocates_nothing_per_bar_beyond_its_records(self, capsys):
        count = 100_000
        chunk = _series(count)
        harness = StrategyHarness(_Flat(universe=("X",)), {"X": chunk}, track_positions=False)

        tracemalloc.start()
        before = tracemalloc.get_traced_memory()[0]
        harness.run()
        after = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        per_bar = (after - before) / count

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"  decision path: {per_bar:,.0f} bytes/bar peak (harness retains every step)"
            )

        # The harness deliberately keeps one record per bar, so this is a
        # ceiling on *that* rather than on the context - which allocates
        # nothing, because the views move with the cursor.
        assert per_bar < 4_000


@pytest.mark.slow
class TestTheLargestSeries:
    def test_five_million_bars_complete(self, capsys):
        count = 5_000_000
        chunk = _series(count)
        elapsed, decisions, _ = _decide(_Flat(universe=("X",)), chunk)

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"\n  5M decisions: {decisions / elapsed:,.0f} decisions/s in {elapsed:.1f}s"
            )

        assert decisions == count
        assert decisions / elapsed > MINIMUM_DECISIONS_PER_SECOND
