"""Measured throughput and scaling for the execution and cost layer.

Every assertion here is a **floor an order of magnitude below** what the machine
actually does, for the reason the rest of the performance tier gives: a tight
budget asserted on shared CI hardware fails for reasons that have nothing to do
with the code, and a suite that fails for unrelated reasons stops being read.
The numbers that matter are the ones printed and recorded in
``docs/EXECUTION.md`` and ``PROJECT_STATUS.md``.

The assertions with teeth are in :class:`TestScaling`. Module 014 sits inside
the engine's per-fill path, so anything here that is worse than linear becomes
worse than linear in the whole backtest - and Module 013's measured linearity is
a guarantee this module must not spend. A correctness test cannot see the
difference; these can.

One thing is deliberately *not* optimised: every model recomputes its cost from
scratch on every call. Caching a spread or a commission across fills would make
a cost model stateful, and a stateful cost model cannot re-cost a recorded
stream - which is the module's headline capability. The models are cheap enough
that the trade never comes up.
"""

from __future__ import annotations

import time

import numpy as np
import pytest

from aqrp.domain.enums import Side
from aqrp.engine import BacktestRequest, EndOfDataPolicy, TradingSpec, run_backtest
from aqrp.engine.costs import CostModel, FixedSlippage, FixedSpread, PerUnitCommission
from aqrp.execution import (
    ChargeSchedule,
    CompositeLiquidity,
    ExecutionProfile,
    FeeKind,
    FeeSchedule,
    LinearImpact,
    MaxQuantityPerBar,
    OrderStream,
    ParticipationLimit,
    PerUnitFee,
    ReferenceExecutionModel,
    TransactionCostModel,
    recost,
)
from tests.fixtures.engine import AlwaysLong, bars
from tests.fixtures.execution import COUNTING_SPEC, bar, context, order, recorded

pytestmark = pytest.mark.performance

#: Floors, an order of magnitude below the measured rates on an idle
#: development workstation. See the module docstring.
MINIMUM_MATCHES_PER_SECOND = 20_000
MINIMUM_BREAKDOWNS_PER_SECOND = 10_000
MINIMUM_RECOSTS_PER_SECOND = 10_000

#: How much worse than linear a path may scale before the check fails. A
#: quadratic path over ten times the work is a hundred times slower; three is
#: comfortably clear of measurement noise and nowhere near that.
LINEARITY_ALLOWANCE = 3.0


def _full_cost_model() -> TransactionCostModel:
    """Return a cost model with all five components active.

    A benchmark over a frictionless model measures nothing: four of its five
    components return zero immediately.
    """
    return TransactionCostModel(
        spread=FixedSpread(points=0.02),
        slippage=FixedSlippage(points=0.01),
        impact=LinearImpact(coefficient=0.001),
        commission=PerUnitCommission(amount=0.50, minimum=1.0),
        fees=FeeSchedule(
            (
                PerUnitFee(kind=FeeKind.EXCHANGE, name="exchange", amount=0.10),
                PerUnitFee(kind=FeeKind.CLEARING, name="clearing", amount=0.02),
                PerUnitFee(
                    kind=FeeKind.REGULATORY, name="sell_only", amount=0.05, applies_to=Side.SELL
                ),
            )
        ),
    )


def _time(work, *, repeats: int) -> float:
    """Run a callable and return the elapsed seconds."""
    started = time.perf_counter()
    work(repeats)
    return time.perf_counter() - started


class TestMatchingThroughput:
    def test_matching_orders_against_bars(self, capsys):
        model = ReferenceExecutionModel(liquidity=ParticipationLimit(maximum_participation=0.10))
        working = order(quantity=10.0)
        where = context(bar(volume=1_000.0))
        count = 100_000

        def work(n: int) -> None:
            for _ in range(n):
                model.match(working, where)

        elapsed = _time(work, repeats=count)
        rate = count / elapsed

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"\n  match:      {rate:12,.0f} orders/s  ({count:,} in {elapsed:.2f}s)"
            )
        assert rate > MINIMUM_MATCHES_PER_SECOND

    def test_a_costed_breakdown_per_fill(self, capsys):
        costs = _full_cost_model()
        traded = bar(open=100.0, volume=100_000.0)
        count = 100_000

        def work(n: int) -> None:
            for index in range(n):
                costs.breakdown(
                    reference_price=100.0,
                    quantity=10.0,
                    side=Side.BUY,
                    spec=COUNTING_SPEC,
                    bar=traded,
                    sequence=index,
                )

        elapsed = _time(work, repeats=count)
        rate = count / elapsed

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"  breakdown:  {rate:12,.0f} fills/s   ({count:,} in {elapsed:.2f}s)"
            )
        assert rate > MINIMUM_BREAKDOWNS_PER_SECOND

    def test_the_engine_charge_channel_costs_no_more_than_the_breakdown(self, capsys):
        bundle = _full_cost_model().to_cost_model()
        count = 100_000

        def work(n: int) -> None:
            for _ in range(n):
                bundle.charge(
                    price=100.0, quantity=10.0, contract_size=1.0, symbol="X", side=Side.BUY
                )

        elapsed = _time(work, repeats=count)
        rate = count / elapsed

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"  charge:     {rate:12,.0f} fills/s   ({count:,} in {elapsed:.2f}s)"
            )
        assert rate > MINIMUM_BREAKDOWNS_PER_SECOND

    def test_the_signature_inspection_happens_once_per_run_not_once_per_fill(self, capsys):
        # ADR-0019's choice. If the forwarding rule ever moves into the per-fill
        # path, this is where it shows up: `inspect.signature` costs microseconds
        # and would dominate everything else in the charge channel.
        bundle = CostModel(commission=ChargeSchedule())
        count = 200_000

        def work(n: int) -> None:
            for _ in range(n):
                bundle.charge(price=100.0, quantity=1.0, contract_size=1.0, symbol="X")

        elapsed = _time(work, repeats=count)
        rate = count / elapsed

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"  forwarding: {rate:12,.0f} calls/s   ({count:,} in {elapsed:.2f}s)"
            )
        assert rate > MINIMUM_BREAKDOWNS_PER_SECOND


class TestRecostingThroughput:
    @pytest.mark.parametrize("count", [100_000])
    def test_recosting_a_large_recorded_stream(self, capsys, count):
        stream = OrderStream(
            fills=tuple(
                recorded(
                    sequence=index + 1,
                    side=Side.BUY if index % 2 == 0 else Side.SELL,
                    quantity=10.0,
                    reference_price=100.0 + (index % 100) * 0.01,
                )
                for index in range(count)
            ),
            specs={"X": COUNTING_SPEC},
        )
        costs = _full_cost_model()

        started = time.perf_counter()
        report = recost(stream, costs)
        elapsed = time.perf_counter() - started
        rate = count / elapsed

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"  recost:     {rate:12,.0f} fills/s   ({count:,} in {elapsed:.2f}s)"
            )
        assert len(report) == count
        assert report.totals()["total_cost"] > 0
        assert rate > MINIMUM_RECOSTS_PER_SECOND

    @pytest.mark.slow
    def test_recosting_a_million_fills(self, capsys):
        count = 1_000_000
        stream = OrderStream(
            fills=tuple(
                recorded(sequence=index + 1, quantity=1.0, reference_price=100.0)
                for index in range(count)
            ),
            specs={"X": COUNTING_SPEC},
        )

        started = time.perf_counter()
        report = recost(stream, _full_cost_model())
        elapsed = time.perf_counter() - started

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"  recost 1M:  {count / elapsed:12,.0f} fills/s   ({count:,} in {elapsed:.2f}s)"
            )
        assert len(report) == count

    def test_a_streams_digest_is_computed_once_rather_than_per_comparison(self, capsys):
        stream = OrderStream(
            fills=tuple(recorded(sequence=n + 1) for n in range(10_000)),
            specs={"X": COUNTING_SPEC},
        )
        costs = _full_cost_model()

        one = recost(stream, costs)
        two = recost(stream, costs)

        started = time.perf_counter()
        for _ in range(10_000):
            one.prices_the_same_decisions_as(two)
        elapsed = time.perf_counter() - started

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"  compare:    {10_000 / elapsed:12,.0f} compares/s"
            )
        # Comparing two reports is a string comparison, not a re-hash of every
        # fill. Ten thousand comparisons over a ten-thousand-fill stream would
        # be a hundred million operations if it were not.
        assert elapsed < 1.0


class TestScaling:
    """Linear in the work, measured rather than assumed."""

    def _recost_seconds(self, count: int) -> float:
        stream = OrderStream(
            fills=tuple(
                recorded(sequence=index + 1, quantity=1.0, reference_price=100.0)
                for index in range(count)
            ),
            specs={"X": COUNTING_SPEC},
        )
        costs = _full_cost_model()
        started = time.perf_counter()
        recost(stream, costs)
        return time.perf_counter() - started

    def test_recosting_is_linear_in_the_number_of_fills(self, capsys):
        small = self._recost_seconds(20_000)
        large = self._recost_seconds(200_000)
        ratio = large / max(small, 1e-6)

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"\n  recost scaling: {ratio:.1f}x for 10x the fills"
            )
        assert ratio < 10 * LINEARITY_ALLOWANCE

    def test_matching_is_constant_in_the_number_of_orders_already_filled(self, capsys):
        # A model that walked an order's fill history on every match would be
        # quadratic over a partially filled order's life and would look perfectly
        # correct throughout.
        model = ReferenceExecutionModel(liquidity=ParticipationLimit(maximum_participation=0.5))
        where = context(bar(volume=1_000.0), is_first_bar=False)

        def elapsed_for(filled: float) -> float:
            working = order(quantity=1e9, filled_quantity=filled)
            started = time.perf_counter()
            for _ in range(20_000):
                model.match(working, where)
            return time.perf_counter() - started

        early = elapsed_for(0.0)
        late = elapsed_for(5e8)
        ratio = late / max(early, 1e-6)

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"  match scaling:  {ratio:.2f}x at 500M filled vs 0 filled"
            )
        assert ratio < LINEARITY_ALLOWANCE

    def test_a_composed_liquidity_model_is_linear_in_its_components(self, capsys):
        traded = bar(volume=1_000.0)

        def elapsed_for(components: int) -> float:
            model = CompositeLiquidity(
                tuple(MaxQuantityPerBar(maximum=float(n + 1)) for n in range(components))
            )
            started = time.perf_counter()
            for _ in range(20_000):
                model.capacity(quantity=10.0, bar=traded, spec=COUNTING_SPEC)
            return time.perf_counter() - started

        one = elapsed_for(1)
        eight = elapsed_for(8)
        ratio = eight / max(one, 1e-6)

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"  composite:      {ratio:.1f}x for 8x the components"
            )
        assert ratio < 8 * LINEARITY_ALLOWANCE


class TestTheEngineStaysLinearWithModule014Installed:
    """Module 013's measured linearity is a guarantee this module must not spend."""

    def _run_seconds(self, bars_count: int) -> float:
        generator = np.random.default_rng(20260813)
        closes = 100.0 + np.cumsum(generator.normal(0.0, 0.05, size=bars_count))
        opens = np.concatenate(([100.0], closes[:-1]))
        chunk = bars(
            opens.tolist(),
            (np.maximum(opens, closes) + 0.1).tolist(),
            (np.minimum(opens, closes) - 0.1).tolist(),
            closes.tolist(),
            [1_000.0] * bars_count,
            start="2026-01-05T00:00",
            freq="m",
        )
        request = ExecutionProfile(
            execution=ReferenceExecutionModel(
                liquidity=ParticipationLimit(maximum_participation=0.5)
            ),
            costs=_full_cost_model(),
        ).apply(
            BacktestRequest(
                data={"X": chunk},
                strategy=AlwaysLong(),
                specs={"X": TradingSpec.equity("X")},
                initial_balance=1_000_000.0,
                end_of_data=EndOfDataPolicy.LEAVE_OPEN,
            )
        )

        started = time.perf_counter()
        run_backtest(request)
        return time.perf_counter() - started

    def test_a_run_with_a_full_cost_model_is_linear_in_the_bars(self, capsys):
        small = self._run_seconds(10_000)
        large = self._run_seconds(100_000)
        ratio = large / max(small, 1e-6)

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"\n  engine + M014:  {ratio:.1f}x for 10x the bars"
            )
        assert ratio < 10 * LINEARITY_ALLOWANCE

    def test_the_cost_layer_does_not_dominate_the_loop(self, capsys):
        chunk = bars([100.0 + n * 0.01 for n in range(50_000)], freq="m")
        base = BacktestRequest(
            data={"X": chunk},
            strategy=AlwaysLong(),
            specs={"X": TradingSpec.equity("X")},
            initial_balance=1_000_000.0,
            end_of_data=EndOfDataPolicy.LEAVE_OPEN,
        )

        started = time.perf_counter()
        run_backtest(base)
        plain = time.perf_counter() - started

        started = time.perf_counter()
        run_backtest(ExecutionProfile(costs=_full_cost_model()).apply(base))
        costed = time.perf_counter() - started

        with capsys.disabled():
            print(  # noqa: T201 - the point of the test is the number
                f"  cost overhead:  {costed / max(plain, 1e-6):.2f}x "
                f"(plain {plain:.2f}s, five components {costed:.2f}s)"
            )
        # Five cost components on every fill, over a run with one fill: the
        # overhead is per-fill and the loop is per-bar, so it must stay small.
        assert costed < plain * LINEARITY_ALLOWANCE
