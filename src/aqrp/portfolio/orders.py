"""An order the portfolio has been asked to allow, and what it would do.

The portfolio never sees a strategy. It sees a :class:`ProposedOrder` - an
instrument, a side, a size, a price and, where the caller declared them, the
protective levels - and answers one question about it: may this proceed, given
what is already held and the limits in force.

**Classification comes before evaluation.** Whether an order increases,
reduces or leaves risk unchanged decides which limits apply at all, and it
decides whether a halted portfolio still lets the order through. Getting it
wrong in the safe-looking direction - treating a reversal as a reduction - is
how a circuit breaker lets an account double down while it is halted.

**A reversal is risk-increasing.** An order larger than the opposing position
closes it *and* opens exposure the other way, and the portfolio ends the
transaction with a position it did not have. Classifying it by its first half
would let a halted portfolio flip from long to short, which is not what "stop
increasing risk" means to anyone who wrote the limit.

**Stop-based risk is measured, or reported unmeasurable.** An order with a stop
risks a computable amount; an order without one risks an unbounded amount, and
:meth:`ProposedOrder.stop_risk` returns ``None`` for it rather than zero. Zero is
the number that makes a book of unprotected positions look risk-free.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

from aqrp.portfolio.enums import OrderDirection
from aqrp.portfolio.errors import PortfolioIntegrityError

if TYPE_CHECKING:
    from datetime import datetime

    from aqrp.domain.enums import Side
    from aqrp.engine.specs import TradingSpec

__all__ = ["ProposedOrder", "classify_direction"]

#: Sizes below this are treated as nothing, matching Module 013's flat epsilon,
#: so a reduction that lands a few ulps short of the position it closes is not
#: classified as a reversal.
_QUANTITY_EPSILON = 1e-9


def classify_direction(*, signed_quantity: float, current_quantity: float) -> OrderDirection:
    """Return what an order does to the exposure already held.

    Args:
        signed_quantity: The order's size, signed by side.
        current_quantity: The signed size already held in the instrument.

    Returns:
        The classification. A zero-size order is neutral; an order in a flat
        instrument, or on the side already held, increases; an order against the
        held side reduces only while it does not exceed it, and increases once
        it does - because past that point the portfolio ends up with exposure in
        the other direction.

    Example:
        >>> classify_direction(signed_quantity=1.0, current_quantity=0.0)
        <OrderDirection.INCREASING: 'increasing'>
        >>> classify_direction(signed_quantity=-1.0, current_quantity=3.0)
        <OrderDirection.REDUCING: 'reducing'>
        >>> classify_direction(signed_quantity=-4.0, current_quantity=3.0)
        <OrderDirection.INCREASING: 'increasing'>
        >>> classify_direction(signed_quantity=0.0, current_quantity=3.0)
        <OrderDirection.NEUTRAL: 'neutral'>
    """
    if abs(signed_quantity) <= _QUANTITY_EPSILON:
        return OrderDirection.NEUTRAL
    if abs(current_quantity) <= _QUANTITY_EPSILON:
        return OrderDirection.INCREASING
    if (signed_quantity > 0) == (current_quantity > 0):
        return OrderDirection.INCREASING
    if abs(signed_quantity) <= abs(current_quantity) + _QUANTITY_EPSILON:
        return OrderDirection.REDUCING
    return OrderDirection.INCREASING


@dataclass(frozen=True, slots=True, kw_only=True)
class ProposedOrder:
    """What the portfolio is being asked to allow.

    Attributes:
        order_id: The caller's identifier, recorded on the decision so the
            refusal can be matched back to the order that caused it.
        symbol: The instrument.
        side: The direction.
        quantity: The size, unsigned.
        price: The price it would trade at.
        spec: The instrument's trading terms.
        timestamp: When it was proposed, UTC. Every figure the decision is made
            against is read as of this instant and never later.
        stop_loss: The protective level, when the caller declared one.
        take_profit: The target, when the caller declared one.
        reduce_only: Whether the caller has declared it may only reduce.
        estimated_cost: What the order is expected to cost in commission and
            fees, in the account currency. Subtracted from projected equity.
            ``0.0`` by default and *documented as an omission* rather than an
            assumption: a portfolio that ignored costs would approve an order
            that leaves it fractionally past a limit, and the fraction is the
            commission.
        purpose: Free text for the audit record - ``entry``, ``exit``,
            ``protective``, ``liquidation``.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.domain.enums import Side
        >>> from aqrp.engine.specs import TradingSpec
        >>> order = ProposedOrder(
        ...     order_id="o1",
        ...     symbol="ES",
        ...     side=Side.BUY,
        ...     quantity=2.0,
        ...     price=5000.0,
        ...     spec=TradingSpec.futures("ES", tick_size=0.25, contract_size=50.0),
        ...     timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        ...     stop_loss=4980.0,
        ... )
        >>> order.notional
        500000.0
        >>> order.stop_risk()
        2000.0
        >>> order.signed_quantity
        2.0
    """

    order_id: str
    symbol: str
    side: Side
    quantity: float
    price: float
    spec: TradingSpec
    timestamp: datetime
    stop_loss: float | None = None
    take_profit: float | None = None
    reduce_only: bool = False
    estimated_cost: float = 0.0
    purpose: str = "entry"

    def __post_init__(self) -> None:
        """Validate the proposal.

        Raises:
            PortfolioIntegrityError: If the size is negative or not finite, the
                price is not positive and finite, or the estimated cost is
                negative. A zero size is permitted and classifies as neutral -
                a sizer that declined is a decision the audit trail should
                record, not an error.
        """
        if not math.isfinite(self.quantity) or self.quantity < 0:
            message = "a proposed order's quantity must be a non-negative, finite number"
            raise PortfolioIntegrityError(
                message, context={"order_id": self.order_id, "quantity": repr(self.quantity)}
            )
        if not math.isfinite(self.price) or self.price <= 0:
            message = "a proposed order's price must be a positive, finite number"
            raise PortfolioIntegrityError(
                message, context={"order_id": self.order_id, "price": repr(self.price)}
            )
        if not math.isfinite(self.estimated_cost) or self.estimated_cost < 0:
            message = "a proposed order's estimated cost must be a non-negative, finite number"
            raise PortfolioIntegrityError(
                message,
                context={"order_id": self.order_id, "estimated_cost": repr(self.estimated_cost)},
            )

    @property
    def signed_quantity(self) -> float:
        """Return the size signed by side."""
        return self.quantity * self.side.sign

    @property
    def notional(self) -> float:
        """Return what the order is worth at its price, unsigned."""
        return self.spec.notional(self.price, self.quantity)

    @property
    def currency(self) -> str:
        """Return the currency the order's profit would accrue in."""
        return self.spec.instrument.quote_currency

    def margin(self, model_initial: float | None = None) -> float:
        """Return what the order would tie up.

        Args:
            model_initial: A requirement already computed by a margin model.
                Passed through unchanged when supplied, so the portfolio's model
                is authoritative and this method never becomes a second one.

        Returns:
            The requirement, from the instrument's terms when no model figure
            was supplied.
        """
        if model_initial is not None:
            return model_initial
        return self.spec.margin_required(self.quantity, self.price)

    def stop_risk(self) -> float | None:
        """Return what reaching the stop would cost, in the quote currency.

        Returns:
            The loss from the order's price to its stop, or ``None`` when no
            usable stop was declared - which is the honest answer for an order
            whose loss is unbounded. A stop on the wrong side of the price is
            also ``None``: it is not a stop, and treating it as one would report
            a *profit* as the risk.

        Example:
            >>> from datetime import UTC, datetime
            >>> from aqrp.domain.enums import Side
            >>> from aqrp.engine.specs import TradingSpec
            >>> spec = TradingSpec.futures("ES", tick_size=0.25, contract_size=50.0)
            >>> unprotected = ProposedOrder(
            ...     order_id="o1",
            ...     symbol="ES",
            ...     side=Side.BUY,
            ...     quantity=2.0,
            ...     price=5000.0,
            ...     spec=spec,
            ...     timestamp=datetime(2026, 1, 1, tzinfo=UTC),
            ... )
            >>> unprotected.stop_risk() is None
            True
        """
        if self.stop_loss is None or not math.isfinite(self.stop_loss):
            return None
        distance = (self.price - self.stop_loss) * self.side.sign
        if distance <= 0:
            return None
        return distance * self.quantity * self.spec.contract_size

    def direction(self, current_quantity: float) -> OrderDirection:
        """Return what this order does to the exposure already held.

        Args:
            current_quantity: The signed size held in this instrument.

        Returns:
            The classification.
        """
        return classify_direction(
            signed_quantity=self.signed_quantity, current_quantity=current_quantity
        )

    def to_dict(self) -> dict[str, object]:
        """Return the proposal as a JSON-serialisable mapping, for the record."""
        return {
            "order_id": self.order_id,
            "symbol": self.symbol,
            "side": str(self.side),
            "quantity": self.quantity,
            "price": self.price,
            "notional": self.notional,
            "timestamp": self.timestamp.isoformat(),
            "stop_loss": self.stop_loss,
            "take_profit": self.take_profit,
            "reduce_only": self.reduce_only,
            "estimated_cost": self.estimated_cost,
            "purpose": self.purpose,
            "currency": self.currency,
        }
