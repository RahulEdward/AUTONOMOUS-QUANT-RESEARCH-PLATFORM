"""Tests for the Module 002 domain models.

Two kinds of test live here. The first are *sweeps*: properties that must hold
for every model, checked by walking the package's public surface rather than by
listing models by hand - so a model added later is covered automatically and a
model that forgets the convention fails on the day it is written.

The second are the invariant tests, which supply a violation and expect the
refusal. Those are the ones that matter: every rejection below is a real data or
logic defect that, unnoticed, produces a plausible and wrong research result.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, time, timedelta
from typing import Any

import pytest

from aqrp import domain
from aqrp.core.errors import DataIntegrityError, ValidationError
from aqrp.domain import (
    AssetClass,
    Bar,
    BootstrapResult,
    Candle,
    Chart,
    ChartType,
    Checkpoint,
    DataQuality,
    Dataset,
    DomainModel,
    EntrySignal,
    Exchange,
    ExitReason,
    ExitSignal,
    Experiment,
    ExperimentResult,
    ExperimentStatus,
    FailureRecord,
    Feature,
    FeatureVector,
    Indicator,
    Instrument,
    KnowledgeRecord,
    Market,
    MarketRegime,
    MonteCarloResult,
    OptimizationJob,
    OptimizationMethod,
    OptimizationResult,
    Order,
    OrderRequest,
    OrderSide,
    OrderStatus,
    OrderType,
    PerformanceMetrics,
    Portfolio,
    Position,
    PositionStatus,
    Quote,
    Report,
    ReportSection,
    ResearchSession,
    RiskLevel,
    RiskMetrics,
    Session,
    SessionSchedule,
    SessionType,
    Side,
    Signal,
    SignalType,
    Spread,
    Strategy,
    StrategyRule,
    StrategyTemplate,
    StrategyType,
    Tick,
    Timeframe,
    Trade,
    TradeStatistics,
    ValidationResult,
    ValidationStatus,
    WalkForwardResult,
)

pytestmark = pytest.mark.unit

START = datetime(2026, 8, 3, tzinfo=UTC)


def instrument() -> Instrument:
    return Instrument("EURUSD", AssetClass.FX, tick_size=0.00001, contract_size=100_000)


def exchange() -> Exchange:
    return Exchange(
        code="XNYS",
        name="NYSE",
        timezone="America/New_York",
        asset_classes=(AssetClass.EQUITY,),
        schedules=(SessionSchedule(SessionType.REGULAR, time(9, 30), time(16, 0)),),
    )


def trade(**overrides: Any) -> Trade:
    fields: dict[str, Any] = {
        "symbol": "EURUSD",
        "side": Side.BUY,
        "quantity": 1.0,
        "entry_time": START,
        "entry_price": 1.0850,
        "exit_time": START + timedelta(hours=1),
        "exit_price": 1.0870,
        "contract_size": 100_000,
    }
    fields.update(overrides)
    return Trade(**fields)


#: One representative instance of every model the package exports. Kept in one
#: place so the sweeps below cover the whole surface.
def every_model() -> dict[str, DomainModel]:
    """Build one instance of each exported domain model."""
    signal_kwargs = {"timestamp": START, "symbol": "EURUSD"}
    return {
        "Bar": Bar(timestamp=START, open=1.0, high=1.1, low=0.9, close=1.05),
        "Tick": Tick(timestamp=START, price=1.085, size=10.0),
        "Quote": Quote(timestamp=START, bid=1.0849, ask=1.0851),
        "Spread": Spread(timestamp=START, absolute=0.0002, points=20.0, basis_points=1.8),
        "Instrument": instrument(),
        "Timeframe": Timeframe.parse("1h"),
        "SessionSchedule": SessionSchedule(SessionType.REGULAR, time(9, 30), time(16, 0)),
        "Session": Session(
            session_type=SessionType.REGULAR,
            opens_at=START,
            closes_at=START + timedelta(hours=6),
        ),
        "Exchange": exchange(),
        "Market": Market(
            identifier="xnys:equity",
            exchange=exchange(),
            asset_class=AssetClass.EQUITY,
        ),
        "OrderRequest": OrderRequest(symbol="EURUSD", side=Side.BUY, quantity=1.0),
        "Order": Order(
            order_id="v-1", request=OrderRequest(symbol="EURUSD", side=Side.BUY, quantity=1.0)
        ),
        "OrderResult": domain.OrderResult(
            order_id="v-1",
            symbol="EURUSD",
            side=Side.BUY,
            status=OrderStatus.CANCELLED,
            requested_quantity=1.0,
        ),
        "Position": Position(
            symbol="EURUSD", side=Side.BUY, quantity=1.0, average_entry_price=1.085
        ),
        "Trade": trade(),
        "Signal": Signal(signal_type=SignalType.ENTRY_LONG, **signal_kwargs),
        "EntrySignal": EntrySignal(signal_type=SignalType.ENTRY_LONG, **signal_kwargs),
        "ExitSignal": ExitSignal(signal_type=SignalType.EXIT_LONG, **signal_kwargs),
        "Indicator": Indicator(name="sma", parameters={"period": 20}),
        "Feature": Feature(name="sma_20", source="sma"),
        "FeatureVector": FeatureVector(timestamp=START, symbol="EURUSD", entries=(("a", 1.0),)),
        "StrategyRule": StrategyRule(
            name="entry", condition="a > b", signal_type=SignalType.ENTRY_LONG
        ),
        "Strategy": Strategy(name="s", strategy_type=StrategyType.MOMENTUM),
        "StrategyTemplate": StrategyTemplate(name="t", strategy_type=StrategyType.MOMENTUM),
        "Experiment": Experiment(experiment_id="exp-1", name="e", hypothesis="h"),
        "ExperimentResult": ExperimentResult(
            run_id="run-1", experiment_id="exp-1", status=ExperimentStatus.COMPLETED
        ),
        "OptimizationJob": OptimizationJob(
            experiment_id="exp-1", method=OptimizationMethod.GRID, objective="sharpe"
        ),
        "OptimizationResult": OptimizationResult(job_id="opt-1", status=ExperimentStatus.COMPLETED),
        "Checkpoint": Checkpoint(checkpoint_id="ck-1", run_id="run-1"),
        "ValidationResult": ValidationResult(gate="g", status=ValidationStatus.PASSED),
        "WalkForwardResult": WalkForwardResult(subject_id="s", status=ValidationStatus.PASSED),
        "MonteCarloResult": MonteCarloResult(
            subject_id="s", status=ValidationStatus.PASSED, statistic="sharpe"
        ),
        "BootstrapResult": BootstrapResult(subject_id="s", statistic="sharpe"),
        "PerformanceMetrics": PerformanceMetrics(),
        "RiskMetrics": RiskMetrics(),
        "TradeStatistics": TradeStatistics(),
        "Portfolio": Portfolio(timestamp=START),
        "DataQuality": DataQuality(),
        "Dataset": Dataset(
            dataset_id="d-1",
            provider="v",
            symbol="EURUSD",
            asset_class=AssetClass.FX,
            timeframe=Timeframe.parse("1m"),
            start=START,
            end=START + timedelta(days=1),
        ),
        "ResearchSession": ResearchSession(session_id="ses-1", goal="g"),
        "KnowledgeRecord": KnowledgeRecord(claim="c"),
        "FailureRecord": FailureRecord(subject="s", category="overfit", reason="r"),
        "ReportSection": ReportSection(title="t"),
        "Report": Report(report_id="rep-1", title="t"),
        "Chart": Chart(chart_id="cht-1", chart_type=ChartType.EQUITY_CURVE, title="t"),
    }


MODELS = every_model()


class TestEveryModel:
    """Properties that must hold for every model in the package."""

    @pytest.mark.parametrize("name", sorted(MODELS))
    def test_round_trips_through_a_dictionary(self, name: str):
        model = MODELS[name]
        assert type(model).from_dict(model.to_dict()) == model

    @pytest.mark.parametrize("name", sorted(MODELS))
    def test_round_trips_through_json(self, name: str):
        model = MODELS[name]
        assert type(model).from_json(model.to_json()) == model

    @pytest.mark.parametrize("name", sorted(MODELS))
    def test_round_trips_through_a_versioned_envelope(self, name: str):
        model = MODELS[name]
        assert type(model).from_envelope(model.to_envelope()) == model

    @pytest.mark.parametrize("name", sorted(MODELS))
    def test_is_hashable(self, name: str):
        # Every model must be usable as a dict key and a cache key. A mapping
        # field left in the comparison set silently breaks this.
        assert isinstance(hash(MODELS[name]), int)

    @pytest.mark.parametrize("name", sorted(MODELS))
    def test_is_frozen(self, name: str):
        model = MODELS[name]
        first_field = dataclasses.fields(model)[0].name  # type: ignore[arg-type]
        with pytest.raises(AttributeError):
            setattr(model, first_field, None)

    @pytest.mark.parametrize("name", sorted(MODELS))
    def test_publishes_a_schema(self, name: str):
        schema = type(MODELS[name]).json_schema()
        assert schema["type"] == "object"
        assert schema["properties"]

    @pytest.mark.parametrize("name", sorted(MODELS))
    def test_fingerprint_is_stable(self, name: str):
        model = MODELS[name]
        assert model.fingerprint() == type(model).from_dict(model.to_dict()).fingerprint()

    def test_the_sweep_covers_every_exported_model(self):
        # Without this, a model added later would be silently uncovered.
        # Compared as classes rather than names, so an alias such as `Candle`
        # counts as covered by the class it aliases.
        exported = {
            getattr(domain, name)
            for name in domain.__all__
            if isinstance(getattr(domain, name), type)
            and issubclass(getattr(domain, name), DomainModel)
            and getattr(domain, name) is not DomainModel
        }
        covered = {type(model) for model in MODELS.values()}
        missing = sorted(cls.__name__ for cls in exported - covered)
        assert missing == []


class TestMarketModels:
    def test_sessions_convert_local_time_to_utc(self):
        sessions = exchange().sessions_on(datetime(2026, 8, 3, tzinfo=UTC).date())
        assert sessions[0].opens_at == datetime(2026, 8, 3, 13, 30, tzinfo=UTC)

    def test_a_holiday_has_no_sessions(self):
        venue = exchange().replace(holidays=(datetime(2026, 8, 3, tzinfo=UTC).date(),))
        assert venue.sessions_on(datetime(2026, 8, 3, tzinfo=UTC).date()) == ()

    def test_a_weekend_has_no_sessions(self):
        # 2026-08-08 is a Saturday.
        assert exchange().sessions_on(datetime(2026, 8, 8, tzinfo=UTC).date()) == ()

    def test_a_continuous_venue_is_always_open(self):
        crypto = Exchange(code="X", name="Crypto", continuous=True)
        assert crypto.is_open(datetime(2026, 8, 9, 3, tzinfo=UTC))

    def test_an_unknown_timezone_is_refused(self):
        with pytest.raises(ValidationError, match="timezone"):
            Exchange(code="X", name="X", timezone="Mars/Olympus", continuous=True)

    def test_a_non_continuous_venue_needs_a_schedule(self):
        with pytest.raises(ValidationError, match="session schedule"):
            Exchange(code="X", name="X")

    def test_a_market_must_match_its_venue_asset_classes(self):
        with pytest.raises(ValidationError, match="asset class"):
            Market(identifier="x", exchange=exchange(), asset_class=AssetClass.CRYPTO)

    def test_a_session_crossing_midnight_reports_its_true_length(self):
        overnight = SessionSchedule(SessionType.OVERNIGHT, time(22, 0), time(6, 0))
        assert overnight.crosses_midnight
        assert overnight.duration_minutes == 480


class TestMarketData:
    def test_candle_is_the_same_object_as_bar(self):
        # Not a parallel type with its own invariants to keep in step.
        assert Candle is Bar

    def test_a_crossed_quote_is_refused(self):
        # Accepting one would let a backtest buy below the price it sells at.
        with pytest.raises(DataIntegrityError, match="crossed"):
            Quote(timestamp=START, bid=1.09, ask=1.08)

    def test_quote_derives_the_spread_in_every_unit(self):
        quote = Quote(timestamp=START, bid=1.0849, ask=1.0851)
        spread = Spread.from_quote(quote, instrument())
        assert spread.absolute == pytest.approx(0.0002)
        assert spread.points == pytest.approx(20.0)
        assert spread.basis_points == pytest.approx(quote.spread_bps)

    def test_quote_prices_the_correct_side(self):
        quote = Quote(timestamp=START, bid=1.0849, ask=1.0851)
        assert quote.price_for(Side.BUY) == quote.ask
        assert quote.price_for(Side.SELL) == quote.bid

    def test_a_non_positive_tick_price_is_refused(self):
        with pytest.raises(DataIntegrityError):
            Tick(timestamp=START, price=0.0)

    def test_quote_imbalance_is_neutral_without_sizes(self):
        assert Quote(timestamp=START, bid=1.0, ask=1.1).imbalance == 0.0


class TestOrders:
    def test_a_limit_order_needs_a_limit_price(self):
        with pytest.raises(ValidationError, match="limit price"):
            OrderRequest(symbol="EURUSD", side=Side.BUY, quantity=1.0, order_type=OrderType.LIMIT)

    def test_a_market_order_rejects_a_limit_price(self):
        # A price silently dropped is a strategy behaving differently from its
        # author's intent.
        with pytest.raises(ValidationError, match="does not use one"):
            OrderRequest(symbol="EURUSD", side=Side.BUY, quantity=1.0, limit_price=1.08)

    def test_a_negative_quantity_is_refused(self):
        with pytest.raises(ValidationError, match="positive"):
            OrderRequest(symbol="EURUSD", side=Side.BUY, quantity=-1.0)

    def test_identical_requests_share_a_client_order_id(self):
        first = OrderRequest(symbol="EURUSD", side=Side.BUY, quantity=1.0)
        second = OrderRequest(symbol="EURUSD", side=Side.BUY, quantity=1.0)
        assert first.client_order_id == second.client_order_id

    def test_an_over_filled_order_is_refused(self):
        request = OrderRequest(symbol="EURUSD", side=Side.BUY, quantity=1.0)
        with pytest.raises(ValidationError, match="beyond its requested"):
            Order(order_id="v-1", request=request, filled_quantity=2.0, average_fill_price=1.0)

    def test_a_filled_status_must_match_the_filled_quantity(self):
        request = OrderRequest(symbol="EURUSD", side=Side.BUY, quantity=2.0)
        with pytest.raises(ValidationError, match="marked filled"):
            Order(
                order_id="v-1",
                request=request,
                status=OrderStatus.FILLED,
                filled_quantity=1.0,
                average_fill_price=1.0,
            )

    def test_a_rejection_must_record_a_reason(self):
        with pytest.raises(ValidationError, match="must record why"):
            domain.OrderResult(
                order_id="v-1",
                symbol="EURUSD",
                side=Side.BUY,
                status=OrderStatus.REJECTED,
                requested_quantity=1.0,
            )

    def test_a_result_records_a_terminal_status_only(self):
        with pytest.raises(ValidationError, match="terminal"):
            domain.OrderResult(
                order_id="v-1",
                symbol="EURUSD",
                side=Side.BUY,
                status=OrderStatus.ACCEPTED,
                requested_quantity=1.0,
            )

    def test_slippage_is_signed_against_the_side(self):
        buy = domain.OrderResult(
            order_id="v-1",
            symbol="EURUSD",
            side=Side.BUY,
            status=OrderStatus.FILLED,
            requested_quantity=1.0,
            filled_quantity=1.0,
            average_price=1.0852,
            reference_price=1.0850,
        )
        sell = buy.replace(side=Side.SELL)
        assert buy.slippage_per_unit == pytest.approx(0.0002)
        assert sell.slippage_per_unit == pytest.approx(-0.0002)

    def test_order_side_is_the_same_object_as_side(self):
        assert OrderSide is Side


class TestPositionsAndTrades:
    def test_a_stop_on_the_wrong_side_is_refused(self):
        # It would trigger immediately and turn the strategy into a fee generator.
        with pytest.raises(ValidationError, match="stop loss"):
            Position(
                symbol="EURUSD",
                side=Side.BUY,
                quantity=1.0,
                average_entry_price=1.085,
                stop_loss=1.09,
            )

    def test_a_target_on_the_wrong_side_is_refused(self):
        with pytest.raises(ValidationError, match="take profit"):
            Position(
                symbol="EURUSD",
                side=Side.SELL,
                quantity=1.0,
                average_entry_price=1.085,
                take_profit=1.09,
            )

    def test_unrealised_profit_uses_the_contract_size(self):
        position = Position(
            symbol="EURUSD",
            side=Side.BUY,
            quantity=1.0,
            average_entry_price=1.0850,
            contract_size=100_000,
        )
        assert position.unrealised_pnl(1.0860) == pytest.approx(100.0)

    def test_a_short_position_profits_when_the_price_falls(self):
        position = Position(
            symbol="EURUSD",
            side=Side.SELL,
            quantity=1.0,
            average_entry_price=1.0850,
            contract_size=100_000,
        )
        assert position.unrealised_pnl(1.0840) == pytest.approx(100.0)

    def test_stop_and_target_detection(self):
        position = Position(
            symbol="EURUSD",
            side=Side.BUY,
            quantity=1.0,
            average_entry_price=1.085,
            stop_loss=1.080,
            take_profit=1.095,
        )
        assert position.is_stop_hit(1.079)
        assert position.is_target_hit(1.096)
        assert not position.is_stop_hit(1.086)

    def test_an_exit_before_its_entry_is_refused(self):
        with pytest.raises(ValidationError, match="precedes its entry"):
            trade(exit_time=START - timedelta(hours=1))

    def test_a_gross_positive_net_negative_trade_is_a_loss(self):
        # Counting it as a win would inflate every hit rate the platform reports.
        losing = trade(commission=500.0)
        assert losing.gross_pnl > 0
        assert not losing.is_winner

    def test_forced_exits_are_identified(self):
        assert trade(exit_reason=ExitReason.BACKTEST_END).is_forced_exit
        assert not trade(exit_reason=ExitReason.TAKE_PROFIT).is_forced_exit

    def test_identical_trades_share_an_identifier(self):
        assert trade().trade_id == trade().trade_id


class TestSignals:
    def test_a_score_outside_the_unit_interval_is_refused(self):
        with pytest.raises(ValidationError, match=r"\[0, 1\]"):
            Signal(
                signal_type=SignalType.ENTRY_LONG,
                timestamp=START,
                symbol="EURUSD",
                strength=1.5,
            )

    def test_an_entry_signal_rejects_an_exit_type(self):
        with pytest.raises(ValidationError, match="entry signal type"):
            EntrySignal(signal_type=SignalType.EXIT_LONG, timestamp=START, symbol="EURUSD")

    def test_an_exit_signal_rejects_an_entry_type(self):
        with pytest.raises(ValidationError, match="exit signal type"):
            ExitSignal(signal_type=SignalType.ENTRY_LONG, timestamp=START, symbol="EURUSD")

    def test_a_stop_on_the_wrong_side_of_the_reference_is_refused(self):
        with pytest.raises(ValidationError, match="stop loss"):
            EntrySignal(
                signal_type=SignalType.ENTRY_LONG,
                timestamp=START,
                symbol="EURUSD",
                reference_price=1.085,
                stop_loss=1.09,
            )

    def test_same_bar_executability_follows_the_price_field(self):
        # The property the validation layer reads instead of inspecting source.
        opening = Signal(
            signal_type=SignalType.ENTRY_LONG,
            timestamp=START,
            symbol="EURUSD",
            price_field=domain.PriceField.OPEN,
        )
        closing = opening.replace(price_field=domain.PriceField.CLOSE)
        assert opening.is_same_bar_executable
        assert not closing.is_same_bar_executable

    def test_an_out_of_range_exit_fraction_is_refused(self):
        with pytest.raises(ValidationError, match=r"\(0, 1\]"):
            ExitSignal(
                signal_type=SignalType.EXIT_LONG,
                timestamp=START,
                symbol="EURUSD",
                fraction=0.0,
            )


class TestFeaturesAndStrategies:
    def test_an_input_feature_may_not_read_future_bars(self):
        with pytest.raises(ValidationError, match="future bars"):
            Feature(name="peek", source="close", lookahead_periods=3)

    def test_a_label_may_read_future_bars(self):
        label = Feature(name="fwd", source="close", lookahead_periods=5, is_label=True)
        assert not label.is_leak_free

    def test_a_strategy_refuses_a_leaking_input_feature(self):
        label = Feature(name="fwd", source="close", lookahead_periods=5, is_label=True)
        with pytest.raises(ValidationError, match="future bars"):
            Strategy(name="s", strategy_type=StrategyType.MOMENTUM, features=(label,))

    def test_indicator_identity_is_deterministic(self):
        first = Indicator(name="sma", parameters={"period": 20, "field": "close"})
        second = Indicator(name="sma", parameters={"field": "close", "period": 20})
        assert first.identifier == second.identifier
        assert first == second

    def test_feature_vector_rejects_duplicate_names(self):
        with pytest.raises(ValidationError, match="duplicate"):
            FeatureVector(timestamp=START, symbol="EURUSD", entries=(("a", 1.0), ("a", 2.0)))

    def test_feature_vector_refuses_to_substitute_a_missing_value(self):
        # Feeding a model a value it never saw in training is worse than failing.
        vector = FeatureVector.from_mapping(timestamp=START, symbol="EURUSD", values={"a": 1.0})
        with pytest.raises(ValidationError, match="missing"):
            vector.as_tuple(("a", "b"))

    def test_feature_vector_orders_values_for_a_model(self):
        vector = FeatureVector.from_mapping(
            timestamp=START, symbol="EURUSD", values={"b": 2.0, "a": 1.0}
        )
        assert vector.as_tuple(("b", "a")) == (2.0, 1.0)

    def test_strategy_identity_ignores_the_name(self):
        # Renaming a strategy does not make it a different rule; an optimiser
        # must recognise the duplicate.
        rule = StrategyRule(name="e", condition="a > b", signal_type=SignalType.ENTRY_LONG)
        first = Strategy(name="one", strategy_type=StrategyType.MOMENTUM, rules=(rule,))
        second = Strategy(name="two", strategy_type=StrategyType.MOMENTUM, rules=(rule,))
        assert first.identifier == second.identifier

    def test_rules_are_ordered_deterministically(self):
        late = StrategyRule(name="b", condition="x", signal_type=SignalType.ENTRY_LONG, priority=2)
        early = StrategyRule(name="a", condition="y", signal_type=SignalType.ENTRY_LONG, priority=1)
        strategy = Strategy(name="s", strategy_type=StrategyType.MOMENTUM, rules=(late, early))
        assert [rule.name for rule in strategy.entry_rules] == ["a", "b"]

    def test_disabled_rules_are_excluded_but_retained(self):
        disabled = StrategyRule(
            name="a", condition="x", signal_type=SignalType.ENTRY_LONG, enabled=False
        )
        strategy = Strategy(name="s", strategy_type=StrategyType.MOMENTUM, rules=(disabled,))
        assert strategy.entry_rules == ()
        assert len(strategy.rules) == 1

    def test_undeclared_rule_references_are_reported(self):
        rule = StrategyRule(
            name="e", condition="rsi_14 < oversold", signal_type=SignalType.ENTRY_LONG
        )
        strategy = Strategy(name="s", strategy_type=StrategyType.MOMENTUM, rules=(rule,))
        assert strategy.undeclared_references() == frozenset({"rsi_14", "oversold"})

    def test_a_template_refuses_an_undeclared_parameter(self):
        template = StrategyTemplate(
            name="t", strategy_type=StrategyType.MOMENTUM, free_parameters=("a",)
        )
        with pytest.raises(ValidationError, match="not declared free"):
            template.instantiate({"b": 1})

    def test_a_template_refuses_a_parameter_with_no_value(self):
        template = StrategyTemplate(
            name="t", strategy_type=StrategyType.MOMENTUM, free_parameters=("a",)
        )
        with pytest.raises(ValidationError, match="neither a value nor a default"):
            template.instantiate({})

    def test_instantiation_records_the_search_dimensionality(self):
        template = StrategyTemplate(
            name="t",
            strategy_type=StrategyType.MOMENTUM,
            free_parameters=("a", "b"),
            defaults={"a": 1, "b": 2},
        )
        assert template.instantiate({}).free_parameter_count == 2


class TestResearchRecords:
    def test_an_experiment_must_state_a_hypothesis(self):
        with pytest.raises(ValidationError, match="hypothesis"):
            Experiment(experiment_id="e", name="n", hypothesis="")

    def test_out_of_order_lifecycle_timestamps_are_refused(self):
        with pytest.raises(ValidationError, match="out of order"):
            Experiment(
                experiment_id="e",
                name="n",
                hypothesis="h",
                started_at=START,
                finished_at=START - timedelta(hours=1),
            )

    def test_a_failed_run_must_record_why(self):
        with pytest.raises(ValidationError, match="failed"):
            ExperimentResult(run_id="r", experiment_id="e", status=ExperimentStatus.FAILED)

    def test_reproducibility_requires_fingerprint_and_version(self):
        incomplete = ExperimentResult(
            run_id="r", experiment_id="e", status=ExperimentStatus.COMPLETED
        )
        complete = incomplete.replace(config_fingerprint="a1", code_version="0.2.0")
        assert not incomplete.is_reproducible
        assert complete.is_reproducible

    def test_a_run_cannot_both_support_and_contradict_a_claim(self):
        with pytest.raises(ValidationError, match="both support and contradict"):
            KnowledgeRecord(claim="c", supporting_run_ids=("r-1",), contradicting_run_ids=("r-1",))

    def test_identical_claims_share_a_record_id(self):
        first = KnowledgeRecord(claim="RSI does not predict returns.")
        second = KnowledgeRecord(claim="RSI  does not   predict returns.")
        assert first.record_id == second.record_id

    def test_a_failure_record_needs_a_reason(self):
        with pytest.raises(ValidationError, match="reason"):
            FailureRecord(subject="s", category="overfit", reason="")

    def test_a_session_stops_at_whichever_limit_binds_first(self):
        budget_bound = ResearchSession(
            session_id="s",
            goal="g",
            compute_budget_seconds=100.0,
            compute_used_seconds=100.0,
        )
        count_bound = ResearchSession(
            session_id="s", goal="g", max_experiments=1, experiment_ids=("e-1",)
        )
        assert not budget_bound.has_capacity
        assert not count_bound.has_capacity

    def test_a_completed_session_must_record_a_conclusion(self):
        with pytest.raises(ValidationError, match="conclusion"):
            ResearchSession(session_id="s", goal="g", status=ExperimentStatus.COMPLETED)


class TestValidationRecords:
    def test_a_non_passing_verdict_must_explain_itself(self):
        with pytest.raises(ValidationError, match="explain itself"):
            ValidationResult(gate="g", status=ValidationStatus.FAILED)

    def test_significance_needs_a_measured_p_value(self):
        # Absence of a test is not evidence of significance.
        assert not ValidationResult(gate="g", status=ValidationStatus.PASSED).is_significant

    def test_walk_forward_efficiency_is_the_overfitting_signal(self):
        result = WalkForwardResult(
            subject_id="s",
            status=ValidationStatus.PASSED,
            in_sample=PerformanceMetrics(annualised_return=0.20),
            out_of_sample=PerformanceMetrics(annualised_return=0.05),
        )
        assert result.efficiency == pytest.approx(0.25)

    def test_leak_control_requires_purging_and_an_embargo(self):
        neither = WalkForwardResult(subject_id="s", status=ValidationStatus.PASSED)
        both = neither.replace(purged=True, embargo_periods=5)
        assert not neither.is_leak_controlled
        assert both.is_leak_controlled

    def test_more_folds_passing_than_ran_is_refused(self):
        with pytest.raises(ValidationError, match="more folds passed"):
            WalkForwardResult(
                subject_id="s", status=ValidationStatus.PASSED, folds=2, folds_passed=3
            )

    def test_a_point_estimate_outside_its_interval_is_refused(self):
        with pytest.raises(ValidationError, match="outside its own"):
            BootstrapResult(
                subject_id="s",
                statistic="sharpe",
                point_estimate=3.0,
                lower_bound=0.0,
                upper_bound=1.0,
            )

    def test_an_interval_containing_zero_is_not_significant(self):
        spanning = BootstrapResult(
            subject_id="s",
            statistic="sharpe",
            point_estimate=0.5,
            lower_bound=-0.2,
            upper_bound=1.2,
        )
        assert not spanning.excludes_zero

    def test_an_ordinary_bootstrap_is_flagged(self):
        # block_size == 1 assumes independence, which returns do not have.
        assert not BootstrapResult(subject_id="s", statistic="x").is_block_bootstrap


class TestMetricsAndPortfolio:
    def test_a_negative_drawdown_is_refused(self):
        # Always a sign error upstream; it would invert every derived ratio.
        with pytest.raises(ValidationError, match=r"\[0, 1\]"):
            PerformanceMetrics(max_drawdown=-0.1)

    def test_metrics_are_comparable_only_on_matching_conventions(self):
        daily = PerformanceMetrics(periods_per_year=252)
        hourly = PerformanceMetrics(periods_per_year=6_048)
        assert daily.is_comparable_with(daily.replace(sharpe_ratio=2.0))
        assert not daily.is_comparable_with(hourly)

    def test_conditional_value_at_risk_cannot_be_below_value_at_risk(self):
        with pytest.raises(ValidationError, match="below value at risk"):
            RiskMetrics(value_at_risk=0.05, conditional_value_at_risk=0.02)

    @pytest.mark.parametrize(
        ("drawdown", "level"),
        [
            (0.02, RiskLevel.MINIMAL),
            (0.08, RiskLevel.LOW),
            (0.20, RiskLevel.MODERATE),
            (0.35, RiskLevel.HIGH),
            (0.60, RiskLevel.SEVERE),
        ],
    )
    def test_risk_level_is_graded_on_drawdown(self, drawdown: float, level: RiskLevel):
        assert RiskMetrics(max_drawdown=drawdown).level is level

    def test_severe_risk_halts_trading(self):
        assert RiskMetrics(max_drawdown=0.7).blocks_trading

    def test_profit_factor_is_zero_with_no_losses(self):
        # Not infinity: a strategy with no losing trades has not been tested
        # against the case that matters.
        assert TradeStatistics(gross_profit=100.0).profit_factor == 0.0

    def test_statistics_aggregate_from_trades(self):
        trades = (
            trade(),
            trade(
                exit_price=1.0840,
                entry_time=START + timedelta(hours=2),
                exit_time=START + timedelta(hours=3),
            ),
        )
        stats = TradeStatistics.from_trades(trades)
        assert stats.total_trades == 2
        assert stats.winning_trades == 1
        assert stats.losing_trades == 1

    def test_empty_statistics_are_all_zero_rather_than_an_error(self):
        assert TradeStatistics.from_trades(()).total_trades == 0

    def test_portfolio_equity_is_cash_plus_exposure(self):
        position = Position(symbol="EURUSD", side=Side.BUY, quantity=1.0, average_entry_price=1.085)
        portfolio = Portfolio(
            timestamp=START,
            cash=1000.0,
            positions=(position,),
            position_values=(500.0,),
            initial_capital=1000.0,
        )
        assert portfolio.equity == 1500.0
        assert portfolio.total_return == pytest.approx(0.5)

    def test_misaligned_position_values_are_refused(self):
        position = Position(symbol="EURUSD", side=Side.BUY, quantity=1.0, average_entry_price=1.085)
        with pytest.raises(ValidationError, match="not aligned"):
            Portfolio(timestamp=START, positions=(position,), position_values=())

    def test_duplicate_symbols_are_refused(self):
        position = Position(symbol="EURUSD", side=Side.BUY, quantity=1.0, average_entry_price=1.085)
        with pytest.raises(ValidationError, match="more than one position"):
            Portfolio(
                timestamp=START,
                positions=(position, position),
                position_values=(1.0, 1.0),
            )

    def test_the_equity_identity_is_checkable(self):
        portfolio = Portfolio(timestamp=START, cash=1000.0)
        portfolio.check_identity(1000.0)
        with pytest.raises(ValidationError, match="does not match"):
            portfolio.check_identity(999.0)


class TestArtifacts:
    def test_a_report_without_provenance_may_not_be_cited(self):
        assert not Report(report_id="r", title="t").has_provenance

    def test_duplicate_section_ordering_is_refused(self):
        with pytest.raises(ValidationError, match="duplicate ordering"):
            Report(
                report_id="r",
                title="t",
                sections=(
                    ReportSection(title="a", order=1),
                    ReportSection(title="b", order=1),
                ),
            )

    def test_sections_render_in_order(self):
        report = Report(
            report_id="r",
            title="t",
            sections=(
                ReportSection(title="second", order=2),
                ReportSection(title="first", order=1),
            ),
        )
        assert [s.title for s in report.ordered_sections] == ["first", "second"]

    def test_a_chart_without_a_data_fingerprint_is_not_reproducible(self):
        chart = Chart(chart_id="c", chart_type=ChartType.PRICE, title="t")
        assert not chart.is_deterministic
        assert chart.replace(data_fingerprint="abc").is_deterministic

    def test_duplicate_series_names_are_refused(self):
        with pytest.raises(ValidationError, match="unique"):
            Chart(
                chart_id="c",
                chart_type=ChartType.LINE,
                title="t",
                series_names=("a", "a"),
            )


class TestDatasets:
    def test_coverage_is_checkable_before_a_request(self):
        dataset = Dataset(
            dataset_id="d",
            provider="v",
            symbol="EURUSD",
            asset_class=AssetClass.FX,
            timeframe=Timeframe.parse("1m"),
            start=START,
            end=START + timedelta(days=10),
        )
        assert dataset.covers(START, START + timedelta(days=5))
        assert not dataset.covers(START - timedelta(days=1), START)

    def test_an_unfingerprinted_dataset_may_not_back_a_result(self):
        dataset = Dataset(
            dataset_id="d",
            provider="v",
            symbol="EURUSD",
            asset_class=AssetClass.FX,
            timeframe=Timeframe.parse("1m"),
            start=START,
            end=START + timedelta(days=1),
        )
        assert not dataset.is_usable_for_research
        assert dataset.replace(content_fingerprint="abc").is_usable_for_research

    def test_more_bars_than_the_calendar_expects_is_refused(self):
        with pytest.raises(ValidationError, match="more bars"):
            DataQuality(expected_bars=100, actual_bars=101)


class TestEnums:
    def test_side_arithmetic(self):
        assert Side.BUY.sign == 1
        assert Side.SELL.opposite is Side.BUY

    def test_risk_levels_order_by_rank_not_alphabetically(self):
        # StrEnum sorts lexically, which would put "high" below "low".
        ordered = sorted(RiskLevel, key=lambda level: level.rank)
        assert ordered[0] is RiskLevel.MINIMAL
        assert ordered[-1] is RiskLevel.SEVERE

    def test_signal_type_implies_a_side_where_it_can(self):
        assert SignalType.ENTRY_LONG.side is Side.BUY
        assert SignalType.EXIT_LONG.side is Side.SELL
        assert SignalType.REVERSE.side is None

    def test_order_status_terminality(self):
        assert OrderStatus.FILLED.is_terminal
        assert OrderStatus.PARTIALLY_FILLED.is_working
        assert not OrderStatus.PENDING.is_terminal

    def test_exit_reasons_distinguish_strategy_decisions(self):
        assert ExitReason.TAKE_PROFIT.is_strategy_driven
        assert not ExitReason.MARGIN_CALL.is_strategy_driven

    def test_validation_status_acceptability(self):
        assert ValidationStatus.WARNING.is_acceptable
        assert not ValidationStatus.INCONCLUSIVE.is_acceptable
        assert not ValidationStatus.NOT_RUN.is_acceptable

    def test_asset_class_properties(self):
        assert AssetClass.FUTURE.has_expiry
        assert AssetClass.CRYPTO.trades_continuously
        assert not AssetClass.EQUITY.trades_continuously

    def test_market_regime_defaults_to_unknown_not_trending(self):
        assert KnowledgeRecord(claim="c").regime is MarketRegime.UNKNOWN

    def test_position_status_values_are_plain_strings(self):
        assert PositionStatus.OPEN == "open"
