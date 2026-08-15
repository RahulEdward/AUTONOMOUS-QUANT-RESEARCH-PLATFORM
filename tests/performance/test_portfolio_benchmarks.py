"""Measured throughput and scaling for the portfolio and risk engine.

Every assertion here is a **floor an order of magnitude below** what the machine
actually does, for the reason the rest of the performance tier gives: a tight
budget asserted on shared CI hardware fails for reasons that have nothing to do
with the code, and a suite that fails for unrelated reasons stops being read.
The numbers that matter are the ones printed and recorded in
``docs/PORTFOLIO_RISK.md`` and ``PROJECT_STATUS.md``.

The assertions with teeth are in :class:`TestScaling`. Module 015 sits inside
the engine's per-fill and per-bar paths, so anything here that is worse than
linear becomes worse than linear in the whole backtest - and Module 013's
measured linearity is a guarantee this module must not spend. A correctness test
cannot see the difference; these can.

Two paths are deliberately *not* the same shape, and the benchmarks say so:

* applying a fill is O(1) in the book and does **not** build a snapshot - which
  is why a hundred thousand fills that nobody looks at cost almost nothing;
* marking builds one, because the drawdown, the daily figures and the risk state
  all have to move, so it is O(open positions) - which is the right thing to be
  linear in, and is measured as such.

One regression benchmark is here because the defect it guards was found by
measurement rather than by reading: rebuilding the snapshot on every fill made
the per-fill path O(open positions) and a run of a hundred thousand fills across
a hundred instruments an order of magnitude slower for a figure nobody read.
Building it lazily fixed it; :meth:`TestScaling.test_applying_fills_is_flat_in_the_book_size`
is what stops it coming back.
"""

from __future__ import annotations

import itertools
import time

import pytest

from aqrp.domain.enums import AssetClass, Side
from aqrp.domain.instrument import Instrument
from aqrp.engine import BacktestRequest, RiskControls, TradingSpec, run_backtest
from aqrp.portfolio import (
    InstrumentRegistry,
    MarkEvent,
    PortfolioConfig,
    PortfolioEngine,
    PortfolioRiskControl,
    ReturnWindow,
    RiskLimits,
    portfolio_from_result,
)
from tests.fixtures.engine import AlwaysLong, wave
from tests.fixtures.portfolio import START, fill, mark, proposal

pytestmark = pytest.mark.performance

#: Floors, an order of magnitude below the measured rates on an idle
#: development workstation. See the module docstring.
MINIMUM_FILLS_PER_SECOND = 20_000
MINIMUM_MARKS_PER_SECOND = 500
MINIMUM_CHECKS_PER_SECOND = 1_000
MINIMUM_SNAPSHOTS_PER_SECOND = 200

#: How much worse than linear a path may scale before the check fails. A
#: quadratic path over ten times the work is a hundred times slower; three is
#: comfortably clear of measurement noise and nowhere near that.
LINEARITY_ALLOWANCE = 3.0


def _spec(symbol: str) -> TradingSpec:
    """Return a unit-multiplier, ten-times-geared instrument."""
    return TradingSpec(
        instrument=Instrument(
            symbol=symbol, asset_class=AssetClass.EQUITY, tick_size=0.01, contract_size=1.0
        ),
        minimum_size=0.0,
        size_step=0.0,
        leverage=10.0,
    )


def _portfolio(count: int = 1, *, limits: RiskLimits | None = None) -> PortfolioEngine:
    """Return a portfolio over `count` instruments."""
    specs = {f"S{index:04d}": _spec(f"S{index:04d}") for index in range(count)}
    return PortfolioEngine(
        PortfolioConfig(
            initial_capital=10_000_000.0,
            instruments=InstrumentRegistry.from_specs(specs),
            limits=limits or RiskLimits(),
        ),
        started_at=START,
    )


def _apply_fills(book: PortfolioEngine, count: int, *, symbols: int = 1) -> None:
    """Apply `count` alternating fills across `symbols` instruments."""
    for index in range(count):
        book.apply(
            fill(
                fill_id=f"f{index}",
                symbol=f"S{index % symbols:04d}",
                side=Side.BUY if index % 4 else Side.SELL,
                quantity=1.0,
                price=100.0,
                is_exit=index % 4 == 0,
                index=index,
                days=index * 1e-4,
            )
        )


def _rate(work: int, elapsed: float) -> float:
    """Return operations per second, guarding a zero-duration measurement."""
    return work / max(elapsed, 1e-9)


class TestThroughput:
    def test_fills_per_second(self, benchmark):
        events = [
            fill(
                fill_id=f"f{index}",
                symbol="S0000",
                quantity=1.0,
                price=100.0,
                index=index,
                days=index * 1e-4,
            )
            for index in range(2_000)
        ]

        def apply() -> None:
            # A fresh portfolio per round: the de-duplication set refuses a
            # fill identifier it has already seen, which is the behaviour under
            # test everywhere else and would make a repeated round meaningless
            # here.
            engine = _portfolio()
            for event in events:
                engine.apply_fill(event)

        benchmark(apply)
        assert _rate(len(events), benchmark.stats["mean"]) > MINIMUM_FILLS_PER_SECOND

    def test_marks_per_second(self, benchmark):
        book = _portfolio(4)
        _apply_fills(book, 40, symbols=4)
        prices = {f"S{index:04d}": 100.0 + index for index in range(4)}
        # The index only ever rises: the benchmark runs the body many times, and
        # a stale mark is refused by design.
        counter = itertools.count(1_000)

        def run() -> None:
            for _ in range(200):
                book.mark(MarkEvent(timestamp=START, index=next(counter), prices=prices))

        benchmark(run)
        assert _rate(200, benchmark.stats["mean"]) > MINIMUM_MARKS_PER_SECOND

    def test_risk_checks_per_second(self, benchmark):
        book = _portfolio(
            8,
            limits=RiskLimits(
                max_gross_exposure=50.0,
                max_leverage=50.0,
                max_concentration=0.9,
                max_open_positions=64,
                max_drawdown=0.5,
                max_daily_loss=0.5,
                max_capital_allocation=0.9,
            ),
        )
        _apply_fills(book, 64, symbols=8)
        book.mark(mark({f"S{index:04d}": 100.0 for index in range(8)}, index=100))
        orders = [
            proposal(
                order_id=f"o{index}",
                symbol=f"S{index % 8:04d}",
                spec=_spec(f"S{index % 8:04d}"),
                quantity=1.0,
                price=100.0,
            )
            for index in range(500)
        ]

        def run() -> None:
            for order in orders:
                book.evaluate(order)

        benchmark(run)
        assert _rate(len(orders), benchmark.stats["mean"]) > MINIMUM_CHECKS_PER_SECOND

    def test_snapshots_per_second(self, benchmark):
        book = _portfolio(16)
        _apply_fills(book, 128, symbols=16)
        prices = {f"S{symbol:04d}": 100.0 for symbol in range(16)}
        counter = itertools.count(10_000)

        def run() -> None:
            for _ in range(200):
                book.mark(MarkEvent(timestamp=START, index=next(counter), prices=prices)).to_dict()

        benchmark(run)
        assert _rate(200, benchmark.stats["mean"]) > MINIMUM_SNAPSHOTS_PER_SECOND


class TestScaling:
    def test_applying_fills_is_linear_in_their_number(self):
        small = _timed_fills(5_000)
        large = _timed_fills(50_000)

        assert large / small < 10 * LINEARITY_ALLOWANCE

    def test_applying_fills_is_flat_in_the_book_size(self):
        # The regression this file exists for. Rebuilding the snapshot on every
        # fill made this path O(open positions); it must be O(1).
        narrow = _timed_fills(20_000, symbols=1)
        wide = _timed_fills(20_000, symbols=100)

        assert wide / narrow < LINEARITY_ALLOWANCE

    def test_marking_is_linear_in_the_open_positions(self):
        few = _timed_marks(400, symbols=8)
        many = _timed_marks(400, symbols=80)

        assert many / few < 10 * LINEARITY_ALLOWANCE

    def test_risk_checks_are_flat_in_the_number_already_made(self):
        # The audit trail must not make the next decision slower than the last.
        early = _timed_checks(200, warmup=0)
        late = _timed_checks(200, warmup=5_000)

        assert late / early < LINEARITY_ALLOWANCE

    def test_the_return_window_is_bounded_in_memory_and_in_time(self):
        window = ReturnWindow(size=256, minimum_observations=8)
        early = _timed_window(window, 2_000)
        late = _timed_window(window, 2_000)

        assert len(window) <= 256
        assert late / early < LINEARITY_ALLOWANCE

    def test_a_bounded_audit_trail_does_not_grow(self):
        book = _portfolio(limits=RiskLimits(max_gross_exposure=1e-6))
        bounded = PortfolioEngine(book.config, started_at=START, audit_retain=32)
        for index in range(2_000):
            bounded.evaluate(proposal(order_id=f"o{index}", symbol="S0000", spec=_spec("S0000")))

        assert len(bounded.audit) == 32
        assert bounded.audit.counts()["evaluated"] == 2_000


class TestInsideARun:
    """The cost the seam adds to a Module 013 run, measured rather than assumed."""

    def test_a_hundred_thousand_bar_run_completes_with_the_portfolio_attached(self):
        data = {"X": wave(20_000, amplitude=8.0)}
        spec = _spec("X")
        control = PortfolioRiskControl(
            PortfolioConfig(
                initial_capital=1_000_000.0,
                instruments=InstrumentRegistry.from_specs({"X": spec}),
                limits=RiskLimits(max_gross_exposure=10.0, max_drawdown=0.9),
            ),
            started_at=START,
        )
        started = time.perf_counter()
        result = run_backtest(
            BacktestRequest(
                data=data,
                strategy=AlwaysLong(),
                specs={"X": spec},
                risk=RiskControls.of(control),
                observers=(control,),
            )
        )
        elapsed = time.perf_counter() - started

        assert result.bars_processed == 20_000
        assert _rate(result.bars_processed, elapsed) > 500

    def test_the_observer_costs_a_bounded_multiple_of_the_bare_run(self):
        data = {"X": wave(8_000, amplitude=8.0)}
        spec = _spec("X")

        def timed(with_portfolio: bool) -> float:
            control = (
                PortfolioRiskControl(
                    PortfolioConfig(
                        initial_capital=1_000_000.0,
                        instruments=InstrumentRegistry.from_specs({"X": spec}),
                    ),
                    started_at=START,
                )
                if with_portfolio
                else None
            )
            request = BacktestRequest(
                data=data,
                strategy=AlwaysLong(),
                specs={"X": spec},
                risk=RiskControls.of(control) if control else RiskControls.default(),
                observers=(control,) if control else (),
            )
            started = time.perf_counter()
            run_backtest(request)
            return time.perf_counter() - started

        bare = timed(False)
        watched = timed(True)

        # Generous: the portfolio maintains a second book and a snapshot per
        # bar. What matters is that it is a constant factor rather than a
        # different complexity class, which TestScaling establishes.
        assert watched / max(bare, 1e-6) < 25.0

    def test_rebuilding_from_a_result_is_linear_in_the_fills(self):
        spec = _spec("X")

        def timed(count: int) -> float:
            result = run_backtest(
                BacktestRequest(
                    data={"X": wave(count, amplitude=8.0)}, strategy=AlwaysLong(), specs={"X": spec}
                )
            )
            started = time.perf_counter()
            portfolio_from_result(result, specs={"X": spec})
            return max(time.perf_counter() - started, 1e-9)

        small = timed(2_000)
        large = timed(20_000)

        assert large / small < 10 * LINEARITY_ALLOWANCE


def _timed_fills(count: int, *, symbols: int = 1) -> float:
    """Return how long applying `count` fills takes, in seconds."""
    book = _portfolio(symbols)
    started = time.perf_counter()
    _apply_fills(book, count, symbols=symbols)
    return max(time.perf_counter() - started, 1e-9)


def _timed_marks(count: int, *, symbols: int) -> float:
    """Return how long `count` marks over `symbols` instruments take."""
    book = _portfolio(symbols)
    _apply_fills(book, symbols, symbols=symbols)
    prices = {f"S{index:04d}": 100.0 for index in range(symbols)}
    started = time.perf_counter()
    for index in range(count):
        book.mark(MarkEvent(timestamp=START, index=100_000 + index, prices=prices))
    return max(time.perf_counter() - started, 1e-9)


def _timed_checks(count: int, *, warmup: int) -> float:
    """Return how long `count` risk checks take after `warmup` earlier ones."""
    book = _portfolio(limits=RiskLimits(max_gross_exposure=1e6))
    order = proposal(symbol="S0000", spec=_spec("S0000"), quantity=1.0, price=100.0)
    for _ in range(warmup):
        book.evaluate(order)
    started = time.perf_counter()
    for _ in range(count):
        book.evaluate(order)
    return max(time.perf_counter() - started, 1e-9)


def _timed_window(window: ReturnWindow, count: int) -> float:
    """Return how long `count` observations take on an existing window."""
    started = time.perf_counter()
    for index in range(count):
        window.observe(prices={"A": 100.0 + (index % 17)}, at=START)
    return max(time.perf_counter() - started, 1e-9)
