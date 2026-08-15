"""What the engine needs to know about an instrument, and the values it passes.

:class:`~aqrp.domain.instrument.Instrument` says what a price *means* - tick
size, contract size, currency. It says nothing about what a venue will *accept*:
the smallest tradeable size, the increment sizes come in, the leverage the
account is granted. Those are properties of the account and the venue rather
than of the instrument, and two brokers quoting the same instrument differ in
all three.

:class:`TradingSpec` pairs the instrument with those trading terms. It is the
engine's unit of "what can be traded here and what a trade costs", and it is
part of a run's fingerprint: the same rule on the same data at 1:30 leverage
with a 0.01 lot minimum is a different backtest from the same rule at 1:1 with
a 1.0 minimum, and a result that could not tell them apart would be
unreproducible in the way that matters most.

The rest of the module is the small frozen values the execution, sizing and risk
protocols exchange. They live here rather than in each implementation's module
so that a third-party model implements a protocol without importing the engine's
internals.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from aqrp.core.errors import ValidationError
from aqrp.domain.enums import AssetClass, Side
from aqrp.domain.instrument import Instrument
from aqrp.engine.enums import IntrabarPolicy, RejectionReason

if TYPE_CHECKING:
    from datetime import datetime

__all__ = [
    "BarSnapshot",
    "ExecutionContext",
    "MatchResult",
    "RiskContext",
    "SizingContext",
    "TradingSpec",
]

#: Guards `round_quantity` against a size that is an exact multiple of the step
#: but lands a fraction below it in binary floating point - 0.3 / 0.1 is
#: 2.9999999999999996, and flooring that trades one step less than asked for.
_STEP_EPSILON = 1e-9

#: Length at which a symbol is treated as a six-character FX pair.
_PAIR_LENGTH = 6

#: Decimal places retained for futures and equity prices by the constructors.
_FUTURES_PRECISION = 4
_EQUITY_PRECISION = 2


@dataclass(frozen=True, slots=True, kw_only=True)
class TradingSpec:
    """An instrument plus the terms on which it can be traded.

    Attributes:
        instrument: Contract specification - tick size, contract size, currency.
        minimum_size: Smallest quantity the venue accepts. An order sized below
            it is rejected rather than rounded up: rounding up trades more than
            the strategy asked for, which changes the rule being tested.
        size_step: Increment sizes come in. Quantities are rounded *down* to it,
            because rounding up can breach a risk limit that was checked against
            the unrounded size.
        leverage: Notional the account may hold per unit of margin. ``1.0`` is
            an unleveraged cash account, where margin equals full notional.
        short_selling: Whether the account may hold a negative position.
            Refusing it is how a long-only mandate is enforced structurally
            rather than by hoping the strategy respects it.
        maximum_size: Largest position the venue will carry, ``None`` for no
            limit.

    Example:
        >>> spec = TradingSpec.futures("ES", tick_size=0.25, contract_size=50.0)
        >>> spec.round_quantity(3.7)
        3.0
        >>> spec.margin_required(2.0, 5000.0)
        25000.0
        >>> spec.value_of(1.0, quantity=2.0)
        100.0
    """

    instrument: Instrument
    minimum_size: float = 0.0
    size_step: float = 0.0
    leverage: float = 1.0
    short_selling: bool = True
    maximum_size: float | None = None

    def __post_init__(self) -> None:
        """Validate the trading terms.

        Raises:
            ValidationError: If a size or the leverage is not usable. Zero
                leverage would make every order require infinite margin, which
                surfaces as "every order rejected" and takes an afternoon to
                trace back to a configuration typo.
        """
        if self.minimum_size < 0 or self.size_step < 0:
            message = "trading sizes cannot be negative"
            raise ValidationError(
                message,
                context={
                    "symbol": self.symbol,
                    "minimum_size": self.minimum_size,
                    "size_step": self.size_step,
                },
            )
        if self.leverage <= 0 or not math.isfinite(self.leverage):
            message = "leverage must be a positive, finite number"
            raise ValidationError(
                message, context={"symbol": self.symbol, "leverage": self.leverage}
            )
        if self.maximum_size is not None and self.maximum_size < max(
            self.minimum_size, self.size_step
        ):
            message = "maximum position size is below the minimum tradeable size"
            raise ValidationError(
                message,
                context={
                    "symbol": self.symbol,
                    "maximum_size": self.maximum_size,
                    "minimum_size": self.minimum_size,
                },
            )

    @property
    def symbol(self) -> str:
        """Return the instrument's canonical symbol."""
        return self.instrument.symbol

    @property
    def contract_size(self) -> float:
        """Return units of the underlying per contract."""
        return self.instrument.contract_size

    def value_of(self, price_move: float, *, quantity: float = 1.0) -> float:
        """Return what a price move is worth in quote currency.

        Args:
            price_move: The price change.
            quantity: Number of contracts or lots.

        Returns:
            The money value, via the instrument's single conversion formula.
        """
        return self.instrument.value_of_move(price_move, quantity)

    def notional(self, price: float, quantity: float) -> float:
        """Return a position's notional value.

        Args:
            price: The price to value at.
            quantity: Number of contracts or lots, unsigned.

        Returns:
            ``price * quantity * contract_size``.
        """
        return price * quantity * self.contract_size

    def margin_required(self, quantity: float, price: float) -> float:
        """Return the margin a position consumes.

        Args:
            quantity: Number of contracts or lots, unsigned.
            price: The price to value at.

        Returns:
            Notional divided by leverage. At leverage ``1.0`` this is the full
            notional, which is what makes one model serve both a cash equity
            account and a margined futures account.
        """
        return self.notional(price, abs(quantity)) / self.leverage

    def round_quantity(self, quantity: float) -> float:
        """Snap a quantity to the venue's size grid.

        Args:
            quantity: The desired quantity, unsigned.

        Returns:
            The quantity rounded **down** to ``size_step``, or unchanged when no
            step is declared. Rounding down never trades more than was asked
            for, and never turns a size that passed a risk check into one that
            would not have.
        """
        if self.size_step <= 0 or not math.isfinite(quantity):
            return quantity
        steps = math.floor(abs(quantity) / self.size_step + _STEP_EPSILON)
        return steps * self.size_step

    def is_tradeable(self, quantity: float) -> RejectionReason | None:
        """Return why a quantity cannot be traded, or ``None`` when it can.

        Args:
            quantity: The quantity, unsigned.

        Returns:
            The rejection reason, or ``None``.
        """
        if not math.isfinite(quantity) or quantity <= 0:
            return RejectionReason.ZERO_QUANTITY
        if quantity < self.minimum_size:
            return RejectionReason.BELOW_MINIMUM_SIZE
        return None

    def fingerprint(self) -> dict[str, object]:
        """Return the specification's identity, for the run manifest.

        Returns:
            A JSON-serialisable mapping. Everything that changes a fill is in
            it; the description and metadata are not.
        """
        return {
            "symbol": self.symbol,
            "asset_class": str(self.instrument.asset_class),
            "tick_size": self.instrument.tick_size,
            "contract_size": self.contract_size,
            "quote_currency": self.instrument.quote_currency,
            "minimum_size": self.minimum_size,
            "size_step": self.size_step,
            "leverage": self.leverage,
            "short_selling": self.short_selling,
            "maximum_size": self.maximum_size,
        }

    @classmethod
    def forex(
        cls,
        symbol: str,
        *,
        tick_size: float = 0.00001,
        contract_size: float = 100_000.0,
        leverage: float = 30.0,
        minimum_size: float = 0.01,
        size_step: float = 0.01,
    ) -> TradingSpec:
        """Build a specification for a spot FX pair.

        Args:
            symbol: The pair, for example ``EURUSD``.
            tick_size: Smallest quoted increment; a fifth decimal by default.
            contract_size: Units per lot; a standard lot by default.
            leverage: Account leverage.
            minimum_size: Smallest tradeable size, a micro lot by default.
            size_step: Size increment.

        Returns:
            The specification.
        """
        return cls(
            instrument=Instrument(
                symbol=symbol,
                asset_class=AssetClass.FX,
                tick_size=tick_size,
                contract_size=contract_size,
                quote_currency=symbol[-3:].upper() if len(symbol) >= _PAIR_LENGTH else "USD",
                base_currency=symbol[:3].upper() if len(symbol) >= _PAIR_LENGTH else "",
            ),
            minimum_size=minimum_size,
            size_step=size_step,
            leverage=leverage,
        )

    @classmethod
    def futures(
        cls,
        symbol: str,
        *,
        tick_size: float,
        contract_size: float,
        leverage: float = 20.0,
        minimum_size: float = 1.0,
        size_step: float = 1.0,
    ) -> TradingSpec:
        """Build a specification for a futures contract.

        Args:
            symbol: The root or contract symbol.
            tick_size: Minimum price increment.
            contract_size: Multiplier - what one point is worth per contract.
            leverage: Account leverage.
            minimum_size: Smallest tradeable size; one contract by default,
                because a fifth of a future does not exist.
            size_step: Size increment.

        Returns:
            The specification.
        """
        return cls(
            instrument=Instrument(
                symbol=symbol,
                asset_class=AssetClass.FUTURE,
                tick_size=tick_size,
                contract_size=contract_size,
                price_precision=_FUTURES_PRECISION,
            ),
            minimum_size=minimum_size,
            size_step=size_step,
            leverage=leverage,
        )

    @classmethod
    def equity(
        cls,
        symbol: str,
        *,
        tick_size: float = 0.01,
        leverage: float = 1.0,
        short_selling: bool = True,
    ) -> TradingSpec:
        """Build a specification for a cash equity.

        Args:
            symbol: The ticker.
            tick_size: Minimum price increment.
            leverage: Account leverage; ``1.0`` means fully funded, so margin
                equals notional and the account behaves as a cash account.
            short_selling: Whether shorting is permitted.

        Returns:
            The specification.
        """
        return cls(
            instrument=Instrument(
                symbol=symbol,
                asset_class=AssetClass.EQUITY,
                tick_size=tick_size,
                contract_size=1.0,
                price_precision=_EQUITY_PRECISION,
            ),
            minimum_size=1.0,
            size_step=1.0,
            leverage=leverage,
            short_selling=short_selling,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class BarSnapshot:
    """One bar, flattened for the execution path.

    A :class:`~aqrp.domain.market_data.Bar` validates on construction, which is
    right at a data boundary and wrong in a loop that touches every bar of a
    ten-million-row series. This carries the same five numbers without the
    validation, because the engine has already validated the series once.

    Attributes:
        symbol: The instrument.
        index: Position in the replay.
        timestamp: The bar's opening instant, UTC.
        open: Opening price.
        high: High price.
        low: Low price.
        close: Closing price.
        volume: Traded volume.
    """

    symbol: str
    index: int
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float

    @property
    def is_up_bar(self) -> bool:
        """Return whether the bar closed at or above its open."""
        return self.close >= self.open

    @property
    def is_tradeable(self) -> bool:
        """Return whether a fill against this bar would be meaningful.

        ``False`` for a bar carrying a non-finite price. Zero volume is
        deliberately *not* disqualifying here: many venues report no volume at
        all, and treating that as untradeable would silently disable every FX
        backtest. A run that wants volume enforced says so in its request.
        """
        return (
            math.isfinite(self.open)
            and math.isfinite(self.high)
            and math.isfinite(self.low)
            and math.isfinite(self.close)
            and self.high >= self.low
        )

    def contains(self, price: float) -> bool:
        """Return whether a price lies within the bar's range.

        Args:
            price: The price to test.

        Returns:
            Whether ``low <= price <= high``.
        """
        return self.low <= price <= self.high


@dataclass(frozen=True, slots=True, kw_only=True)
class ExecutionContext:
    """Everything an execution model may read when matching one order.

    Deliberately a closed set. An execution model that could reach the whole
    replay could match against a later bar, which is the same look-ahead the
    strategy is protected from and would be far harder to notice.

    Attributes:
        bar: The bar being matched against.
        spec: The instrument's trading terms.
        intrabar: How to resolve a bar that reaches two levels.
        is_first_bar: Whether the order became live on this bar. A market order
            fills on its first bar at the open; a stop that was already live
            fills anywhere in the range.
        permits_same_bar: Whether the order may execute within the bar that
            produced it.
        previous_close: The prior bar's close, for detecting a gap. ``None`` on
            the first bar of the series.
    """

    bar: BarSnapshot
    spec: TradingSpec
    intrabar: IntrabarPolicy = IntrabarPolicy.WORST_CASE
    is_first_bar: bool = False
    permits_same_bar: bool = False
    previous_close: float | None = None

    @property
    def gapped(self) -> bool:
        """Return whether the bar opened away from the previous close."""
        return self.previous_close is not None and self.bar.open != self.previous_close


@dataclass(frozen=True, slots=True, kw_only=True)
class MatchResult:
    """What an execution model decided about one order against one bar.

    The model answers *whether and at what price the order's own terms are
    met*. It does not apply spread, slippage or commission - those come from the
    cost model and are applied by the engine, so that every execution model
    costs trades the same way and a recorded order stream can be re-costed
    without re-running the loop.

    Attributes:
        quantity: How much traded. ``0.0`` means the order did not execute.
        reference_price: The price the order's terms imply, before costs. This
            is what slippage is measured against.
        rejection: Why the order was refused, when it was refused rather than
            merely not filled. A limit order that did not trade is ``None``:
            it is still working.
        note: Free text for the ledger, for example ``gapped through the stop``.
    """

    quantity: float = 0.0
    reference_price: float | None = None
    rejection: RejectionReason | None = None
    note: str = ""

    @property
    def filled(self) -> bool:
        """Return whether anything traded."""
        return self.quantity > 0 and self.reference_price is not None

    @classmethod
    def no_fill(cls) -> MatchResult:
        """Return the result meaning "still working, nothing traded"."""
        return cls()

    @classmethod
    def refused(cls, reason: RejectionReason, note: str = "") -> MatchResult:
        """Return a rejection.

        Args:
            reason: Why the order cannot be executed.
            note: Optional detail for the ledger.

        Returns:
            The result.
        """
        return cls(rejection=reason, note=note)

    @classmethod
    def fill(cls, quantity: float, price: float, note: str = "") -> MatchResult:
        """Return a fill.

        Args:
            quantity: How much traded, positive.
            price: The reference price the order's terms imply.
            note: Optional detail for the ledger.

        Returns:
            The result.
        """
        return cls(quantity=quantity, reference_price=price, note=note)


@dataclass(frozen=True, slots=True, kw_only=True)
class SizingContext:
    """What a position sizer may read.

    Attributes:
        symbol: The instrument being sized.
        side: The direction.
        price: The price the size will be taken at.
        spec: The instrument's trading terms.
        equity: Account equity now.
        free_margin: Margin available now.
        suggested_quantity: What the strategy proposed, when it proposed one.
        stop_loss: The protective level, when one is declared. A risk-per-trade
            sizer needs it; without one it cannot size by risk and must say so
            rather than guess.
        current_quantity: Signed size already held in this instrument.
    """

    symbol: str
    side: Side
    price: float
    spec: TradingSpec
    equity: float
    free_margin: float
    suggested_quantity: float | None = None
    stop_loss: float | None = None
    current_quantity: float = 0.0

    @property
    def risk_per_unit(self) -> float | None:
        """Return the price distance to the stop, when there is one."""
        if self.stop_loss is None:
            return None
        distance = abs(self.price - self.stop_loss)
        return distance if distance > 0 else None


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskContext:
    """What a risk control may read before an order is allowed through.

    Attributes:
        symbol: The instrument.
        side: The direction.
        quantity: The size about to be traded, unsigned.
        price: The price it would be traded at.
        spec: The instrument's trading terms.
        equity: Account equity now.
        balance: Settled cash now.
        free_margin: Margin available now.
        used_margin: Margin already committed.
        open_positions: How many instruments are currently held.
        current_quantity: Signed size already held in this instrument.
        gross_exposure: Total absolute notional across the book.
        drawdown: Current drawdown as a fraction of the running peak equity.
        metadata: Free-form detail a bespoke control may read.
    """

    symbol: str
    side: Side
    quantity: float
    price: float
    spec: TradingSpec
    equity: float
    balance: float
    free_margin: float
    used_margin: float
    open_positions: int
    current_quantity: float = 0.0
    gross_exposure: float = 0.0
    drawdown: float = 0.0
    metadata: dict[str, float] = field(default_factory=dict)

    @property
    def increases_exposure(self) -> bool:
        """Return whether the order would grow rather than reduce the position."""
        signed = self.quantity * self.side.sign
        if self.current_quantity == 0:
            return True
        return (signed > 0) == (self.current_quantity > 0)
