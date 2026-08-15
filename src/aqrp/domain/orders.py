"""Orders: intent, live state and outcome.

Three models rather than one, because an order is three different things at
three points in its life and conflating them loses information a research
platform needs:

:class:`OrderRequest`
    What the strategy *asked for*. Immutable, and the only thing a strategy
    produces. Kept separate so a recorded order stream can be re-costed under a
    different execution model without re-running the engine.
:class:`Order`
    What the venue is *working*. Carries status and fill progress.
:class:`OrderResult`
    What actually *happened*, including the costs. The difference between the
    request price and the result price is slippage, and a platform that cannot
    state that difference cannot tell whether a strategy is executable.

**On numeric types.** Prices and quantities are ``float`` throughout the domain
layer, matching :class:`~aqrp.domain.market_data.Bar` and the numeric stack that
consumes it. Monetary settlement - where accumulated float error would matter -
is quantised once, with :class:`~decimal.Decimal`, by the portfolio module. One
consistent representation with a single conversion point is safer than two
representations meeting in the middle of every calculation.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import ClassVar, Self

from aqrp.core.clock import ensure_utc
from aqrp.core.errors import ValidationError
from aqrp.core.identifiers import content_id
from aqrp.domain.base import DomainModel
from aqrp.domain.enums import OrderStatus, OrderType, Side, TimeInForce

__all__ = ["Order", "OrderRequest", "OrderResult"]


@dataclass(frozen=True, slots=True, kw_only=True)
class OrderRequest(DomainModel):
    """An instruction to trade, as issued by a strategy.

    Attributes:
        symbol: Instrument to trade.
        side: Direction.
        quantity: Size in contracts or lots. Always positive; direction is
            carried by ``side`` so that a negative quantity can never silently
            invert a trade.
        order_type: How the order should execute.
        limit_price: Required for limit and stop-limit orders.
        stop_price: Required for stop and stop-limit orders.
        time_in_force: How long the order remains live.
        created_at: When the strategy issued it, UTC.
        strategy_id: Which strategy issued it, for attribution.
        client_order_id: Caller-supplied identifier. Derived from the request's
            content when omitted, so an identical request always carries an
            identical id - which is what makes duplicate submission detectable.
        reduce_only: Whether the order may only reduce existing exposure.
        metadata: Free-form annotations; excluded from equality.

    Example:
        >>> from datetime import UTC, datetime
        >>> request = OrderRequest(
        ...     symbol="EURUSD",
        ...     side=Side.BUY,
        ...     quantity=1.0,
        ...     order_type=OrderType.LIMIT,
        ...     limit_price=1.0850,
        ...     created_at=datetime(2026, 8, 3, tzinfo=UTC),
        ... )
        >>> request.client_order_id.startswith("ord-")
        True
        >>> request.signed_quantity
        1.0
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    symbol: str
    side: Side
    quantity: float
    order_type: OrderType = OrderType.MARKET
    limit_price: float | None = None
    stop_price: float | None = None
    time_in_force: TimeInForce = TimeInForce.GTC
    created_at: datetime | None = None
    strategy_id: str = ""
    client_order_id: str = ""
    reduce_only: bool = False
    metadata: dict[str, str] = field(default_factory=dict, compare=False)

    def _normalise(self) -> None:
        """Canonicalise the symbol, the timestamp and the client identifier."""
        object.__setattr__(self, "symbol", self.symbol.strip().upper())
        if self.created_at is not None:
            object.__setattr__(self, "created_at", ensure_utc(self.created_at))
        if not self.client_order_id:
            object.__setattr__(self, "client_order_id", self._derive_client_id())

    def _validate(self) -> None:
        """Check size, prices and the order-type contract.

        Raises:
            ValidationError: If the quantity is not positive, a required price
                is missing, a price is not positive, or a price is supplied
                that the order type does not use. The last case is rejected
                rather than ignored because a limit price silently dropped from
                a market order is a strategy behaving differently from its
                author's intent.
        """
        if not self.symbol:
            message = "order symbol must not be empty"
            raise ValidationError(message, context={"side": str(self.side)})
        if self.quantity <= 0:
            message = "order quantity must be positive; direction is carried by the side"
            raise ValidationError(
                message, context={"symbol": self.symbol, "quantity": self.quantity}
            )

        if self.order_type.requires_limit_price and self.limit_price is None:
            message = "order type requires a limit price"
            raise ValidationError(
                message, context={"symbol": self.symbol, "order_type": str(self.order_type)}
            )
        if self.order_type.requires_stop_price and self.stop_price is None:
            message = "order type requires a stop price"
            raise ValidationError(
                message, context={"symbol": self.symbol, "order_type": str(self.order_type)}
            )
        if self.limit_price is not None and not self.order_type.requires_limit_price:
            message = "limit price supplied for an order type that does not use one"
            raise ValidationError(
                message, context={"symbol": self.symbol, "order_type": str(self.order_type)}
            )
        if self.stop_price is not None and not self.order_type.requires_stop_price:
            message = "stop price supplied for an order type that does not use one"
            raise ValidationError(
                message, context={"symbol": self.symbol, "order_type": str(self.order_type)}
            )

        for name, price in (("limit_price", self.limit_price), ("stop_price", self.stop_price)):
            if price is not None and price <= 0:
                message = "order price must be positive"
                raise ValidationError(
                    message, context={"symbol": self.symbol, "field": name, "price": price}
                )

    def _derive_client_id(self) -> str:
        """Derive a content-addressed client order identifier.

        Returns:
            An identifier stable across processes for an identical request.
        """
        return content_id(
            {
                "symbol": self.symbol,
                "side": str(self.side),
                "quantity": self.quantity,
                "order_type": str(self.order_type),
                "limit_price": self.limit_price,
                "stop_price": self.stop_price,
                "time_in_force": str(self.time_in_force),
                "created_at": self.created_at.isoformat() if self.created_at else None,
                "strategy_id": self.strategy_id,
            },
            prefix="ord",
        )

    @property
    def signed_quantity(self) -> float:
        """Return the quantity signed by side: positive long, negative short."""
        return self.quantity * self.side.sign

    @property
    def is_marketable(self) -> bool:
        """Return whether the order can execute immediately on submission."""
        return self.order_type is OrderType.MARKET


@dataclass(frozen=True, slots=True, kw_only=True)
class Order(DomainModel):
    """A submitted order and its progress at the venue.

    Attributes:
        order_id: Venue or simulator identifier.
        request: The instruction this order was submitted from.
        status: Where the order stands.
        filled_quantity: How much has traded so far.
        average_fill_price: Volume-weighted price of the fills so far.
        submitted_at: When the order reached the venue, UTC.
        updated_at: When the status last changed, UTC.
        venue_message: Free text from the venue, populated on a rejection.

    Example:
        >>> from datetime import UTC, datetime
        >>> request = OrderRequest(symbol="EURUSD", side=Side.BUY, quantity=2.0)
        >>> order = Order(
        ...     order_id="v-1",
        ...     request=request,
        ...     filled_quantity=0.5,
        ...     average_fill_price=1.085,
        ...     status=OrderStatus.PARTIALLY_FILLED,
        ... )
        >>> order.remaining_quantity
        1.5
        >>> order.fill_ratio
        0.25
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    order_id: str
    request: OrderRequest
    status: OrderStatus = OrderStatus.PENDING
    filled_quantity: float = 0.0
    average_fill_price: float | None = None
    submitted_at: datetime | None = None
    updated_at: datetime | None = None
    venue_message: str = ""

    def _normalise(self) -> None:
        """Convert both timestamps to UTC."""
        for name in ("submitted_at", "updated_at"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, ensure_utc(value))

    def _validate(self) -> None:
        """Check the fill state against the request and the status.

        Raises:
            ValidationError: If the order is over-filled, if a fill price is
                missing or non-positive while quantity has traded, or if the
                status contradicts the fill progress. A ``FILLED`` order that
                has not traded its full size is a simulator bug that would
                otherwise surface as an unexplained position mismatch.
        """
        if not self.order_id:
            message = "order identifier must not be empty"
            raise ValidationError(message, context={"symbol": self.request.symbol})
        if self.filled_quantity < 0:
            message = "filled quantity cannot be negative"
            raise ValidationError(
                message, context={"order_id": self.order_id, "filled": self.filled_quantity}
            )
        if self.filled_quantity > self.request.quantity:
            message = "order is filled beyond its requested quantity"
            raise ValidationError(
                message,
                context={
                    "order_id": self.order_id,
                    "filled": self.filled_quantity,
                    "requested": self.request.quantity,
                },
            )
        if self.filled_quantity > 0 and (
            self.average_fill_price is None or self.average_fill_price <= 0
        ):
            message = "a partially or fully filled order needs a positive average fill price"
            raise ValidationError(
                message,
                context={"order_id": self.order_id, "average_fill_price": self.average_fill_price},
            )
        if self.status is OrderStatus.FILLED and self.filled_quantity != self.request.quantity:
            message = "order is marked filled but has not traded its full quantity"
            raise ValidationError(
                message,
                context={
                    "order_id": self.order_id,
                    "filled": self.filled_quantity,
                    "requested": self.request.quantity,
                },
            )

    @property
    def symbol(self) -> str:
        """Return the instrument being traded."""
        return self.request.symbol

    @property
    def side(self) -> Side:
        """Return the order's direction."""
        return self.request.side

    @property
    def remaining_quantity(self) -> float:
        """Return the quantity still working."""
        return self.request.quantity - self.filled_quantity

    @property
    def fill_ratio(self) -> float:
        """Return the fraction filled, in ``[0, 1]``."""
        return self.filled_quantity / self.request.quantity

    @property
    def is_complete(self) -> bool:
        """Return whether the order will not trade again."""
        return self.status.is_terminal


@dataclass(frozen=True, slots=True, kw_only=True)
class OrderResult(DomainModel):
    """The settled outcome of an order, including its costs.

    Separating this from :class:`Order` is what makes execution analysis
    possible: the result records the requested price alongside the achieved
    one, so slippage is a measured quantity rather than an assumption.

    Attributes:
        order_id: The order this result settles.
        client_order_id: The requesting strategy's identifier.
        symbol: Instrument traded.
        side: Direction.
        status: Terminal status.
        requested_quantity: What was asked for.
        filled_quantity: What traded.
        average_price: Volume-weighted achieved price.
        reference_price: The price the request implied - the limit price, or
            the prevailing price for a market order. Slippage is measured
            against this.
        commission: Commission paid, in quote currency.
        slippage: Signed cost of the difference between reference and achieved
            price, in quote currency. Positive means the fill was worse than
            the reference.
        submitted_at: When the order was sent, UTC.
        completed_at: When it reached its terminal status, UTC.
        rejection_reason: Why the venue refused it, when it did.

    Example:
        >>> result = OrderResult(
        ...     order_id="v-1",
        ...     symbol="EURUSD",
        ...     side=Side.BUY,
        ...     status=OrderStatus.FILLED,
        ...     requested_quantity=1.0,
        ...     filled_quantity=1.0,
        ...     average_price=1.0852,
        ...     reference_price=1.0850,
        ...     commission=2.5,
        ... )
        >>> round(result.slippage_per_unit, 4)
        0.0002
        >>> result.is_complete_fill
        True
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    order_id: str
    symbol: str
    side: Side
    status: OrderStatus
    requested_quantity: float
    filled_quantity: float = 0.0
    average_price: float | None = None
    reference_price: float | None = None
    commission: float = 0.0
    slippage: float = 0.0
    client_order_id: str = ""
    submitted_at: datetime | None = None
    completed_at: datetime | None = None
    rejection_reason: str = ""

    def _normalise(self) -> None:
        """Canonicalise the symbol and convert timestamps to UTC."""
        object.__setattr__(self, "symbol", self.symbol.strip().upper())
        for name in ("submitted_at", "completed_at"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, ensure_utc(value))

    def _validate(self) -> None:
        """Check quantities, costs and the status contract.

        Raises:
            ValidationError: If quantities are inconsistent, commission is
                negative, or a rejected result carries no reason. An
                unexplained rejection in a research archive is
                indistinguishable from a lost result.
        """
        if self.requested_quantity <= 0:
            message = "requested quantity must be positive"
            raise ValidationError(
                message, context={"order_id": self.order_id, "quantity": self.requested_quantity}
            )
        if not 0 <= self.filled_quantity <= self.requested_quantity:
            message = "filled quantity is outside the requested quantity"
            raise ValidationError(
                message,
                context={
                    "order_id": self.order_id,
                    "filled": self.filled_quantity,
                    "requested": self.requested_quantity,
                },
            )
        if self.commission < 0:
            message = "commission cannot be negative"
            raise ValidationError(
                message, context={"order_id": self.order_id, "commission": self.commission}
            )
        if self.filled_quantity > 0 and (self.average_price is None or self.average_price <= 0):
            message = "a filled result needs a positive average price"
            raise ValidationError(
                message, context={"order_id": self.order_id, "average_price": self.average_price}
            )
        if self.status is OrderStatus.REJECTED and not self.rejection_reason:
            message = "a rejected order result must record why"
            raise ValidationError(message, context={"order_id": self.order_id})
        if not self.status.is_terminal:
            message = "an order result records a terminal status only"
            raise ValidationError(
                message, context={"order_id": self.order_id, "status": str(self.status)}
            )

    @property
    def is_complete_fill(self) -> bool:
        """Return whether the whole requested quantity traded."""
        return self.filled_quantity == self.requested_quantity

    @property
    def notional(self) -> float:
        """Return the traded value in quote currency, before costs."""
        if self.average_price is None:
            return 0.0
        return self.average_price * self.filled_quantity

    @property
    def total_cost(self) -> float:
        """Return commission plus slippage - the full friction of this order."""
        return self.commission + self.slippage

    @property
    def slippage_per_unit(self) -> float:
        """Return the per-unit price difference from the reference.

        Returns:
            Signed price difference, positive when the fill was worse than the
            reference. ``0.0`` when either price is unknown, which is the
            honest reading: an unmeasurable slippage is not a zero one, and the
            caller can distinguish the two by checking ``reference_price``.
        """
        if self.average_price is None or self.reference_price is None:
            return 0.0
        return (self.average_price - self.reference_price) * self.side.sign

    @classmethod
    def rejected(cls, order_id: str, symbol: str, side: Side, quantity: float, reason: str) -> Self:
        """Build a rejection result.

        Args:
            order_id: The order that was refused.
            symbol: Instrument.
            side: Direction.
            quantity: Requested quantity.
            reason: Why the venue or a risk check refused it.

        Returns:
            A terminal, zero-fill result carrying the reason.
        """
        return cls(
            order_id=order_id,
            symbol=symbol,
            side=side,
            status=OrderStatus.REJECTED,
            requested_quantity=quantity,
            rejection_reason=reason,
        )
