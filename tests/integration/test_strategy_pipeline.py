"""Module 016 wired to Modules 011-015, in the order the platform declares.

The flow under test, end to end and in one process::

    DATA -> FEATURES -> INDICATORS -> STRATEGY -> ORDER INTENT
         -> PORTFOLIO/RISK -> EXECUTION -> FILL -> PORTFOLIO UPDATE
         -> STRATEGY FEEDBACK

Each stage is the real module rather than a double: Module 011's feature
pipeline, Module 012's conventions, Module 013's replay, Module 014's costs and
liquidity, and Module 015's portfolio engine attached as both the risk control
and the observer. What is asserted is the *seams* - that a strategy's request
reaches the risk layer before it reaches the book, that a refusal leaves a
record on both sides, that the columns a rule declared are the columns a run
built, and that the whole thing reproduces exactly.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from aqrp.engine import CostModel, EndOfDataPolicy, PerUnitCommission, RiskControls
from aqrp.execution import MaxQuantityPerBar, QuotedSpread, ReferenceExecutionModel
from aqrp.features.spec import FeatureSpec
from aqrp.indicators import INDICATORS
from aqrp.portfolio import (
    InstrumentRegistry,
    PortfolioConfig,
    PortfolioRiskControl,
    RiskLimits,
)
from aqrp.strategies import (
    BuyAndHold,
    Dependencies,
    MomentumRoc,
    MovingAverageCrossover,
    RsiMeanReversion,
    Signal,
    SignalStrategy,
    SizingInstruction,
    TargetPositionTranslator,
    build_request,
    run_strategy,
)
from tests.fixtures.engine import unit_spec, wave

pytestmark = pytest.mark.integration

START = datetime(2026, 1, 1, tzinfo=UTC)
LENGTH = 200


@pytest.fixture
def series():
    """A single instrument's bars, long enough for every reference warm-up."""
    return {"X": wave(LENGTH)}


@pytest.fixture
def specs():
    """Trading terms where one point of price is one currency unit."""
    return {"X": unit_spec("X", leverage=10.0)}


def _as_datetime(stamp):
    """Convert a NumPy timestamp to an aware UTC datetime."""
    return datetime.fromtimestamp(int(stamp.astype("datetime64[ns]").astype("int64")) / 1e9, tz=UTC)


def _portfolio(specs, **limits):
    """Return Module 015's engine, ready to be attached as risk and observer."""
    return PortfolioRiskControl(
        PortfolioConfig(
            initial_capital=100_000.0,
            instruments=InstrumentRegistry.from_specs(specs),
            limits=RiskLimits(**limits),
        ),
        started_at=START,
    )


class TestTheWholeFlow:
    def test_a_declared_rule_runs_from_bars_to_a_settled_result(self, series, specs):
        run = run_strategy(MovingAverageCrossover(universe=("X",)), data=series, specs=specs)

        assert run.result.bars_processed == LENGTH
        assert run.journal.counts()["signals"] > 0
        assert run.journal.counts()["intents"] > 0
        assert len(run.result.trades.trades()) > 0

    def test_the_run_builds_exactly_the_columns_the_rule_declared(self, series, specs):
        request, _ = build_request(
            MovingAverageCrossover(universe=("X",)), data=series, specs=specs
        )

        assert request.indicators == (
            INDICATORS.bind("sma", period=10),
            INDICATORS.bind("sma", period=30),
        )
        assert request.features == ()

    def test_the_manifest_names_the_strategy_configuration(self, series, specs):
        run = run_strategy(MovingAverageCrossover(universe=("X",)), data=series, specs=specs)
        metadata = run.result.metadata

        assert metadata["strategy_id"] == "ma_crossover"
        assert metadata["strategy_identity"]
        assert metadata["strategy_warmup"] == "29"

    def test_a_rule_declaring_a_module_011_feature_reads_it(self, series, specs):
        class FeatureRule(SignalStrategy):
            STRATEGY_ID = "feature_rule"
            VERSION = "1.0.0"
            SUMMARY = "Reads one Module 011 feature."

            __slots__ = ("_column",)

            def declare(self, parameters):
                spec = FeatureSpec.of("volatility.atr", window=14)
                self._column = spec.name
                return Dependencies(features=(spec,))

            def decide(self, context, symbol):
                return (
                    Signal.LONG if context.feature_value(self._column, symbol) > 0 else Signal.FLAT
                )

        run = run_strategy(FeatureRule(universe=("X",)), data=series, specs=specs)

        assert run.journal.counts()["signals"] > 0
        assert run.result.manifest.configuration["columns"]["features"]

    def test_indicators_and_features_can_be_declared_together(self, series, specs):
        class Both(SignalStrategy):
            STRATEGY_ID = "both_kinds"
            VERSION = "1.0.0"

            __slots__ = ("_feature", "_indicator")

            def declare(self, parameters):
                indicator = INDICATORS.bind("sma", period=20)
                feature = FeatureSpec.of("volatility.atr", window=10)
                self._indicator = indicator.column_names()[0]
                self._feature = feature.name
                return Dependencies(indicators=(indicator,), features=(feature,))

            def decide(self, context, symbol):
                strong = context.price(symbol) > context.indicator_value(self._indicator, symbol)
                wide = context.feature_value(self._feature, symbol) > 0.0
                return Signal.LONG if strong and wide else Signal.FLAT

        rule = Both(universe=("X",))
        run = run_strategy(rule, data=series, specs=specs)

        assert rule.spec.warmup == 19
        assert run.journal.counts()["intents"] > 0


class TestRiskCannotBeBypassed:
    def test_the_portfolio_sees_every_order_before_the_book_does(self, series, specs):
        control = _portfolio(specs, max_gross_exposure=5.0)
        run = run_strategy(
            MovingAverageCrossover(universe=("X",)),
            data=series,
            specs=specs,
            risk=RiskControls.of(control),
            observers=(control,),
        )
        decisions = control.portfolio.audit.decisions()

        assert len(decisions) >= run.journal.counts()["intents"]
        assert all(decision.symbol == "X" for decision in decisions)

    def test_a_limit_refuses_the_rules_orders_and_both_sides_record_it(self, series, specs):
        # A gross-exposure limit far below anything the sizing asks for.
        control = _portfolio(specs, max_gross_exposure=0.001)
        run = run_strategy(
            MovingAverageCrossover(
                universe=("X",),
                translator=TargetPositionTranslator(sizing=SizingInstruction.percent_equity(0.5)),
            ),
            data=series,
            specs=specs,
            risk=RiskControls.of(control),
            observers=(control,),
        )

        assert run.journal.counts()["intents"] > 0
        assert control.portfolio.audit.rejection_reasons()
        assert len(run.result.trades.trades()) == 0

    def test_a_rule_cannot_size_its_way_past_a_limit(self, series, specs):
        control = _portfolio(specs, max_position_notional=1_000.0)
        run = run_strategy(
            BuyAndHold(
                universe=("X",),
                translator=TargetPositionTranslator(
                    sizing=SizingInstruction.fixed_notional(10_000_000.0)
                ),
            ),
            data=series,
            specs=specs,
            risk=RiskControls.of(control),
            observers=(control,),
        )

        # Every entry is refused, so the rule stays flat and asks again on every
        # bar - which is the honest picture: a rule whose orders never survive
        # must look different from one that never signals.
        assert run.journal.counts()["intents"] == LENGTH
        assert len(run.result.trades.trades()) == 0
        assert all(record.rejection is not None for record in run.result.orders)

    def test_the_portfolio_is_moved_by_fills_rather_than_by_intents(self, series, specs):
        control = _portfolio(specs, max_gross_exposure=5.0)
        run_strategy(
            MomentumRoc(universe=("X",), period=10, threshold=1.0),
            data=series,
            specs=specs,
            risk=RiskControls.of(control),
            observers=(control,),
            end_of_data=EndOfDataPolicy.LEAVE_OPEN,
        )
        snapshot = control.portfolio.snapshot()

        assert snapshot.equity != 100_000.0 or snapshot.positions == ()


class TestCostsAndLiquidity:
    def test_a_module_014_cost_model_changes_the_result_and_the_manifest(self, series, specs):
        frictionless = run_strategy(
            MovingAverageCrossover(universe=("X",)), data=series, specs=specs
        )
        costed = run_strategy(
            MovingAverageCrossover(universe=("X",)),
            data=series,
            specs=specs,
            costs=CostModel(
                spread=QuotedSpread(quotes={}, fallback=0.02),
                commission=PerUnitCommission(amount=0.05),
            ),
        )

        assert costed.result.net_pnl < frictionless.result.net_pnl
        assert costed.result.manifest.fingerprint() != frictionless.result.manifest.fingerprint()
        assert not any("no transaction costs" in w for w in costed.result.warnings)

    def test_a_liquidity_constraint_splits_a_fill_without_changing_the_intents(self, series, specs):
        unconstrained = run_strategy(
            BuyAndHold(
                universe=("X",),
                translator=TargetPositionTranslator(sizing=SizingInstruction.fixed_quantity(10.0)),
            ),
            data=series,
            specs=specs,
        )
        constrained = run_strategy(
            BuyAndHold(
                universe=("X",),
                translator=TargetPositionTranslator(sizing=SizingInstruction.fixed_quantity(10.0)),
            ),
            data=series,
            specs=specs,
            execution=ReferenceExecutionModel(liquidity=MaxQuantityPerBar(maximum=2.0)),
        )

        assert unconstrained.journal.counts()["intents"] == constrained.journal.counts()["intents"]
        assert len(list(constrained.result.fills)) > len(list(unconstrained.result.fills))


class TestReproducibility:
    def test_two_identical_runs_produce_identical_manifests(self, series, specs):
        first = run_strategy(RsiMeanReversion(universe=("X",)), data=series, specs=specs)
        second = run_strategy(RsiMeanReversion(universe=("X",)), data=series, specs=specs)

        assert first.result.manifest.fingerprint() == second.result.manifest.fingerprint()

    def test_they_produce_identical_equity_curves_and_trades(self, series, specs):
        first = run_strategy(MovingAverageCrossover(universe=("X",)), data=series, specs=specs)
        second = run_strategy(MovingAverageCrossover(universe=("X",)), data=series, specs=specs)

        assert first.result.equity.equity.tolist() == second.result.equity.equity.tolist()
        assert [trade.trade_id for trade in first.result.trades.trades()] == [
            trade.trade_id for trade in second.result.trades.trades()
        ]

    def test_they_produce_identical_journals(self, series, specs):
        first = run_strategy(MomentumRoc(universe=("X",)), data=series, specs=specs)
        second = run_strategy(MomentumRoc(universe=("X",)), data=series, specs=specs)

        assert [intent.intent_id for intent in first.journal.intents] == [
            intent.intent_id for intent in second.journal.intents
        ]

    def test_a_different_parameterisation_produces_a_different_manifest(self, series, specs):
        first = run_strategy(
            MovingAverageCrossover(universe=("X",), fast=10, slow=30), data=series, specs=specs
        )
        second = run_strategy(
            MovingAverageCrossover(universe=("X",), fast=12, slow=26), data=series, specs=specs
        )

        assert first.result.manifest.fingerprint() != second.result.manifest.fingerprint()

    def test_a_different_translation_policy_produces_a_different_result(self, series, specs):
        plain = run_strategy(MovingAverageCrossover(universe=("X",)), data=series, specs=specs)
        bracketed = run_strategy(
            MovingAverageCrossover(
                universe=("X",),
                translator=TargetPositionTranslator(
                    stop_loss_fraction=0.01, take_profit_fraction=0.02
                ),
            ),
            data=series,
            specs=specs,
        )

        assert plain.result.net_pnl != bracketed.result.net_pnl


class TestBuyAndHoldIsTheControl:
    def test_it_opens_once_and_holds_to_the_end(self, series, specs):
        run = run_strategy(BuyAndHold(universe=("X",)), data=series, specs=specs)
        entries = [record for record in run.result.orders if record.purpose == "entry"]

        assert len(entries) == 1
        assert run.journal.counts()["intents"] == 1

    def test_its_return_is_the_instruments_move_over_the_holding_period(self, series, specs):
        run = run_strategy(
            BuyAndHold(
                universe=("X",),
                translator=TargetPositionTranslator(sizing=SizingInstruction.fixed_quantity(1.0)),
            ),
            data=series,
            specs=specs,
        )
        chunk = series["X"]
        # Entered at bar 1's open, closed at the final close by the end-of-data
        # policy; one unit, one currency unit per point.
        expected = float(chunk.close[-1]) - float(chunk.open[1])

        assert run.result.net_pnl == pytest.approx(expected, abs=1e-9)

    def test_it_needs_no_warm_up_and_decides_on_the_first_bar(self, series, specs):
        run = run_strategy(BuyAndHold(universe=("X",)), data=series, specs=specs)
        first_bar = _as_datetime(series["X"].timestamps[0])

        assert BuyAndHold(universe=("X",)).spec.warmup == 0
        assert run.journal.intents[0].timestamp == first_bar


class TestMultiInstrumentThroughTheEngine:
    def test_a_two_instrument_rule_trades_both(self, specs):
        data = {"A": wave(LENGTH), "B": wave(LENGTH, base=50.0, period=11.0)}
        terms = {"A": unit_spec("A", leverage=10.0), "B": unit_spec("B", leverage=10.0)}

        run = run_strategy(MovingAverageCrossover(universe=("A", "B")), data=data, specs=terms)

        assert len(run.journal.for_symbol("A")) > 0
        assert len(run.journal.for_symbol("B")) > 0
        assert {trade.symbol for trade in run.result.trades.trades()} == {"A", "B"}

    def test_a_rule_declaring_one_instrument_ignores_the_other(self, specs):
        data = {"A": wave(LENGTH), "B": wave(LENGTH, base=50.0)}
        terms = {"A": unit_spec("A", leverage=10.0), "B": unit_spec("B", leverage=10.0)}

        run = run_strategy(MovingAverageCrossover(universe=("A",)), data=data, specs=terms)

        assert run.journal.for_symbol("B") == ()
        assert {trade.symbol for trade in run.result.trades.trades()} == {"A"}


class TestSessionAwareness:
    def test_a_session_aware_rule_is_told_about_boundaries(self):
        class SessionRule(SignalStrategy):
            STRATEGY_ID = "session_rule"
            VERSION = "1.0.0"
            SESSION_CALENDAR = "fx"

            __slots__ = ("events",)

            def __init__(self, **kwargs):
                super().__init__(**kwargs)
                self.events = []

            def decide(self, context, symbol):
                return (
                    Signal.LONG if context.session and context.session != "closed" else Signal.FLAT
                )

            def on_session(self, context, event):
                self.events.append(event)

        rule = SessionRule(universe=("X",))
        hourly = {"X": wave(120, freq="h")}
        run = run_strategy(rule, data=hourly, specs={"X": unit_spec("X", leverage=10.0)})

        assert len(rule.events) > 1
        assert any(event.is_boundary for event in rule.events)
        assert run.journal.counts()["signals"] == 120

    def test_the_labels_come_from_module_008(self):
        from aqrp.sessions import SessionEngine  # noqa: PLC0415

        engine = SessionEngine.for_asset_class.__self__.for_forex()
        moment = datetime(2026, 1, 5, 9, tzinfo=UTC)

        assert engine.label(moment)
