"""Working orders and the book that holds them.

An order the strategy submits does not execute where it was written. It becomes
*working*: live from a stated bar, matched against each bar's range until it
fills, expires or is cancelled. :class:`WorkingOrder` is that in-flight state,
and :class:`OrderBook` is the deterministic collection of it.

**Determinism is the book's job.** Two orders that could both fill on the same
bar must fill in the same order on every replay, on every machine, forever. The
book therefore iterates in submission sequence - a monotonically increasing
integer assigned when the order arrives - and never in dictionary, set or hash
order. This is unglamorous and it is the difference between a reproducible
result and one that differs in the fourth decimal place between two runs.

**Protective exits are not orders here.** A stop loss and a take profit attached
to a position live on the position, are evaluated by the engine's exit step, and
are *recorded* into the order ledger afterwards so the audit trail is complete.
Modelling them as working orders would mean resizing them on every partial exit
and cancelling them on every close, which is bookkeeping with nothing to show
for it. What the strategy submits is what lives in this book.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from aqrp.domain.enums import ExitReason, OrderStatus, OrderType, Side, TimeInForce
from aqrp.engine.enums import RejectionReason

if TYPE_CHECKING:
    from collections.abc import Iterator
    from datetime import datetime

    from aqrp.domain.orders import OrderRequest

__all__ = ["Fill", "OrderBook", "OrderPurpose", "WorkingOrder"]


@dataclass(frozen=True, slots=True, kw_only=True)
class Fill:
    """One executed leg, with its costs broken out.

    :class:`~aqrp.domain.orders.OrderResult` records ``slippage`` as a single
    figure, and :class:`~aqrp.domain.positions.Trade` does the same. That is the
    right shape for a stored record and the wrong shape for diagnosing a
    strategy that is unprofitable *because of* one cost component: a rule
    killed by the spread and a rule killed by commission need different fixes,
    and a netted number cannot tell them apart. The engine keeps them separate
    here and nets them at the domain boundary.

    Attributes:
        order_id: The order this leg belongs to.
        symbol: Instrument traded.
        side: Direction of the leg.
        quantity: Size traded, unsigned.
        reference_price: The price the order's terms implied, before costs.
        price: The price actually paid or received, after spread and slippage.
        timestamp: When it executed, UTC.
        index: The replay index it executed at.
        commission: Commission paid, in quote currency.
        spread_cost: Cost of crossing the spread, in quote currency.
        slippage_cost: Cost of the modelled slippage, in quote currency.
        is_exit: Whether this leg reduced an existing position.
        exit_reason: Why, when it was an exit.
        note: Free text from the execution model, for the ledger.
    """

    order_id: str
    symbol: str
    side: Side
    quantity: float
    reference_price: float
    price: float
    timestamp: datetime
    index: int
    commission: float = 0.0
    spread_cost: float = 0.0
    slippage_cost: float = 0.0
    is_exit: bool = False
    exit_reason: ExitReason | None = None
    note: str = ""

    @property
    def price_cost(self) -> float:
        """Return the friction expressed in the price: spread plus slippage."""
        return self.spread_cost + self.slippage_cost

    @property
    def total_cost(self) -> float:
        """Return every cost of this leg."""
        return self.commission + self.price_cost

    @property
    def signed_quantity(self) -> float:
        """Return the quantity signed by side."""
        return self.quantity * self.side.sign


class OrderPurpose:
    """Why an order exists, as a namespace of string constants.

    Not an enumeration: this is recorded on the ledger for a human reader and
    never branched on, and adding a member to a closed enum in the domain layer
    for the sake of a log line would be the wrong trade.
    """

    ENTRY = "entry"
    """Opens or increases exposure."""

    EXIT = "exit"
    """Reduces or closes exposure, at the strategy's request."""

    PROTECTIVE = "protective"
    """A stop loss, take profit or trailing stop the engine executed."""

    LIQUIDATION = "liquidation"
    """Forced: end of data, margin call, or a session rule."""


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkingOrder:
    """A submitted order and where it stands in the replay.

    Attributes:
        order_id: The simulator's identifier.
        sequence: Submission order. The book's sort key, and the reason two
            orders that fill on the same bar always fill in the same order.
        request: What the strategy asked for.
        submitted_index: The bar the strategy submitted it on.
        activation_index: The first bar it may execute on. Under the default
            timing this is ``submitted_index + 1``: the strategy read the
            submitting bar's close, so filling inside that bar would be
            look-ahead.
        status: Where the order stands.
        filled_quantity: How much has traded.
        average_fill_price: Volume-weighted price of the fills so far.
        purpose: Why the order exists, for the ledger.
        reduce_only: Whether it may only reduce exposure.
        exit_reason: Recorded on the resulting trade when this order closes one.
        expires_after_index: Last bar the order may live on, for a day order.

    Example:
        >>> from aqrp.domain.orders import OrderRequest
        >>> request = OrderRequest(symbol="EURUSD", side=Side.BUY, quantity=1.0)
        >>> order = WorkingOrder(
        ...     order_id="sim-1",
        ...     sequence=1,
        ...     request=request,
        ...     submitted_index=4,
        ...     activation_index=5,
        ... )
        >>> order.is_live(4)
        False
        >>> order.is_live(5)
        True
        >>> order.remaining_quantity
        1.0
    """

    order_id: str
    sequence: int
    request: OrderRequest
    submitted_index: int
    activation_index: int
    status: OrderStatus = OrderStatus.PENDING
    filled_quantity: float = 0.0
    average_fill_price: float | None = None
    purpose: str = OrderPurpose.ENTRY
    reduce_only: bool = False
    exit_reason: ExitReason | None = None
    expires_after_index: int | None = None

    @property
    def symbol(self) -> str:
        """Return the instrument."""
        return self.request.symbol

    @property
    def side(self) -> Side:
        """Return the direction."""
        return self.request.side

    @property
    def order_type(self) -> OrderType:
        """Return how the order executes."""
        return self.request.order_type

    @property
    def time_in_force(self) -> TimeInForce:
        """Return how long it stays live."""
        return self.request.time_in_force

    @property
    def remaining_quantity(self) -> float:
        """Return the size still working."""
        return self.request.quantity - self.filled_quantity

    @property
    def is_terminal(self) -> bool:
        """Return whether the order will not trade again."""
        return self.status.is_terminal

    def is_live(self, index: int) -> bool:
        """Return whether the order may be matched at a replay index.

        Args:
            index: The bar being processed.

        Returns:
            Whether the order is active, has size left and has reached its
            activation bar.
        """
        return (
            not self.is_terminal and index >= self.activation_index and self.remaining_quantity > 0
        )

    def is_first_bar(self, index: int) -> bool:
        """Return whether this is the order's first eligible bar.

        Args:
            index: The bar being processed.

        Returns:
            Whether the order became live on this bar. A market order fills at
            the open on its first bar; a resting order that survives to a later
            bar may fill anywhere in that bar's range.
        """
        return index == self.activation_index

    def has_expired(self, index: int) -> bool:
        """Return whether the order's time in force has run out.

        Args:
            index: The bar being processed.

        Returns:
            Whether the order should be expired before it is matched.
        """
        if self.time_in_force in {TimeInForce.IOC, TimeInForce.FOK}:
            return index > self.activation_index
        if self.expires_after_index is None:
            return False
        return index > self.expires_after_index

    def with_fill(self, quantity: float, price: float) -> WorkingOrder:
        """Return the order after a fill.

        Args:
            quantity: How much traded on this fill.
            price: The executed price.

        Returns:
            A new order with the fill folded in and the status advanced. The
            average price is re-weighted rather than replaced, so a partially
            filled order reports what it actually achieved.
        """
        filled = self.filled_quantity + quantity
        if self.average_fill_price is None:
            average = price
        else:
            average = (self.average_fill_price * self.filled_quantity + price * quantity) / filled
        complete = filled >= self.request.quantity - _QUANTITY_EPSILON
        return replace(
            self,
            filled_quantity=min(filled, self.request.quantity),
            average_fill_price=average,
            status=OrderStatus.FILLED if complete else OrderStatus.PARTIALLY_FILLED,
        )

    def closed(self, status: OrderStatus) -> WorkingOrder:
        """Return the order in a terminal status.

        Args:
            status: The terminal status to move to.

        Returns:
            A new order in that status.
        """
        return replace(self, status=status)


class OrderBook:
    """Every working order, in a deterministic sequence.

    Example:
        >>> from aqrp.domain.orders import OrderRequest
        >>> book = OrderBook()
        >>> first = book.submit(
        ...     OrderRequest(symbol="EURUSD", side=Side.BUY, quantity=1.0),
        ...     submitted_index=0,
        ...     activation_index=1,
        ... )
        >>> first.order_id
        'sim-000001'
        >>> len(book.live(1))
        1
        >>> book.cancel(first.order_id, RejectionReason.CANCELLED)
        True
        >>> len(book.live(1))
        0
    """

    __slots__ = ("_active", "_cancelled_reasons", "_orders", "_sequence")

    def __init__(self) -> None:
        """Create an empty book."""
        self._orders: dict[str, WorkingOrder] = {}
        # The orders that have not reached a terminal status, kept separately.
        # Every bar asks which orders are live; scanning and re-sorting every
        # order the run has ever produced to answer that makes the loop
        # quadratic in the number of orders - which is invisible to every
        # correctness test and fatal on a long series. Identifiers are assigned
        # monotonically and a dict preserves insertion order, so iterating this
        # is already submission order and no sort is needed.
        self._active: dict[str, WorkingOrder] = {}
        self._cancelled_reasons: dict[str, RejectionReason] = {}
        self._sequence = 0

    def __len__(self) -> int:
        """Return how many orders the book has ever held."""
        return len(self._orders)

    def submit(
        self,
        request: OrderRequest,
        *,
        submitted_index: int,
        activation_index: int,
        purpose: str = OrderPurpose.ENTRY,
        exit_reason: ExitReason | None = None,
        expires_after_index: int | None = None,
    ) -> WorkingOrder:
        """Add an order to the book.

        Args:
            request: What the strategy asked for.
            submitted_index: The bar it was submitted on.
            activation_index: The first bar it may execute on.
            purpose: Why it exists.
            exit_reason: Recorded on the trade if it closes one.
            expires_after_index: Last bar it may live on.

        Returns:
            The working order, with an identifier assigned.
        """
        self._sequence += 1
        order = WorkingOrder(
            order_id=f"sim-{self._sequence:06d}",
            sequence=self._sequence,
            request=request,
            submitted_index=submitted_index,
            activation_index=activation_index,
            status=OrderStatus.ACCEPTED,
            purpose=purpose,
            reduce_only=request.reduce_only,
            exit_reason=exit_reason,
            expires_after_index=expires_after_index,
        )
        self._orders[order.order_id] = order
        self._active[order.order_id] = order
        return order

    def get(self, order_id: str) -> WorkingOrder | None:
        """Return one order by identifier.

        Args:
            order_id: The identifier.

        Returns:
            The order, or ``None`` when the book never held it.
        """
        return self._orders.get(order_id)

    def replace(self, order: WorkingOrder) -> None:
        """Store an updated order.

        Args:
            order: The new state of an order the book already holds. An order
                that has reached a terminal status leaves the active set, which
                is what keeps the per-bar scan proportional to what is working
                rather than to what has ever worked.
        """
        self._orders[order.order_id] = order
        if order.is_terminal:
            self._active.pop(order.order_id, None)
        else:
            self._active[order.order_id] = order

    def live(self, index: int) -> tuple[WorkingOrder, ...]:
        """Return every order eligible to be matched at a bar.

        Args:
            index: The bar being processed.

        Returns:
            The live orders in submission sequence - the ordering that makes a
            replay reproducible.
        """
        return tuple(order for order in self._active.values() if order.is_live(index))

    def outstanding(self) -> tuple[WorkingOrder, ...]:
        """Return every order that has not reached a terminal status.

        Returns:
            The orders, in submission sequence.
        """
        return tuple(self._active.values())

    def all_orders(self) -> tuple[WorkingOrder, ...]:
        """Return every order the book has held, in submission sequence."""
        return tuple(sorted(self._orders.values(), key=_by_sequence))

    def cancel(self, order_id: str, reason: RejectionReason) -> bool:
        """Cancel one order.

        Args:
            order_id: The order to cancel.
            reason: Why, recorded for the ledger.

        Returns:
            Whether anything was cancelled. ``False`` for an unknown or already
            terminal order, so a strategy cancelling twice is not an error.
        """
        order = self._orders.get(order_id)
        if order is None or order.is_terminal:
            return False
        status = OrderStatus.EXPIRED if reason is RejectionReason.EXPIRED else OrderStatus.CANCELLED
        self._orders[order_id] = order.closed(status)
        self._active.pop(order_id, None)
        self._cancelled_reasons[order_id] = reason
        return True

    def cancel_for_symbol(self, symbol: str, reason: RejectionReason) -> tuple[str, ...]:
        """Cancel every outstanding order in one instrument.

        Args:
            symbol: The instrument.
            reason: Why.

        Returns:
            The identifiers cancelled, in submission sequence.
        """
        cancelled = [
            order.order_id
            for order in self.outstanding()
            if order.symbol == symbol and self.cancel(order.order_id, reason)
        ]
        return tuple(cancelled)

    def cancellation_reason(self, order_id: str) -> RejectionReason | None:
        """Return why an order was cancelled, when it was.

        Args:
            order_id: The order.

        Returns:
            The reason, or ``None``.
        """
        return self._cancelled_reasons.get(order_id)

    def __iter__(self) -> Iterator[WorkingOrder]:
        """Iterate every order in submission sequence."""
        return iter(self.all_orders())

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"OrderBook(orders={len(self._orders)}, outstanding={len(self.outstanding())})"


def _by_sequence(order: WorkingOrder) -> int:
    """Return an order's submission sequence, the book's only sort key.

    Args:
        order: The order.

    Returns:
        Its sequence number.
    """
    return order.sequence


#: Quantities are floats, so "filled completely" cannot be an equality test: a
#: sequence of partial fills summing to 1.0 lands a few ulps below it, and an
#: order that is 0.9999999999 filled would rest forever.
_QUANTITY_EPSILON = 1e-9
