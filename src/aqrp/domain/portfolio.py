"""Portfolio state.

A :class:`Portfolio` is a *snapshot*: what the platform holds, what it is worth,
and what it has earned, at one instant. It is immutable like everything else in
this layer - a mutable portfolio makes a backtest's result depend on the order
in which its consumers looked at it.

The accounting engine that produces successive snapshots belongs to Module 010.
What lives here is the record, plus the identities that any implementation of
that engine must satisfy: equity is cash plus position value, and exposure is
the sum of what the positions are worth. Those are checked on construction, so
an accounting bug surfaces at the snapshot that first violates them rather than
as an unexplained equity curve.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import ClassVar, Self

from aqrp.core.clock import ensure_utc
from aqrp.core.errors import ValidationError
from aqrp.domain.base import DomainModel
from aqrp.domain.positions import Position

__all__ = ["Portfolio"]

#: Tolerance for the equity identity, in quote-currency units. Larger than the
#: kernel's float tolerance because equity is a sum over many positions and
#: accumulated rounding is expected; small enough that a real accounting error
#: cannot hide inside it.
_EQUITY_TOLERANCE = 1e-6


@dataclass(frozen=True, slots=True, kw_only=True)
class Portfolio(DomainModel):
    """What the platform holds and what it is worth at an instant.

    Attributes:
        timestamp: The instant this snapshot describes, UTC.
        cash: Uninvested balance in the base currency.
        positions: Open positions, keyed by nothing - held as a tuple so the
            snapshot is hashable and its order is deterministic.
        position_values: Mark-to-market value of each position at this instant,
            aligned with ``positions`` by index.
        realised_pnl: Profit crystallised since inception.
        commission_paid: Commission paid since inception.
        initial_capital: Capital the portfolio started with, so returns can be
            computed from the snapshot alone.
        base_currency: Currency the monetary figures are expressed in.
        run_id: The run this snapshot belongs to.
        metadata: Free-form annotations; excluded from equality.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.domain.enums import Side
        >>> position = Position(
        ...     symbol="EURUSD",
        ...     side=Side.BUY,
        ...     quantity=1.0,
        ...     average_entry_price=1.0850,
        ...     contract_size=100_000,
        ... )
        >>> portfolio = Portfolio(
        ...     timestamp=datetime(2026, 8, 3, tzinfo=UTC),
        ...     cash=90_000.0,
        ...     positions=(position,),
        ...     position_values=(108_600.0,),
        ...     initial_capital=100_000.0,
        ... )
        >>> portfolio.exposure
        108600.0
        >>> portfolio.equity
        198600.0
        >>> round(portfolio.total_return, 4)
        0.986
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    timestamp: datetime
    cash: float = 0.0
    positions: tuple[Position, ...] = ()
    position_values: tuple[float, ...] = ()
    realised_pnl: float = 0.0
    commission_paid: float = 0.0
    initial_capital: float = 0.0
    base_currency: str = "USD"
    run_id: str = ""
    metadata: dict[str, str] = field(default_factory=dict, compare=False)

    def _normalise(self) -> None:
        """Convert the timestamp to UTC and canonicalise the currency."""
        object.__setattr__(self, "timestamp", ensure_utc(self.timestamp))
        object.__setattr__(self, "base_currency", self.base_currency.strip().upper())

    def _validate(self) -> None:
        """Check the accounting identities and the value alignment.

        Raises:
            ValidationError: If the position values do not align with the
                positions, a symbol appears twice, or commission or initial
                capital is negative. Duplicate symbols are refused because a
                netted portfolio holding two records for one instrument will
                double-count its exposure in every risk calculation.
        """
        if len(self.position_values) != len(self.positions):
            message = "position values are not aligned with positions"
            raise ValidationError(
                message,
                context={
                    "positions": len(self.positions),
                    "values": len(self.position_values),
                },
            )

        symbols = [position.symbol for position in self.positions]
        if len(set(symbols)) != len(symbols):
            duplicates = sorted({s for s in symbols if symbols.count(s) > 1})
            message = "portfolio holds more than one position per symbol"
            raise ValidationError(
                message,
                context={"timestamp": self.timestamp.isoformat(), "duplicates": duplicates},
            )

        if self.commission_paid < 0:
            message = "commission paid cannot be negative"
            raise ValidationError(message, context={"commission_paid": self.commission_paid})
        if self.initial_capital < 0:
            message = "initial capital cannot be negative"
            raise ValidationError(message, context={"initial_capital": self.initial_capital})

    @property
    def exposure(self) -> float:
        """Return the total mark-to-market value of the open positions."""
        return sum(self.position_values)

    @property
    def gross_exposure(self) -> float:
        """Return exposure ignoring direction - long plus short, both positive.

        Net exposure can be near zero while the book is very large; risk limits
        need the gross figure, and a report quoting only the net one understates
        what is at stake.
        """
        return sum(abs(value) for value in self.position_values)

    @property
    def equity(self) -> float:
        """Return cash plus the value of the open positions.

        This is the accounting identity every equity curve is built from, and
        the one figure a performance statistic may read.
        """
        return self.cash + self.exposure

    @property
    def net_pnl(self) -> float:
        """Return profit since inception, net of commission."""
        return self.equity - self.initial_capital

    @property
    def total_return(self) -> float:
        """Return profit as a fraction of initial capital.

        Returns:
            The fractional return, or ``0.0`` when no initial capital was
            recorded - in which case a return is undefined rather than zero,
            and the caller should check ``initial_capital``.
        """
        if self.initial_capital <= 0:
            return 0.0
        return self.net_pnl / self.initial_capital

    @property
    def leverage(self) -> float:
        """Return gross exposure divided by equity.

        Returns:
            The leverage ratio, or ``0.0`` when equity is not positive - a
            portfolio at or below zero equity has no meaningful leverage, it
            has a margin call.
        """
        equity = self.equity
        if equity <= 0:
            return 0.0
        return self.gross_exposure / equity

    @property
    def open_symbols(self) -> tuple[str, ...]:
        """Return the symbols currently held, in sorted order."""
        return tuple(sorted(position.symbol for position in self.positions))

    @property
    def is_flat(self) -> bool:
        """Return whether the portfolio holds no positions."""
        return not self.positions

    def position_for(self, symbol: str) -> Position | None:
        """Return the position in one instrument, if any.

        Args:
            symbol: The instrument to look up; matched case-insensitively.

        Returns:
            The position, or ``None`` when the portfolio is flat in it.
        """
        wanted = symbol.strip().upper()
        for position in self.positions:
            if position.symbol == wanted:
                return position
        return None

    def value_for(self, symbol: str) -> float:
        """Return the mark-to-market value of one instrument's position.

        Args:
            symbol: The instrument to look up.

        Returns:
            The value, or ``0.0`` when the portfolio is flat in it.
        """
        wanted = symbol.strip().upper()
        for position, value in zip(self.positions, self.position_values, strict=True):
            if position.symbol == wanted:
                return value
        return 0.0

    def concentration(self) -> float:
        """Return the largest single position as a fraction of gross exposure.

        Returns:
            The fraction in ``[0, 1]``, or ``0.0`` for an empty book. Feeds the
            concentration figure on :class:`~aqrp.domain.metrics.RiskMetrics`.
        """
        gross = self.gross_exposure
        if gross <= 0:
            return 0.0
        return max(abs(value) for value in self.position_values) / gross

    def check_identity(self, expected_equity: float) -> None:
        """Verify the equity identity against an independently computed value.

        Called by the accounting engine after each update. Checking here rather
        than trusting the engine means a drift is caught at the snapshot that
        first exhibits it, where the offending event is still identifiable.

        Args:
            expected_equity: Equity computed independently of this snapshot.

        Raises:
            ValidationError: If the two disagree beyond the tolerance.
        """
        difference = abs(self.equity - expected_equity)
        if difference > _EQUITY_TOLERANCE:
            message = "portfolio equity does not match the independently computed value"
            raise ValidationError(
                message,
                context={
                    "timestamp": self.timestamp.isoformat(),
                    "snapshot_equity": self.equity,
                    "expected_equity": expected_equity,
                    "difference": difference,
                    "tolerance": _EQUITY_TOLERANCE,
                },
            )

    @classmethod
    def opening(
        cls,
        *,
        timestamp: datetime,
        initial_capital: float,
        base_currency: str = "USD",
        run_id: str = "",
    ) -> Self:
        """Build the snapshot a run starts from.

        Args:
            timestamp: When the run begins.
            initial_capital: Starting capital, held entirely as cash.
            base_currency: Currency the figures are expressed in.
            run_id: The run this belongs to.

        Returns:
            A flat portfolio whose equity equals its initial capital.
        """
        return cls(
            timestamp=timestamp,
            cash=initial_capital,
            initial_capital=initial_capital,
            base_currency=base_currency,
            run_id=run_id,
        )
