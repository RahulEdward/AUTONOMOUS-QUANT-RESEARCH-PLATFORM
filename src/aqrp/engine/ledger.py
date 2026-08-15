"""The audit trail: every order, every fill, every trade, every equity point.

A backtest's headline number is worth exactly as much as the record behind it.
These ledgers are that record, and they are deliberately complete rather than
summarised: every order the strategy submitted including the ones that were
refused, every leg that executed including its cost breakdown, every completed
round trip including why it ended, and the account's worth at every instant.

**Rejections are recorded, not dropped.** An order refused for margin is a fact
about the strategy - it wanted a position the account could not carry - and a
ledger that omitted it would present the strategy as one that simply traded
less. :meth:`OrderLedger.rejections` is often the most informative thing in a
result.

**The equity curve is stored columnar, and preallocated.** One run over ten
million bars produces ten million equity points; a list of frozen objects would
cost gigabytes and make every downstream statistic a Python loop. A replay knows
its length before it starts, so the curve allocates its columns once and writes
into them by index - which is both smaller and faster than appending.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import numpy as np

from aqrp.domain.enums import ExitReason, OrderStatus

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from datetime import datetime

    from numpy.typing import NDArray

    from aqrp.domain.orders import OrderResult
    from aqrp.domain.positions import Trade
    from aqrp.engine.accounting import AccountState
    from aqrp.engine.enums import RejectionReason
    from aqrp.engine.orders import Fill

__all__ = ["EquityCurve", "EquitySeries", "FillLedger", "OrderLedger", "OrderRecord", "TradeLedger"]


@dataclass(frozen=True, slots=True, kw_only=True)
class OrderRecord:
    """One order's whole life, from submission to terminal status.

    Wraps the domain's :class:`~aqrp.domain.orders.OrderResult` - which is the
    portable, storable record - with the replay detail a researcher needs and a
    stored result does not: which bar it was submitted on, which bar it filled
    on, why it exists, and the cost breakdown the domain model nets into one
    number.

    Attributes:
        result: The settled domain record.
        purpose: Why the order existed - entry, exit, protective, liquidation.
        submitted_index: The replay index it was submitted on.
        settled_index: The replay index it reached its terminal status on.
        spread_cost: Spread component of the friction, in quote currency.
        slippage_cost: Slippage component, in quote currency.
        rejection: The typed reason it was refused, when it was.
        note: Free text from the execution model, for example a gap
            explanation.
    """

    result: OrderResult
    purpose: str
    submitted_index: int
    settled_index: int
    spread_cost: float = 0.0
    slippage_cost: float = 0.0
    rejection: RejectionReason | None = None
    note: str = ""

    @property
    def order_id(self) -> str:
        """Return the simulator's identifier."""
        return self.result.order_id

    @property
    def symbol(self) -> str:
        """Return the instrument."""
        return self.result.symbol

    @property
    def was_rejected(self) -> bool:
        """Return whether the order was refused."""
        return self.result.status is OrderStatus.REJECTED

    @property
    def was_filled(self) -> bool:
        """Return whether anything traded."""
        return self.result.filled_quantity > 0


class OrderLedger:
    """Every order the run produced, in submission sequence.

    Example:
        >>> ledger = OrderLedger()
        >>> len(ledger)
        0
        >>> ledger.counts()
        {'submitted': 0, 'filled': 0, 'rejected': 0, 'cancelled': 0}
    """

    __slots__ = ("_records",)

    def __init__(self) -> None:
        """Create an empty ledger."""
        self._records: list[OrderRecord] = []

    def __len__(self) -> int:
        """Return how many orders were recorded."""
        return len(self._records)

    def __iter__(self) -> Iterator[OrderRecord]:
        """Iterate the records in submission sequence."""
        return iter(self._records)

    def record(self, entry: OrderRecord) -> None:
        """Append one order's settled record.

        Args:
            entry: The record.
        """
        self._records.append(entry)

    def records(self) -> tuple[OrderRecord, ...]:
        """Return every record, in submission sequence."""
        return tuple(self._records)

    def rejections(self) -> tuple[OrderRecord, ...]:
        """Return every refused order.

        Returns:
            The refused records. Frequently the most informative part of a
            result: a strategy whose orders are mostly refused has said
            something the equity curve cannot.
        """
        return tuple(record for record in self._records if record.was_rejected)

    def for_symbol(self, symbol: str) -> tuple[OrderRecord, ...]:
        """Return every record for one instrument.

        Args:
            symbol: The instrument.

        Returns:
            The records, in submission sequence.
        """
        return tuple(record for record in self._records if record.symbol == symbol)

    def counts(self) -> dict[str, int]:
        """Return a summary of order outcomes.

        Returns:
            Submitted, filled, rejected and cancelled counts.
        """
        return {
            "submitted": len(self._records),
            "filled": sum(1 for record in self._records if record.was_filled),
            "rejected": sum(1 for record in self._records if record.was_rejected),
            "cancelled": sum(
                1
                for record in self._records
                if record.result.status in {OrderStatus.CANCELLED, OrderStatus.EXPIRED}
            ),
        }

    def rejection_reasons(self) -> dict[str, int]:
        """Return how many orders each rejection reason accounted for.

        Returns:
            Reason to count, sorted by reason so the mapping is deterministic.
        """
        tally: dict[str, int] = {}
        for record in self._records:
            if record.rejection is not None:
                tally[str(record.rejection)] = tally.get(str(record.rejection), 0) + 1
        return dict(sorted(tally.items()))

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"OrderLedger({self.counts()})"


class FillLedger:
    """Every executed leg, with its costs broken out.

    Finer-grained than the order ledger: a partially filled order produces
    several entries here and one there. This is what a study reads to ask what
    the spread actually cost, or whether the fills clustered at a particular
    hour.

    Example:
        >>> ledger = FillLedger()
        >>> ledger.totals()
        {'commission': 0.0, 'spread': 0.0, 'slippage': 0.0}
    """

    __slots__ = ("_by_order", "_fills")

    def __init__(self) -> None:
        """Create an empty ledger."""
        self._fills: list[Fill] = []
        # Legs indexed by their order, because settling an order needs its own
        # legs and scanning every fill in the run to find them makes the loop
        # quadratic in the number of fills.
        self._by_order: dict[str, list[Fill]] = {}

    def __len__(self) -> int:
        """Return how many legs executed."""
        return len(self._fills)

    def __iter__(self) -> Iterator[Fill]:
        """Iterate the fills in execution order."""
        return iter(self._fills)

    def record(self, fill: Fill) -> None:
        """Append one executed leg.

        Args:
            fill: The leg.
        """
        self._fills.append(fill)
        self._by_order.setdefault(fill.order_id, []).append(fill)

    def for_order(self, order_id: str) -> tuple[Fill, ...]:
        """Return one order's executed legs, in execution order.

        Args:
            order_id: The order.

        Returns:
            Its legs, empty when it never traded.
        """
        return tuple(self._by_order.get(order_id, ()))

    def fills(self) -> tuple[Fill, ...]:
        """Return every leg, in execution order."""
        return tuple(self._fills)

    def totals(self) -> dict[str, float]:
        """Return the summed cost components.

        Returns:
            Commission, spread and slippage totals in quote currency. These must
            equal the account's running totals at the end of a run, which the
            engine asserts.
        """
        return {
            "commission": sum((fill.commission for fill in self._fills), 0.0),
            "spread": sum((fill.spread_cost for fill in self._fills), 0.0),
            "slippage": sum((fill.slippage_cost for fill in self._fills), 0.0),
        }

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"FillLedger(fills={len(self._fills)})"


class TradeLedger:
    """Every completed round trip, in the order they closed.

    Example:
        >>> ledger = TradeLedger()
        >>> ledger.exit_reasons()
        {}
    """

    __slots__ = ("_trades",)

    def __init__(self) -> None:
        """Create an empty ledger."""
        self._trades: list[Trade] = []

    def __len__(self) -> int:
        """Return how many round trips closed."""
        return len(self._trades)

    def __iter__(self) -> Iterator[Trade]:
        """Iterate the trades in closing order."""
        return iter(self._trades)

    def record(self, trade: Trade) -> None:
        """Append one completed round trip.

        Args:
            trade: The trade.
        """
        self._trades.append(trade)

    def trades(self) -> tuple[Trade, ...]:
        """Return every trade, in closing order."""
        return tuple(self._trades)

    def closed_by(self, index_of: Sequence[float]) -> tuple[Trade, ...]:
        """Return the trades, filtered by a caller-supplied mask.

        Args:
            index_of: One truthy value per trade.

        Returns:
            The trades whose corresponding value is truthy.
        """
        return tuple(trade for trade, keep in zip(self._trades, index_of, strict=True) if keep)

    def exit_reasons(self) -> dict[str, int]:
        """Return how many trades each exit reason accounted for.

        Returns:
            Reason to count, sorted. The *mix* is diagnostic in a way aggregate
            return is not: a rule whose winners are take-profits and whose
            losers are backtest-end exits is a rule that does not cut losses.
        """
        tally: dict[str, int] = {}
        for trade in self._trades:
            tally[str(trade.exit_reason)] = tally.get(str(trade.exit_reason), 0) + 1
        return dict(sorted(tally.items()))

    def forced_exits(self) -> tuple[Trade, ...]:
        """Return the trades whose exit was imposed rather than chosen.

        Returns:
            End-of-sample and margin-call exits. Statistics that treat these as
            strategy decisions overstate what the rule actually did.
        """
        return tuple(trade for trade in self._trades if trade.is_forced_exit)

    def totals(self) -> dict[str, float]:
        """Return summed profit and costs across every trade.

        Returns:
            Gross, net, commission and slippage totals.
        """
        return {
            "gross_pnl": sum((trade.gross_pnl for trade in self._trades), 0.0),
            "net_pnl": sum((trade.net_pnl for trade in self._trades), 0.0),
            "commission": sum((trade.commission for trade in self._trades), 0.0),
            "slippage": sum((trade.slippage for trade in self._trades), 0.0),
        }

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"TradeLedger(trades={len(self._trades)})"


@dataclass(frozen=True, slots=True, kw_only=True)
class EquitySeries:
    """The equity curve, frozen into columns.

    Attributes:
        timestamps: One instant per replay bar, UTC, as ``datetime64[ns]``.
        equity: Account worth at each instant.
        balance: Settled cash at each instant.
        drawdown: Fraction below the running peak at each instant.
        exposure: Gross notional held at each instant.

    Example:
        >>> series = EquitySeries(
        ...     timestamps=np.array(["2026-01-01", "2026-01-02"], dtype="datetime64[ns]"),
        ...     equity=np.array([100.0, 110.0]),
        ...     balance=np.array([100.0, 100.0]),
        ...     drawdown=np.array([0.0, 0.0]),
        ...     exposure=np.array([0.0, 50.0]),
        ... )
        >>> len(series)
        2
        >>> series.final_equity
        110.0
        >>> series.max_drawdown
        0.0
    """

    timestamps: NDArray[np.datetime64]
    equity: NDArray[np.float64]
    balance: NDArray[np.float64]
    drawdown: NDArray[np.float64]
    exposure: NDArray[np.float64]

    def __len__(self) -> int:
        """Return how many instants the curve covers."""
        return int(self.equity.shape[0])

    def __bool__(self) -> bool:
        """Return whether the curve holds any points."""
        return len(self) > 0

    @property
    def initial_equity(self) -> float:
        """Return equity at the first instant, or ``0.0`` for an empty curve."""
        return float(self.equity[0]) if len(self) else 0.0

    @property
    def final_equity(self) -> float:
        """Return equity at the last instant, or ``0.0`` for an empty curve."""
        return float(self.equity[-1]) if len(self) else 0.0

    @property
    def max_drawdown(self) -> float:
        """Return the deepest drawdown reached, as a fraction."""
        return float(self.drawdown.max()) if len(self) else 0.0

    def returns(self) -> NDArray[np.float64]:
        """Return the simple return between consecutive instants.

        Returns:
            One fewer value than the curve has points. Instants where the prior
            equity was not positive yield ``0.0`` rather than an infinity: an
            account that reached zero has no meaningful return afterwards, and
            an infinity would poison every statistic computed from the series.
        """
        if len(self) < _MINIMUM_FOR_RETURNS:
            return np.zeros(0, dtype=np.float64)
        previous = self.equity[:-1]
        current = self.equity[1:]
        safe = previous > 0
        result = np.zeros(previous.shape, dtype=np.float64)
        np.divide(current - previous, previous, out=result, where=safe)
        return result

    def to_arrays(self) -> dict[str, NDArray[Any]]:
        """Return the columns as a mapping, for Arrow or pandas without a copy."""
        return {
            "timestamp": self.timestamps,
            "equity": self.equity,
            "balance": self.balance,
            "drawdown": self.drawdown,
            "exposure": self.exposure,
        }


class EquityCurve:
    """Accumulates equity points during a run and freezes them at the end.

    Written into preallocated NumPy arrays rather than into Python lists. A
    replay knows how many instants it will visit before it starts, and the
    difference is not marginal: five million points held as Python floats in
    five lists costs about a gigabyte in object headers and pointers, and the
    same points held as columns cost two hundred megabytes. The list version is
    also slower, because every append allocates.

    Example:
        >>> from datetime import UTC, datetime
        >>> curve = EquityCurve(capacity=1)
        >>> curve.append(
        ...     timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        ...     equity=100.0,
        ...     balance=100.0,
        ...     drawdown=0.0,
        ...     exposure=0.0,
        ... )
        >>> len(curve)
        1
        >>> curve.freeze().final_equity
        100.0
    """

    __slots__ = ("_balance", "_drawdown", "_equity", "_exposure", "_length", "_timestamps")

    def __init__(self, capacity: int = 0) -> None:
        """Create a curve sized for the replay it will record.

        Args:
            capacity: How many points the curve will hold. Growing beyond it is
                supported - the arrays double - but a run that knows its length
                should say so, because doubling copies.
        """
        size = max(int(capacity), _INITIAL_CAPACITY)
        self._timestamps = np.empty(size, dtype="datetime64[ns]")
        self._equity = np.empty(size, dtype=np.float64)
        self._balance = np.empty(size, dtype=np.float64)
        self._drawdown = np.empty(size, dtype=np.float64)
        self._exposure = np.empty(size, dtype=np.float64)
        self._length = 0

    def __len__(self) -> int:
        """Return how many points have been accumulated."""
        return self._length

    def append(
        self,
        *,
        timestamp: datetime,
        equity: float,
        balance: float,
        drawdown: float,
        exposure: float,
    ) -> None:
        """Add one instant's point.

        Args:
            timestamp: The instant, UTC.
            equity: Account worth.
            balance: Settled cash.
            drawdown: Fraction below the running peak.
            exposure: Gross notional held.
        """
        if self._length == self._equity.shape[0]:
            self._grow()
        index = self._length
        self._timestamps[index] = np.datetime64(timestamp.replace(tzinfo=None), "ns")
        self._equity[index] = equity
        self._balance[index] = balance
        self._drawdown[index] = drawdown
        self._exposure[index] = exposure
        self._length = index + 1

    def _grow(self) -> None:
        """Double every column, for a curve that outgrew its declared capacity."""
        size = self._equity.shape[0] * 2
        self._timestamps = np.resize(self._timestamps, size)
        self._equity = np.resize(self._equity, size)
        self._balance = np.resize(self._balance, size)
        self._drawdown = np.resize(self._drawdown, size)
        self._exposure = np.resize(self._exposure, size)

    def record_state(self, state: AccountState) -> None:
        """Add one instant's point from an account snapshot.

        Args:
            state: The snapshot.
        """
        self.append(
            timestamp=state.timestamp,
            equity=state.equity,
            balance=state.balance,
            drawdown=state.drawdown,
            exposure=state.gross_exposure,
        )

    def freeze(self) -> EquitySeries:
        """Return the accumulated points as immutable columns.

        Returns:
            The frozen series. Called once, at the end of a run.
        """
        end = self._length
        return EquitySeries(
            timestamps=self._timestamps[:end].copy(),
            equity=self._equity[:end].copy(),
            balance=self._balance[:end].copy(),
            drawdown=self._drawdown[:end].copy(),
            exposure=self._exposure[:end].copy(),
        )

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"EquityCurve(points={len(self)})"


@dataclass(frozen=True, slots=True, kw_only=True)
class ExitTally:
    """How a run's positions ended, counted by reason.

    Attributes:
        counts: Exit reason to number of trades.
    """

    counts: dict[str, int] = field(default_factory=dict)

    @property
    def strategy_driven(self) -> int:
        """Return how many exits the strategy chose."""
        return sum(
            count for reason, count in self.counts.items() if ExitReason(reason).is_strategy_driven
        )

    @property
    def forced(self) -> int:
        """Return how many exits were imposed."""
        return sum(self.counts.values()) - self.strategy_driven


#: A return needs two points; a curve with one has no return, not a zero one.
_MINIMUM_FOR_RETURNS = 2

#: Smallest allocation for a curve whose length was not declared, so a doctest
#: or a test double does not allocate an array to hold one number.
_INITIAL_CAPACITY = 16
