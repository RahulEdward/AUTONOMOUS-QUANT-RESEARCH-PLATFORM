"""How the portfolio holds what it owns, under two explicit models.

Module 013 nets: one position per instrument, a reversal is a close followed by
an open, and :class:`~aqrp.domain.portfolio.Portfolio` refuses to hold two
records for one symbol. That is the platform's default and it is this module's
default too. It is not the only model a venue offers, and the difference is not
cosmetic - two opposing legs held independently have a net exposure of zero and
a gross exposure of two, they have paid two spreads rather than none, and
closing one of them realises profit while the other still runs.

**Both models are implemented, neither is inferred, and they are never mixed.**
:class:`~aqrp.portfolio.enums.PositionModel` selects one for the whole
portfolio. A book that netted some instruments and hedged others would report an
exposure that is neither, and every risk figure computed from it would be wrong
by an amount nobody could state.

**The position arithmetic is Module 013's, reused rather than rewritten.**
:class:`~aqrp.engine.positions.EnginePosition` already re-weights two averages
on an increase, apportions entry costs to the quantity that closes, and produces
the completed trade. Re-deriving that here would create a second implementation
of the one calculation the platform must not have two of, and the two would
disagree in the fourth decimal place of a scaled-in position.

**A hedging fill must say whether it opens or closes.** In a netted book the
question does not arise - a buy against a short reduces it, and there is nothing
else it could mean. In a hedged book a buy against a short can open a second leg
*or* close the first, and the data does not say which. The fill carries
``is_exit``, which Module 013 already records, and a book that guessed instead
would silently turn every scale-in into a scale-out.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from aqrp.domain.enums import ExitReason
from aqrp.engine.positions import FLAT_EPSILON, ClosedPortion, EnginePosition, PositionBook
from aqrp.portfolio.errors import PortfolioIntegrityError

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime, timedelta

    from aqrp.domain.enums import Side
    from aqrp.domain.positions import Position
    from aqrp.engine.specs import TradingSpec
    from aqrp.portfolio.events import FillEvent

__all__ = [
    "HedgingBook",
    "NettingBook",
    "PositionLedger",
    "PositionView",
    "build_book",
]


class PositionLedger(Protocol):
    """What both position models offer the portfolio above them.

    Deliberately the surface Module 013's :class:`~aqrp.engine.positions.PositionBook`
    already has, extended by :meth:`apply` and by per-instrument aggregates. A
    third model - a venue with per-account sub-books, say - satisfies this and
    needs no change above it.
    """

    @property
    def model(self) -> str:
        """Return which position model this book implements."""
        ...

    def __len__(self) -> int:
        """Return how many positions are open."""
        ...

    def apply(self, event: FillEvent, spec: TradingSpec) -> tuple[ClosedPortion, ...]:
        """Move the book for one executed leg.

        Args:
            event: The leg.
            spec: The instrument's trading terms.

        Returns:
            Every portion closed by the leg, in the order it closed. Empty for a
            leg that only opened exposure.
        """
        ...

    def positions(self) -> tuple[EnginePosition, ...]:
        """Return every open position, in a deterministic order."""
        ...

    def symbols(self) -> tuple[str, ...]:
        """Return the instruments held, sorted."""
        ...

    def signed_quantity(self, symbol: str) -> float:
        """Return the net signed size held in one instrument."""
        ...

    def unrealised(self, *, prices: Mapping[str, float]) -> float:
        """Return total open profit at a set of marking prices."""
        ...

    def used_margin(self, *, prices: Mapping[str, float]) -> float:
        """Return the total margin committed at a set of marking prices."""
        ...

    def instrument_exposure(self, *, prices: Mapping[str, float]) -> dict[str, float]:
        """Return signed notional per instrument at a set of marking prices."""
        ...

    def position_ids(self) -> tuple[str, ...]:
        """Return a stable identifier per open position, aligned with :meth:`positions`.

        Returns:
            The identifiers. A symbol is enough under netting and is not under
            hedging, where one instrument holds several legs - so the book
            supplies them rather than the caller deriving them and getting it
            right for only one of the two models.
        """
        ...

    def updated_at(self, symbol: str) -> datetime | None:
        """Return when an instrument's exposure last changed.

        Args:
            symbol: The instrument.

        Returns:
            The instant, or ``None`` when the book has never held it.
        """
        ...


@dataclass(frozen=True, slots=True, kw_only=True)
class PositionView:
    """One position, frozen for a snapshot.

    The immutable record a study reads.
    :class:`~aqrp.engine.positions.EnginePosition` is mutable by design and
    owned by the book; handing it out would make a stored snapshot change when
    the next fill arrived.

    Attributes:
        position_id: Stable within a run. The symbol in a netted book, and the
            symbol plus an ordinal in a hedged one, where a symbol is not unique.
        symbol: The instrument.
        side: Direction of the exposure.
        quantity: Size held, always positive.
        average_entry_price: Volume-weighted price actually paid, costs included.
        average_reference_price: Volume-weighted price the orders implied.
        cost_basis: ``average_entry_price * quantity * contract_size`` - what
            the position cost, at the price actually achieved.
        market_value: The position's notional at the marking price, unsigned.
        exposure: The same value signed by direction.
        unrealised_pnl: Open profit at the marking price.
        realised_pnl: Profit already crystallised out of this position.
        opened_at: When the first entry filled, UTC.
        updated_at: When the position last changed, UTC.
        holding_duration: How long it has been open at the marking instant.
        marking_price: The price the values above were computed at.
        contract_size: Units of the underlying per contract, so a reader can
            convert a price distance into money without the specification.
        currency: The currency the position's profit accrues in.
        group: The instrument's declared group, or ``unknown``.
        asset_class: The instrument's family.
        stop_loss: The protective level in force, when one is attached.
        take_profit: The target in force, when one is attached.
        domain: The domain layer's portable record of the same exposure,
            produced by :meth:`~aqrp.engine.positions.EnginePosition.to_domain`.
            Carried rather than rebuilt here so there is one implementation of
            the conversion - including its rule for a trailing stop that has
            ratcheted past the entry, which the domain model refuses.
    """

    position_id: str
    symbol: str
    side: Side
    quantity: float
    average_entry_price: float
    average_reference_price: float
    cost_basis: float
    market_value: float
    exposure: float
    unrealised_pnl: float
    realised_pnl: float
    opened_at: datetime
    updated_at: datetime
    holding_duration: timedelta
    marking_price: float
    contract_size: float
    currency: str
    group: str
    asset_class: str
    domain: Position
    stop_loss: float | None = None
    take_profit: float | None = None

    @property
    def is_long(self) -> bool:
        """Return whether the exposure is long."""
        return self.exposure > 0

    def risk_to_stop(self) -> float | None:
        """Return what reaching the stop would cost, in quote currency.

        Returns:
            The loss from the *actual* average entry to the stop, or ``None``
            when no stop is attached. ``None`` rather than zero: a position with
            no stop has unbounded loss, and reporting that as zero risk is the
            single most flattering mistake a risk report can make.
        """
        if self.stop_loss is None:
            return None
        distance = (self.average_entry_price - self.stop_loss) * self.side.sign
        if not math.isfinite(distance) or distance <= 0:
            return None
        return distance * self.quantity * self.contract_size


class NettingBook:
    """One net position per instrument. The default model.

    Delegates every arithmetic operation to Module 013's
    :class:`~aqrp.engine.positions.PositionBook`, and adds only the sequencing a
    reversal needs - which Module 013 leaves to its caller on purpose, so the
    closed trade is not lost inside an "open".

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.domain.enums import Side
        >>> from aqrp.engine.specs import TradingSpec
        >>> from aqrp.portfolio.events import FillEvent
        >>> spec = TradingSpec.futures("ES", tick_size=0.25, contract_size=50.0)
        >>> book = NettingBook()
        >>> _ = book.apply(
        ...     FillEvent(
        ...         fill_id="f1",
        ...         order_id="o1",
        ...         symbol="ES",
        ...         side=Side.BUY,
        ...         quantity=2.0,
        ...         price=5000.0,
        ...         reference_price=5000.0,
        ...         timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        ...         index=0,
        ...     ),
        ...     spec,
        ... )
        >>> book.signed_quantity("ES")
        2.0
        >>> closed = book.apply(
        ...     FillEvent(
        ...         fill_id="f2",
        ...         order_id="o2",
        ...         symbol="ES",
        ...         side=Side.SELL,
        ...         quantity=3.0,
        ...         price=5010.0,
        ...         reference_price=5010.0,
        ...         timestamp=datetime(2026, 1, 2, tzinfo=UTC),
        ...         index=1,
        ...         is_exit=True,
        ...     ),
        ...     spec,
        ... )
        >>> round(closed[0].realised_cash, 2)
        1000.0
        >>> book.signed_quantity("ES")
        -1.0
    """

    __slots__ = ("_book", "_updated")

    def __init__(self) -> None:
        """Create an empty book."""
        self._book = PositionBook()
        self._updated: dict[str, datetime] = {}

    @property
    def model(self) -> str:
        """Return which position model this book implements."""
        return "netting"

    def __len__(self) -> int:
        """Return how many instruments are held."""
        return len(self._book)

    def apply(self, event: FillEvent, spec: TradingSpec) -> tuple[ClosedPortion, ...]:
        """Move the book for one executed leg.

        Args:
            event: The leg.
            spec: The instrument's trading terms.

        Returns:
            The closed portion, when the leg met an opposing position, in a
            one-element tuple; otherwise empty. A leg larger than the opposing
            position closes it and opens the remainder in the new direction, so
            a reversal produces one completed trade and one new position rather
            than a position that silently changed sign.
        """
        self._updated[event.symbol] = event.timestamp
        held = self._book.get(event.symbol)
        if held is None or held.side is event.side:
            self._book.open(
                symbol=event.symbol,
                side=event.side,
                quantity=event.quantity,
                price=event.price,
                reference_price=event.reference_price,
                commission=event.commission,
                spread=event.spread_cost,
                slippage=event.slippage_cost,
                timestamp=event.timestamp,
                index=event.index,
                spec=spec,
                stop_loss=event.stop_loss,
                take_profit=event.take_profit,
                strategy_id=event.strategy_id,
            )
            return ()

        closing = min(event.quantity, held.quantity)
        share = closing / event.quantity
        closed = self._book.close(
            symbol=event.symbol,
            quantity=closing,
            price=event.price,
            reference_price=event.reference_price,
            commission=event.commission * share,
            spread=event.spread_cost * share,
            slippage=event.slippage_cost * share,
            timestamp=event.timestamp,
            exit_reason=event.exit_reason or ExitReason.SIGNAL,
        )
        remainder = event.quantity - closing
        if remainder > FLAT_EPSILON:
            self._book.open(
                symbol=event.symbol,
                side=event.side,
                quantity=remainder,
                price=event.price,
                reference_price=event.reference_price,
                commission=event.commission * (1.0 - share),
                spread=event.spread_cost * (1.0 - share),
                slippage=event.slippage_cost * (1.0 - share),
                timestamp=event.timestamp,
                index=event.index,
                spec=spec,
                stop_loss=event.stop_loss,
                take_profit=event.take_profit,
                strategy_id=event.strategy_id,
            )
        return (closed,)

    def positions(self) -> tuple[EnginePosition, ...]:
        """Return every open position, ordered by symbol."""
        return self._book.open_positions()

    def symbols(self) -> tuple[str, ...]:
        """Return the instruments held, sorted."""
        return self._book.symbols()

    def signed_quantity(self, symbol: str) -> float:
        """Return the net signed size held in one instrument.

        Args:
            symbol: The instrument.

        Returns:
            Positive for long, negative for short, ``0.0`` when flat.
        """
        return self._book.signed_quantity(symbol)

    def unrealised(self, *, prices: Mapping[str, float]) -> float:
        """Return total open profit at a set of marking prices.

        Args:
            prices: Marking price per symbol.

        Returns:
            The sum over open positions.
        """
        return self._book.unrealised(prices=dict(prices))

    def used_margin(self, *, prices: Mapping[str, float]) -> float:
        """Return the total margin committed at a set of marking prices.

        Args:
            prices: Marking price per symbol.

        Returns:
            The sum of each position's requirement.
        """
        return self._book.used_margin(prices=dict(prices))

    def instrument_exposure(self, *, prices: Mapping[str, float]) -> dict[str, float]:
        """Return signed notional per instrument.

        Args:
            prices: Marking price per symbol.

        Returns:
            Symbol to signed notional, in symbol order.
        """
        return {
            position.symbol: position.notional(
                prices.get(position.symbol, position.average_entry_price)
            )
            * position.side.sign
            for position in self._book.open_positions()
        }

    def updated_at(self, symbol: str) -> datetime | None:
        """Return when an instrument's position last changed.

        Args:
            symbol: The instrument.

        Returns:
            The instant, or ``None`` when the book never held it.
        """
        return self._updated.get(symbol)

    def position_ids(self) -> tuple[str, ...]:
        """Return a stable identifier per open position, in book order."""
        return tuple(position.symbol for position in self._book.open_positions())

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"NettingBook(symbols={list(self.symbols())})"


class HedgingBook:
    """Independent legs, which may coexist on both sides of one instrument.

    A leg is opened by any fill whose ``is_exit`` is false, and closed - oldest
    first - by any fill whose ``is_exit`` is true. That rule is the model's whole
    ambiguity resolved in one place: without it a buy against a short is both a
    scale-in and a scale-out, and a book that chose for itself would silently
    turn one into the other.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.domain.enums import Side
        >>> from aqrp.engine.specs import TradingSpec
        >>> from aqrp.portfolio.events import FillEvent
        >>> spec = TradingSpec.futures("ES", tick_size=0.25, contract_size=50.0)
        >>> book = HedgingBook()
        >>> def leg(fill_id, side, quantity, price, is_exit=False):
        ...     return FillEvent(
        ...         fill_id=fill_id,
        ...         order_id=fill_id,
        ...         symbol="ES",
        ...         side=side,
        ...         quantity=quantity,
        ...         price=price,
        ...         reference_price=price,
        ...         timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        ...         index=0,
        ...         is_exit=is_exit,
        ...     )
        >>> _ = book.apply(leg("a", Side.BUY, 1.0, 5000.0), spec)
        >>> _ = book.apply(leg("b", Side.SELL, 1.0, 5020.0), spec)
        >>> len(book)
        2
        >>> book.signed_quantity("ES")
        0.0
        >>> book.gross_quantity("ES")
        2.0
    """

    __slots__ = ("_legs", "_sequence", "_updated")

    def __init__(self) -> None:
        """Create an empty book."""
        self._legs: dict[str, list[tuple[int, EnginePosition]]] = {}
        self._sequence = 0
        self._updated: dict[str, datetime] = {}

    @property
    def model(self) -> str:
        """Return which position model this book implements."""
        return "hedging"

    def __len__(self) -> int:
        """Return how many legs are open across every instrument."""
        return sum(len(legs) for legs in self._legs.values())

    def apply(self, event: FillEvent, spec: TradingSpec) -> tuple[ClosedPortion, ...]:
        """Move the book for one executed leg.

        Args:
            event: The leg.
            spec: The instrument's trading terms.

        Returns:
            Every portion closed, oldest first. A closing fill larger than the
            opposing legs closes all of them and the surplus is refused rather
            than silently opening a position in the exit's direction.

        Raises:
            PortfolioIntegrityError: If a closing fill exceeds the opposing
                exposure. In a hedged book that is not a reversal - there is no
                single position to reverse - it is an instruction the book
                cannot carry out, and carrying out part of it silently would
                leave the caller's records and the book's disagreeing.
        """
        self._updated[event.symbol] = event.timestamp
        if not event.is_exit:
            self._open(event, spec)
            return ()

        legs = self._legs.get(event.symbol, [])
        opposing = [entry for entry in legs if entry[1].side is not event.side]
        available = sum(position.quantity for _, position in opposing)
        if event.quantity > available + FLAT_EPSILON:
            message = "a closing fill exceeds the opposing exposure in a hedged book"
            raise PortfolioIntegrityError(
                message,
                context={
                    "symbol": event.symbol,
                    "fill_id": event.fill_id,
                    "requested": event.quantity,
                    "available": available,
                },
            )

        closed: list[ClosedPortion] = []
        remaining = event.quantity
        for ordinal, position in opposing:
            if remaining <= FLAT_EPSILON:
                break
            closing = min(remaining, position.quantity)
            share = closing / event.quantity
            portion = position.close(
                quantity=closing,
                price=event.price,
                reference_price=event.reference_price,
                commission=event.commission * share,
                spread=event.spread_cost * share,
                slippage=event.slippage_cost * share,
                timestamp=event.timestamp,
                exit_reason=event.exit_reason or ExitReason.SIGNAL,
            )
            closed.append(portion)
            remaining -= closing
            if portion.fully_closed:
                self._legs[event.symbol] = [
                    entry for entry in self._legs[event.symbol] if entry[0] != ordinal
                ]
        if not self._legs.get(event.symbol):
            self._legs.pop(event.symbol, None)
        return tuple(closed)

    def _open(self, event: FillEvent, spec: TradingSpec) -> None:
        """Add one new leg.

        Args:
            event: The leg.
            spec: The instrument's trading terms.
        """
        self._sequence += 1
        position = EnginePosition(
            symbol=event.symbol,
            side=event.side,
            quantity=event.quantity,
            average_entry_price=event.price,
            average_reference_price=event.reference_price,
            entry_time=event.timestamp,
            entry_index=event.index,
            spec=spec,
            open_commission=event.commission,
            open_spread=event.spread_cost,
            open_slippage=event.slippage_cost,
            stop_loss=event.stop_loss,
            take_profit=event.take_profit,
            extreme_price=event.price,
            strategy_id=event.strategy_id,
        )
        self._legs.setdefault(event.symbol, []).append((self._sequence, position))

    def positions(self) -> tuple[EnginePosition, ...]:
        """Return every open leg, ordered by symbol then by age."""
        return tuple(
            position
            for symbol in sorted(self._legs)
            for _, position in sorted(self._legs[symbol], key=_by_ordinal)
        )

    def symbols(self) -> tuple[str, ...]:
        """Return the instruments held, sorted."""
        return tuple(sorted(self._legs))

    def signed_quantity(self, symbol: str) -> float:
        """Return the net signed size across every leg in one instrument.

        Args:
            symbol: The instrument.

        Returns:
            The sum of the legs' signed sizes, which is zero for a fully hedged
            instrument holding two opposing legs.
        """
        return sum(position.signed_quantity for _, position in self._legs.get(symbol, []))

    def gross_quantity(self, symbol: str) -> float:
        """Return the total size held in one instrument, ignoring direction.

        Args:
            symbol: The instrument.

        Returns:
            The sum of the legs' absolute sizes. A fully hedged instrument has a
            net of zero and a gross of twice one leg, and only the second number
            says what the venue is holding.
        """
        return sum(position.quantity for _, position in self._legs.get(symbol, []))

    def unrealised(self, *, prices: Mapping[str, float]) -> float:
        """Return total open profit across every leg.

        Args:
            prices: Marking price per symbol.

        Returns:
            The sum over legs.
        """
        total = 0.0
        for position in self.positions():
            price = prices.get(position.symbol, position.average_entry_price)
            total += position.unrealised_pnl(price)
        return total

    def used_margin(self, *, prices: Mapping[str, float]) -> float:
        """Return the total margin committed across every leg.

        Args:
            prices: Marking price per symbol.

        Returns:
            The sum of each leg's requirement. Legs are **not** netted for
            margin: a venue offering hedged positions charges for both, which is
            most of the reason to know which model a portfolio is using.
        """
        total = 0.0
        for position in self.positions():
            price = prices.get(position.symbol, position.average_entry_price)
            total += position.margin(price)
        return total

    def instrument_exposure(self, *, prices: Mapping[str, float]) -> dict[str, float]:
        """Return signed notional per instrument, netted across its legs.

        Args:
            prices: Marking price per symbol.

        Returns:
            Symbol to signed notional. Netted here because *exposure* is a
            question about market risk, where two opposing legs genuinely cancel
            - unlike margin, where they do not.
        """
        exposure: dict[str, float] = {}
        for position in self.positions():
            price = prices.get(position.symbol, position.average_entry_price)
            exposure[position.symbol] = (
                exposure.get(position.symbol, 0.0) + position.notional(price) * position.side.sign
            )
        return exposure

    def updated_at(self, symbol: str) -> datetime | None:
        """Return when an instrument's legs last changed.

        Args:
            symbol: The instrument.

        Returns:
            The instant, or ``None`` when the book never held it.
        """
        return self._updated.get(symbol)

    def position_ids(self) -> tuple[str, ...]:
        """Return a stable identifier per open leg, in book order."""
        return tuple(
            f"{symbol}#{ordinal}"
            for symbol in sorted(self._legs)
            for ordinal, _ in sorted(self._legs[symbol], key=_by_ordinal)
        )

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"HedgingBook(legs={len(self)}, symbols={list(self.symbols())})"


def build_book(model: str) -> PositionLedger:
    """Return the book implementing a position model.

    Args:
        model: The model's value, from
            :class:`~aqrp.portfolio.enums.PositionModel`.

    Returns:
        An empty book.

    Raises:
        PortfolioIntegrityError: If the model is not one of the two.

    Example:
        >>> build_book("netting").model
        'netting'
        >>> build_book("hedging").model
        'hedging'
    """
    if model == "netting":
        return NettingBook()
    if model == "hedging":
        return HedgingBook()
    message = "unknown position model"
    raise PortfolioIntegrityError(message, context={"model": model})


def _by_ordinal(entry: tuple[int, EnginePosition]) -> int:
    """Return a leg's opening ordinal, the hedged book's only sort key.

    Args:
        entry: The ``(ordinal, position)`` pair.

    Returns:
        The ordinal, which orders legs oldest first and is what makes the
        first-in, first-out close rule deterministic.
    """
    return entry[0]
