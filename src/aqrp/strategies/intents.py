"""An order intent: everything a venue would need, and nothing it would decide.

An intent is the strategy engine's output. It is a *request*, and the word is
load-bearing in three separate places:

* the **size** is a request. Module 015 owns sizing and risk, and a rule that
  named a final quantity could route around every limit;
* the **protective levels** are a request. Module 013 decides whether a bar
  reached one, and Module 014 decides at what price;
* the **existence of the order** is a request. Nothing here submits anything.
  An intent that fails sizing or a risk check is recorded as a rejection, which
  is why a rule whose orders never survive looks different in a result from a
  rule that never signals.

**An intent is frozen, timestamped and content-identified.** Nothing mutable
goes inside one - metadata is a sorted tuple of string pairs, not a dictionary -
because an intent goes into a ledger, and a record that could be edited after it
was written is not a record. :meth:`OrderIntent.create` derives the identifier
from the content, so replaying the same rule over the same bars produces the same
identifiers on any machine.

**Nothing is repaired.** A ``nan`` quantity, a stop above a long entry, a limit
price on a market order, a take-profit on a reduce-only close: each is refused at
construction with a typed :class:`~aqrp.strategies.errors.IntentError`. A
framework that fixed any of them would be trading a rule nobody wrote.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.domain.enums import ExitReason, OrderType, Side, TimeInForce
from aqrp.domain.orders import OrderRequest
from aqrp.engine.context import OrderIntent as EngineOrderIntent
from aqrp.engine.orders import OrderPurpose
from aqrp.strategies.enums import SizingMethod
from aqrp.strategies.errors import IntentError
from aqrp.strategies.signals import normalise_metadata
from aqrp.utils.hashing import hash_value
from aqrp.utils.timeutils import to_utc

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

    from aqrp.engine.positions import TrailingStop

__all__ = ["INTENT_PURPOSES", "OrderIntent", "SizingInstruction"]

#: The purposes an intent may declare. Module 013's ``PROTECTIVE`` and
#: ``LIQUIDATION`` are deliberately absent: those describe orders the *engine*
#: placed - a stop that fired, a position closed because the series ended - and
#: a strategy claiming one would be mislabelling its own decision as a forced
#: one, which is precisely the distinction the exit statistics depend on.
INTENT_PURPOSES: tuple[str, ...] = (OrderPurpose.ENTRY, OrderPurpose.EXIT)

#: How many hex characters a derived identifier carries after its prefix.
_DIGEST_LENGTH = 16

#: The size an intent's order request carries while the run's sizer is the one
#: deciding. `OrderRequest` validates its quantity at construction, so a
#: deferred intent needs *some* positive number; Module 013 replaces it before
#: the order reaches the book, and never reads it.
_PLACEHOLDER_QUANTITY = 1.0


@dataclass(frozen=True, slots=True)
class SizingInstruction:
    """The basis a rule wants its order sized on.

    Attributes:
        method: Which basis.
        value: The magnitude the basis needs - a quantity, a notional, or a
            fraction of equity. Zero, and required to be zero, for
            :attr:`~aqrp.strategies.enums.SizingMethod.DEFERRED`.

    Example:
        >>> SizingInstruction.percent_equity(0.02).value
        0.02
        >>> SizingInstruction.deferred().method
        <SizingMethod.DEFERRED: 'deferred'>
        >>> SizingInstruction.fixed_quantity(float("nan"))
        Traceback (most recent call last):
            ...
        aqrp.strategies.errors.IntentError: a sizing instruction needs a positive, finite ...
    """

    method: SizingMethod = SizingMethod.DEFERRED
    value: float = 0.0

    def __post_init__(self) -> None:
        """Validate the instruction.

        Raises:
            IntentError: If a method that needs a magnitude has none, if a
                fractional method's value lies outside ``(0, 1]``, or if a
                deferred instruction carries a value it cannot mean.
        """
        if not self.method.requires_value:
            if self.value != 0.0:
                message = "a deferred sizing instruction cannot carry a value"
                raise IntentError(
                    message, context={"method": str(self.method), "value": repr(self.value)}
                )
            return
        if not math.isfinite(self.value) or self.value <= 0:
            message = "a sizing instruction needs a positive, finite value"
            raise IntentError(
                message, context={"method": str(self.method), "value": repr(self.value)}
            )
        if self.method.is_fraction and self.value > 1:
            message = "a fractional sizing instruction must lie in (0, 1]"
            raise IntentError(message, context={"method": str(self.method), "value": self.value})

    @classmethod
    def deferred(cls) -> SizingInstruction:
        """Return the instruction meaning "whatever the run's sizer decides"."""
        return cls(SizingMethod.DEFERRED, 0.0)

    @classmethod
    def fixed_quantity(cls, quantity: float) -> SizingInstruction:
        """Return an instruction for a stated number of contracts or lots.

        Args:
            quantity: The size, unsigned.

        Returns:
            The instruction.

        Raises:
            IntentError: If the quantity is not positive and finite.
        """
        return cls(SizingMethod.FIXED_QUANTITY, quantity)

    @classmethod
    def fixed_notional(cls, notional: float) -> SizingInstruction:
        """Return an instruction for a stated currency value.

        Args:
            notional: The value to deploy per trade.

        Returns:
            The instruction.

        Raises:
            IntentError: If the notional is not positive and finite.
        """
        return cls(SizingMethod.FIXED_NOTIONAL, notional)

    @classmethod
    def percent_equity(cls, fraction: float) -> SizingInstruction:
        """Return an instruction for a stated fraction of equity as notional.

        Args:
            fraction: The share of equity, in ``(0, 1]``.

        Returns:
            The instruction.

        Raises:
            IntentError: If the fraction lies outside ``(0, 1]``.
        """
        return cls(SizingMethod.PERCENT_EQUITY, fraction)

    @classmethod
    def risk_per_trade(cls, fraction: float) -> SizingInstruction:
        """Return an instruction for a stated fraction of equity at risk.

        Args:
            fraction: The share of equity lost if the declared stop is reached,
                in ``(0, 1]``.

        Returns:
            The instruction. An intent carrying it must declare a stop loss;
            without one the loss is unbounded and no size risks a stated
            fraction.

        Raises:
            IntentError: If the fraction lies outside ``(0, 1]``.
        """
        return cls(SizingMethod.RISK_PER_TRADE, fraction)

    def describe(self) -> dict[str, Any]:
        """Return the instruction as a JSON-ready mapping."""
        return {"method": str(self.method), "value": self.value}

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return str(self.method) if not self.method.requires_value else f"{self.method}={self.value}"


@dataclass(frozen=True, slots=True, kw_only=True)
class OrderIntent:
    """One request to trade, fully specified and attributable.

    Attributes:
        intent_id: Content-derived identifier, stable across replays.
        signal_id: The conclusion this request came from, empty when the intent
            was built directly.
        strategy_id: Which rule asked.
        strategy_version: Which revision of that rule.
        timestamp: The bar the request was made on, UTC. Under Module 013's
            default timing the earliest it can execute is the *next* bar's open.
        instrument: The symbol.
        side: The direction.
        sizing: The basis the size was specified on.
        order_type: How it should execute.
        limit_price: Required for a limit or stop-limit order, refused otherwise.
        stop_price: Required for a stop or stop-limit order, refused otherwise.
        stop_loss: Protective level for the resulting position.
        take_profit: Target for the resulting position.
        trailing: Trailing stop for the resulting position.
        reduce_only: Whether the order may only reduce exposure.
        time_in_force: How long it stays live.
        purpose: ``entry`` or ``exit``; see :data:`INTENT_PURPOSES`.
        exit_reason: Recorded on the trade this closes, for an exit only.
        reason: One short phrase saying why, carried to the ledger.
        metadata: Free-form annotations, immutable and sorted.

    Example:
        >>> from datetime import UTC, datetime
        >>> intent = OrderIntent.create(
        ...     strategy_id="ma_crossover",
        ...     strategy_version="1.0.0",
        ...     timestamp=datetime(2026, 1, 5, tzinfo=UTC),
        ...     instrument="EURUSD",
        ...     side=Side.BUY,
        ...     sizing=SizingInstruction.percent_equity(0.05),
        ...     stop_loss=1.05,
        ...     take_profit=1.20,
        ... )
        >>> intent.intent_id.startswith("int-")
        True
        >>> intent.is_entry
        True
        >>> OrderIntent.create(
        ...     strategy_id="ma_crossover",
        ...     strategy_version="1.0.0",
        ...     timestamp=datetime(2026, 1, 5, tzinfo=UTC),
        ...     instrument="EURUSD",
        ...     side=Side.BUY,
        ...     sizing=SizingInstruction.fixed_quantity(1.0),
        ...     stop_loss=1.20,
        ...     take_profit=1.05,
        ... )
        Traceback (most recent call last):
            ...
        aqrp.strategies.errors.IntentError: a long order's take profit must sit above its ...
    """

    intent_id: str
    signal_id: str = ""
    strategy_id: str
    strategy_version: str
    timestamp: datetime
    instrument: str
    side: Side
    sizing: SizingInstruction = field(default_factory=SizingInstruction.deferred)
    order_type: OrderType = OrderType.MARKET
    limit_price: float | None = None
    stop_price: float | None = None
    stop_loss: float | None = None
    take_profit: float | None = None
    trailing: TrailingStop | None = None
    reduce_only: bool = False
    time_in_force: TimeInForce = TimeInForce.GTC
    purpose: str = OrderPurpose.ENTRY
    exit_reason: ExitReason | None = None
    reason: str = ""
    metadata: tuple[tuple[str, str], ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        """Validate every part of the request.

        Raises:
            IntentError: If the instrument is empty, the timestamp is naive, the
                purpose is not one this module recognises, a price is not a
                positive finite number, the order type's price contract is not
                met, the protective levels are on the wrong side, or two
                instructions contradict each other. Nothing is corrected.
        """
        self._check_identity()
        self._check_prices()
        self._check_order_type()
        self._check_protection()
        self._check_purpose()

    # -- validation ------------------------------------------------------------

    def _check_identity(self) -> None:
        """Refuse an intent that cannot be attributed to a bar and an instrument.

        Raises:
            IntentError: If the instrument is empty or the timestamp is naive.
        """
        if not self.instrument:
            message = "an order intent must name an instrument"
            raise IntentError(message, context={"strategy_id": self.strategy_id})
        if self.timestamp.tzinfo is None:
            message = "an order intent timestamp must be timezone-aware"
            raise IntentError(
                message,
                context={"instrument": self.instrument, "timestamp": repr(self.timestamp)},
            )

    def _check_prices(self) -> None:
        """Refuse any price that is not a positive, finite number.

        Raises:
            IntentError: If a supplied price is ``nan``, infinite or not above
                zero. Checked before anything is compared, so a ``nan`` never
                reaches a comparison that silently answers ``False``.
        """
        for name, value in (
            ("limit_price", self.limit_price),
            ("stop_price", self.stop_price),
            ("stop_loss", self.stop_loss),
            ("take_profit", self.take_profit),
        ):
            if value is not None and (not math.isfinite(value) or value <= 0):
                message = "an order intent price must be a positive, finite number"
                raise IntentError(
                    message,
                    context={"instrument": self.instrument, "field": name, "value": repr(value)},
                )
        if self.trailing is not None and (
            not math.isfinite(self.trailing.distance) or self.trailing.distance <= 0
        ):
            message = "a trailing stop distance must be a positive, finite number"
            raise IntentError(
                message,
                context={"instrument": self.instrument, "distance": repr(self.trailing.distance)},
            )

    def _check_order_type(self) -> None:
        """Enforce the order type's price contract.

        Raises:
            IntentError: If a required price is missing, or a price the type
                does not use was supplied. The second is refused rather than
                ignored, for the reason
                :class:`~aqrp.domain.orders.OrderRequest` gives: a limit price
                silently dropped from a market order is a rule behaving
                differently from its author's intent.
        """
        if self.order_type.requires_limit_price and self.limit_price is None:
            message = "this order type needs a limit price"
            raise IntentError(
                message,
                context={"instrument": self.instrument, "order_type": str(self.order_type)},
            )
        if not self.order_type.requires_limit_price and self.limit_price is not None:
            message = "this order type does not use a limit price"
            raise IntentError(
                message,
                context={"instrument": self.instrument, "order_type": str(self.order_type)},
            )
        if self.order_type.requires_stop_price and self.stop_price is None:
            message = "this order type needs a stop price"
            raise IntentError(
                message,
                context={"instrument": self.instrument, "order_type": str(self.order_type)},
            )
        if not self.order_type.requires_stop_price and self.stop_price is not None:
            message = "this order type does not use a stop price"
            raise IntentError(
                message,
                context={"instrument": self.instrument, "order_type": str(self.order_type)},
            )

    def _check_protection(self) -> None:
        """Refuse contradictory or inverted protective levels.

        Raises:
            IntentError: If a reduce-only order carries protection, if a
                risk-per-trade instruction has no stop, or if the stop and the
                target sit on the wrong sides of each other or of a stated
                entry price.
        """
        has_protection = (
            self.stop_loss is not None or self.take_profit is not None or self.trailing is not None
        )
        if self.reduce_only and has_protection:
            message = "a reduce-only order cannot carry protective levels"
            raise IntentError(
                message,
                context={
                    "instrument": self.instrument,
                    "hint": "protection belongs to the position an entry opens, not to its close",
                },
            )
        if self.sizing.method.requires_stop and self.stop_loss is None:
            message = "risk-per-trade sizing needs a stop loss"
            raise IntentError(
                message,
                context={
                    "instrument": self.instrument,
                    "hint": "without a stop the loss is unbounded, so no size risks a fixed share",
                },
            )
        if self.stop_loss is not None and self.take_profit is not None:
            long_inverted = self.side is Side.BUY and self.take_profit <= self.stop_loss
            short_inverted = self.side is Side.SELL and self.take_profit >= self.stop_loss
            if long_inverted:
                message = "a long order's take profit must sit above its stop loss"
                raise IntentError(message, context=self._levels_context())
            if short_inverted:
                message = "a short order's take profit must sit below its stop loss"
                raise IntentError(message, context=self._levels_context())
        self._check_levels_against_entry()

    def _check_levels_against_entry(self) -> None:
        """Refuse protection on the wrong side of a stated entry price.

        Raises:
            IntentError: If the intent names an entry price - a limit or stop
                level - and its stop or target sits on the side that would
                trigger immediately. A market order states no entry price, so
                there is nothing to check against and nothing is assumed.
        """
        entry = self.limit_price if self.limit_price is not None else self.stop_price
        if entry is None:
            return
        long_side = self.side is Side.BUY
        if self.stop_loss is not None and (
            (long_side and self.stop_loss >= entry) or (not long_side and self.stop_loss <= entry)
        ):
            message = "the stop loss sits on the wrong side of the order's entry price"
            raise IntentError(message, context={**self._levels_context(), "entry": entry})
        if self.take_profit is not None and (
            (long_side and self.take_profit <= entry)
            or (not long_side and self.take_profit >= entry)
        ):
            message = "the take profit sits on the wrong side of the order's entry price"
            raise IntentError(message, context={**self._levels_context(), "entry": entry})

    def _check_purpose(self) -> None:
        """Refuse an unrecognised purpose or an exit reason on an entry.

        Raises:
            IntentError: If the purpose is not one of :data:`INTENT_PURPOSES`,
                or an entry declares the reason a trade closed - which would
                label an opening order as the thing that ended a trade.
        """
        if self.purpose not in INTENT_PURPOSES:
            message = "a strategy may only declare an entry or an exit"
            raise IntentError(
                message,
                context={"purpose": self.purpose, "permitted": list(INTENT_PURPOSES)},
            )
        if self.purpose == OrderPurpose.ENTRY and self.exit_reason is not None:
            message = "an entry cannot declare an exit reason"
            raise IntentError(
                message,
                context={"instrument": self.instrument, "exit_reason": str(self.exit_reason)},
            )

    def _levels_context(self) -> dict[str, Any]:
        """Return the protective levels, for an error's context."""
        return {
            "instrument": self.instrument,
            "side": str(self.side),
            "stop_loss": self.stop_loss,
            "take_profit": self.take_profit,
        }

    # -- construction ----------------------------------------------------------

    @classmethod
    def create(  # noqa: PLR0913 - each argument is one independent field of the request
        cls,
        *,
        strategy_id: str,
        strategy_version: str,
        timestamp: datetime,
        instrument: str,
        side: Side,
        sizing: SizingInstruction | None = None,
        order_type: OrderType = OrderType.MARKET,
        limit_price: float | None = None,
        stop_price: float | None = None,
        stop_loss: float | None = None,
        take_profit: float | None = None,
        trailing: TrailingStop | None = None,
        reduce_only: bool = False,
        time_in_force: TimeInForce = TimeInForce.GTC,
        purpose: str = OrderPurpose.ENTRY,
        exit_reason: ExitReason | None = None,
        reason: str = "",
        signal_id: str = "",
        metadata: Mapping[str, str] | None = None,
        sequence: int = 0,
    ) -> OrderIntent:
        """Build an intent, deriving its identifier from its content.

        Args:
            strategy_id: Which rule asked.
            strategy_version: Which revision of that rule.
            timestamp: The bar the request was made on.
            instrument: The symbol.
            side: The direction.
            sizing: The basis the size was specified on; deferred when omitted.
            order_type: How it should execute.
            limit_price: Limit level, for a limit or stop-limit order.
            stop_price: Stop level, for a stop or stop-limit order.
            stop_loss: Protective level for the resulting position.
            take_profit: Target for the resulting position.
            trailing: Trailing stop for the resulting position.
            reduce_only: Whether it may only reduce exposure.
            time_in_force: How long it stays live.
            purpose: ``entry`` or ``exit``.
            exit_reason: Recorded on the trade this closes, for an exit only.
            reason: One short phrase saying why.
            signal_id: The conclusion this came from.
            metadata: Free-form annotations.
            sequence: Distinguishes two intents a rule emitted for the same
                instrument, side and purpose at the same instant - a reversal's
                close and its re-entry, say.

        Returns:
            The intent.

        Raises:
            IntentError: If any part of the request is invalid.
        """
        instruction = sizing if sizing is not None else SizingInstruction.deferred()
        moment = to_utc(timestamp) if timestamp.tzinfo is not None else timestamp
        symbol = instrument.strip().upper()
        digest = hash_value(
            {
                "strategy_id": strategy_id,
                "strategy_version": strategy_version,
                "timestamp": moment.isoformat() if moment.tzinfo is not None else str(moment),
                "instrument": symbol,
                "side": str(side),
                "purpose": purpose,
                "sizing": instruction.describe(),
                "order_type": str(order_type),
                "sequence": sequence,
            }
        )
        return cls(
            intent_id=f"int-{digest[:_DIGEST_LENGTH]}",
            signal_id=signal_id,
            strategy_id=strategy_id,
            strategy_version=strategy_version,
            timestamp=moment,
            instrument=symbol,
            side=side,
            sizing=instruction,
            order_type=order_type,
            limit_price=limit_price,
            stop_price=stop_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            trailing=trailing,
            reduce_only=reduce_only,
            time_in_force=time_in_force,
            purpose=purpose,
            exit_reason=exit_reason,
            reason=reason,
            metadata=normalise_metadata(metadata),
        )

    # -- reading ---------------------------------------------------------------

    @property
    def is_entry(self) -> bool:
        """Return whether the intent opens or increases exposure."""
        return self.purpose == OrderPurpose.ENTRY

    @property
    def is_exit(self) -> bool:
        """Return whether the intent reduces or closes exposure."""
        return self.purpose == OrderPurpose.EXIT

    @property
    def defers_sizing(self) -> bool:
        """Return whether the run's configured sizer decides the quantity."""
        return not self.sizing.method.requires_value

    def to_engine_intent(self, *, quantity: float | None) -> EngineOrderIntent:
        """Return the Module 013 intent this request submits as.

        Args:
            quantity: The resolved size, or ``None`` to leave it to the run's
                configured sizer. A resolved size is a *proposal*: Module 013's
                venue checks, its risk controls and Module 015's portfolio rules
                all still apply to it, and any of them may refuse it.

        Returns:
            The engine-level intent, ready for
            :meth:`~aqrp.engine.context.StrategyContext.submit`.

        Raises:
            IntentError: If a resolved quantity is not a positive, finite
                number. Zero is not submitted as a one-unit order and ``nan`` is
                not submitted at all: an intent that cannot be sized is recorded
                as declined by the runner, where the reason survives.

        Example:
            >>> from datetime import UTC, datetime
            >>> intent = OrderIntent.create(
            ...     strategy_id="demo",
            ...     strategy_version="1.0.0",
            ...     timestamp=datetime(2026, 1, 5, tzinfo=UTC),
            ...     instrument="X",
            ...     side=Side.BUY,
            ...     sizing=SizingInstruction.fixed_quantity(2.0),
            ... )
            >>> engine_intent = intent.to_engine_intent(quantity=2.0)
            >>> engine_intent.request.quantity, engine_intent.use_suggested_quantity
            (2.0, True)
            >>> intent.to_engine_intent(quantity=None).use_suggested_quantity
            False
        """
        if quantity is not None and (not math.isfinite(quantity) or quantity <= 0):
            message = "a resolved order quantity must be a positive, finite number"
            raise IntentError(
                message, context={"instrument": self.instrument, "quantity": repr(quantity)}
            )
        return EngineOrderIntent(
            request=OrderRequest(
                symbol=self.instrument,
                side=self.side,
                quantity=quantity if quantity is not None else _PLACEHOLDER_QUANTITY,
                order_type=self.order_type,
                limit_price=self.limit_price,
                stop_price=self.stop_price,
                time_in_force=self.time_in_force,
                created_at=self.timestamp,
                strategy_id=self.strategy_id,
                reduce_only=self.reduce_only,
            ),
            stop_loss=self.stop_loss,
            take_profit=self.take_profit,
            trailing=self.trailing,
            purpose=self.purpose,
            exit_reason=self.exit_reason,
            reduce_only=self.reduce_only,
            use_suggested_quantity=quantity is not None,
            tag=self.intent_id,
        )

    def describe(self) -> dict[str, Any]:
        """Return the intent as a JSON-ready mapping.

        Returns:
            Every field, with the timestamp in ISO-8601 and the enumerations as
            their string values - the form a ledger and a stored record want.
        """
        return {
            "intent_id": self.intent_id,
            "signal_id": self.signal_id,
            "strategy_id": self.strategy_id,
            "strategy_version": self.strategy_version,
            "timestamp": self.timestamp.isoformat(),
            "instrument": self.instrument,
            "side": str(self.side),
            "sizing": self.sizing.describe(),
            "order_type": str(self.order_type),
            "limit_price": self.limit_price,
            "stop_price": self.stop_price,
            "stop_loss": self.stop_loss,
            "take_profit": self.take_profit,
            "trailing": None
            if self.trailing is None
            else {
                "distance": self.trailing.distance,
                "relative": self.trailing.relative,
                "activation": self.trailing.activation,
            },
            "reduce_only": self.reduce_only,
            "time_in_force": str(self.time_in_force),
            "purpose": self.purpose,
            "exit_reason": None if self.exit_reason is None else str(self.exit_reason),
            "reason": self.reason,
            "metadata": dict(self.metadata),
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return (
            f"{self.timestamp.isoformat()} {self.purpose} {self.side} "
            f"{self.instrument} ({self.sizing})"
        )
