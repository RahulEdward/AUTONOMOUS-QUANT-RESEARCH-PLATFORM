"""What a backtest returns.

One immutable object carrying everything the run produced: the manifest that
identifies it, the equity curve, the four ledgers, the metrics, the positions
still open at the end, and the warnings.

**The warnings are not decoration.** They are where the engine says what it had
to assume: that no transaction costs were modelled, that an instrument's
contract size was defaulted, that same-bar fills were permitted, that a position
was closed because the file ended rather than because the rule said so. A
headline return read without them is a number without its units.

**Nothing here is optimised for looking good.** There is no gross-of-costs
return, no figure that excludes the losing trades, and no summary that omits the
rejected orders. Every aggregate is computed from the same ledgers a reader can
inspect.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.utils.serialization import dump_json

if TYPE_CHECKING:
    from datetime import datetime

    from aqrp.domain.metrics import PerformanceMetrics, TradeStatistics
    from aqrp.domain.positions import Position
    from aqrp.engine.accounting import AccountState
    from aqrp.engine.ledger import EquitySeries, FillLedger, OrderLedger, TradeLedger
    from aqrp.engine.reproducibility import RunManifest

__all__ = ["BacktestResult"]


@dataclass(frozen=True, slots=True, kw_only=True)
class BacktestResult:
    """Everything one backtest produced.

    Attributes:
        manifest: What identifies the run; built before the first bar.
        equity: The equity curve, one point per replay instant.
        orders: Every order, including the refused ones.
        fills: Every executed leg, with its costs broken out.
        trades: Every completed round trip.
        metrics: Headline performance, net of costs.
        trade_statistics: Trade-level summary, net of costs.
        final_state: The account at the last instant.
        open_positions: What was still held when the run ended.
        warnings: What the engine had to assume, and what a reader must know.
        bars_processed: How many instants were replayed.
        exposure_periods: How many instants had a position open.
        elapsed_seconds: Wall-clock time the run took.
        name: The request's label.
        metadata: The request's annotations.
    """

    manifest: RunManifest
    equity: EquitySeries
    orders: OrderLedger
    fills: FillLedger
    trades: TradeLedger
    metrics: PerformanceMetrics
    trade_statistics: TradeStatistics
    final_state: AccountState
    open_positions: tuple[Position, ...] = ()
    warnings: tuple[str, ...] = ()
    bars_processed: int = 0
    exposure_periods: int = 0
    elapsed_seconds: float = 0.0
    name: str = ""
    metadata: dict[str, str] = field(default_factory=dict)

    @property
    def fingerprint(self) -> str:
        """Return the run's identity.

        Two results with the same fingerprint were produced from the same
        request and must be identical. Two with different fingerprints are
        different backtests, whatever their headline numbers suggest.
        """
        return self.manifest.fingerprint()

    @property
    def initial_equity(self) -> float:
        """Return the balance the run started with."""
        return self.equity.initial_equity

    @property
    def final_equity(self) -> float:
        """Return account equity at the last instant."""
        return self.equity.final_equity

    @property
    def net_pnl(self) -> float:
        """Return profit over the whole run, after every cost."""
        return self.final_equity - self.initial_equity

    @property
    def total_return(self) -> float:
        """Return profit as a fraction of starting capital."""
        return self.metrics.total_return

    @property
    def max_drawdown(self) -> float:
        """Return the deepest peak-to-trough decline, as a positive fraction."""
        return self.metrics.max_drawdown

    @property
    def trade_count(self) -> int:
        """Return how many round trips completed."""
        return len(self.trades)

    @property
    def is_profitable(self) -> bool:
        """Return whether the run ended above its starting capital.

        Stated as a plain fact with no threshold attached. The engine has no
        notion of a good result, and nothing in it branches on this.
        """
        return self.net_pnl > 0

    def costs(self) -> dict[str, float]:
        """Return every cost the run paid, broken out.

        Returns:
            Commission, spread, slippage and their total. Reconciled against the
            account by the engine before the result is returned, so these agree
            with the equity curve by construction rather than by coincidence.
        """
        totals = self.fills.totals()
        return {**totals, "total": sum(totals.values(), 0.0)}

    def summary(self) -> dict[str, Any]:
        """Return the figures a reader wants first.

        Returns:
            A JSON-serialisable mapping. Deliberately includes the costs, the
            rejected-order count and the forced-exit count alongside the return:
            a summary that omitted them would let a rule that could not have
            been traded look like one that could.
        """
        return {
            "name": self.name,
            "fingerprint": self.fingerprint,
            "bars": self.bars_processed,
            "initial_equity": self.initial_equity,
            "final_equity": self.final_equity,
            "net_pnl": self.net_pnl,
            "total_return": self.total_return,
            "max_drawdown": self.max_drawdown,
            "sharpe_ratio": self.metrics.sharpe_ratio,
            "trades": self.trade_count,
            "win_rate": self.metrics.win_rate,
            "profit_factor": self.metrics.profit_factor,
            "exposure": self.metrics.exposure,
            "costs": self.costs(),
            "orders": self.orders.counts(),
            "rejections": self.orders.rejection_reasons(),
            "exit_reasons": self.trades.exit_reasons(),
            "forced_exits": len(self.trades.forced_exits()),
            "open_positions": len(self.open_positions),
            "warnings": list(self.warnings),
            "elapsed_seconds": round(self.elapsed_seconds, 4),
        }

    def lines(self) -> tuple[str, ...]:
        """Return the summary as human-readable lines.

        Returns:
            One line per figure, for a terminal or a log. Costs and warnings are
            included: a rendering that dropped them would be the one people
            quote.
        """
        summary = self.summary()
        costs = self.costs()
        lines = [
            (
                f"backtest {self.name or self.manifest.strategy.get('strategy_id', 'unnamed')}"
                f" [{self.fingerprint}]"
            ),
            f"  bars           {self.bars_processed:,}",
            f"  equity         {self.initial_equity:,.2f} -> {self.final_equity:,.2f}",
            f"  net P&L        {self.net_pnl:,.2f} ({self.total_return:+.2%})",
            f"  max drawdown   {self.max_drawdown:.2%}",
            (
                f"  trades         {self.trade_count} "
                f"(win rate {self.metrics.win_rate:.1%}, "
                f"profit factor {self.metrics.profit_factor:.2f})"
            ),
            (
                f"  costs          {costs['total']:,.2f} "
                f"(commission {costs['commission']:,.2f}, "
                f"spread {costs['spread']:,.2f}, slippage {costs['slippage']:,.2f})"
            ),
            f"  orders         {summary['orders']}",
        ]
        if self.trades.exit_reasons():
            lines.append(f"  exits          {self.trades.exit_reasons()}")
        if self.open_positions:
            lines.append(f"  still open     {[p.symbol for p in self.open_positions]}")
        lines.extend(f"  warning        {warning}" for warning in self.warnings)
        return tuple(lines)

    def to_json(self) -> str:
        """Return the summary and the manifest as indented JSON.

        Returns:
            The text. The ledgers are deliberately excluded: a run over ten
            million bars has an equity curve that does not belong in a JSON
            document, and the columnar arrays are the right transport for it.
        """
        return dump_json({"summary": self.summary(), "manifest": self.manifest.to_dict()}, indent=2)

    def period(self) -> tuple[datetime, datetime] | None:
        """Return the first and last instant replayed.

        Returns:
            The bounds, or ``None`` for an empty run.
        """
        if self.metrics.start is None or self.metrics.end is None:
            return None
        return self.metrics.start, self.metrics.end

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return (
            f"BacktestResult(bars={self.bars_processed}, trades={self.trade_count}, "
            f"return={self.total_return:+.2%}, fingerprint={self.fingerprint!r})"
        )
