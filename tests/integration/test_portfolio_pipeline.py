"""Module 015 wired into a real Module 013 run, and rebuilt from its result.

The properties asserted here cannot be asserted anywhere else, because each of
them is a statement about two components agreeing:

* the portfolio's equity equals the engine's, bar for bar, over a whole run;
* an order the portfolio refuses never reaches the order book;
* a fill the engine settles always reaches the portfolio;
* attaching an observer changes no fill, no trade and no equity point;
* replaying the finished result's fills reproduces the portfolio the run built.

Every run here is deterministic and small enough to reason about: a ramp, a
sawtooth and a crash, driven by rules with no state beyond the position.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from aqrp.domain.chunks import BarChunk
from aqrp.engine import (
    BacktestRequest,
    CostModel,
    FixedCommission,
    RiskControls,
    run_backtest,
)
from aqrp.engine.specs import TradingSpec
from aqrp.execution import (
    ExecutionProfile,
    MaxQuantityPerBar,
    ReferenceExecutionModel,
    TransactionCostModel,
)
from aqrp.portfolio import (
    InstrumentRegistry,
    PortfolioConfig,
    PortfolioRiskControl,
    RiskConfigurationError,
    RiskLimits,
    RiskState,
    portfolio_from_result,
    registry_from_result,
)
from tests.fixtures.portfolio import (
    portfolio as standalone_portfolio,
    proposal as standalone_proposal,
)

pytestmark = pytest.mark.integration

START = datetime(2026, 1, 1, tzinfo=UTC)
SPEC = TradingSpec(
    instrument=TradingSpec.equity("X", tick_size=0.01).instrument,
    minimum_size=0.0,
    size_step=0.0,
    leverage=10.0,
)
SPEC_B = TradingSpec(
    instrument=TradingSpec.equity("Y", tick_size=0.01).instrument,
    minimum_size=0.0,
    size_step=0.0,
    leverage=10.0,
)


def _stamps(count: int) -> list[str]:
    """Return `count` consecutive daily timestamps from the run's start."""
    return [(START + timedelta(days=index)).strftime("%Y-%m-%d") for index in range(count)]


def _chunk(closes: list[float]) -> BarChunk:
    """Return a flat-range chunk whose every bar prints at its close."""
    stamps = _stamps(len(closes))
    return BarChunk.from_arrays(
        stamps,
        closes,
        [value + 0.5 for value in closes],
        [value - 0.5 for value in closes],
        closes,
        [1_000.0] * len(closes),
    )


def ramp(count: int = 40, *, step: float = 1.0, start: float = 100.0) -> BarChunk:
    """Return a steadily rising series."""
    return _chunk([start + index * step for index in range(count)])


def crash(count: int = 40, *, start: float = 100.0) -> BarChunk:
    """Return a series that rises then falls hard, for the loss limits."""
    peak = count // 3
    closes = [start + index * 2.0 for index in range(peak)]
    top = closes[-1]
    closes.extend(top - (index + 1) * 4.0 for index in range(count - peak))
    return _chunk(closes)


class Accumulator:
    """Buys a fixed size on every bar; refused orders are simply not filled."""

    strategy_id = "accumulator"
    version = "1.0.0"

    def __init__(self, quantity: float = 50.0, symbol: str = "X") -> None:
        self.quantity = quantity
        self.symbol = symbol

    def on_bar(self, context) -> None:
        context.buy(symbol=self.symbol, quantity=self.quantity)


def flat(count: int = 40, *, level: float = 100.0) -> BarChunk:
    """Return a series that never moves, so only the orders explain the result."""
    return _chunk([level] * count)


class Burst:
    """Submits several orders on every bar, to test the same-bar commitment."""

    strategy_id = "burst"
    version = "1.0.0"

    def __init__(self, quantity: float = 300.0, count: int = 5) -> None:
        self.quantity = quantity
        self.count = count

    def on_bar(self, context) -> None:
        for _ in range(self.count):
            context.buy(quantity=self.quantity)


class BuyAndHold:
    """Opens once and holds."""

    strategy_id = "buy_and_hold"
    version = "1.0.0"

    def __init__(self, quantity: float = 100.0) -> None:
        self.quantity = quantity

    def on_bar(self, context) -> None:
        if not context.has_position():
            context.buy(quantity=self.quantity)


def _control(strategy_id: str = "", **limits) -> PortfolioRiskControl:
    """Return a control over the two fixture instruments."""
    return PortfolioRiskControl(
        PortfolioConfig(
            initial_capital=100_000.0,
            instruments=InstrumentRegistry.from_specs(
                {"X": SPEC, "Y": SPEC_B}, groups={"X": "alpha", "Y": "beta"}
            ),
            limits=RiskLimits(**limits),
        ),
        started_at=START,
        strategy_id=strategy_id,
    )


def _request(strategy, data, control=None, **changes) -> BacktestRequest:
    """Return a request over the fixture instruments, optionally gated."""
    return BacktestRequest(
        data=data,
        strategy=strategy,
        specs={symbol: (SPEC if symbol == "X" else SPEC_B) for symbol in data},
        risk=RiskControls.of(control) if control else RiskControls.default(),
        observers=(control,) if control else (),
        costs=CostModel(commission=FixedCommission(amount=1.0)),
        **changes,
    )


class TestThePortfolioAgreesWithTheEngine:
    def test_the_equity_matches_at_the_end_of_the_run(self):
        control = _control()
        result = run_backtest(_request(BuyAndHold(), {"X": ramp()}, control))

        assert control.portfolio.snapshot().equity == pytest.approx(result.final_state.equity)

    def test_the_realised_profit_and_the_costs_match(self):
        control = _control()
        result = run_backtest(_request(Accumulator(quantity=10.0), {"X": ramp()}, control))
        snapshot = control.portfolio.snapshot()

        assert snapshot.realised_pnl == pytest.approx(result.final_state.realised_pnl)
        assert snapshot.commission_paid == pytest.approx(result.final_state.commission_paid)
        assert snapshot.spread_paid == pytest.approx(result.final_state.spread_paid)
        assert snapshot.slippage_paid == pytest.approx(result.final_state.slippage_paid)

    def test_the_trades_match_one_for_one(self):
        control = _control(strategy_id="accumulator")
        result = run_backtest(_request(Accumulator(quantity=10.0), {"X": crash()}, control))

        assert [trade.trade_id for trade in control.portfolio.trades()] == [
            trade.trade_id for trade in result.trades
        ]

    def test_the_positions_match_at_the_end(self):
        control = _control()
        result = run_backtest(
            _request(BuyAndHold(), {"X": ramp()}, control, end_of_data="leave_open")
        )
        snapshot = control.portfolio.snapshot()

        assert snapshot.open_positions == len(result.open_positions)
        if result.open_positions:
            assert snapshot.positions[0].quantity == pytest.approx(
                result.open_positions[0].quantity
            )

    def test_the_used_margin_matches_under_the_default_margin_model(self):
        # The default model is Module 013's own arithmetic, so the two figures
        # must agree exactly; a different model would legitimately differ.
        control = _control()
        result = run_backtest(
            _request(BuyAndHold(), {"X": ramp()}, control, end_of_data="leave_open")
        )

        assert control.portfolio.snapshot().used_capital == pytest.approx(
            result.final_state.used_margin
        )

    def test_every_settled_fill_reached_the_portfolio(self):
        control = _control()
        result = run_backtest(_request(Accumulator(quantity=10.0), {"X": crash()}, control))
        applied = [
            event for event in control.portfolio.events if type(event).__name__ == "FillEvent"
        ]

        assert len(applied) == len(result.fills)

    def test_the_accounting_identities_hold_on_every_bar(self):
        control = _control()
        run_backtest(_request(Accumulator(quantity=10.0), {"X": crash()}, control))

        # `mark` asserts them on every bar; reaching here at all is the test,
        # and the final check makes the assertion explicit.
        control.portfolio.snapshot().check()

    def test_a_multi_instrument_run_agrees_too(self):
        control = _control()
        data = {"X": ramp(), "Y": crash()}
        result = run_backtest(_request(Accumulator(quantity=5.0, symbol="X"), data, control))

        assert control.portfolio.snapshot().equity == pytest.approx(result.final_state.equity)


class TestTheGateActuallyGates:
    def test_a_refused_order_never_reaches_the_book(self):
        control = _control(max_gross_exposure=0.5)
        result = run_backtest(_request(Accumulator(quantity=200.0), {"X": ramp()}, control))

        rejected = [record for record in result.orders if record.was_rejected]
        assert rejected
        assert control.portfolio.audit.counts()["rejected"] == len(rejected)

    def test_the_exposure_limit_is_never_exceeded_during_the_run(self):
        control = _control(max_gross_exposure=0.5)
        run_backtest(_request(Accumulator(quantity=200.0), {"X": ramp()}, control))

        # Prices rise, so the *held* exposure can drift past the cap without an
        # order; what must never happen is an order taking it there.
        for decision in control.portfolio.audit.decisions():
            if decision.approved and decision.direction.increases_risk:
                projected = decision.projection["projected_gross"]
                equity = decision.projection["projected_equity"]
                assert projected / equity <= 0.5 + 1e-9

    def test_a_drawdown_limit_halts_the_run_and_the_state_says_so(self):
        control = _control(max_drawdown=0.05)
        run_backtest(_request(Accumulator(quantity=100.0), {"X": crash()}, control))

        assert control.portfolio.state is RiskState.HALTED
        assert "max_drawdown" in control.portfolio.assessment.breached

    def test_a_daily_loss_limit_refuses_new_exposure_the_same_day(self):
        control = _control(max_daily_loss=0.01)
        result = run_backtest(_request(Accumulator(quantity=100.0), {"X": crash()}, control))

        reasons = control.portfolio.audit.rejection_reasons()
        assert result.orders.counts()["rejected"] > 0
        assert reasons

    def test_the_rejection_reason_reaches_the_engines_ledger(self):
        control = _control(max_gross_exposure=0.2)
        result = run_backtest(_request(Accumulator(quantity=500.0), {"X": ramp()}, control))

        assert "risk_limit" in result.orders.rejection_reasons()

    def test_an_unfundable_order_is_reported_as_a_margin_rejection(self):
        control = PortfolioRiskControl(
            PortfolioConfig(
                initial_capital=1_000.0,
                instruments=InstrumentRegistry.from_specs({"X": SPEC}),
            ),
            started_at=START,
        )
        result = run_backtest(_request(Accumulator(quantity=10_000.0), {"X": ramp()}, control))

        assert "insufficient_margin" in result.orders.rejection_reasons()

    def test_five_orders_on_one_bar_cannot_collectively_breach_a_cap(self):
        # Only a fill moves the portfolio, so each of five orders submitted on
        # one bar would pass a 100% cap alone and breach it together once they
        # all filled. The control counts what it has already approved.
        control = _control(max_gross_exposure=1.0)
        result = run_backtest(
            _request(
                Burst(quantity=300.0, count=5), {"X": flat()}, control, end_of_data="leave_open"
            )
        )
        snapshot = control.portfolio.snapshot()

        assert result.orders.counts()["rejected"] > 0
        assert snapshot.exposure.gross_leverage <= 1.0 + 1e-9

    def test_the_same_burst_without_a_cap_is_not_refused(self):
        # The control for the test above: nothing about a burst is refused per
        # se, only a burst that would breach a configured limit.
        control = _control()
        run_backtest(
            _request(
                Burst(quantity=10.0, count=5), {"X": flat()}, control, end_of_data="leave_open"
            )
        )

        assert control.portfolio.audit.counts()["rejected"] == 0

    def test_the_commitment_tally_does_not_drift_across_bars(self):
        # It is reset on every mark rather than decremented on every fill: an
        # approved order that never filled would otherwise be counted forever,
        # and the control cannot see a cancellation.
        control = _control(max_gross_exposure=1.0)
        run_backtest(
            _request(
                Burst(quantity=100.0, count=2), {"X": flat(60)}, control, end_of_data="leave_open"
            )
        )
        snapshot = control.portfolio.snapshot()

        # Without a reset the tally would grow every bar and refuse everything
        # long before the cap was reached.
        assert snapshot.exposure.gross_leverage > 0.5
        assert snapshot.exposure.gross_leverage <= 1.0 + 1e-9

    def test_the_decision_records_what_was_already_committed(self):
        control = _control(max_gross_exposure=1.0)
        run_backtest(
            _request(
                Burst(quantity=300.0, count=5), {"X": flat()}, control, end_of_data="leave_open"
            )
        )
        refusal = control.portfolio.audit.rejections()[0]

        assert refusal.projection["commitments"] is not None
        assert refusal.projection["commitments"]["gross"] is not None

    def test_the_full_reasoning_is_on_the_audit_trail_not_in_the_enum(self):
        control = _control(max_gross_exposure=0.2)
        run_backtest(_request(Accumulator(quantity=500.0), {"X": ramp()}, control))
        refusal = control.portfolio.audit.rejections()[0]

        assert refusal.reason
        assert refusal.rejection.limit > 0
        assert refusal.projection["projected_gross"] > refusal.projection["gross"]


class TestObservingChangesNothing:
    def test_a_run_with_an_observer_produces_the_same_fills(self):
        data = {"X": ramp()}
        plain = run_backtest(_request(BuyAndHold(), data))
        watched = run_backtest(
            _request(BuyAndHold(), data, control=None).with_(
                observers=(_recording_observer(),),
            )
        )

        assert [fill.price for fill in plain.fills] == [fill.price for fill in watched.fills]
        assert plain.equity.equity.tolist() == watched.equity.equity.tolist()

    def test_a_run_with_an_observer_produces_the_same_trades(self):
        data = {"X": crash()}
        plain = run_backtest(_request(Accumulator(quantity=10.0), data))
        watched = run_backtest(
            _request(Accumulator(quantity=10.0), data).with_(observers=(_recording_observer(),))
        )

        assert [trade.trade_id for trade in plain.trades] == [
            trade.trade_id for trade in watched.trades
        ]

    def test_the_observer_saw_every_fill_and_every_bar(self):
        observer = _recording_observer()
        result = run_backtest(
            _request(Accumulator(quantity=10.0), {"X": crash()}).with_(observers=(observer,))
        )

        assert len(observer.fills) == len(result.fills)
        assert len(observer.marks) >= result.bars_processed

    def test_an_observer_implementing_one_hook_is_called_for_that_hook_only(self):
        class FillsOnly:
            def __init__(self) -> None:
                self.seen = 0

            def on_fill(self, fill, spec) -> None:
                self.seen += 1

        observer = FillsOnly()
        result = run_backtest(
            _request(Accumulator(quantity=10.0), {"X": ramp()}).with_(observers=(observer,))
        )

        assert observer.seen == len(result.fills)

    def test_the_manifest_records_the_observers(self):
        observer = _recording_observer()
        result = run_backtest(_request(BuyAndHold(), {"X": ramp()}).with_(observers=(observer,)))
        recorded = result.manifest.configuration["observers"]

        assert len(recorded) == 1
        assert recorded[0]["hooks"] == ["on_fill", "on_mark"]

    def test_a_run_with_no_observers_records_an_empty_list(self):
        result = run_backtest(_request(BuyAndHold(), {"X": ramp()}))

        assert result.manifest.configuration["observers"] == []

    def test_attaching_an_observer_changes_the_runs_fingerprint(self):
        # It cannot change a fill, and it can be half of a pair that changes a
        # decision - so the record must be able to tell the two runs apart.
        data = {"X": ramp()}
        plain = run_backtest(_request(BuyAndHold(), data))
        watched = run_backtest(
            _request(BuyAndHold(), data).with_(observers=(_recording_observer(),))
        )

        assert plain.fingerprint != watched.fingerprint


class TestRebuildingFromAResult:
    def test_the_replay_reproduces_the_runs_realised_profit(self):
        result = run_backtest(_request(Accumulator(quantity=10.0), {"X": crash()}))
        rebuilt = portfolio_from_result(result, specs={"X": SPEC})

        assert rebuilt.snapshot().realised_pnl == pytest.approx(result.final_state.realised_pnl)

    def test_the_replay_reproduces_the_runs_costs(self):
        result = run_backtest(_request(Accumulator(quantity=10.0), {"X": crash()}))
        snapshot = portfolio_from_result(result, specs={"X": SPEC}).snapshot()

        assert snapshot.commission_paid == pytest.approx(result.final_state.commission_paid)
        assert snapshot.spread_paid == pytest.approx(result.final_state.spread_paid)

    def test_the_replay_reproduces_the_runs_trades(self):
        result = run_backtest(_request(Accumulator(quantity=10.0), {"X": crash()}))
        rebuilt = portfolio_from_result(result, specs={"X": SPEC})

        assert [trade.trade_id for trade in rebuilt.trades()] == [
            trade.trade_id for trade in result.trades
        ]

    def test_the_replay_agrees_with_the_in_run_portfolio(self):
        control = _control()
        result = run_backtest(_request(Accumulator(quantity=10.0), {"X": crash()}, control))
        rebuilt = portfolio_from_result(result, specs={"X": SPEC, "Y": SPEC_B})

        assert rebuilt.snapshot().realised_pnl == pytest.approx(
            control.portfolio.snapshot().realised_pnl
        )

    def test_the_replay_adds_the_classification_the_run_never_had(self):
        # The audit path's whole point: a result produced before the portfolio
        # existed can still be aggregated by group.
        result = run_backtest(_request(BuyAndHold(), {"X": ramp()}, end_of_data="leave_open"))
        rebuilt = portfolio_from_result(result, specs={"X": SPEC}, groups={"X": "alpha"})

        assert set(rebuilt.snapshot().exposure.by_group) <= {"alpha"}

    def test_an_instrument_the_terms_do_not_cover_is_refused(self):
        result = run_backtest(_request(BuyAndHold(), {"X": ramp()}))

        with pytest.raises(RiskConfigurationError, match="do not cover"):
            registry_from_result(result, {"Y": SPEC_B})

    def test_rebuilding_needs_either_a_configuration_or_terms(self):
        result = run_backtest(_request(BuyAndHold(), {"X": ramp()}))

        with pytest.raises(RiskConfigurationError):
            portfolio_from_result(result)

    def test_two_replays_of_one_result_agree_field_for_field(self):
        result = run_backtest(_request(Accumulator(quantity=10.0), {"X": crash()}))

        first = portfolio_from_result(result, specs={"X": SPEC}).snapshot().to_dict()
        second = portfolio_from_result(result, specs={"X": SPEC}).snapshot().to_dict()

        assert first == second


class TestTheStopBasedLimitationIsRefusedNotHidden:
    @pytest.mark.parametrize("limit", ["max_order_risk", "max_portfolio_risk"])
    def test_a_stop_based_limit_cannot_be_attached_to_a_run(self, limit):
        with pytest.raises(RiskConfigurationError, match="no stop loss"):
            _control(**{limit: 0.02})

    def test_the_same_limit_works_on_the_standalone_path(self):
        # The alternative the refusal points at, exercised so the message is
        # true rather than merely reassuring.
        book = standalone_portfolio(limits=RiskLimits(max_order_risk=0.01))
        allowed = book.evaluate(standalone_proposal(quantity=10.0, price=100.0, stop_loss=95.0))

        assert allowed.approved is True


class TestWithModule014ExecutionModels:
    def test_the_portfolio_agrees_with_a_run_under_the_reference_execution_model(self):
        control = _control()
        profile = ExecutionProfile(
            execution=ReferenceExecutionModel(), costs=TransactionCostModel()
        )
        request = profile.apply(_request(Accumulator(quantity=10.0), {"X": crash()}, control))
        result = run_backtest(request)

        assert control.portfolio.snapshot().equity == pytest.approx(result.final_state.equity)

    def test_partial_fills_reach_the_portfolio_as_separate_legs(self):
        control = _control()
        profile = ExecutionProfile(
            execution=ReferenceExecutionModel(liquidity=MaxQuantityPerBar(maximum=3.0)),
            costs=TransactionCostModel(),
        )
        result = run_backtest(
            profile.apply(_request(Accumulator(quantity=10.0), {"X": ramp()}, control))
        )
        legs = [event for event in control.portfolio.events if type(event).__name__ == "FillEvent"]

        assert len(legs) == len(result.fills)
        assert control.portfolio.snapshot().equity == pytest.approx(result.final_state.equity)


def _recording_observer():
    """Return an observer that records what it was told and does nothing else."""

    class Recorder:
        def __init__(self) -> None:
            self.fills: list[object] = []
            self.marks: list[object] = []

        def on_fill(self, fill, spec) -> None:
            self.fills.append(fill)

        def on_mark(self, state, prices) -> None:
            self.marks.append(state)

        def fingerprint(self) -> dict[str, str]:
            return {"observer": "recorder"}

    return Recorder()
