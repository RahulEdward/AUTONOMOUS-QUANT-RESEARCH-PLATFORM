"""What moves the portfolio, and the order it moves in.

The portfolio is a fold over an ordered stream of events. That is the whole
model, and it is what makes the module reproducible: the same events applied to
the same configuration produce the same positions, the same equity, the same
drawdown and the same risk decisions, on any machine, forever.

Three events exist and no more:

* :class:`FillEvent` - a leg executed. The **only** thing that changes a
  position. An order that was submitted, accepted or rejected changes nothing
  here, because an order that has not filled has not happened.
* :class:`MarkEvent` - a set of prices at an instant. The only thing that
  changes unrealised profit, equity, exposure, drawdown and the risk state.
* :class:`CashEvent` - a deposit, a withdrawal or a financing charge. Nothing
  in a backtest produces one; a live or paper account does, and a portfolio that
  could not express one would silently attribute a deposit to trading profit.

**Every event validates itself.** A negative quantity, a non-finite price, a
negative cost: refused at construction, where the offending source is still
identifiable. Nothing is clamped, and nothing is repaired - a portfolio that
quietly corrected a ``nan`` price would report a state that no sequence of
trades could produce.

**Ordering is checked, not assumed.** :class:`EventStream` refuses an event that
sorts before the one already applied, and refuses a fill whose identifier has
been seen. Both are silent corruptions otherwise: a duplicate fill doubles a
position, and a stale mark rewinds the equity curve while leaving the peak
behind it, which understates every drawdown after it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from aqrp.portfolio.errors import PortfolioIntegrityError

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from datetime import datetime

    from aqrp.domain.enums import ExitReason, Side
    from aqrp.engine.orders import Fill

__all__ = ["CashEvent", "EventStream", "FillEvent", "MarkEvent", "PortfolioEvent"]


@dataclass(frozen=True, slots=True, kw_only=True)
class FillEvent:
    """One executed leg, as the portfolio sees it.

    Deliberately close to Module 013's :class:`~aqrp.engine.orders.Fill`, with
    two additions the portfolio needs and the engine does not carry on the fill:
    an identifier that survives de-duplication, and the protective levels
    attached to the position the leg opens.

    Attributes:
        fill_id: Unique within a run. The de-duplication key: an order fills
            many times, so the order's identifier is not one.
        order_id: The order this leg belongs to.
        symbol: The instrument.
        side: Direction of the leg.
        quantity: Size traded, unsigned and positive.
        price: The price actually paid or received, after spread and slippage.
        reference_price: The price the order's terms implied, before costs.
        timestamp: When it executed, UTC.
        index: The replay index it executed at, the stream's ordering key.
        commission: Commission paid, in quote currency.
        spread_cost: Cost of crossing the spread, already inside ``price``.
        slippage_cost: Cost of the modelled slippage, already inside ``price``.
        is_exit: Whether this leg reduced exposure. Load-bearing in a hedged
            book, where a buy against a short is otherwise ambiguous.
        exit_reason: Why, when it was an exit.
        stop_loss: Protective level to attach to the position it opens.
        take_profit: Target to attach to the position it opens.
        strategy_id: Which rule produced it, carried into the trade record.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.domain.enums import Side
        >>> event = FillEvent(
        ...     fill_id="f1",
        ...     order_id="o1",
        ...     symbol="ES",
        ...     side=Side.BUY,
        ...     quantity=2.0,
        ...     price=5000.5,
        ...     reference_price=5000.0,
        ...     timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        ...     index=3,
        ... )
        >>> event.signed_quantity
        2.0
        >>> event.sort_key
        (3, 'f1')
    """

    fill_id: str
    order_id: str
    symbol: str
    side: Side
    quantity: float
    price: float
    reference_price: float
    timestamp: datetime
    index: int
    commission: float = 0.0
    spread_cost: float = 0.0
    slippage_cost: float = 0.0
    is_exit: bool = False
    exit_reason: ExitReason | None = None
    stop_loss: float | None = None
    take_profit: float | None = None
    strategy_id: str = ""

    def __post_init__(self) -> None:
        """Validate the leg.

        Raises:
            PortfolioIntegrityError: If the identifier is blank, the quantity or
                a price is not positive and finite, or a cost is negative or not
                finite. A negative cost is a credit, and a portfolio that
                accepted one would make every strategy that traded look
                profitable.
        """
        if not self.fill_id.strip():
            message = "a fill must carry an identifier"
            raise PortfolioIntegrityError(message, context={"order_id": self.order_id})
        for name, value in (("quantity", self.quantity), ("price", self.price)):
            _require_positive(name, value, self)
        _require_positive("reference_price", self.reference_price, self)
        for name, value in (
            ("commission", self.commission),
            ("spread_cost", self.spread_cost),
            ("slippage_cost", self.slippage_cost),
        ):
            _require_non_negative(name, value, self)

    @property
    def signed_quantity(self) -> float:
        """Return the quantity signed by side."""
        return self.quantity * self.side.sign

    @property
    def sort_key(self) -> tuple[int, str]:
        """Return the stream's ordering key: replay index, then identifier.

        The identifier breaks ties rather than arrival order, so a stream
        reconstructed from storage in any order replays identically.
        """
        return (self.index, self.fill_id)

    @property
    def total_cost(self) -> float:
        """Return every cost of this leg."""
        return self.commission + self.spread_cost + self.slippage_cost

    @classmethod
    def from_fill(
        cls,
        fill: Fill,
        *,
        sequence: int,
        stop_loss: float | None = None,
        take_profit: float | None = None,
        strategy_id: str = "",
    ) -> FillEvent:
        """Adapt one of Module 013's fills.

        Args:
            fill: The engine's record of the leg.
            sequence: The leg's ordinal in the run, which makes the identifier
                unique. Module 013 assigns one identifier per *order* and an
                order fills more than once.
            stop_loss: Protective level to attach.
            take_profit: Target to attach.
            strategy_id: Which rule produced it.

        Returns:
            The event.
        """
        return cls(
            fill_id=f"{fill.order_id}:{sequence:06d}",
            order_id=fill.order_id,
            symbol=fill.symbol,
            side=fill.side,
            quantity=fill.quantity,
            price=fill.price,
            reference_price=fill.reference_price,
            timestamp=fill.timestamp,
            index=fill.index,
            commission=fill.commission,
            spread_cost=fill.spread_cost,
            slippage_cost=fill.slippage_cost,
            is_exit=fill.is_exit,
            exit_reason=fill.exit_reason,
            stop_loss=stop_loss,
            take_profit=take_profit,
            strategy_id=strategy_id,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class MarkEvent:
    """A set of marking prices at one instant.

    Attributes:
        timestamp: The instant, UTC.
        index: The replay index, the stream's ordering key.
        prices: Marking price per symbol. A held instrument absent from this
            mapping is marked at its own average entry - contributing zero
            unrealised profit - rather than skipped, because skipping it makes
            equity jump when the price returns.

    Example:
        >>> from datetime import UTC, datetime
        >>> mark = MarkEvent(
        ...     timestamp=datetime(2026, 1, 1, tzinfo=UTC), index=0, prices={"ES": 5000.0}
        ... )
        >>> mark.sort_key
        (0, '')
    """

    timestamp: datetime
    index: int
    prices: Mapping[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Validate every marking price.

        Raises:
            PortfolioIntegrityError: If a price is not positive and finite. A
                ``nan`` price marks the whole account at ``nan`` from this
                instant onward, and the resulting equity curve looks like a
                plotting bug rather than an accounting one.
        """
        for symbol, price in self.prices.items():
            if not math.isfinite(price) or price <= 0:
                message = "a marking price must be a positive, finite number"
                raise PortfolioIntegrityError(
                    message,
                    context={
                        "symbol": symbol,
                        "price": repr(price),
                        "index": self.index,
                        "timestamp": self.timestamp.isoformat(),
                    },
                )

    @property
    def sort_key(self) -> tuple[int, str]:
        """Return the stream's ordering key."""
        return (self.index, "")


@dataclass(frozen=True, slots=True, kw_only=True)
class CashEvent:
    """Money entering or leaving the account other than by trading.

    Attributes:
        cash_id: Unique within a run, the de-duplication key.
        timestamp: The instant, UTC.
        index: The replay index, the stream's ordering key.
        amount: Signed. Positive is a deposit, negative a withdrawal or a
            financing charge.
        reason: Free text for the audit trail.

    A backtest produces none of these; the engine's account moves only through
    realised profit and commission. They exist so that a live or paper account
    reconciled through this module does not have to disguise a deposit as
    profit - which would inflate every return computed from the equity curve.

    Example:
        >>> from datetime import UTC, datetime
        >>> CashEvent(
        ...     cash_id="d1",
        ...     timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        ...     index=0,
        ...     amount=-25.0,
        ...     reason="overnight financing",
        ... ).amount
        -25.0
    """

    cash_id: str
    timestamp: datetime
    index: int
    amount: float
    reason: str = ""

    def __post_init__(self) -> None:
        """Validate the movement.

        Raises:
            PortfolioIntegrityError: If the identifier is blank or the amount is
                not finite.
        """
        if not self.cash_id.strip():
            message = "a cash movement must carry an identifier"
            raise PortfolioIntegrityError(message, context={"reason": self.reason})
        if not math.isfinite(self.amount):
            message = "a cash movement must be a finite amount"
            raise PortfolioIntegrityError(
                message, context={"cash_id": self.cash_id, "amount": repr(self.amount)}
            )

    @property
    def sort_key(self) -> tuple[int, str]:
        """Return the stream's ordering key."""
        return (self.index, self.cash_id)


#: Anything the portfolio can be handed. A closed set: an event the portfolio
#: cannot name is an event whose effect on the accounting nobody has stated.
PortfolioEvent = FillEvent | MarkEvent | CashEvent


class EventStream:
    """An ordered, de-duplicated sequence of portfolio events.

    Holds no portfolio state - it decides only what may be applied next, which
    is deliberately a separate question from what applying it does. That
    separation is what lets the ordering rules be tested without an account,
    and lets a stored stream be validated before it is replayed.

    Example:
        >>> from datetime import UTC, datetime
        >>> stream = EventStream()
        >>> stream.add(MarkEvent(timestamp=datetime(2026, 1, 1, tzinfo=UTC), index=0))
        >>> stream.add(MarkEvent(timestamp=datetime(2026, 1, 2, tzinfo=UTC), index=1))
        >>> len(stream)
        2
        >>> stream.add(MarkEvent(timestamp=datetime(2025, 1, 1, tzinfo=UTC), index=0))
        Traceback (most recent call last):
            ...
        aqrp.portfolio.errors.PortfolioIntegrityError: a portfolio event arrived out of order ...
        >>> stream.last_index
        1
    """

    __slots__ = ("_events", "_last_index", "_seen")

    def __init__(self) -> None:
        """Create an empty stream."""
        self._events: list[PortfolioEvent] = []
        self._seen: set[str] = set()
        self._last_index = -1

    def __len__(self) -> int:
        """Return how many events the stream holds."""
        return len(self._events)

    def __iter__(self) -> Iterator[PortfolioEvent]:
        """Iterate the events in application order."""
        return iter(self._events)

    @property
    def last_index(self) -> int:
        """Return the replay index of the most recent event, ``-1`` when empty."""
        return self._last_index

    def add(self, event: PortfolioEvent) -> None:
        """Append one event, checking order and identity.

        Args:
            event: The event.

        Raises:
            PortfolioIntegrityError: If the event belongs to an earlier replay
                index than the last one applied, or repeats an identifier
                already seen. Neither is recoverable by re-ordering here: an
                engine that emitted a stale event has a bug, and a portfolio
                that quietly sorted around it would hide the bug and keep the
                wrong state.

        Several events may share one index, and routinely do: a bar produces its
        fills and then its mark. Only a move *backwards* is refused. The
        :attr:`FillEvent.sort_key` tie-break exists so a stored stream sorts
        deterministically, not to order events within a bar - the order they are
        applied in is the order they happened in, and the caller knows it.
        """
        if event.index < self._last_index:
            message = "a portfolio event arrived out of order"
            raise PortfolioIntegrityError(
                message,
                context={
                    "event": type(event).__name__,
                    "index": event.index,
                    "last_index": self._last_index,
                    "timestamp": event.timestamp.isoformat(),
                },
            )
        identifier = _identity_of(event)
        if identifier is not None:
            if identifier in self._seen:
                message = "a portfolio event was applied twice"
                raise PortfolioIntegrityError(
                    message,
                    context={
                        "event": type(event).__name__,
                        "identifier": identifier,
                        "index": event.index,
                    },
                )
            self._seen.add(identifier)
        self._events.append(event)
        self._last_index = event.index

    def extend(self, events: Iterator[PortfolioEvent] | list[PortfolioEvent]) -> None:
        """Append several events in the order given.

        Args:
            events: The events.
        """
        for event in events:
            self.add(event)

    def events(self) -> tuple[PortfolioEvent, ...]:
        """Return every event, in application order."""
        return tuple(self._events)

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"EventStream(events={len(self._events)}, last_index={self.last_index})"


def _identity_of(event: PortfolioEvent) -> str | None:
    """Return an event's de-duplication key, or ``None`` when it has none.

    Args:
        event: The event.

    Returns:
        A namespaced identifier, or ``None`` for a mark. Marks are deliberately
        not de-duplicated: marking twice at one instant is idempotent, and a
        re-mark after a fill on the same bar is normal.
    """
    if isinstance(event, FillEvent):
        return f"fill:{event.fill_id}"
    if isinstance(event, CashEvent):
        return f"cash:{event.cash_id}"
    return None


def _require_positive(name: str, value: float, event: FillEvent) -> None:
    """Refuse a quantity or price that is not positive and finite.

    Args:
        name: The field's name, for the message.
        value: The supplied value.
        event: The fill, for the error context.

    Raises:
        PortfolioIntegrityError: If the value is not usable.
    """
    if not math.isfinite(value) or value <= 0:
        message = "a fill's quantities and prices must be positive, finite numbers"
        raise PortfolioIntegrityError(
            message,
            context={
                "field": name,
                "value": repr(value),
                "fill_id": event.fill_id,
                "symbol": event.symbol,
            },
        )


def _require_non_negative(name: str, value: float, event: FillEvent) -> None:
    """Refuse a cost that is negative or not finite.

    Args:
        name: The field's name, for the message.
        value: The supplied value.
        event: The fill, for the error context.

    Raises:
        PortfolioIntegrityError: If the value is not usable.
    """
    if not math.isfinite(value) or value < 0:
        message = "a fill's costs must be non-negative, finite numbers"
        raise PortfolioIntegrityError(
            message,
            context={
                "field": name,
                "value": repr(value),
                "fill_id": event.fill_id,
                "symbol": event.symbol,
            },
        )
