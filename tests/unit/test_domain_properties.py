"""Tests for the derived properties of the domain models.

Every property here is something a report, a risk check or an optimiser will
read, and each one has a defined answer for the degenerate case - an empty
portfolio, a strategy with no trades, an interval with no dispersion. Those
answers are chosen deliberately (usually a conservative zero rather than an
infinity or a NaN) and are asserted here, because a report that renders ``inf``
is a report nobody trusts.
"""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta

import pytest

from aqrp.core.errors import ValidationError
from aqrp.domain import (
    AssetClass,
    Bar,
    BootstrapResult,
    Chart,
    ChartType,
    Checkpoint,
    DataQuality,
    Dataset,
    Exchange,
    ExitReason,
    Experiment,
    ExperimentResult,
    ExperimentStatus,
    Feature,
    FeatureVector,
    Indicator,
    Instrument,
    KnowledgeRecord,
    Market,
    MonteCarloResult,
    OptimizationJob,
    OptimizationMethod,
    OptimizationResult,
    Order,
    OrderRequest,
    OrderResult,
    OrderStatus,
    OrderType,
    PerformanceMetrics,
    Portfolio,
    Position,
    PriceField,
    Quote,
    Report,
    ReportSection,
    ResearchSession,
    RiskMetrics,
    Session,
    SessionSchedule,
    SessionType,
    Side,
    SignalType,
    Spread,
    Strategy,
    StrategyRule,
    StrategyType,
    Tick,
    Timeframe,
    Trade,
    TradeStatistics,
    ValidationResult,
    ValidationStatus,
)

pytestmark = pytest.mark.unit

START = datetime(2026, 8, 3, tzinfo=UTC)


def position(symbol: str = "EURUSD", **overrides: object) -> Position:
    fields: dict[str, object] = {
        "symbol": symbol,
        "side": Side.BUY,
        "quantity": 1.0,
        "average_entry_price": 1.0850,
        "contract_size": 100_000,
    }
    fields.update(overrides)
    return Position(**fields)  # type: ignore[arg-type]


class TestPortfolioProperties:
    def test_an_empty_portfolio_is_flat_with_no_exposure(self):
        empty = Portfolio(timestamp=START)
        assert empty.is_flat
        assert empty.exposure == 0.0
        assert empty.gross_exposure == 0.0
        assert empty.open_symbols == ()

    def test_gross_exposure_counts_shorts_positively(self):
        # Net exposure can be near zero while the book is very large; a risk
        # limit needs the gross figure.
        book = Portfolio(
            timestamp=START,
            positions=(position("EURUSD"), position("GBPUSD", side=Side.SELL)),
            position_values=(100_000.0, -95_000.0),
        )
        assert book.exposure == pytest.approx(5_000.0)
        assert book.gross_exposure == pytest.approx(195_000.0)

    def test_leverage_is_zero_at_or_below_zero_equity(self):
        # A portfolio at zero equity has no meaningful leverage; it has a
        # margin call.
        wiped_out = Portfolio(
            timestamp=START,
            cash=-100_000.0,
            positions=(position(),),
            position_values=(100_000.0,),
        )
        assert wiped_out.leverage == 0.0

    def test_leverage_is_gross_exposure_over_equity(self):
        book = Portfolio(
            timestamp=START,
            cash=50_000.0,
            positions=(position(),),
            position_values=(100_000.0,),
        )
        assert book.leverage == pytest.approx(100_000.0 / 150_000.0)

    def test_concentration_is_zero_for_an_empty_book(self):
        assert Portfolio(timestamp=START).concentration() == 0.0

    def test_concentration_is_the_largest_share_of_gross_exposure(self):
        book = Portfolio(
            timestamp=START,
            positions=(position("EURUSD"), position("GBPUSD")),
            position_values=(75_000.0, 25_000.0),
        )
        assert book.concentration() == pytest.approx(0.75)

    def test_lookup_by_symbol_is_case_insensitive_and_total(self):
        book = Portfolio(timestamp=START, positions=(position(),), position_values=(1_000.0,))
        assert book.position_for("eurusd") is not None
        assert book.value_for("EURUSD") == 1_000.0
        assert book.position_for("GBPUSD") is None
        assert book.value_for("GBPUSD") == 0.0

    def test_total_return_is_zero_without_recorded_capital(self):
        # Undefined rather than zero; the caller checks initial_capital.
        assert Portfolio(timestamp=START, cash=500.0).total_return == 0.0

    def test_the_opening_snapshot_holds_everything_as_cash(self):
        opening = Portfolio.opening(timestamp=START, initial_capital=100_000.0, run_id="run-1")
        assert opening.equity == 100_000.0
        assert opening.is_flat
        assert opening.net_pnl == 0.0


class TestPositionProperties:
    def test_signed_quantity_follows_the_side(self):
        assert position().signed_quantity == 1.0
        assert position(side=Side.SELL).signed_quantity == -1.0

    def test_notional_and_market_value_use_the_contract_size(self):
        held = position()
        assert held.notional == pytest.approx(108_500.0)
        assert held.market_value(1.0860) == pytest.approx(108_600.0)

    def test_total_pnl_nets_realised_unrealised_and_commission(self):
        held = position(realised_pnl=50.0, commission_paid=10.0)
        assert held.total_pnl(1.0860) == pytest.approx(50.0 + 100.0 - 10.0)

    def test_return_pct_is_relative_to_entry_notional(self):
        assert position().return_pct(1.0860) == pytest.approx(100.0 / 108_500.0 * 100)

    def test_a_position_without_protective_levels_never_triggers(self):
        held = position()
        assert not held.is_stop_hit(0.5)
        assert not held.is_target_hit(2.0)

    def test_a_short_position_triggers_on_the_opposite_direction(self):
        short = position(side=Side.SELL, stop_loss=1.09, take_profit=1.08)
        assert short.is_stop_hit(1.0901)
        assert short.is_target_hit(1.0799)


class TestTradeProperties:
    def test_a_short_trade_profits_when_the_price_falls(self):
        short = Trade(
            symbol="EURUSD",
            side=Side.SELL,
            quantity=1.0,
            entry_time=START,
            entry_price=1.0870,
            exit_time=START + timedelta(hours=1),
            exit_price=1.0850,
            contract_size=100_000,
        )
        assert short.price_move == pytest.approx(0.0020)
        assert short.gross_pnl == pytest.approx(200.0)

    def test_return_pct_is_zero_for_a_zero_notional_trade(self):
        # Not a division error; the caller checks entry_notional.
        tiny = Trade(
            symbol="EURUSD",
            side=Side.BUY,
            quantity=1.0,
            entry_time=START,
            entry_price=1.0,
            exit_time=START,
            exit_price=1.0,
            contract_size=1.0,
        )
        assert tiny.return_pct == 0.0

    def test_total_cost_is_commission_plus_slippage(self):
        costed = Trade(
            symbol="EURUSD",
            side=Side.BUY,
            quantity=1.0,
            entry_time=START,
            entry_price=1.0,
            exit_time=START,
            exit_price=1.1,
            commission=3.0,
            slippage=2.0,
        )
        assert costed.total_cost == pytest.approx(5.0)
        assert costed.net_pnl == pytest.approx(costed.gross_pnl - 5.0)


class TestMetricProperties:
    def test_return_over_max_drawdown_is_zero_without_a_drawdown(self):
        # Conservative: a strategy with no observed drawdown has not been
        # observed long enough for the ratio to mean anything.
        assert PerformanceMetrics(annualised_return=0.2).return_over_max_drawdown == 0.0

    def test_duration_is_none_without_both_bounds(self):
        assert PerformanceMetrics(start=START).duration is None
        assert PerformanceMetrics(start=START, end=START + timedelta(days=1)).duration == timedelta(
            days=1
        )

    def test_profitability_reads_total_return(self):
        assert PerformanceMetrics(total_return=0.1).is_profitable
        assert not PerformanceMetrics(total_return=-0.1).is_profitable

    def test_a_measurement_period_cannot_end_before_it_starts(self):
        with pytest.raises(ValidationError, match="ends before"):
            PerformanceMetrics(start=START, end=START - timedelta(days=1))

    def test_tail_severity_is_zero_without_a_measured_var(self):
        assert RiskMetrics().tail_severity == 0.0

    def test_tail_severity_reports_how_much_worse_the_tail_is(self):
        risk = RiskMetrics(value_at_risk=0.02, conditional_value_at_risk=0.05)
        assert risk.tail_severity == pytest.approx(2.5)

    def test_negative_leverage_is_refused(self):
        with pytest.raises(ValidationError, match="leverage"):
            RiskMetrics(leverage=-1.0)

    def test_empty_trade_statistics_answer_every_property(self):
        empty = TradeStatistics()
        assert empty.win_rate == 0.0
        assert empty.profit_factor == 0.0
        assert empty.expectancy == 0.0
        assert empty.payoff_ratio == 0.0
        assert empty.forced_exit_rate == 0.0
        assert empty.average_duration == timedelta(0)

    def test_payoff_ratio_needs_a_loss_to_divide_by(self):
        assert TradeStatistics(average_win=100.0).payoff_ratio == 0.0
        assert TradeStatistics(average_win=100.0, average_loss=50.0).payoff_ratio == pytest.approx(
            2.0
        )

    def test_forced_exits_are_reported_as_a_rate(self):
        stats = TradeStatistics(total_trades=10, forced_exits=3)
        assert stats.forced_exit_rate == pytest.approx(0.3)

    def test_more_forced_exits_than_trades_is_refused(self):
        with pytest.raises(ValidationError, match="forced exits exceed"):
            TradeStatistics(total_trades=2, forced_exits=3)

    def test_win_and_loss_counts_may_not_exceed_the_total(self):
        with pytest.raises(ValidationError, match="exceed the total"):
            TradeStatistics(total_trades=2, winning_trades=2, losing_trades=1)

    def test_streaks_are_measured_over_the_trade_sequence(self):
        def make(exit_price: float, offset: int) -> Trade:
            return Trade(
                symbol="EURUSD",
                side=Side.BUY,
                quantity=1.0,
                entry_time=START + timedelta(hours=offset),
                entry_price=1.0850,
                exit_time=START + timedelta(hours=offset, minutes=30),
                exit_price=exit_price,
                contract_size=100_000,
                exit_reason=ExitReason.SIGNAL,
            )

        # win, win, loss, win
        trades = (make(1.086, 0), make(1.086, 1), make(1.084, 2), make(1.086, 3))
        stats = TradeStatistics.from_trades(trades)
        assert stats.max_consecutive_wins == 2
        assert stats.max_consecutive_losses == 1
        assert stats.net_profit == pytest.approx(stats.gross_profit - stats.gross_loss)


class TestExecutionProperties:
    def test_an_order_exposes_its_request(self):
        request = OrderRequest(symbol="EURUSD", side=Side.BUY, quantity=2.0)
        order = Order(order_id="v-1", request=request)
        assert order.symbol == "EURUSD"
        assert order.side is Side.BUY
        assert order.remaining_quantity == 2.0
        assert order.fill_ratio == 0.0
        assert not order.is_complete

    def test_a_market_order_is_marketable_and_a_limit_order_is_not(self):
        market = OrderRequest(symbol="EURUSD", side=Side.BUY, quantity=1.0)
        limit = OrderRequest(
            symbol="EURUSD",
            side=Side.BUY,
            quantity=1.0,
            order_type=OrderType.LIMIT,
            limit_price=1.08,
        )
        assert market.is_marketable
        assert not limit.is_marketable

    def test_a_stop_limit_order_needs_both_prices(self):
        with pytest.raises(ValidationError, match="stop price"):
            OrderRequest(
                symbol="EURUSD",
                side=Side.BUY,
                quantity=1.0,
                order_type=OrderType.STOP_LIMIT,
                limit_price=1.08,
            )

    def test_a_non_positive_order_price_is_refused(self):
        with pytest.raises(ValidationError, match="must be positive"):
            OrderRequest(
                symbol="EURUSD",
                side=Side.BUY,
                quantity=1.0,
                order_type=OrderType.LIMIT,
                limit_price=0.0,
            )

    def test_an_unfilled_result_has_no_notional_or_slippage(self):
        cancelled = OrderResult(
            order_id="v-1",
            symbol="EURUSD",
            side=Side.BUY,
            status=OrderStatus.CANCELLED,
            requested_quantity=1.0,
        )
        assert cancelled.notional == 0.0
        assert cancelled.slippage_per_unit == 0.0
        assert not cancelled.is_complete_fill

    def test_total_cost_is_commission_plus_slippage(self):
        filled = OrderResult(
            order_id="v-1",
            symbol="EURUSD",
            side=Side.BUY,
            status=OrderStatus.FILLED,
            requested_quantity=1.0,
            filled_quantity=1.0,
            average_price=1.0852,
            commission=2.0,
            slippage=1.0,
        )
        assert filled.total_cost == pytest.approx(3.0)
        assert filled.notional == pytest.approx(1.0852)

    def test_the_rejection_constructor_builds_a_terminal_result(self):
        rejected = OrderResult.rejected("v-1", "EURUSD", Side.BUY, 1.0, "insufficient margin")
        assert rejected.status is OrderStatus.REJECTED
        assert rejected.filled_quantity == 0.0
        assert "margin" in rejected.rejection_reason

    def test_a_negative_commission_is_refused(self):
        with pytest.raises(ValidationError, match="commission"):
            OrderResult(
                order_id="v-1",
                symbol="EURUSD",
                side=Side.BUY,
                status=OrderStatus.CANCELLED,
                requested_quantity=1.0,
                commission=-1.0,
            )


class TestMarketDataProperties:
    def test_tick_notional_is_price_times_size(self):
        assert Tick(timestamp=START, price=1.085, size=10.0).notional == pytest.approx(10.85)

    def test_quote_imbalance_reports_which_side_is_deeper(self):
        bid_heavy = Quote(timestamp=START, bid=1.0849, ask=1.0851, bid_size=300.0, ask_size=100.0)
        assert bid_heavy.imbalance == pytest.approx(0.5)

    def test_a_negative_quote_size_is_refused(self):
        with pytest.raises(Exception, match="sizes are negative"):
            Quote(timestamp=START, bid=1.0, ask=1.1, bid_size=-1.0)

    def test_a_negative_spread_measure_is_refused(self):
        with pytest.raises(Exception, match="cannot be negative"):
            Spread(timestamp=START, absolute=-0.1, points=1.0, basis_points=1.0)

    def test_every_derived_price_field_is_reachable(self):
        bar = Bar(timestamp=START, open=1.0, high=1.2, low=0.8, close=1.1)
        for field in PriceField:
            assert isinstance(bar.price(field), float)

    def test_a_negative_tick_size_is_refused(self):
        with pytest.raises(ValidationError, match="tick size"):
            Instrument("EURUSD", AssetClass.FX, tick_size=-1.0)

    def test_negative_price_precision_is_refused(self):
        with pytest.raises(ValidationError, match="precision"):
            Instrument("EURUSD", AssetClass.FX, tick_size=0.1, price_precision=-1)

    def test_a_non_fx_instrument_reports_its_symbol_as_the_pair(self):
        equity = Instrument("AAPL", AssetClass.EQUITY, tick_size=0.01, base_currency="")
        assert equity.pair == "AAPL"

    @pytest.mark.parametrize("price", [float("nan"), float("inf"), float("-inf")])
    def test_a_non_finite_price_is_refused(self, price: float):
        # NaN in particular survives Decimal quantisation without raising, so it
        # would otherwise propagate silently into every derived statistic.
        with pytest.raises(ValidationError, match="finite"):
            Instrument("EURUSD", AssetClass.FX, tick_size=0.01).round_to_tick(price)


class TestSpecificationProperties:
    def test_an_indicator_without_parameters_identifies_by_name(self):
        assert Indicator(name="atr").identifier == "atr"

    def test_a_multi_timeframe_indicator_declares_its_timeframe(self):
        higher = Indicator(name="sma", timeframe=Timeframe.parse("4h"))
        assert higher.is_multi_timeframe
        assert not Indicator(name="sma").is_multi_timeframe

    def test_duplicate_indicator_outputs_are_refused(self):
        with pytest.raises(ValidationError, match="unique"):
            Indicator(name="bb", output_names=("upper", "upper"))

    def test_a_negative_warmup_is_refused(self):
        with pytest.raises(ValidationError, match="warm-up"):
            Indicator(name="sma", warmup_periods=-1)

    def test_a_feature_identifier_names_its_transformation(self):
        plain = Feature(name="close", source="close")
        transformed = Feature(name="close_z", source="close", transformation="zscore")
        assert plain.identifier == "close"
        assert transformed.identifier == "zscore(close)->close_z"

    def test_total_warmup_accounts_for_the_underlying_indicator(self):
        indicator = Indicator(name="sma", warmup_periods=50)
        feature = Feature(name="f", source="sma", indicator=indicator, warmup_periods=10)
        assert feature.total_warmup == 50

    def test_an_empty_feature_name_is_refused(self):
        with pytest.raises(ValidationError, match="feature name"):
            Feature(name="", source="close")

    def test_an_empty_feature_source_is_refused(self):
        with pytest.raises(ValidationError, match="source"):
            Feature(name="f", source="")

    def test_a_feature_vector_supports_membership_and_length(self):
        vector = FeatureVector.from_mapping(
            timestamp=START, symbol="EURUSD", values={"a": 1.0, "b": 2.0}
        )
        assert len(vector) == 2
        assert "a" in vector
        assert vector.get("absent", default=0.0) == 0.0
        assert vector.values == {"a": 1.0, "b": 2.0}

    def test_an_unknown_feature_lookup_lists_what_is_available(self):
        vector = FeatureVector.from_mapping(timestamp=START, symbol="EURUSD", values={"a": 1.0})
        with pytest.raises(ValidationError) as caught:
            _ = vector["absent"]
        assert caught.value.context["available"] == ["a"]

    def test_strategy_warmup_is_the_largest_of_its_features(self):
        strategy = Strategy(
            name="s",
            strategy_type=StrategyType.MOMENTUM,
            features=(
                Feature(name="a", source="close", warmup_periods=10),
                Feature(name="b", source="close", warmup_periods=50),
            ),
        )
        assert strategy.warmup_periods == 50
        assert Strategy(name="s", strategy_type=StrategyType.MOMENTUM).warmup_periods == 0

    def test_multi_symbol_strategies_are_identified(self):
        assert Strategy(
            name="s", strategy_type=StrategyType.MOMENTUM, symbols=("EURUSD", "GBPUSD")
        ).is_multi_symbol

    def test_duplicate_rule_names_are_refused(self):
        rule = StrategyRule(name="a", condition="x", signal_type=SignalType.ENTRY_LONG)
        with pytest.raises(ValidationError, match="rule names"):
            Strategy(name="s", strategy_type=StrategyType.MOMENTUM, rules=(rule, rule.replace()))

    def test_a_rule_without_a_condition_is_refused(self):
        with pytest.raises(ValidationError, match="condition"):
            StrategyRule(name="a", condition="", signal_type=SignalType.ENTRY_LONG)

    def test_a_negative_free_parameter_count_is_refused(self):
        with pytest.raises(ValidationError, match="free parameter count"):
            Strategy(name="s", strategy_type=StrategyType.MOMENTUM, free_parameter_count=-1)


class TestResearchRecordProperties:
    def test_experiment_duration_needs_both_bounds(self):
        assert Experiment(experiment_id="e", name="n", hypothesis="h").duration is None
        ran = Experiment(
            experiment_id="e",
            name="n",
            hypothesis="h",
            started_at=START,
            finished_at=START + timedelta(hours=2),
        )
        assert ran.duration == timedelta(hours=2)

    def test_a_terminal_experiment_that_started_must_record_its_finish(self):
        with pytest.raises(ValidationError, match="when it finished"):
            Experiment(
                experiment_id="e",
                name="n",
                hypothesis="h",
                status=ExperimentStatus.COMPLETED,
                started_at=START,
            )

    def test_a_result_must_record_a_terminal_status(self):
        with pytest.raises(ValidationError, match="terminal"):
            ExperimentResult(run_id="r", experiment_id="e", status=ExperimentStatus.RUNNING)

    def test_a_negative_seed_is_refused(self):
        with pytest.raises(ValidationError, match="seed"):
            ExperimentResult(
                run_id="r",
                experiment_id="e",
                status=ExperimentStatus.COMPLETED,
                seed=-1,
            )

    def test_an_optimisation_job_must_name_its_objective(self):
        with pytest.raises(ValidationError, match="objective"):
            OptimizationJob(experiment_id="e", method=OptimizationMethod.GRID, objective="")

    def test_identical_optimisation_jobs_share_an_identifier(self):
        def build() -> OptimizationJob:
            return OptimizationJob(
                experiment_id="e",
                method=OptimizationMethod.RANDOM,
                objective="sharpe",
                seed=7,
            )

        assert build().job_id == build().job_id

    def test_effective_trials_is_the_evaluation_count(self):
        result = OptimizationResult(job_id="o", status=ExperimentStatus.COMPLETED, evaluations=250)
        assert result.effective_trials == 250

    def test_a_failed_optimisation_must_record_why(self):
        with pytest.raises(ValidationError, match="failed optimisation"):
            OptimizationResult(job_id="o", status=ExperimentStatus.FAILED)

    def test_the_initial_checkpoint_starts_at_zero(self):
        checkpoint = Checkpoint.initial("run-1", created_at=START)
        assert checkpoint.sequence == 0
        assert checkpoint.progress == 0.0
        assert not checkpoint.is_complete

    def test_out_of_range_checkpoint_progress_is_refused(self):
        with pytest.raises(ValidationError, match=r"\[0, 1\]"):
            Checkpoint(checkpoint_id="c", run_id="r", progress=1.5)

    def test_session_budget_use_is_zero_when_unbudgeted(self):
        unbudgeted = ResearchSession(session_id="s", goal="g")
        assert unbudgeted.budget_used_fraction == 0.0
        assert unbudgeted.is_within_budget
        assert unbudgeted.has_capacity

    def test_session_duration_needs_both_bounds(self):
        assert ResearchSession(session_id="s", goal="g").duration is None

    def test_a_negative_session_budget_is_refused(self):
        with pytest.raises(ValidationError, match="budget"):
            ResearchSession(session_id="s", goal="g", compute_budget_seconds=-1.0)

    def test_knowledge_evidence_ratio_is_zero_without_evidence(self):
        unevidenced = KnowledgeRecord(claim="c")
        assert unevidenced.evidence_ratio == 0.0
        assert unevidenced.evidence_count == 0
        assert not unevidenced.is_contested
        assert unevidenced.is_current
        assert not unevidenced.is_regime_scoped

    def test_out_of_range_confidence_is_refused(self):
        with pytest.raises(ValidationError, match=r"\[0, 1\]"):
            KnowledgeRecord(claim="c", confidence=2.0)


class TestValidationRecordProperties:
    def test_a_p_value_outside_the_unit_interval_is_refused(self):
        with pytest.raises(ValidationError, match=r"\[0, 1\]"):
            ValidationResult(gate="g", status=ValidationStatus.PASSED, p_value=1.5)

    def test_a_negative_sample_size_is_refused(self):
        with pytest.raises(ValidationError, match="sample size"):
            ValidationResult(gate="g", status=ValidationStatus.PASSED, sample_size=-1)

    def test_monte_carlo_z_score_is_zero_without_dispersion(self):
        flat = MonteCarloResult(subject_id="s", status=ValidationStatus.PASSED, statistic="sharpe")
        assert flat.z_score == 0.0

    def test_an_out_of_range_percentile_is_refused(self):
        with pytest.raises(ValidationError, match="percentile"):
            MonteCarloResult(
                subject_id="s",
                status=ValidationStatus.PASSED,
                statistic="sharpe",
                percentile=101.0,
            )

    def test_a_negative_simulation_count_is_refused(self):
        with pytest.raises(ValidationError, match="simulation count"):
            MonteCarloResult(
                subject_id="s",
                status=ValidationStatus.PASSED,
                statistic="sharpe",
                simulations=-1,
            )

    def test_inverted_bootstrap_bounds_are_refused(self):
        with pytest.raises(ValidationError, match="inverted"):
            BootstrapResult(
                subject_id="s",
                statistic="x",
                lower_bound=1.0,
                upper_bound=0.0,
                point_estimate=0.5,
            )

    def test_an_out_of_range_confidence_level_is_refused(self):
        with pytest.raises(ValidationError, match=r"\(0, 1\)"):
            BootstrapResult(subject_id="s", statistic="x", confidence=1.0)

    def test_a_negative_standard_error_is_refused(self):
        with pytest.raises(ValidationError, match="standard error"):
            BootstrapResult(subject_id="s", statistic="x", standard_error=-1.0)


class TestDatasetAndArtifactProperties:
    def test_data_quality_completeness_is_zero_when_unassessed(self):
        # Nothing expected means the coverage has not been assessed, not that
        # the data is perfect.
        assert DataQuality().completeness == 0.0
        assert not DataQuality().is_complete

    def test_defect_count_sums_the_flagged_categories(self):
        quality = DataQuality(gaps=3, outliers_flagged=2, stale_bars=1)
        assert quality.defect_count == 6

    def test_a_negative_quality_counter_is_refused(self):
        with pytest.raises(ValidationError, match="counter"):
            DataQuality(gaps=-1)

    def test_a_dataset_with_gaps_is_not_usable_for_research(self):
        dataset = Dataset(
            dataset_id="d",
            provider="v",
            symbol="EURUSD",
            asset_class=AssetClass.FX,
            timeframe=Timeframe.parse("1m"),
            start=START,
            end=START + timedelta(days=1),
            content_fingerprint="abc",
            quality=DataQuality(gaps=5),
        )
        assert not dataset.is_usable_for_research

    def test_an_inverted_dataset_coverage_is_refused(self):
        with pytest.raises(ValidationError, match="ends before"):
            Dataset(
                dataset_id="d",
                provider="v",
                symbol="EURUSD",
                asset_class=AssetClass.FX,
                timeframe=Timeframe.parse("1m"),
                start=START,
                end=START - timedelta(days=1),
            )

    def test_a_negative_dataset_counter_is_refused(self):
        with pytest.raises(ValidationError, match="counter"):
            Dataset(
                dataset_id="d",
                provider="v",
                symbol="EURUSD",
                asset_class=AssetClass.FX,
                timeframe=Timeframe.parse("1m"),
                start=START,
                end=START + timedelta(days=1),
                row_count=-1,
            )

    def test_a_section_without_content_reports_so(self):
        assert not ReportSection(title="Empty").has_content
        assert ReportSection(title="Full", body="text").has_content

    def test_a_negative_section_order_is_refused(self):
        with pytest.raises(ValidationError, match="order"):
            ReportSection(title="t", order=-1)

    def test_a_zero_heading_level_is_refused(self):
        with pytest.raises(ValidationError, match="heading level"):
            ReportSection(title="t", level=0)

    def test_report_chart_ids_are_deduplicated_in_order(self):
        report = Report(
            report_id="r",
            title="t",
            sections=(
                ReportSection(title="a", order=1, chart_ids=("c1", "c2")),
                ReportSection(title="b", order=2, chart_ids=("c2", "c3")),
            ),
        )
        assert report.chart_ids == ("c1", "c2", "c3")

    def test_a_zero_chart_dimension_is_refused(self):
        with pytest.raises(ValidationError, match="dimension"):
            Chart(chart_id="c", chart_type=ChartType.PRICE, title="t", width=0)

    def test_chart_series_count_and_aspect_ratio(self):
        chart = Chart(
            chart_id="c",
            chart_type=ChartType.LINE,
            title="t",
            series_names=("a", "b"),
            width=800,
            height=400,
        )
        assert chart.series_count == 2
        assert chart.aspect_ratio == pytest.approx(2.0)


class TestMarketStructureProperties:
    def test_an_empty_weekday_set_is_refused(self):
        with pytest.raises(ValidationError, match="at least one weekday"):
            SessionSchedule(SessionType.REGULAR, time(9, 30), time(16, 0), weekdays=())

    def test_an_out_of_range_weekday_is_refused(self):
        with pytest.raises(ValidationError, match="weekday index"):
            SessionSchedule(SessionType.REGULAR, time(9), time(16), weekdays=(7,))

    def test_a_zero_length_window_is_refused(self):
        with pytest.raises(ValidationError, match="same time"):
            SessionSchedule(SessionType.REGULAR, time(9), time(9))

    def test_a_session_that_closes_before_it_opens_is_refused(self):
        with pytest.raises(ValidationError, match="before it opens"):
            Session(
                session_type=SessionType.REGULAR,
                opens_at=START + timedelta(hours=1),
                closes_at=START,
            )

    def test_duplicate_session_types_are_refused(self):
        schedule = SessionSchedule(SessionType.REGULAR, time(9), time(16))
        with pytest.raises(ValidationError, match="duplicate session type"):
            Exchange(code="X", name="X", schedules=(schedule, schedule.replace()))

    def test_an_empty_exchange_code_is_refused(self):
        with pytest.raises(ValidationError, match="code"):
            Exchange(code="", name="X", continuous=True)

    def test_a_continuous_venue_is_never_on_holiday(self):
        venue = Exchange(code="X", name="X", continuous=True, holidays=(START.date(),))
        assert not venue.is_holiday(START.date())

    def test_the_venue_reports_no_session_outside_its_hours(self):
        venue = Exchange(
            code="XNYS",
            name="NYSE",
            timezone="America/New_York",
            schedules=(SessionSchedule(SessionType.REGULAR, time(9, 30), time(16, 0)),),
        )
        assert venue.session_at(datetime(2026, 8, 3, 3, tzinfo=UTC)) is None
        assert not venue.is_open(datetime(2026, 8, 3, 3, tzinfo=UTC))

    def test_a_malformed_currency_code_is_refused(self):
        venue = Exchange(code="X", name="X", continuous=True)
        with pytest.raises(ValidationError, match="ISO 4217"):
            Market(
                identifier="x",
                exchange=venue,
                asset_class=AssetClass.CRYPTO,
                quote_currency="US",
            )

    def test_a_crypto_market_is_continuous(self):
        venue = Exchange(code="X", name="X", continuous=True)
        market = Market(identifier="x", exchange=venue, asset_class=AssetClass.CRYPTO)
        assert market.is_continuous
        assert market.is_open(START)
        assert str(market) == "x"
