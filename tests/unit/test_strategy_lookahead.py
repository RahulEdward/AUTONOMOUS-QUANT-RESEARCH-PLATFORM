"""Look-ahead in Module 016: three defences, and proof the detector can fail.

Module 013 already makes reading a later bar unexpressible; this module adds two
restrictions on top and inherits the third. All four are tested here because
they catch different things and no one of them would be sufficient.

**The bounded view.** Every price a rule can reach arrives through
:class:`~aqrp.engine.view.SeriesView`, which refuses a positive offset. Catches
every leak anybody would write by accident.

**The declared universe.** A rule may only read an instrument it declared. Stops
a rule written for one market from quietly consuming another one's prices - the
leak that produces a perfectly causal result about the wrong thing.

**The declared dependencies.** A rule may only read a column it declared. Without
this a rule's warm-up would be uncomputable, because nobody could say which
columns it actually depends on - and a decision taken during an undeclared
column's warm-up is a decision taken on ``nan``.

**The truncation invariant.** Run a rule over the whole series and again over a
prefix; every decision at or before the truncation point must match. This is the
only one of the four that catches a leak the API cannot: a rule that normalises
against a statistic of the whole file reads nothing beyond the cursor and still
depends on every bar in it.

The fourth is only worth having if it can fail, so
:class:`~tests.fixtures.strategies.WholeSeriesRule` is asserted to fail it.
"""

from __future__ import annotations

import numpy as np
import pytest

from aqrp.engine.errors import LookaheadError
from aqrp.strategies import (
    BuyAndHold,
    MomentumRoc,
    MovingAverageCrossover,
    RsiMeanReversion,
    StrategyDefinitionError,
    UniverseError,
)
from tests.fixtures.engine import wave
from tests.fixtures.strategies import (
    FutureReadingRule,
    StrategyHarness,
    UndeclaredColumnRule,
    WholeSeriesRule,
    steps_through,
)

pytestmark = pytest.mark.unit

#: Where every truncation test cuts the series. Well inside the overlap, so a
#: leak has room to change a decision the two runs share.
TRUNCATION = 90

#: How long the series is. Long enough that the slowest reference rule's warm-up
#: leaves a substantial decided region on both sides of the cut.
LENGTH = 140


def _decisions(rule, chunk, *, until: int) -> list[tuple[int, tuple[str, ...]]]:
    """Return every conclusion a rule drew at or before an index.

    Args:
        rule: The strategy.
        chunk: The series.
        until: The last index to compare.

    Returns:
        One entry per decided bar: the index and the signals drawn on it.
    """
    return [
        (step.index, tuple(str(signal.signal) for signal in step.signals))
        for step in steps_through(rule, {"X": chunk})
        if step.signals and step.index <= until
    ]


class TestTheViewRefusesTheFuture:
    def test_a_rule_reaching_one_bar_forward_raises(self):
        harness = StrategyHarness(FutureReadingRule(universe=("X",)), {"X": wave(20)})

        with pytest.raises(LookaheadError, match="future value"):
            harness.run()

    def test_the_error_names_the_offset_it_refused(self):
        harness = StrategyHarness(FutureReadingRule(universe=("X",)), {"X": wave(20)})

        with pytest.raises(LookaheadError) as failure:
            harness.run()

        assert failure.value.context["offset"] == 1

    def test_the_context_hands_back_bounded_views_rather_than_arrays(self):
        harness = StrategyHarness(BuyAndHold(universe=("X",)), {"X": wave(20)})
        harness.step()
        view = harness.context.closes("X")

        assert not isinstance(view, np.ndarray)
        assert len(view) == 1
        with pytest.raises(LookaheadError):
            view[1]

    def test_a_window_is_a_prefix_and_never_reaches_beyond_now(self):
        harness = StrategyHarness(BuyAndHold(universe=("X",)), {"X": wave(20)})
        harness.run(until=9)
        window = harness.context.closes("X").window(5)

        assert len(window) == 5
        assert window[-1] == harness.context.price("X")

    def test_history_stops_at_the_cursor(self):
        harness = StrategyHarness(BuyAndHold(universe=("X",)), {"X": wave(20)})
        harness.run(until=6)

        assert len(harness.context.closes("X").history()) == 7


class TestTheUniverseIsAWall:
    def test_a_rule_cannot_read_an_instrument_it_did_not_declare(self):
        harness = StrategyHarness(
            BuyAndHold(universe=("X",)), {"X": wave(20), "Y": wave(20, base=50.0)}
        )
        harness.step()

        with pytest.raises(UniverseError):
            harness.context.closes("Y")

    def test_it_cannot_read_an_undeclared_instruments_position_either(self):
        harness = StrategyHarness(
            BuyAndHold(universe=("X",)), {"X": wave(20), "Y": wave(20, base=50.0)}
        )
        harness.step()

        with pytest.raises(UniverseError):
            harness.context.position("Y")


class TestDependenciesMustBeDeclared:
    def test_reading_an_undeclared_column_raises(self):
        harness = StrategyHarness(UndeclaredColumnRule(universe=("X",)), {"X": wave(20)})

        with pytest.raises(StrategyDefinitionError, match="did not declare"):
            harness.run()

    def test_the_error_lists_what_was_declared(self):
        rule = MovingAverageCrossover(universe=("X",))
        harness = StrategyHarness(rule, {"X": wave(60)})
        harness.run(until=40)

        with pytest.raises(StrategyDefinitionError) as failure:
            harness.context.indicator("indicator_rsi_14", "X")

        assert failure.value.context["declared"] == ["indicator_sma_10", "indicator_sma_30"]

    def test_only_the_declared_columns_are_built_for_a_run(self):
        rule = MovingAverageCrossover(universe=("X",))
        harness = StrategyHarness(rule, {"X": wave(60)})

        assert set(harness.columns.indicators("X").names()) == {
            "indicator_sma_10",
            "indicator_sma_30",
        }


class TestTheTruncationInvariant:
    """A prefix run and a whole run must agree everywhere they overlap."""

    @pytest.mark.parametrize(
        "factory",
        [BuyAndHold, MovingAverageCrossover, MomentumRoc, RsiMeanReversion],
        ids=lambda factory: factory.STRATEGY_ID,
    )
    def test_every_reference_rule_agrees_with_its_own_prefix(self, factory):
        chunk = wave(LENGTH)

        whole = _decisions(factory(universe=("X",)), chunk, until=TRUNCATION)
        prefix = _decisions(
            factory(universe=("X",)), chunk.slice(0, TRUNCATION + 1), until=TRUNCATION
        )

        assert whole == prefix
        assert whole, "the rule decided nothing inside the overlap; the test proves nothing"

    @pytest.mark.parametrize("cut", [40, 70, 100, 130])
    def test_it_holds_at_every_cut(self, cut):
        chunk = wave(LENGTH)

        whole = _decisions(MovingAverageCrossover(universe=("X",)), chunk, until=cut)
        prefix = _decisions(
            MovingAverageCrossover(universe=("X",)), chunk.slice(0, cut + 1), until=cut
        )

        assert whole == prefix

    def test_a_rules_emitted_requests_agree_too(self):
        chunk = wave(LENGTH)

        whole = [
            (step.index, step.keys())
            for step in steps_through(MomentumRoc(universe=("X",)), {"X": chunk})
            if step.intents and step.index <= TRUNCATION
        ]
        prefix = [
            (step.index, step.keys())
            for step in steps_through(
                MomentumRoc(universe=("X",)), {"X": chunk.slice(0, TRUNCATION + 1)}
            )
            if step.intents and step.index <= TRUNCATION
        ]

        assert whole == prefix
        assert whole


class TestTheDetectorCanFail:
    """Without this, the truncation invariant proves nothing."""

    def test_a_whole_series_normaliser_disagrees_with_its_own_prefix(self):
        chunk = wave(LENGTH)
        cut = chunk.slice(0, TRUNCATION + 1)

        whole = _decisions(
            WholeSeriesRule(universe=("X",), closes=chunk.close.tolist()), chunk, until=TRUNCATION
        )
        prefix = _decisions(
            WholeSeriesRule(universe=("X",), closes=cut.close.tolist()), cut, until=TRUNCATION
        )

        assert whole != prefix, (
            "the whole-series control passed the truncation invariant, "
            "which means the invariant is not testing anything"
        )

    def test_it_reads_nothing_beyond_the_cursor_while_doing_it(self):
        # The point of the control: it is caught by the invariant precisely
        # because the API cannot catch it.
        harness = StrategyHarness(
            WholeSeriesRule(universe=("X",), closes=wave(LENGTH).close.tolist()),
            {"X": wave(LENGTH)},
        )

        harness.run()

        assert len(harness.steps) == LENGTH
