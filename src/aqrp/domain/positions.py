"""Positions and completed trades.

:class:`Position` is *current exposure*: what the platform holds right now, and
what it is worth at a given price. :class:`Trade` is a *completed round trip*:
entry, exit, and every cost between them.

The separation matters because they answer different questions. A portfolio
report reads positions; every performance statistic reads trades. Keeping them
apart also keeps the trade record complete: a trade carries its exit reason,
and the *mix* of exit reasons is diagnostic in a way aggregate return is not -
a strategy whose winners come from take-profits and whose losers come from
margin calls is a different animal from one whose exits are all signal-driven,
even at identical returns.

Numeric convention as elsewhere in the domain: prices and quantities are
``float``; monetary settlement is quantised once by the portfolio module.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import ClassVar

from aqrp.core.clock import ensure_utc
from aqrp.core.errors import ValidationError
from aqrp.core.identifiers import content_id
from aqrp.domain.base import DomainModel
from aqrp.domain.enums import ExitReason, PositionStatus, Side

__all__ = ["Position", "Trade"]

#: Percent conversion factor, kept named so return arithmetic reads clearly.
_PERCENT = 100.0


@dataclass(frozen=True, slots=True, kw_only=True)
class Position(DomainModel):
    """Open exposure in one instrument.

    Attributes:
        symbol: The instrument held.
        side: Direction of the exposure.
        quantity: Size currently held. Always positive; direction is carried by
            ``side``.
        average_entry_price: Volume-weighted price of the entries that built
            this position.
        opened_at: When the first entry filled, UTC.
        status: Whether the position is open, reduced or closed.
        realised_pnl: Profit already crystallised by partial closes, in quote
            currency.
        commission_paid: Commission incurred so far.
        contract_size: Units of the underlying per contract, copied from the
            instrument so the position can value itself without a lookup.
        stop_loss: Protective stop level, when one is attached.
        take_profit: Profit target, when one is attached.
        strategy_id: Which strategy owns the exposure.
        metadata: Free-form annotations; excluded from equality.

    Example:
        >>> from datetime import UTC, datetime
        >>> position = Position(
        ...     symbol="EURUSD",
        ...     side=Side.BUY,
        ...     quantity=1.0,
        ...     average_entry_price=1.0850,
        ...     contract_size=100_000,
        ...     opened_at=datetime(2026, 8, 3, tzinfo=UTC),
        ... )
        >>> round(position.unrealised_pnl(1.0860), 2)
        100.0
        >>> position.is_open
        True
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    symbol: str
    side: Side
    quantity: float
    average_entry_price: float
    opened_at: datetime | None = None
    status: PositionStatus = PositionStatus.OPEN
    realised_pnl: float = 0.0
    commission_paid: float = 0.0
    contract_size: float = 1.0
    stop_loss: float | None = None
    take_profit: float | None = None
    strategy_id: str = ""
    metadata: dict[str, str] = field(default_factory=dict, compare=False)

    def _normalise(self) -> None:
        """Canonicalise the symbol and convert the timestamp to UTC."""
        object.__setattr__(self, "symbol", self.symbol.strip().upper())
        if self.opened_at is not None:
            object.__setattr__(self, "opened_at", ensure_utc(self.opened_at))

    def _validate(self) -> None:
        """Check sizes, prices and the protective levels.

        Raises:
            ValidationError: If the size or price is not positive, or a
                protective level sits on the wrong side of the entry. A stop
                above the entry on a long position would trigger immediately
                and turn a strategy into a fee generator, so it is refused at
                construction.
        """
        if not self.symbol:
            message = "position symbol must not be empty"
            raise ValidationError(message, context={"side": str(self.side)})
        if self.quantity <= 0 and self.status is not PositionStatus.CLOSED:
            message = "an open position must have a positive quantity"
            raise ValidationError(
                message, context={"symbol": self.symbol, "quantity": self.quantity}
            )
        if self.average_entry_price <= 0:
            message = "average entry price must be positive"
            raise ValidationError(
                message, context={"symbol": self.symbol, "price": self.average_entry_price}
            )
        if self.contract_size <= 0:
            message = "contract size must be positive"
            raise ValidationError(
                message, context={"symbol": self.symbol, "contract_size": self.contract_size}
            )
        if self.commission_paid < 0:
            message = "commission paid cannot be negative"
            raise ValidationError(
                message, context={"symbol": self.symbol, "commission": self.commission_paid}
            )

        if self.stop_loss is not None:
            wrong_side = (
                self.stop_loss >= self.average_entry_price
                if self.side is Side.BUY
                else self.stop_loss <= self.average_entry_price
            )
            if wrong_side:
                message = "stop loss is on the wrong side of the entry price"
                raise ValidationError(
                    message,
                    context={
                        "symbol": self.symbol,
                        "side": str(self.side),
                        "entry": self.average_entry_price,
                        "stop_loss": self.stop_loss,
                    },
                )

        if self.take_profit is not None:
            wrong_side = (
                self.take_profit <= self.average_entry_price
                if self.side is Side.BUY
                else self.take_profit >= self.average_entry_price
            )
            if wrong_side:
                message = "take profit is on the wrong side of the entry price"
                raise ValidationError(
                    message,
                    context={
                        "symbol": self.symbol,
                        "side": str(self.side),
                        "entry": self.average_entry_price,
                        "take_profit": self.take_profit,
                    },
                )

    @property
    def is_open(self) -> bool:
        """Return whether any exposure remains."""
        return self.status is not PositionStatus.CLOSED

    @property
    def signed_quantity(self) -> float:
        """Return the quantity signed by side: positive long, negative short."""
        return self.quantity * self.side.sign

    @property
    def notional(self) -> float:
        """Return the position's entry notional in quote currency."""
        return self.average_entry_price * self.quantity * self.contract_size

    def market_value(self, price: float) -> float:
        """Return the position's value at a price.

        Args:
            price: The current market price.

        Returns:
            The value in quote currency.
        """
        return price * self.quantity * self.contract_size

    def unrealised_pnl(self, price: float) -> float:
        """Return the open profit at a price.

        This is the single formula converting price movement into money for an
        open position; every valuation in the platform routes through it, so a
        venue with an unusual contract size is handled in one place.

        Args:
            price: The current market price.

        Returns:
            Profit in quote currency, signed by direction.
        """
        move = (price - self.average_entry_price) * self.side.sign
        return move * self.quantity * self.contract_size

    def total_pnl(self, price: float) -> float:
        """Return realised plus unrealised profit, net of commission.

        Args:
            price: The current market price.

        Returns:
            Total profit in quote currency.
        """
        return self.realised_pnl + self.unrealised_pnl(price) - self.commission_paid

    def return_pct(self, price: float) -> float:
        """Return the unrealised return as a percentage of entry notional.

        Args:
            price: The current market price.

        Returns:
            The percentage return. ``0.0`` for a zero-notional position rather
            than a division error.
        """
        notional = self.notional
        if notional == 0:
            return 0.0
        return (self.unrealised_pnl(price) / notional) * _PERCENT

    def is_stop_hit(self, price: float) -> bool:
        """Return whether a price would trigger the protective stop.

        Args:
            price: The price to test.

        Returns:
            ``False`` when no stop is attached.
        """
        if self.stop_loss is None:
            return False
        return price <= self.stop_loss if self.side is Side.BUY else price >= self.stop_loss

    def is_target_hit(self, price: float) -> bool:
        """Return whether a price would reach the profit target.

        Args:
            price: The price to test.

        Returns:
            ``False`` when no target is attached.
        """
        if self.take_profit is None:
            return False
        return price >= self.take_profit if self.side is Side.BUY else price <= self.take_profit


@dataclass(frozen=True, slots=True, kw_only=True)
class Trade(DomainModel):
    """A completed round trip: entry, exit and everything paid between them.

    Every performance statistic the platform computes reads a sequence of
    these, so the record is deliberately complete: costs are separate fields
    rather than netted into the price, and the exit reason is mandatory.

    Attributes:
        trade_id: Stable identifier; derived from the trade's content when
            omitted, so re-recording the same trade cannot create a duplicate.
        symbol: Instrument traded.
        side: Direction of the position that was opened.
        quantity: Size traded.
        entry_time: When the position opened, UTC.
        entry_price: Volume-weighted entry price.
        exit_time: When it closed, UTC.
        exit_price: Volume-weighted exit price.
        exit_reason: Why it closed.
        commission: Total commission for both legs.
        slippage: Total slippage cost for both legs.
        contract_size: Units of the underlying per contract.
        strategy_id: Which strategy produced it.
        tags: Free-form labels for slicing statistics - regime, session, fold.
        metadata: Free-form annotations; excluded from equality.

    Example:
        >>> from datetime import UTC, datetime
        >>> trade = Trade(
        ...     symbol="EURUSD",
        ...     side=Side.BUY,
        ...     quantity=1.0,
        ...     entry_time=datetime(2026, 8, 3, 9, tzinfo=UTC),
        ...     entry_price=1.0850,
        ...     exit_time=datetime(2026, 8, 3, 15, tzinfo=UTC),
        ...     exit_price=1.0870,
        ...     exit_reason=ExitReason.TAKE_PROFIT,
        ...     contract_size=100_000,
        ...     commission=5.0,
        ... )
        >>> round(trade.gross_pnl, 2)
        200.0
        >>> round(trade.net_pnl, 2)
        195.0
        >>> trade.is_winner
        True
        >>> trade.duration
        datetime.timedelta(seconds=21600)
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    symbol: str
    side: Side
    quantity: float
    entry_time: datetime
    entry_price: float
    exit_time: datetime
    exit_price: float
    exit_reason: ExitReason = ExitReason.SIGNAL
    commission: float = 0.0
    slippage: float = 0.0
    contract_size: float = 1.0
    trade_id: str = ""
    strategy_id: str = ""
    tags: tuple[str, ...] = ()
    metadata: dict[str, str] = field(default_factory=dict, compare=False)

    def _normalise(self) -> None:
        """Canonicalise the symbol, the timestamps and the identifier."""
        object.__setattr__(self, "symbol", self.symbol.strip().upper())
        object.__setattr__(self, "entry_time", ensure_utc(self.entry_time))
        object.__setattr__(self, "exit_time", ensure_utc(self.exit_time))
        if not self.trade_id:
            object.__setattr__(self, "trade_id", self._derive_trade_id())

    def _validate(self) -> None:
        """Check ordering, sizes, prices and costs.

        Raises:
            ValidationError: If the exit precedes the entry, a size or price is
                not positive, or a cost is negative. An exit before its entry
                produces a negative holding period, which silently corrupts
                every duration statistic derived from it.
        """
        if not self.symbol:
            message = "trade symbol must not be empty"
            raise ValidationError(message, context={"side": str(self.side)})
        if self.exit_time < self.entry_time:
            message = "trade exit precedes its entry"
            raise ValidationError(
                message,
                context={
                    "symbol": self.symbol,
                    "entry_time": self.entry_time.isoformat(),
                    "exit_time": self.exit_time.isoformat(),
                },
            )
        if self.quantity <= 0:
            message = "trade quantity must be positive"
            raise ValidationError(
                message, context={"symbol": self.symbol, "quantity": self.quantity}
            )
        if self.entry_price <= 0 or self.exit_price <= 0:
            message = "trade prices must be positive"
            raise ValidationError(
                message,
                context={
                    "symbol": self.symbol,
                    "entry_price": self.entry_price,
                    "exit_price": self.exit_price,
                },
            )
        if self.contract_size <= 0:
            message = "contract size must be positive"
            raise ValidationError(
                message, context={"symbol": self.symbol, "contract_size": self.contract_size}
            )
        if self.commission < 0 or self.slippage < 0:
            message = "trade costs cannot be negative"
            raise ValidationError(
                message,
                context={
                    "symbol": self.symbol,
                    "commission": self.commission,
                    "slippage": self.slippage,
                },
            )

    def _derive_trade_id(self) -> str:
        """Derive a content-addressed trade identifier.

        Returns:
            An identifier stable across processes for an identical trade.
        """
        return content_id(
            {
                "symbol": self.symbol,
                "side": str(self.side),
                "quantity": self.quantity,
                "entry_time": self.entry_time.isoformat(),
                "entry_price": self.entry_price,
                "exit_time": self.exit_time.isoformat(),
                "exit_price": self.exit_price,
                "strategy_id": self.strategy_id,
            },
            prefix="trd",
        )

    @property
    def duration(self) -> timedelta:
        """Return how long the position was held."""
        return self.exit_time - self.entry_time

    @property
    def price_move(self) -> float:
        """Return the price change signed by direction."""
        return (self.exit_price - self.entry_price) * self.side.sign

    @property
    def gross_pnl(self) -> float:
        """Return profit before costs, in quote currency."""
        return self.price_move * self.quantity * self.contract_size

    @property
    def total_cost(self) -> float:
        """Return commission plus slippage."""
        return self.commission + self.slippage

    @property
    def net_pnl(self) -> float:
        """Return profit after costs - the only figure a report should quote."""
        return self.gross_pnl - self.total_cost

    @property
    def entry_notional(self) -> float:
        """Return the capital committed at entry, in quote currency."""
        return self.entry_price * self.quantity * self.contract_size

    @property
    def return_pct(self) -> float:
        """Return the net return as a percentage of entry notional.

        Returns:
            The percentage return, or ``0.0`` for a zero-notional trade.
        """
        notional = self.entry_notional
        if notional == 0:
            return 0.0
        return (self.net_pnl / notional) * _PERCENT

    @property
    def is_winner(self) -> bool:
        """Return whether the trade was profitable after costs.

        Costs are included deliberately: a trade that is gross-positive and
        net-negative is a loss, and counting it as a win inflates every hit
        rate the platform reports.
        """
        return self.net_pnl > 0

    @property
    def is_forced_exit(self) -> bool:
        """Return whether the exit was imposed rather than chosen.

        End-of-sample and margin-call exits are not strategy decisions, and
        statistics that treat them as such overstate the rule's behaviour.
        """
        return not self.exit_reason.is_strategy_driven
