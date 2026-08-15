"""Repositories for what a backtest actually did.

Signals, orders and trades, in the order they occur: a strategy emits a signal,
the engine turns it into an order, the order fills into a trade. Keeping all
three rather than only trades is what makes a run auditable - "why was there no
trade here?" is answerable only if the signal that was never filled was
recorded.

These are the platform's high-volume tables. A single multi-year run over
several instruments produces hundreds of thousands of rows across them, and a
sweep multiplies that by the number of trials. Everything here is designed
around that: bulk insert, streaming reads, and composite indexes that cover
both the filter and the sort.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from aqrp.database.query import Direction, Operator, Query
from aqrp.database.repository import Repository
from aqrp.database.schema import ORDERS_TABLE, SIGNALS_TABLE, TRADES_TABLE

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator
    from datetime import datetime

    from aqrp.database.repository import Record

__all__ = ["OrderRepository", "SignalRepository", "TradeRepository"]


class TradeRepository(Repository):
    """Executed trades.

    The largest table in the schema and the one every report reads. Both of its
    composite indexes exist to serve one shape of query - a run's or a symbol's
    trades in time order - from the index alone, without a sort.
    """

    table = TRADES_TABLE
    identifier = "trade_id"

    def describe(self) -> str:
        """Return what this repository stores."""
        return "trades: executed round trips with entry, exit and realised P&L"

    def for_run(self, run_id: str) -> list[Record]:
        """Return a run's trades in entry order.

        Args:
            run_id: The run.

        Returns:
            The trades, earliest entry first. Served by
            ``ix_trades_run_entry``.

        For a run with more than a few thousand trades, prefer
        :meth:`stream_run`: this method materialises the whole result.
        """
        return self.select(Query.by("run_id", run_id).order_by("entry_time"))

    def stream_run(self, run_id: str, *, batch_size: int = 1000) -> Iterator[Record]:
        """Yield a run's trades without materialising them.

        Args:
            run_id: The run.
            batch_size: Rows per driver round trip.

        Yields:
            Trades in entry order.

        The correct way to read a large run. A ten-million-trade sweep read via
        :meth:`for_run` would hold the whole result in memory twice.
        """
        query = Query.by("run_id", run_id).order_by("entry_time")
        yield from self.stream(query, batch_size=batch_size)

    def for_symbol(
        self, symbol: str, *, start: datetime | None = None, end: datetime | None = None
    ) -> list[Record]:
        """Return trades on one instrument, optionally within a window.

        Args:
            symbol: The instrument symbol.
            start: Earliest entry time, inclusive.
            end: Latest entry time, inclusive.

        Returns:
            The trades in entry order.
        """
        query = Query.by("symbol", symbol)
        if start is not None:
            query = query.where("entry_time", Operator.GE, value=start)
        if end is not None:
            query = query.where("entry_time", Operator.LE, value=end)
        return self.select(query.order_by("entry_time"))

    def open_trades(self, run_id: str) -> list[Record]:
        """Return a run's trades that have not been closed.

        Args:
            run_id: The run.

        Returns:
            The open trades in entry order. At the end of a completed run this
            should be empty or exactly the positions held at the final bar;
            anything else means the engine lost track of a position.
        """
        query = Query.by("run_id", run_id).where("exit_time", Operator.IS_NULL)
        return self.select(query.order_by("entry_time"))

    def record_batch(self, trades: Iterable[Record], *, batch_size: int = 500) -> int:
        """Insert many trades in batches.

        Args:
            trades: The trades to record.
            batch_size: Rows per driver call.

        Returns:
            Rows inserted.

        The write path the engine uses at the end of a run. Named rather than
        left as the inherited ``add_all`` so the call site says what it is.
        """
        return self.add_all(trades, batch_size=batch_size)

    def summary(self, run_id: str) -> dict[str, Any]:
        """Return aggregate trade statistics for a run.

        Args:
            run_id: The run.

        Returns:
            Counts and P&L totals. Computed in the database rather than by
            reading every trade into Python: for a large run the difference is
            seconds against minutes, and this summary is the first thing every
            report asks for.
        """
        placeholder = self.dialect.placeholder
        row = self._unit.fetch_one(
            "SELECT COUNT(*) AS trades, "
            'SUM(CASE WHEN "pnl" > 0 THEN 1 ELSE 0 END) AS winners, '
            'SUM(CASE WHEN "pnl" < 0 THEN 1 ELSE 0 END) AS losers, '
            'SUM("pnl") AS total_pnl, '
            'SUM("fees") AS total_fees, '
            'MIN("entry_time") AS first_entry, '
            'MAX("exit_time") AS last_exit '
            f'FROM "trades" WHERE "run_id" = {placeholder}',
            (run_id,),
        )
        if row is None:  # pragma: no cover - an aggregate always returns a row
            return {"trades": 0}

        trades = int(row["trades"] or 0)
        winners = int(row["winners"] or 0)
        return {
            "trades": trades,
            "winners": winners,
            "losers": int(row["losers"] or 0),
            # Reported as None rather than 0.0 when there are no trades: a win
            # rate of zero and an undefined win rate are different findings.
            "win_rate": (winners / trades) if trades else None,
            "total_pnl": float(row["total_pnl"]) if row["total_pnl"] is not None else None,
            "total_fees": float(row["total_fees"]) if row["total_fees"] is not None else None,
            "first_entry": row["first_entry"],
            "last_exit": row["last_exit"],
        }

    def symbols(self, run_id: str) -> list[str]:
        """Return the instruments a run traded.

        Args:
            run_id: The run.

        Returns:
            The symbols in alphabetical order.
        """
        placeholder = self.dialect.placeholder
        rows = self._unit.fetch_all(
            f'SELECT DISTINCT "symbol" FROM "trades" WHERE "run_id" = {placeholder} '
            'ORDER BY "symbol"',
            (run_id,),
        )
        return [row[0] for row in rows]


class OrderRepository(Repository):
    """Submitted orders, filled or not.

    Kept separately from trades because an order that never filled leaves no
    trade, and those are exactly the orders worth examining when a strategy
    underperforms its own backtest.
    """

    table = ORDERS_TABLE
    identifier = "order_id"

    def describe(self) -> str:
        """Return what this repository stores."""
        return "orders: submitted orders and their fill status"

    def for_run(self, run_id: str) -> list[Record]:
        """Return a run's orders in submission order.

        Args:
            run_id: The run.

        Returns:
            The orders, earliest first.
        """
        return self.select(Query.by("run_id", run_id).order_by("submitted_at"))

    def by_status(self, run_id: str, status: str) -> list[Record]:
        """Return a run's orders in one status.

        Args:
            run_id: The run.
            status: The order status.

        Returns:
            The orders, earliest first.
        """
        query = Query.by("run_id", run_id).where("status", value=status)
        return self.select(query.order_by("submitted_at"))

    def unfilled(self, run_id: str) -> list[Record]:
        """Return a run's orders with no fill recorded.

        Args:
            run_id: The run.

        Returns:
            The orders, earliest first.
        """
        query = Query.by("run_id", run_id).where("filled_quantity", Operator.IS_NULL)
        return self.select(query.order_by("submitted_at"))

    def status_counts(self, run_id: str) -> dict[str, int]:
        """Return how many orders reached each status.

        Args:
            run_id: The run.

        Returns:
            Status to count. A run where most orders are 'rejected' is not
            producing the results it appears to.
        """
        placeholder = self.dialect.placeholder
        rows = self._unit.fetch_all(
            f'SELECT "status", COUNT(*) AS n FROM "orders" WHERE "run_id" = {placeholder} '
            'GROUP BY "status"',
            (run_id,),
        )
        return {row["status"]: int(row["n"]) for row in rows}


class SignalRepository(Repository):
    """Signals emitted by strategies.

    ``generated_at`` and ``executable_at`` are separate columns on purpose.
    The gap between them is the platform's look-ahead guard made durable: a
    signal generated on a bar's close is not executable until the next bar
    opens, and storing both means a stored run can be *audited* for look-ahead
    bias rather than merely trusted not to have it.
    """

    table = SIGNALS_TABLE
    identifier = "signal_id"

    def describe(self) -> str:
        """Return what this repository stores."""
        return "signals: strategy signals with generation and execution times"

    def for_run(self, run_id: str) -> list[Record]:
        """Return a run's signals in generation order.

        Args:
            run_id: The run.

        Returns:
            The signals, earliest first.
        """
        return self.select(Query.by("run_id", run_id).order_by("generated_at"))

    def for_strategy(self, strategy_id: str, *, limit: int = 1000) -> list[Record]:
        """Return one strategy's signals across runs.

        Args:
            strategy_id: The strategy.
            limit: Maximum rows.

        Returns:
            The signals, newest first.
        """
        query = (
            Query.by("strategy_id", strategy_id)
            .order_by("generated_at", Direction.DESC)
            .paginate(1, limit)
        )
        return self.select(query)

    def strongest(self, run_id: str, *, limit: int = 20) -> list[Record]:
        """Return a run's highest-conviction signals.

        Args:
            run_id: The run.
            limit: Maximum rows.

        Returns:
            The signals, strongest first.
        """
        query = Query.by("run_id", run_id).order_by("strength", Direction.DESC).paginate(1, limit)
        return self.select(query)

    def leaking(self, run_id: str) -> list[Record]:
        """Return signals executable no later than they were generated.

        Args:
            run_id: The run.

        Returns:
            The offending signals, earliest first; empty for a sound run.

        A non-empty result is a look-ahead bias finding: the run acted on
        information at or before the moment it became available, which makes
        every result derived from it invalid. It is a query rather than a
        constraint because the answer is worth *reporting* per run, not just
        rejecting per row.
        """
        placeholder = self.dialect.placeholder
        rows = self._unit.fetch_all(
            'SELECT * FROM "signals" '
            f'WHERE "run_id" = {placeholder} AND "executable_at" IS NOT NULL '
            'AND "executable_at" <= "generated_at" ORDER BY "generated_at"',
            (run_id,),
        )
        return [self.to_record(row) for row in rows]
