"""Run a backtest, then show what the engine refuses to do.

Three parts, in the order a researcher meets them:

1. **A backtest.** A moving-average crossover on a synthetic series, with real
   trading terms and real costs, and the result read back.
2. **The look-ahead defence.** What happens when a rule reaches for the next
   bar, and what the engine cannot stop - which is why the truncation invariant
   exists as well.
3. **The research boundary.** Two configurations are two backtests, submitted by
   the caller. The engine will not vary a parameter itself, and the imports that
   would let it are refused by the architecture checker.

Run it from the repository root, with or without an install::

    python examples/05_backtest_a_strategy.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

# Makes the example runnable from a bare checkout, before `pip install -e .`.
_SRC = Path(__file__).resolve().parent.parent / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from aqrp.domain.chunks import BarChunk
from aqrp.engine import (
    BacktestRequest,
    CostModel,
    LookaheadError,
    RiskPerTradeSizer,
    StrategyContext,
    TradingSpec,
    run_backtest,
)

BARS = 4_000
SEED = 20260812


def build_series() -> BarChunk:
    """Return a synthetic minute series with a drift and a range on every bar.

    Returns:
        The bars. Seeded, so this example prints the same numbers every time -
        which is the property the whole platform is built around.
    """
    generator = np.random.default_rng(SEED)
    closes = 1.10 + np.cumsum(generator.normal(0.0, 0.0004, size=BARS))
    opens = np.concatenate(([1.10], closes[:-1]))
    wick = np.abs(generator.normal(0.0, 0.0003, size=BARS))
    stamps = np.datetime64("2026-01-05T00:00", "ns") + np.arange(BARS) * np.timedelta64(
        1, "m"
    ).astype("timedelta64[ns]")
    return BarChunk.from_arrays(
        stamps,
        opens,
        np.maximum(opens, closes) + wick,
        np.minimum(opens, closes) - wick,
        closes,
        np.full(BARS, 100.0),
    )


class Crossover:
    """Holds long while a fast average is above a slow one."""

    strategy_id = "sma_crossover"
    version = "1.0.0"

    def __init__(self, *, fast: int, slow: int) -> None:
        """Name the two averages.

        Args:
            fast: The fast period.
            slow: The slow period.
        """
        self.fast = f"indicator_sma_{fast}"
        self.slow = f"indicator_sma_{slow}"

    def on_bar(self, context: StrategyContext) -> None:
        """Cross up to buy, cross down to close."""
        indicators = context.indicators()
        fast = indicators[self.fast]
        slow = indicators[self.slow]
        if not fast.is_finite or not slow.is_finite:
            return
        if fast.value > slow.value and not context.is_long():
            context.buy(stop_loss=context.market.close.value - 0.0020)
        elif fast.value < slow.value and context.is_long():
            context.close()


class Peeker:
    """A rule that asks for the next bar. It does not get one."""

    strategy_id = "peeker"
    version = "1.0.0"

    def on_bar(self, context: StrategyContext) -> None:
        """Try to read one bar ahead."""
        _ = context.market.close[+1]


def request_for(*, fast: int, slow: int) -> BacktestRequest:
    """Build one fully specified backtest.

    Args:
        fast: The fast average's period.
        slow: The slow average's period.

    Returns:
        The request. Everything that can change a number is on this object:
        there is no ambient configuration the engine reads.
    """
    return BacktestRequest(
        data={"EURUSD": build_series()},
        strategy=Crossover(fast=fast, slow=slow),
        specs={"EURUSD": TradingSpec.forex("EURUSD")},
        indicators=(("sma", {"period": fast}), ("sma", {"period": slow})),
        costs=CostModel.retail_forex(),
        sizer=RiskPerTradeSizer(risk_fraction=0.01, fallback=0.1),
        initial_balance=10_000.0,
        periods_per_year=525_600,
        name=f"crossover-{fast}-{slow}",
    )


def main() -> None:
    """Run the three parts."""
    print("=" * 72)
    print("1. A BACKTEST")
    print("=" * 72)

    result = run_backtest(request_for(fast=10, slow=30))
    print("\n".join(result.lines()))

    print("\nThe first three trades:")
    for trade in result.trades.trades()[:3]:
        print(
            f"  {trade.side:<4} {trade.quantity:>5.2f} @ {trade.entry_price:.5f}"
            f" -> {trade.exit_price:.5f}  {trade.exit_reason:<14}"
            f" net {trade.net_pnl:>8.2f}"
        )

    print("\nWhat identifies this run:")
    print(f"  fingerprint    {result.fingerprint}")
    print(f"  dataset hash   {result.manifest.dataset_hashes['EURUSD']}")
    print(
        f"  strategy       {result.manifest.strategy['strategy_id']} "
        f"v{result.manifest.strategy['version']}"
    )
    print(f"  intrabar       {result.manifest.configuration['intrabar']}")
    print(f"  fill timing    {result.manifest.configuration['fill_timing']}")

    again = run_backtest(request_for(fast=10, slow=30))
    identical = again.equity.equity.tolist() == result.equity.equity.tolist()
    print(f"\n  re-running the same request is identical: {identical}")

    print()
    print("=" * 72)
    print("2. THE LOOK-AHEAD DEFENCE")
    print("=" * 72)

    peeking = BacktestRequest(
        data={"EURUSD": build_series()},
        strategy=Peeker(),
        specs={"EURUSD": TradingSpec.forex("EURUSD")},
    )
    try:
        run_backtest(peeking)
    except Exception as error:  # noqa: BLE001 - the point of the example is the error
        cause = error.__cause__
        assert isinstance(cause, LookaheadError)
        print(f"\n  a rule asking for the next bar gets: {type(cause).__name__}")
        print(f"  {cause.message}")

    print("\n  What the API cannot stop is a rule that reads no future bar and")
    print("  still depends on every bar in the file - one normalising against")
    print("  the whole series' mean, say. That is what the truncation invariant")
    print("  in tests/unit/test_engine_lookahead.py exists to catch, and there")
    print("  is a control there asserted to fail it.")

    print()
    print("=" * 72)
    print("3. THE RESEARCH BOUNDARY")
    print("=" * 72)

    print("\n  Two configurations are two backtests. The *caller* submits both;")
    print("  the engine never varies a parameter itself.\n")
    for fast, slow in ((10, 30), (5, 50)):
        outcome = run_backtest(request_for(fast=fast, slow=slow))
        print(
            f"  sma({fast:>2}, {slow:>2})  return {outcome.total_return:>+7.2%}"
            f"  trades {outcome.trade_count:>3}"
            f"  drawdown {outcome.max_drawdown:>6.2%}"
            f"  [{outcome.fingerprint[:16]}...]"
        )

    print("\n  Both are separately identifiable, and neither is 'the best' - the")
    print("  engine has no notion of one. Ranking, selecting and searching")
    print("  belong to Modules 016 and 018-025, and `aqrp.engine` is forbidden")
    print("  to import any of them. See docs/BACKTEST.md and ADR-0017.")


if __name__ == "__main__":
    main()
