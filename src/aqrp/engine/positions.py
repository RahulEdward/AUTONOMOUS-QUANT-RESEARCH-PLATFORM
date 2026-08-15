"""Open exposure, and turning it into completed trades.

One net position per instrument. A second position in the same symbol would be
double exposure that every risk calculation understates, and
:class:`~aqrp.domain.portfolio.Portfolio` refuses to hold one.

**Two average entry prices are tracked, and both are needed.** The *actual*
average is what was paid, including the spread and slippage embedded in each
fill, and it is what cash profit is computed from. The *reference* average is
what the order's terms implied before those costs, and it is what
:class:`~aqrp.domain.positions.Trade` records - because the domain model states
``net_pnl = gross_pnl - commission - slippage``, and a trade whose entry price
already contained the slippage would subtract it twice. Keeping both makes the
engine's cash and the domain model's arithmetic agree exactly, which is checked
by the reference fixtures.

**Costs follow the quantity they belong to.** When part of a position closes,
its share of the entry costs closes with it, proportional to the fraction
exited. Nothing is dropped and nothing is counted twice, so the sum of every
trade's costs equals the account's cost totals at the end of a run - which is
also asserted.

**A reversal is a close and an open, in that order.** An order larger than an
opposing position produces one completed trade for the closed part and a new
position for the remainder, rather than a single position that silently changed
sign and lost its entry price.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

from aqrp.domain.enums import ExitReason, PositionStatus, Side
from aqrp.domain.positions import Position, Trade
from aqrp.engine.errors import AccountingError

if TYPE_CHECKING:
    from collections.abc import Iterator
    from datetime import datetime

    from aqrp.engine.specs import BarSnapshot, TradingSpec

__all__ = ["ClosedPortion", "EnginePosition", "PositionBook", "TrailingStop"]

#: Sizes below this are treated as flat, so a sequence of partial exits summing
#: to the whole position does not leave a residue of 1e-17 contracts open.
FLAT_EPSILON = 1e-9


@dataclass(frozen=True, slots=True)
class TrailingStop:
    """A stop that follows the price in the favourable direction only.

    Attributes:
        distance: How far behind the extreme the stop sits. In price units when
            ``relative`` is false, otherwise as a fraction of the extreme.
        relative: Whether ``distance`` is a fraction rather than price units.
        activation: Profit in price units the position must reach before the
            trail starts, ``None`` to trail from entry. Until it activates the
            original stop, if any, still applies.

    Example:
        >>> trail = TrailingStop(distance=1.0)
        >>> trail.level(extreme=105.0, side=Side.BUY)
        104.0
        >>> trail.level(extreme=95.0, side=Side.SELL)
        96.0
    """

    distance: float
    relative: bool = False
    activation: float | None = None

    def level(self, *, extreme: float, side: Side) -> float:
        """Return the stop level implied by an extreme price.

        Args:
            extreme: The best price reached since entry - the highest high for a
                long, the lowest low for a short.
            side: The position's direction.

        Returns:
            The stop level, behind the extreme by the configured distance.
        """
        offset = abs(extreme) * self.distance if self.relative else self.distance
        return extreme - offset if side is Side.BUY else extreme + offset

    def is_active(self, *, entry: float, extreme: float, side: Side) -> bool:
        """Return whether the trail has met its activation threshold.

        Args:
            entry: The position's entry price.
            extreme: The best price reached since entry.
            side: The position's direction.

        Returns:
            Whether the trailing stop should be used.
        """
        if self.activation is None:
            return True
        return (extreme - entry) * side.sign >= self.activation


@dataclass(frozen=True, slots=True, kw_only=True)
class ClosedPortion:
    """What closing part of a position produced.

    Attributes:
        trade: The completed round trip, for the ledger and every statistic.
        realised_cash: Profit to credit to the account, gross of the exit
            commission and net of the price costs already inside the fill price.
        entry_commission: The closed portion's share of the entry commission.
        quantity: How much closed.
        fully_closed: Whether the position is now flat.
    """

    trade: Trade
    realised_cash: float
    entry_commission: float
    quantity: float
    fully_closed: bool


@dataclass(slots=True)
class EnginePosition:
    """One instrument's net exposure while a run is in progress.

    Mutable by design and owned solely by :class:`PositionBook`. The immutable
    record a study reads is :class:`~aqrp.domain.positions.Position`, produced by
    :meth:`to_domain`.

    Attributes:
        symbol: The instrument.
        side: Direction of the exposure.
        quantity: Size held, always positive.
        average_entry_price: Volume-weighted price actually paid, costs included.
        average_reference_price: Volume-weighted price the orders implied,
            before costs. What the trade record uses.
        entry_time: When the first entry filled, UTC.
        entry_index: The replay index of the first entry.
        spec: The instrument's trading terms.
        open_commission: Entry commission attributable to the size still open.
        open_spread: Entry spread cost attributable to the size still open.
        open_slippage: Entry slippage cost attributable to the size still open.
        realised_pnl: Profit crystallised by partial closes of this position.
        stop_loss: Protective level, when one is attached.
        take_profit: Profit target, when one is attached.
        trailing: Trailing stop configuration, when one is attached.
        extreme_price: Best price reached since entry, driving the trail.
        strategy_id: Which strategy owns it.
        bars_held: How many replay instants the position has been open for.
    """

    symbol: str
    side: Side
    quantity: float
    average_entry_price: float
    average_reference_price: float
    entry_time: datetime
    entry_index: int
    spec: TradingSpec
    open_commission: float = 0.0
    open_spread: float = 0.0
    open_slippage: float = 0.0
    realised_pnl: float = 0.0
    stop_loss: float | None = None
    take_profit: float | None = None
    trailing: TrailingStop | None = None
    extreme_price: float = 0.0
    strategy_id: str = ""
    bars_held: int = 0

    @property
    def signed_quantity(self) -> float:
        """Return the size signed by direction."""
        return self.quantity * self.side.sign

    @property
    def is_open(self) -> bool:
        """Return whether any exposure remains."""
        return self.quantity > FLAT_EPSILON

    def notional(self, price: float) -> float:
        """Return the position's notional value at a price.

        Args:
            price: The marking price.

        Returns:
            The absolute notional.
        """
        return self.spec.notional(price, self.quantity)

    def margin(self, price: float) -> float:
        """Return the margin the position consumes at a price.

        Args:
            price: The marking price.

        Returns:
            The margin requirement.
        """
        return self.spec.margin_required(self.quantity, price)

    def unrealised_pnl(self, price: float) -> float:
        """Return open profit at a price.

        Args:
            price: The marking price.

        Returns:
            Profit in quote currency, measured from the *actual* average entry -
            so it is what the account would realise by closing at this price,
            before the exit's own costs.
        """
        return (
            (price - self.average_entry_price)
            * self.side.sign
            * self.quantity
            * (self.spec.contract_size)
        )

    def add(
        self,
        *,
        quantity: float,
        price: float,
        reference_price: float,
        commission: float,
        spread: float,
        slippage: float,
    ) -> None:
        """Increase the position.

        Args:
            quantity: How much was added.
            price: The executed price.
            reference_price: The price the order's terms implied.
            commission: Commission on this leg.
            spread: Spread cost on this leg.
            slippage: Slippage cost on this leg.

        Both averages are re-weighted, which is what makes a scaled-in position
        report the price it actually achieved rather than the price of its first
        fill.
        """
        total = self.quantity + quantity
        self.average_entry_price = (
            self.average_entry_price * self.quantity + price * quantity
        ) / total
        self.average_reference_price = (
            self.average_reference_price * self.quantity + reference_price * quantity
        ) / total
        self.quantity = total
        self.open_commission += commission
        self.open_spread += spread
        self.open_slippage += slippage

    def close(
        self,
        *,
        quantity: float,
        price: float,
        reference_price: float,
        commission: float,
        spread: float,
        slippage: float,
        timestamp: datetime,
        exit_reason: ExitReason,
    ) -> ClosedPortion:
        """Reduce the position and produce the resulting trade.

        Args:
            quantity: How much to close; capped at what is held.
            price: The executed exit price.
            reference_price: The exit price the order's terms implied.
            commission: Commission on the exit leg.
            spread: Spread cost on the exit leg.
            slippage: Slippage cost on the exit leg.
            timestamp: When it closed, UTC.
            exit_reason: Why.

        Returns:
            The closed portion: the trade, the cash to realise and the entry
            commission that closed with it.

        Raises:
            AccountingError: If the position is already flat. Closing nothing
                would produce a zero-quantity trade, which the domain model
                refuses and which would corrupt every count that reads it.
        """
        if not self.is_open:
            message = "attempted to close a position that is already flat"
            raise AccountingError(
                message, context={"symbol": self.symbol, "quantity": self.quantity}
            )

        closing = min(quantity, self.quantity)
        fraction = closing / self.quantity

        entry_commission = self.open_commission * fraction
        entry_spread = self.open_spread * fraction
        entry_slippage = self.open_slippage * fraction
        self.open_commission -= entry_commission
        self.open_spread -= entry_spread
        self.open_slippage -= entry_slippage

        realised_cash = (
            (price - self.average_entry_price) * self.side.sign * closing * self.spec.contract_size
        )
        self.realised_pnl += realised_cash
        self.quantity -= closing
        if self.quantity < FLAT_EPSILON:
            self.quantity = 0.0

        trade = Trade(
            symbol=self.symbol,
            side=self.side,
            quantity=closing,
            entry_time=self.entry_time,
            entry_price=self.average_reference_price,
            exit_time=timestamp,
            exit_price=reference_price,
            exit_reason=exit_reason,
            commission=entry_commission + commission,
            slippage=entry_spread + entry_slippage + spread + slippage,
            contract_size=self.spec.contract_size,
            strategy_id=self.strategy_id,
        )
        return ClosedPortion(
            trade=trade,
            realised_cash=realised_cash,
            entry_commission=entry_commission,
            quantity=closing,
            fully_closed=not self.is_open,
        )

    def observe(self, bar: BarSnapshot) -> None:
        """Update the position's running extreme from a bar.

        Args:
            bar: The bar just processed.

        The extreme drives the trailing stop, and it is updated *after* the
        bar's exits have been evaluated. A trail that moved to this bar's high
        and was then tested against this bar's low would be reading the bar's
        path, which an OHLC bar does not contain - and the reading would always
        be the favourable one.
        """
        if self.extreme_price == 0.0:
            self.extreme_price = self.average_entry_price
        self.extreme_price = (
            max(self.extreme_price, bar.high)
            if self.side is Side.BUY
            else min(self.extreme_price, bar.low)
        )

    def effective_stop(self) -> float | None:
        """Return the stop level actually in force.

        Returns:
            The trailing level when a trail is attached and active and it is
            tighter than the fixed stop; otherwise the fixed stop, or ``None``
            when neither is set. A trail never loosens a stop - taking the
            tighter of the two is what "ratchet" means.
        """
        if self.trailing is None:
            return self.stop_loss
        if self.extreme_price == 0.0:
            return self.stop_loss
        if not self.trailing.is_active(
            entry=self.average_entry_price, extreme=self.extreme_price, side=self.side
        ):
            return self.stop_loss
        trailed = self.trailing.level(extreme=self.extreme_price, side=self.side)
        if self.stop_loss is None:
            return trailed
        return (
            max(trailed, self.stop_loss) if self.side is Side.BUY else min(trailed, self.stop_loss)
        )

    def to_domain(self) -> Position:
        """Return the immutable record of this exposure.

        Returns:
            The domain :class:`~aqrp.domain.positions.Position`. Protective
            levels are omitted when they sit on the wrong side of the *actual*
            entry - which a trailing stop legitimately can, once it has
            ratcheted past break-even - because the domain model refuses those,
            and refusing to report a position at all would be worse than
            reporting it without a level the caller can recompute.
        """
        stop = self.effective_stop()
        if stop is not None and not _is_protective(stop, self.average_entry_price, self.side):
            stop = None
        target = self.take_profit
        if target is not None and not _is_target(target, self.average_entry_price, self.side):
            target = None
        return Position(
            symbol=self.symbol,
            side=self.side,
            quantity=self.quantity,
            average_entry_price=self.average_entry_price,
            opened_at=self.entry_time,
            status=PositionStatus.OPEN if self.is_open else PositionStatus.CLOSED,
            realised_pnl=self.realised_pnl,
            commission_paid=self.open_commission,
            contract_size=self.spec.contract_size,
            stop_loss=stop,
            take_profit=target,
            strategy_id=self.strategy_id,
        )


class PositionBook:
    """Every open position, one per instrument.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.engine.specs import TradingSpec
        >>> book = PositionBook()
        >>> spec = TradingSpec.futures("ES", tick_size=0.25, contract_size=50.0)
        >>> _ = book.open(
        ...     symbol="ES",
        ...     side=Side.BUY,
        ...     quantity=1.0,
        ...     price=5000.0,
        ...     reference_price=5000.0,
        ...     commission=2.0,
        ...     spread=0.0,
        ...     slippage=0.0,
        ...     timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        ...     index=0,
        ...     spec=spec,
        ... )
        >>> book.unrealised(prices={"ES": 5010.0})
        500.0
        >>> closed = book.close(
        ...     symbol="ES",
        ...     quantity=1.0,
        ...     price=5010.0,
        ...     reference_price=5010.0,
        ...     commission=2.0,
        ...     spread=0.0,
        ...     slippage=0.0,
        ...     timestamp=datetime(2026, 1, 2, tzinfo=UTC),
        ...     exit_reason=ExitReason.SIGNAL,
        ... )
        >>> closed.trade.net_pnl
        496.0
        >>> book.is_flat
        True
    """

    __slots__ = ("_ordered", "_positions")

    def __init__(self) -> None:
        """Create an empty book."""
        self._positions: dict[str, EnginePosition] = {}
        # The symbol-ordered tuple, cached. Marking the account asks for it four
        # times a bar and sorting on each call costs more than every other part
        # of the mark put together. Invalidated whenever the *set* changes;
        # mutating a position in place does not change the ordering.
        self._ordered: tuple[EnginePosition, ...] | None = None

    def __len__(self) -> int:
        """Return how many instruments are held."""
        return len(self._positions)

    def __contains__(self, symbol: object) -> bool:
        """Return whether an instrument is held."""
        return symbol in self._positions

    def __iter__(self) -> Iterator[EnginePosition]:
        """Iterate the open positions in symbol order, for determinism."""
        return iter(self.open_positions())

    @property
    def is_flat(self) -> bool:
        """Return whether nothing is held."""
        return not self._positions

    def get(self, symbol: str) -> EnginePosition | None:
        """Return the position in one instrument.

        Args:
            symbol: The instrument.

        Returns:
            The position, or ``None`` when flat in it.
        """
        return self._positions.get(symbol)

    def open_positions(self) -> tuple[EnginePosition, ...]:
        """Return every open position, ordered by symbol.

        Returns:
            The positions. Sorted rather than insertion-ordered so that
            iteration order does not depend on the sequence of trades, which is
            what keeps a multi-instrument run reproducible.
        """
        if self._ordered is None:
            self._ordered = tuple(self._positions[symbol] for symbol in sorted(self._positions))
        return self._ordered

    def symbols(self) -> tuple[str, ...]:
        """Return the instruments held, sorted."""
        return tuple(sorted(self._positions))

    def signed_quantity(self, symbol: str) -> float:
        """Return the signed size held in one instrument.

        Args:
            symbol: The instrument.

        Returns:
            Positive for long, negative for short, ``0.0`` when flat.
        """
        position = self._positions.get(symbol)
        return position.signed_quantity if position is not None else 0.0

    def open(  # noqa: PLR0913 - a fill, its costs, its levels and its instrument
        self,
        *,
        symbol: str,
        side: Side,
        quantity: float,
        price: float,
        reference_price: float,
        commission: float,
        spread: float,
        slippage: float,
        timestamp: datetime,
        index: int,
        spec: TradingSpec,
        stop_loss: float | None = None,
        take_profit: float | None = None,
        trailing: TrailingStop | None = None,
        strategy_id: str = "",
    ) -> EnginePosition:
        """Open a position, or add to one already held.

        Args:
            symbol: The instrument.
            side: Direction.
            quantity: Size to add.
            price: Executed price.
            reference_price: Price the order's terms implied.
            commission: Commission on this leg.
            spread: Spread cost on this leg.
            slippage: Slippage cost on this leg.
            timestamp: When it filled, UTC.
            index: The replay index.
            spec: The instrument's trading terms.
            stop_loss: Protective level to attach.
            take_profit: Target to attach.
            trailing: Trailing stop to attach.
            strategy_id: Which strategy owns it.

        Returns:
            The position after the addition.

        Raises:
            AccountingError: If an existing position is on the other side. A
                reversal is a close followed by an open, sequenced by the
                engine; folding it in here would lose the closed trade.
        """
        existing = self._positions.get(symbol)
        if existing is None:
            position = EnginePosition(
                symbol=symbol,
                side=side,
                quantity=quantity,
                average_entry_price=price,
                average_reference_price=reference_price,
                entry_time=timestamp,
                entry_index=index,
                spec=spec,
                open_commission=commission,
                open_spread=spread,
                open_slippage=slippage,
                stop_loss=stop_loss,
                take_profit=take_profit,
                trailing=trailing,
                extreme_price=price,
                strategy_id=strategy_id,
            )
            self._positions[symbol] = position
            self._ordered = None
            return position

        if existing.side is not side:
            message = "cannot add to a position on the opposite side; reverse it instead"
            raise AccountingError(
                message,
                context={"symbol": symbol, "held": str(existing.side), "adding": str(side)},
            )

        existing.add(
            quantity=quantity,
            price=price,
            reference_price=reference_price,
            commission=commission,
            spread=spread,
            slippage=slippage,
        )
        if stop_loss is not None:
            existing.stop_loss = stop_loss
        if take_profit is not None:
            existing.take_profit = take_profit
        if trailing is not None:
            existing.trailing = trailing
        return existing

    def close(  # noqa: PLR0913 - a fill and its costs, in the same shape as open()
        self,
        *,
        symbol: str,
        quantity: float,
        price: float,
        reference_price: float,
        commission: float,
        spread: float,
        slippage: float,
        timestamp: datetime,
        exit_reason: ExitReason,
    ) -> ClosedPortion:
        """Reduce or close a position.

        Args:
            symbol: The instrument.
            quantity: How much to close.
            price: Executed exit price.
            reference_price: Exit price the order's terms implied.
            commission: Commission on the exit leg.
            spread: Spread cost on the exit leg.
            slippage: Slippage cost on the exit leg.
            timestamp: When it closed, UTC.
            exit_reason: Why.

        Returns:
            The closed portion.

        Raises:
            AccountingError: If nothing is held in the instrument.
        """
        position = self._positions.get(symbol)
        if position is None:
            message = "attempted to close a position that is not held"
            raise AccountingError(message, context={"symbol": symbol})

        closed = position.close(
            quantity=quantity,
            price=price,
            reference_price=reference_price,
            commission=commission,
            spread=spread,
            slippage=slippage,
            timestamp=timestamp,
            exit_reason=exit_reason,
        )
        if closed.fully_closed:
            del self._positions[symbol]
            self._ordered = None
        return closed

    def unrealised(self, *, prices: dict[str, float]) -> float:
        """Return total open profit at a set of marking prices.

        Args:
            prices: Marking price per symbol.

        Returns:
            The sum over open positions. A position whose symbol has no price is
            marked at its own entry - contributing zero - rather than skipped,
            because skipping it would make equity jump when the price returns.
        """
        total = 0.0
        for symbol in sorted(self._positions):
            position = self._positions[symbol]
            price = prices.get(symbol, position.average_entry_price)
            total += position.unrealised_pnl(price)
        return total

    def exposure(self, *, prices: dict[str, float]) -> tuple[float, float]:
        """Return gross and net notional at a set of marking prices.

        Args:
            prices: Marking price per symbol.

        Returns:
            ``(gross, net)``. Gross sums absolute notionals; net signs them. A
            market-neutral book has a small net and a large gross, and a report
            quoting only the net understates what is at stake.
        """
        gross = 0.0
        net = 0.0
        for symbol in sorted(self._positions):
            position = self._positions[symbol]
            price = prices.get(symbol, position.average_entry_price)
            notional = position.notional(price)
            gross += notional
            net += notional * position.side.sign
        return gross, net

    def used_margin(self, *, prices: dict[str, float]) -> float:
        """Return the total margin committed at a set of marking prices.

        Args:
            prices: Marking price per symbol.

        Returns:
            The sum of each position's requirement.
        """
        total = 0.0
        for symbol in sorted(self._positions):
            position = self._positions[symbol]
            price = prices.get(symbol, position.average_entry_price)
            total += position.margin(price)
        return total

    def to_domain(
        self, *, prices: dict[str, float]
    ) -> tuple[tuple[Position, ...], tuple[float, ...]]:
        """Return immutable records of every position and their values.

        Args:
            prices: Marking price per symbol.

        Returns:
            The positions and their mark-to-market values, aligned by index and
            ordered by symbol - the shape
            :class:`~aqrp.domain.portfolio.Portfolio` takes.
        """
        positions = self.open_positions()
        values = tuple(
            position.notional(prices.get(position.symbol, position.average_entry_price))
            * position.side.sign
            for position in positions
        )
        return tuple(position.to_domain() for position in positions), values

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"PositionBook(symbols={list(self.symbols())})"


def _is_protective(stop: float, entry: float, side: Side) -> bool:
    """Return whether a stop sits on the protective side of an entry.

    Args:
        stop: The stop level.
        entry: The entry price.
        side: The position's direction.

    Returns:
        Whether the domain model would accept it.
    """
    if not math.isfinite(stop):
        return False
    return stop < entry if side is Side.BUY else stop > entry


def _is_target(target: float, entry: float, side: Side) -> bool:
    """Return whether a target sits on the profitable side of an entry.

    Args:
        target: The target level.
        entry: The entry price.
        side: The position's direction.

    Returns:
        Whether the domain model would accept it.
    """
    if not math.isfinite(target):
        return False
    return target > entry if side is Side.BUY else target < entry
