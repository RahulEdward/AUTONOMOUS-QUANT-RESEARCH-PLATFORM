"""Matching an order against a bar.

This module answers one question and answers it the same way every time: given a
working order and one OHLC bar, did the order's own terms get met, and at what
price. Costs are not applied here - the engine applies them from the cost model
- so an order stream recorded under one set of assumptions can be re-costed
under another without re-running the loop.

Three rules decide almost every fill, and each one is a place where a naive
engine flatters a strategy:

**A market order fills at the next bar's open.** The strategy read the close of
the bar it was called on, so filling inside that bar would be look-ahead. Under
:attr:`~aqrp.engine.enums.FillTiming.SAME_BAR_CLOSE` the order fills at that
bar's close instead, which is legitimate only for an order genuinely routed
before an auction, and the run's manifest records that it was used.

**A gap fills at the open, not at the level.** If a bar opens beyond a stop, the
stop became a market order at the open and that is where it trades - worse than
the level, usually much worse. If a bar opens beyond a limit, the limit fills at
the open, which is *better* than the level, because a limit order is a promise
about the worst price, not the exact one. An engine that fills every triggered
stop exactly at the stop price has silently removed gap risk, which is where a
large part of real trading loss lives.

**A bar that reaches two levels is ambiguous, and the ambiguity is resolved by a
stated policy.** :func:`resolve_intrabar` is where that happens, and it is the
single most consequential function in the package: a resolution that quietly
prefers the profitable level turns every ambiguous bar into a win.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.domain.enums import OrderType, Side
from aqrp.engine.enums import IntrabarPolicy, RejectionReason
from aqrp.engine.errors import IntrabarAmbiguityError
from aqrp.engine.specs import MatchResult

if TYPE_CHECKING:
    from aqrp.engine.orders import WorkingOrder
    from aqrp.engine.specs import BarSnapshot, ExecutionContext

__all__ = ["ImmediateExecutionModel", "resolve_intrabar", "touch_price"]


def touch_price(  # noqa: PLR0911 - one return per (stop|limit) x (side) x (gapped|touched)
    bar: BarSnapshot, level: float, *, side: Side, is_stop: bool
) -> float | None:
    """Return the price at which a resting level would trade on a bar.

    This is the gap rule, written once. Every stop, limit, protective stop and
    protective target in the engine goes through it, so a venue's behaviour on a
    gap is defined in one place rather than re-derived at four call sites with
    three different sign errors.

    Args:
        bar: The bar to match against.
        level: The order's stop or limit price.
        side: The direction the order would trade in.
        is_stop: Whether the level is a stop - triggered by the price reaching
            it from the *other* side, and becoming a market order - or a limit,
            which trades at its price or better.

    Returns:
        The fill price, or ``None`` when the bar never reached the level.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.engine.specs import BarSnapshot
        >>> bar = BarSnapshot(
        ...     symbol="X",
        ...     index=0,
        ...     timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        ...     open=100.0,
        ...     high=105.0,
        ...     low=95.0,
        ...     close=104.0,
        ...     volume=1.0,
        ... )
        >>> touch_price(bar, 96.0, side=Side.SELL, is_stop=True)
        96.0
        >>> gapped = BarSnapshot(
        ...     symbol="X",
        ...     index=1,
        ...     timestamp=datetime(2026, 1, 2, tzinfo=UTC),
        ...     open=90.0,
        ...     high=92.0,
        ...     low=88.0,
        ...     close=91.0,
        ...     volume=1.0,
        ... )
        >>> touch_price(gapped, 96.0, side=Side.SELL, is_stop=True)
        90.0
    """
    if not math.isfinite(level):
        return None

    if is_stop:
        # A sell stop triggers when the price falls to it; a buy stop when it
        # rises to it. Either way it becomes a market order at the trigger, so
        # a bar that opened through the level fills at the open.
        if side is Side.SELL:
            if bar.open <= level:
                return bar.open
            return level if bar.low <= level else None
        if bar.open >= level:
            return bar.open
        return level if bar.high >= level else None

    # A limit trades at its price or better. A bar that opened through it fills
    # at the open, which is the better price.
    if side is Side.BUY:
        if bar.open <= level:
            return bar.open
        return level if bar.low <= level else None
    if bar.open >= level:
        return bar.open
    return level if bar.high >= level else None


def resolve_intrabar(
    bar: BarSnapshot,
    *,
    stop_price: float,
    target_price: float,
    side: Side,
    policy: IntrabarPolicy,
) -> tuple[bool, str]:
    """Decide which of a stop and a target a bar hit first.

    Called only when the bar reached *both*. An OHLC bar records four prices and
    no path, so the question has no answer in the data; what it has is a policy,
    and the policy is recorded on the result.

    Args:
        bar: The bar that reached both levels.
        stop_price: The protective stop.
        target_price: The profit target.
        side: The direction of the position being protected.
        policy: How to resolve it.

    Returns:
        ``(stop_first, explanation)``. The explanation goes into the trade's
        ledger entry so a reader can see that the bar was ambiguous and which
        rule decided it.

    Raises:
        IntrabarAmbiguityError: Under
            :attr:`~aqrp.engine.enums.IntrabarPolicy.REJECT`, which exists for
            studies where an ambiguous bar invalidates the result rather than
            costing it a few points.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.engine.specs import BarSnapshot
        >>> bar = BarSnapshot(
        ...     symbol="X",
        ...     index=0,
        ...     timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        ...     open=100.0,
        ...     high=110.0,
        ...     low=90.0,
        ...     close=105.0,
        ...     volume=1.0,
        ... )
        >>> resolve_intrabar(
        ...     bar,
        ...     stop_price=95.0,
        ...     target_price=108.0,
        ...     side=Side.BUY,
        ...     policy=IntrabarPolicy.WORST_CASE,
        ... )[0]
        True
        >>> resolve_intrabar(
        ...     bar,
        ...     stop_price=95.0,
        ...     target_price=108.0,
        ...     side=Side.BUY,
        ...     policy=IntrabarPolicy.BAR_DIRECTION,
        ... )
        (True, 'up bar assumed to travel open -> low -> high -> close')
    """
    if policy is IntrabarPolicy.REJECT:
        message = "bar reached both the stop and the target and the policy refuses to guess"
        raise IntrabarAmbiguityError(
            message,
            context={
                "symbol": bar.symbol,
                "index": bar.index,
                "timestamp": bar.timestamp.isoformat(),
                "open": bar.open,
                "high": bar.high,
                "low": bar.low,
                "close": bar.close,
                "stop_price": stop_price,
                "target_price": target_price,
                "side": str(side),
            },
        )
    if policy is IntrabarPolicy.WORST_CASE:
        return True, "ambiguous bar resolved against the position (worst case)"
    if policy is IntrabarPolicy.BEST_CASE:
        return False, "ambiguous bar resolved in favour of the position (best case)"

    # BAR_DIRECTION: assume an up bar dipped before it rallied, and a down bar
    # rallied before it fell. For a long position the stop is below and the
    # target above, so an up bar hits the stop first; for a short the levels are
    # inverted and so is the conclusion.
    if bar.is_up_bar:
        return side is Side.BUY, "up bar assumed to travel open -> low -> high -> close"
    return side is Side.SELL, "down bar assumed to travel open -> high -> low -> close"


@dataclass(frozen=True, slots=True)
class ImmediateExecutionModel:
    """Fills whatever the bar's range allows, in full, with no latency.

    The engine's reference execution model, and the one every test fixture uses
    because its behaviour can be worked out on paper.

    What it models: order type semantics, the gap rule, activation timing, and
    an optional refusal to trade a bar with no volume. What it deliberately does
    *not* model: latency, queue position, partial fills driven by available
    liquidity, and venue rejections. Those are Module 014's, they implement this
    same protocol, and a study that needs them should wait for that module
    rather than have this one grow toward it.

    Attributes:
        require_volume: Refuse to fill against a bar reporting zero volume. Off
            by default because many venues - most FX feeds among them - report
            no volume at all, and defaulting it on would silently disable those
            backtests entirely.
        max_participation: Cap a fill at this fraction of the bar's volume,
            ``None`` for no cap. A crude liquidity model: crude enough to be
            honest about being crude, and far better than assuming a hundred-lot
            order fills instantly in a bar that traded three.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.domain.orders import OrderRequest
        >>> from aqrp.engine.orders import WorkingOrder
        >>> from aqrp.engine.specs import BarSnapshot, ExecutionContext, TradingSpec
        >>> bar = BarSnapshot(
        ...     symbol="EURUSD",
        ...     index=1,
        ...     timestamp=datetime(2026, 1, 2, tzinfo=UTC),
        ...     open=1.10,
        ...     high=1.12,
        ...     low=1.09,
        ...     close=1.11,
        ...     volume=100.0,
        ... )
        >>> order = WorkingOrder(
        ...     order_id="sim-1",
        ...     sequence=1,
        ...     request=OrderRequest(symbol="EURUSD", side=Side.BUY, quantity=1.0),
        ...     submitted_index=0,
        ...     activation_index=1,
        ... )
        >>> context = ExecutionContext(
        ...     bar=bar,
        ...     spec=TradingSpec.forex("EURUSD"),
        ...     is_first_bar=True,
        ... )
        >>> result = ImmediateExecutionModel().match(order, context)
        >>> result.quantity, result.reference_price
        (1.0, 1.1)
    """

    require_volume: bool = False
    max_participation: float | None = None

    @property
    def name(self) -> str:
        """Return the model's short identifier."""
        return "immediate"

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity and parameters."""
        return {
            "execution": self.name,
            "require_volume": self.require_volume,
            "max_participation": self.max_participation,
        }

    def match(self, order: WorkingOrder, context: ExecutionContext) -> MatchResult:
        """Match one order against one bar.

        Args:
            order: The working order.
            context: The bar and the policies in force.

        Returns:
            What traded and at what reference price, why the order was refused,
            or an empty result meaning it is still working.
        """
        bar = context.bar
        if not bar.is_tradeable:
            return MatchResult.refused(
                RejectionReason.UNTRADEABLE_BAR, "bar carries a non-finite or inverted price"
            )
        if self.require_volume and bar.volume <= 0:
            return MatchResult.refused(RejectionReason.UNTRADEABLE_BAR, "bar reports no volume")

        price = self._reference_price(order, context)
        if price is None:
            return MatchResult.no_fill()

        quantity = self._fillable(order, context)
        if quantity <= 0:
            return MatchResult.no_fill()
        return MatchResult.fill(quantity, price, note=self._note(order, context, price))

    def _reference_price(  # noqa: PLR0911 - one return per order type and outcome
        self, order: WorkingOrder, context: ExecutionContext
    ) -> float | None:
        """Return the price the order's terms imply on this bar.

        Args:
            order: The working order.
            context: The bar and the policies.

        Returns:
            The price, or ``None`` when the bar did not meet the order's terms.
        """
        bar = context.bar
        side = order.side

        if order.order_type is OrderType.MARKET:
            # A market order executes on the bar it becomes live on and nowhere
            # else. Same-bar timing means the strategy's own bar, at its close;
            # otherwise the next bar, at its open.
            if not context.is_first_bar:
                return None
            if context.permits_same_bar and order.activation_index == order.submitted_index:
                return bar.close
            return bar.open

        if order.order_type is OrderType.LIMIT:
            return touch_price(
                bar, _require_price(order.request.limit_price), side=side, is_stop=False
            )

        if order.order_type is OrderType.STOP:
            return touch_price(
                bar, _require_price(order.request.stop_price), side=side, is_stop=True
            )

        # STOP_LIMIT: the stop must trigger, and only then does the limit apply.
        # Both are tested against the same bar, which is the standard
        # simplification: with no path inside the bar there is no way to know
        # whether the limit was reachable after the trigger, and assuming it was
        # is the optimistic reading. The limit price is therefore required to
        # have been touched too.
        triggered = touch_price(
            bar, _require_price(order.request.stop_price), side=side, is_stop=True
        )
        if triggered is None:
            return None
        return touch_price(bar, _require_price(order.request.limit_price), side=side, is_stop=False)

    def _fillable(self, order: WorkingOrder, context: ExecutionContext) -> float:
        """Return how much of the order this bar can absorb.

        Args:
            order: The working order.
            context: The bar and the policies.

        Returns:
            The quantity, capped by participation when a cap is configured.
        """
        wanted = order.remaining_quantity
        if self.max_participation is None:
            return wanted
        available = context.bar.volume * self.max_participation
        return max(0.0, min(wanted, available))

    def _note(self, order: WorkingOrder, context: ExecutionContext, price: float) -> str:
        """Return a ledger note explaining an unusual fill.

        Args:
            order: The working order.
            context: The bar and the policies.
            price: The reference price decided on.

        Returns:
            A short explanation, or an empty string for an ordinary fill.
        """
        if order.order_type is OrderType.MARKET:
            if context.permits_same_bar and order.activation_index == order.submitted_index:
                return "same-bar close fill (look-ahead permitted by request)"
            return ""
        level = (
            order.request.stop_price
            if order.order_type in {OrderType.STOP, OrderType.STOP_LIMIT}
            else order.request.limit_price
        )
        if level is not None and price != level:
            direction = "through" if _is_worse(price, level, order.side) else "past"
            return f"gapped {direction} the level: filled at {price:g}, level was {level:g}"
        return ""


def _require_price(value: float | None) -> float:
    """Return a price the order type guarantees is present.

    Args:
        value: The limit or stop price.

    Returns:
        The price. :class:`~aqrp.domain.orders.OrderRequest` validates that the
        price an order type needs is supplied, so ``None`` here would be a
        broken invariant rather than a user error - and ``nan`` propagates to
        :func:`touch_price`, which refuses it.
    """
    return math.nan if value is None else value


def _is_worse(price: float, level: float, side: Side) -> bool:
    """Return whether a fill price is worse than the level for the side.

    Args:
        price: The achieved price.
        level: The order's level.
        side: The direction traded.

    Returns:
        Whether the fill was adverse.
    """
    return (price - level) * side.sign > 0
