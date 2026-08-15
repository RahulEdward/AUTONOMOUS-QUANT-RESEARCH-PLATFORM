"""Matching an order against a bar, with liquidity, latency and time in force.

One execution model, composed of four single-responsibility parts rather than
grown into a class that does everything:

* a **liquidity** model, which says how much of the order the bar can absorb;
* a **latency** model, which says how many bars pass before it may trade;
* a set of **time-in-force rules**, which say what happens to what is left;
* a **gap policy**, which says where a stop fills when the bar opened past it.

Swap any one and the others are unchanged. That is the whole reason the module
is shaped this way: a study comparing two liquidity assumptions should be able
to change one object and know that nothing else moved.

**It reproduces Module 013 exactly under its defaults.** With unlimited
liquidity, zero latency, the default remainder policies and the conservative gap
policy, :class:`ReferenceExecutionModel` produces the same
:class:`~aqrp.engine.specs.MatchResult` as
:class:`~aqrp.engine.execution.ImmediateExecutionModel` for every order and bar -
asserted by test rather than claimed. That equivalence is what makes this a
drop-in replacement rather than a second, competing set of fill rules, and it is
why the module reuses Module 013's :func:`~aqrp.engine.execution.touch_price`
instead of re-deriving the gap arithmetic. There is one place in the platform
where a resting level meets a bar, and this is not a second one.

**Costs are not applied here.** The model answers *whether the order's own terms
were met by this bar, and for how much*. Spread, slippage, impact, commission
and fees are the cost model's, applied by the engine - which is what allows a
recorded order stream to be re-costed under different assumptions without
re-running the loop, and what stops two execution models from disagreeing about
what a commission is.

**The context stays closed.** The model reads the bar, the instrument's terms
and the policies in force, and nothing else. It cannot reach the replay, the
dataset, the portfolio or a later bar. Every field it uses is one
:class:`~aqrp.engine.specs.ExecutionContext` already exposed; Module 014 asked
for no new access and got none.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.domain.enums import OrderType
from aqrp.engine.enums import RejectionReason
from aqrp.engine.execution import touch_price
from aqrp.engine.specs import MatchResult
from aqrp.execution.enums import ExecutionReason, GapPolicy, RemainderPolicy
from aqrp.execution.identity import fingerprint_of
from aqrp.execution.latency import ZeroLatency
from aqrp.execution.liquidity import UnlimitedLiquidity
from aqrp.execution.timeinforce import TimeInForceRules

if TYPE_CHECKING:
    from aqrp.engine.orders import WorkingOrder
    from aqrp.engine.specs import ExecutionContext
    from aqrp.execution.protocols import LatencyModel, LiquidityModel

__all__ = ["ReferenceExecutionModel"]

#: Quantities are floats, so "the bar absorbed all of it" cannot be an equality
#: test. Matches Module 013's order-book tolerance for the same reason: a
#: capacity that lands a few ulps below the remaining quantity must count as
#: filling it, or a fill-or-kill order would be killed by rounding.
_QUANTITY_EPSILON = 1e-9


@dataclass(frozen=True, slots=True, kw_only=True)
class ReferenceExecutionModel:
    """The composed execution model: liquidity, latency, time in force, gaps.

    Attributes:
        liquidity: How much of an order one bar can absorb.
        latency: How many whole bars pass before an order may trade.
        time_in_force: What happens to an unfilled remainder.
        gap_policy: Where a stop fills when the bar opened beyond it.
        name_suffix: Appended to the model's name, so two configurations of it
            are distinguishable in a manifest at a glance. The fingerprint
            already distinguishes them; this is for the reader.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.domain.enums import Side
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
        >>> context = ExecutionContext(bar=bar, spec=TradingSpec.forex("EURUSD"), is_first_bar=True)
        >>> result = ReferenceExecutionModel().match(order, context)
        >>> result.quantity, result.reference_price
        (1.0, 1.1)
        >>> result.note
        'market_open'
    """

    liquidity: LiquidityModel = field(default_factory=UnlimitedLiquidity)
    latency: LatencyModel = field(default_factory=ZeroLatency)
    time_in_force: TimeInForceRules = field(default_factory=TimeInForceRules)
    gap_policy: GapPolicy = GapPolicy.OPEN
    name_suffix: str = ""

    @property
    def name(self) -> str:
        """Return the model's short identifier, recorded in the run manifest."""
        return f"reference-{self.name_suffix}" if self.name_suffix else "reference"

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity and every component's parameters.

        Returns:
            A JSON-serialisable mapping. Two runs whose execution fingerprints
            differ are not comparable, so every component that can change a fill
            appears here - including the gap policy, which is the one setting in
            this package that can make a result an upper bound.
        """
        return {
            "execution": self.name,
            "gap_policy": str(self.gap_policy),
            "conservative_gaps": self.gap_policy.is_conservative,
            **fingerprint_of(self.liquidity, "liquidity"),
            **fingerprint_of(self.latency, "latency"),
            **self.time_in_force.fingerprint(),
        }

    def match(self, order: WorkingOrder, context: ExecutionContext) -> MatchResult:
        """Match one order against one bar.

        Args:
            order: The working order.
            context: The bar, the instrument's terms and the policies in force.

        Returns:
            What traded and at what reference price, why the order was refused,
            or an empty result meaning it is still working.

        The steps are ordered so that a refusal always beats a fill. An order
        that both could have filled and should have been cancelled is cancelled:
        the alternative lets an expired immediate-or-cancel trade on the strength
        of arriving first.
        """
        bar = context.bar
        if not bar.is_tradeable:
            return MatchResult.refused(
                RejectionReason.UNTRADEABLE_BAR, "bar carries a non-finite or inverted price"
            )

        policy = self.time_in_force.policy_for(order.time_in_force)
        settled = self._settle_remainder(order, policy)
        if settled is not None:
            return settled

        if bar.index < order.activation_index + self.latency.bars_delayed(
            order=order, context=context
        ):
            return MatchResult.no_fill()

        priced = self._reference_price(order, context)
        if priced is None:
            return MatchResult.no_fill()
        price, reason = priced

        return self._fill(order, context, price=price, reason=reason, policy=policy)

    def _settle_remainder(self, order: WorkingOrder, policy: RemainderPolicy) -> MatchResult | None:
        """Refuse an order whose remainder its time in force has already killed.

        Args:
            order: The working order.
            policy: The remainder policy in force for it.

        Returns:
            The refusal, or ``None`` when the order may still trade.

        Module 013 expires an immediate-or-cancel order one bar after it becomes
        live, which handles the ordinary case. This handles the one it cannot:
        under same-bar fill timing the engine matches twice at the same index,
        and a remainder cancelled by the first pass would be offered the second.
        A cancelled remainder never fills, and this is where that is true rather
        than merely intended.
        """
        if order.filled_quantity <= 0:
            return None
        if policy is RemainderPolicy.CANCEL:
            return MatchResult.refused(
                RejectionReason.EXPIRED,
                "immediate-or-cancel: the unfilled remainder is cancelled",
            )
        if policy is RemainderPolicy.REJECT_PARTIAL:  # pragma: no cover - unreachable by design
            # A fill-or-kill order is refused before it can fill partly, so it
            # cannot reach this branch. Kept because the alternative is an
            # `elif` chain that silently rests a remainder if that ever changes.
            return MatchResult.refused(
                RejectionReason.INSUFFICIENT_LIQUIDITY,
                "fill-or-kill: no partial fill is permitted",
            )
        return None

    def _reference_price(
        self, order: WorkingOrder, context: ExecutionContext
    ) -> tuple[float, ExecutionReason] | None:
        """Return the price this order's terms imply on this bar, and why.

        Args:
            order: The working order.
            context: The bar and the policies.

        Returns:
            ``(price, reason)``, or ``None`` when the bar did not meet the
            order's terms.
        """
        if order.order_type is OrderType.MARKET:
            return self._market_price(order, context)
        if order.order_type is OrderType.LIMIT:
            return self._limit_price(order, context, order.request.limit_price)
        if order.order_type is OrderType.STOP:
            return self._stop_price(order, context)
        return self._stop_limit_price(order, context)

    def _market_price(
        self, order: WorkingOrder, context: ExecutionContext
    ) -> tuple[float, ExecutionReason]:
        """Return where a market order trades on this bar.

        Args:
            order: The working order.
            context: The bar and the policies.

        Returns:
            The bar's open, or its close under same-bar timing.

        A market order that could not be filled in full - because a liquidity
        model capped it - continues at the *next* bar's open, and the one after
        that, until it is filled or its time in force ends it. Module 013's
        reference model returns nothing on any bar but the first, which leaves
        such a remainder resting forever; that difference is unreachable without
        a liquidity cap, which Module 013 has no general way to configure.
        """
        same_bar = (
            context.permits_same_bar
            and order.activation_index == order.submitted_index
            and context.bar.index == order.activation_index
        )
        if same_bar:
            return context.bar.close, ExecutionReason.SAME_BAR_CLOSE
        return context.bar.open, ExecutionReason.MARKET_OPEN

    def _limit_price(
        self, order: WorkingOrder, context: ExecutionContext, level: float | None
    ) -> tuple[float, ExecutionReason] | None:
        """Return where a limit trades on this bar.

        Args:
            order: The working order.
            context: The bar and the policies.
            level: The limit price.

        Returns:
            ``(price, reason)``, or ``None`` when the bar never reached it.

        A bar that opened through the limit fills at the open, which is *better*
        than the level - a limit order is a promise about the worst price, not
        the exact one. That is arithmetic rather than a policy and is not
        configurable, here or in Module 013.
        """
        if level is None:
            return None
        price = touch_price(context.bar, level, side=order.side, is_stop=False)
        if price is None:
            return None
        reason = ExecutionReason.LIMIT_LEVEL if price == level else ExecutionReason.LIMIT_GAP
        return price, reason

    def _stop_price(
        self, order: WorkingOrder, context: ExecutionContext
    ) -> tuple[float, ExecutionReason] | None:
        """Return where a stop trades on this bar, under the gap policy.

        Args:
            order: The working order.
            context: The bar and the policies.

        Returns:
            ``(price, reason)``, or ``None`` when the bar never reached the
            level.
        """
        level = order.request.stop_price
        if level is None:
            return None
        price = touch_price(context.bar, level, side=order.side, is_stop=True)
        if price is None:
            return None
        if price == level:
            return price, ExecutionReason.STOP_LEVEL
        if self.gap_policy is GapPolicy.LEVEL:
            return level, ExecutionReason.STOP_GAP
        return price, ExecutionReason.STOP_GAP

    def _stop_limit_price(
        self, order: WorkingOrder, context: ExecutionContext
    ) -> tuple[float, ExecutionReason] | None:
        """Return where a stop-limit trades on this bar.

        Args:
            order: The working order.
            context: The bar and the policies.

        Returns:
            ``(price, reason)``, or ``None``.

        The stop must trigger *and* the limit must be reached, both within this
        bar. With no path inside a bar there is no way to know whether the limit
        was reachable after the trigger, and assuming it was is the optimistic
        reading. Module 013's limitation, inherited deliberately rather than
        quietly improved on.
        """
        level = order.request.stop_price
        if level is None or touch_price(context.bar, level, side=order.side, is_stop=True) is None:
            return None
        reached = self._limit_price(order, context, order.request.limit_price)
        if reached is None:
            return None
        return reached[0], ExecutionReason.STOP_LIMIT

    def _fill(
        self,
        order: WorkingOrder,
        context: ExecutionContext,
        *,
        price: float,
        reason: ExecutionReason,
        policy: RemainderPolicy,
    ) -> MatchResult:
        """Apply the liquidity constraint and the remainder policy to a fill.

        Args:
            order: The working order.
            context: The bar and the policies.
            price: The reference price the order's terms imply.
            reason: Why the order trades at that price.
            policy: The remainder policy in force.

        Returns:
            The fill, the refusal, or an empty result.
        """
        wanted = order.remaining_quantity
        decision = self.liquidity.capacity(quantity=wanted, bar=context.bar, spec=context.spec)
        if decision.refused:
            return MatchResult.refused(RejectionReason.INSUFFICIENT_LIQUIDITY, decision.note)

        quantity = min(wanted, decision.quantity)
        complete = quantity >= wanted - _QUANTITY_EPSILON

        if policy is RemainderPolicy.REJECT_PARTIAL and not complete:
            return MatchResult.refused(
                RejectionReason.INSUFFICIENT_LIQUIDITY,
                f"fill-or-kill: bar {context.bar.index} could absorb "
                f"{quantity:g} of {wanted:g}" + (f" ({decision.note})" if decision.note else ""),
            )
        if quantity <= 0:
            if policy is RemainderPolicy.CANCEL:
                return MatchResult.refused(
                    RejectionReason.EXPIRED,
                    "immediate-or-cancel: nothing could be filled"
                    + (f" ({decision.note})" if decision.note else ""),
                )
            return MatchResult.no_fill()

        return MatchResult.fill(
            quantity, price, note=self._note(reason, decision, complete=complete)
        )

    def _note(self, reason: ExecutionReason, decision: Any, *, complete: bool) -> str:
        """Return the ledger note for a fill.

        Args:
            reason: Why the order traded at the price it did.
            decision: What the liquidity model concluded.
            complete: Whether the whole remaining quantity traded.

        Returns:
            A note beginning with the execution reason, so
            :meth:`~aqrp.execution.enums.ExecutionReason.from_note` can read it
            back off a recorded fill without the ledger needing a new column.
        """
        if complete and not decision.note:
            return str(reason)
        detail = "" if complete else "partial fill"
        if decision.note:
            detail = f"{detail}: {decision.note}" if detail else decision.note
        return f"{reason}: {detail}" if detail else str(reason)
