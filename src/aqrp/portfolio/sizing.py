"""Turning an explicit instruction into a quantity, and nothing more.

Module 013's sizers answer the same question per order. These answer it with the
portfolio's figures in hand - equity, free margin, what is already held - and
return a *result* rather than a bare number, because "no size" and "a size of
zero" are different answers and only one of them is a decision.

**A sizer consumes inputs; it never produces a signal.** It is told the
instrument, the side, the price and, where the model needs one, the stop. It
does not decide whether to trade, does not read market data, does not look at
past results and does not tune its own parameters. A sizer that chose its
fraction from what worked last month would be an optimiser wearing a sizer's
interface, and the risk this package exists to bound would be the risk it was
quietly taking.

**Risk-per-trade requires a stop and says so when it has none.** Without a stop
the loss on a trade is unbounded, so there is no size that risks a stated
fraction. The result comes back unavailable, with a reason, rather than falling
back to a notional rule that risks an unknown amount - which is the failure mode
that makes a backtest's position sizes look disciplined and its losses not.

**Nothing here escalates after a loss.** There is no martingale, no
anti-martingale, no recovery multiplier and no hook to add one: every sizer is a
pure function of its configuration and the request, and the request carries no
history. A sizing rule that grew after a loss would turn a bounded drawdown into
an unbounded one, and it would do so most aggressively exactly where the
strategy was doing worst.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from aqrp.portfolio.errors import RiskConfigurationError

if TYPE_CHECKING:
    from aqrp.domain.enums import Side
    from aqrp.engine.specs import TradingSpec

__all__ = [
    "FixedNotionalSizing",
    "FixedQuantitySizing",
    "PercentEquitySizing",
    "PortfolioSizer",
    "RiskPerTradeSizing",
    "SizingRequest",
    "SizingResult",
]


@dataclass(frozen=True, slots=True, kw_only=True)
class SizingRequest:
    """Everything a sizer may read.

    A closed set, for the reason Module 013's execution context is one: a sizer
    that could reach the portfolio's history could size from what had already
    happened, which is how a sizing rule becomes a strategy without anybody
    deciding that it should.

    Attributes:
        symbol: The instrument.
        side: The direction.
        price: The price the size will be taken at.
        spec: The instrument's trading terms.
        equity: Account worth now.
        free_margin: Margin available now.
        stop_loss: The protective level, when one is declared.
        current_quantity: Signed size already held in this instrument.

    Example:
        >>> from aqrp.domain.enums import Side
        >>> from aqrp.engine.specs import TradingSpec
        >>> request = SizingRequest(
        ...     symbol="ES",
        ...     side=Side.BUY,
        ...     price=5000.0,
        ...     spec=TradingSpec.futures("ES", tick_size=0.25, contract_size=50.0),
        ...     equity=100_000.0,
        ...     free_margin=100_000.0,
        ...     stop_loss=4980.0,
        ... )
        >>> request.risk_per_unit
        20.0
        >>> request.unit_notional
        250000.0
    """

    symbol: str
    side: Side
    price: float
    spec: TradingSpec
    equity: float
    free_margin: float
    stop_loss: float | None = None
    current_quantity: float = 0.0

    @property
    def unit_notional(self) -> float:
        """Return what one contract or lot is worth at this price."""
        return self.price * self.spec.contract_size

    @property
    def risk_per_unit(self) -> float | None:
        """Return the price distance to the stop, when there is a usable one.

        Returns:
            The distance, or ``None`` when no stop was declared or the stop sits
            at the entry. A zero distance implies an infinite size, which every
            sizer must refuse rather than return.
        """
        if self.stop_loss is None:
            return None
        distance = abs(self.price - self.stop_loss)
        return distance if distance > 0 and math.isfinite(distance) else None


@dataclass(frozen=True, slots=True, kw_only=True)
class SizingResult:
    """A size, or a stated reason there is none.

    Attributes:
        quantity: The size, unsigned. ``0.0`` when unavailable.
        available: Whether a size could be computed.
        basis: Which sizer produced it.
        reason: Why no size was produced, empty otherwise.
        rounded: Whether the quantity has been snapped to the venue's grid.

    Example:
        >>> SizingResult.unavailable("risk_per_trade", "no stop loss was declared").quantity
        0.0
        >>> SizingResult(quantity=2.0, available=True, basis="fixed_quantity").available
        True
    """

    quantity: float = 0.0
    available: bool = False
    basis: str = ""
    reason: str = ""
    rounded: bool = False

    @classmethod
    def of(cls, quantity: float, *, basis: str) -> SizingResult:
        """Return a computed size.

        Args:
            quantity: The size, unsigned.
            basis: Which sizer produced it.

        Returns:
            The result, unavailable when the arithmetic produced something a
            venue could not accept - a negative size, or one that is not finite.
        """
        if not math.isfinite(quantity) or quantity < 0:
            return cls.unavailable(basis, "the sizing arithmetic produced an unusable quantity")
        return cls(quantity=quantity, available=True, basis=basis)

    @classmethod
    def unavailable(cls, basis: str, reason: str) -> SizingResult:
        """Return the result meaning "this rule cannot size this trade".

        Args:
            basis: Which sizer declined.
            reason: Why, for the audit record.

        Returns:
            An unavailable result.
        """
        return cls(basis=basis, reason=reason)

    def to_venue_grid(self, spec: TradingSpec) -> SizingResult:
        """Return the size snapped to what the venue will accept.

        Args:
            spec: The instrument's trading terms.

        Returns:
            The result with the quantity rounded **down** to the size step, and
            unavailable when what remains is below the minimum tradeable size.
            Down rather than to nearest, for Module 013's reason: rounding up
            trades more than was asked for and can breach a limit that was
            checked against the unrounded size.
        """
        if not self.available:
            return self
        quantity = spec.round_quantity(self.quantity)
        refusal = spec.is_tradeable(quantity)
        if refusal is not None:
            return SizingResult(
                basis=self.basis,
                reason=f"the venue refuses this size: {refusal}",
                rounded=True,
            )
        return SizingResult(quantity=quantity, available=True, basis=self.basis, rounded=True)


@runtime_checkable
class PortfolioSizer(Protocol):
    """Turns a request into a size, or declines with a reason."""

    @property
    def name(self) -> str:
        """Return a short identifier, recorded in the portfolio's record."""
        ...

    def size(self, request: SizingRequest) -> SizingResult:
        """Return the quantity to trade.

        Args:
            request: The instrument, the price and the account.

        Returns:
            The result, which may be unavailable.
        """
        ...

    def fingerprint(self) -> dict[str, object]:
        """Return the sizer's identity and parameters."""
        ...


@dataclass(frozen=True, slots=True)
class FixedQuantitySizing:
    """Always the same size, whatever the account is worth.

    Attributes:
        quantity: The size, in contracts or lots.

    Example:
        >>> from aqrp.domain.enums import Side
        >>> from aqrp.engine.specs import TradingSpec
        >>> request = SizingRequest(
        ...     symbol="ES",
        ...     side=Side.BUY,
        ...     price=5000.0,
        ...     spec=TradingSpec.futures("ES", tick_size=0.25, contract_size=50.0),
        ...     equity=100_000.0,
        ...     free_margin=100_000.0,
        ... )
        >>> FixedQuantitySizing(3.0).size(request).quantity
        3.0
    """

    quantity: float = 1.0

    def __post_init__(self) -> None:
        """Validate the size.

        Raises:
            RiskConfigurationError: If it is not a positive, finite number.
        """
        _require_positive("quantity", self.quantity)

    @property
    def name(self) -> str:
        """Return the sizer's short identifier."""
        return "fixed_quantity"

    def size(self, request: SizingRequest) -> SizingResult:
        """Return the configured quantity.

        Args:
            request: Unused.

        Returns:
            The fixed size.
        """
        del request
        return SizingResult.of(self.quantity, basis=self.name)

    def fingerprint(self) -> dict[str, object]:
        """Return the sizer's identity and parameters."""
        return {"sizer": self.name, "quantity": self.quantity}


@dataclass(frozen=True, slots=True)
class FixedNotionalSizing:
    """Always the same notional, whatever the price.

    Attributes:
        notional: Currency value to deploy per trade.

    Example:
        >>> from aqrp.domain.enums import Side
        >>> from aqrp.engine.specs import TradingSpec
        >>> request = SizingRequest(
        ...     symbol="AAPL",
        ...     side=Side.BUY,
        ...     price=200.0,
        ...     spec=TradingSpec.equity("AAPL"),
        ...     equity=100_000.0,
        ...     free_margin=100_000.0,
        ... )
        >>> FixedNotionalSizing(50_000.0).size(request).quantity
        250.0
    """

    notional: float = 10_000.0

    def __post_init__(self) -> None:
        """Validate the notional.

        Raises:
            RiskConfigurationError: If it is not a positive, finite number.
        """
        _require_positive("notional", self.notional)

    @property
    def name(self) -> str:
        """Return the sizer's short identifier."""
        return "fixed_notional"

    def size(self, request: SizingRequest) -> SizingResult:
        """Return the quantity whose notional is the configured amount.

        Args:
            request: The price and the instrument's contract size.

        Returns:
            The size, or unavailable when one contract is worth nothing.
        """
        if request.unit_notional <= 0:
            return SizingResult.unavailable(self.name, "one contract has no value at this price")
        return SizingResult.of(self.notional / request.unit_notional, basis=self.name)

    def fingerprint(self) -> dict[str, object]:
        """Return the sizer's identity and parameters."""
        return {"sizer": self.name, "notional": self.notional}


@dataclass(frozen=True, slots=True)
class PercentEquitySizing:
    """A fixed share of equity, deployed as notional.

    Attributes:
        fraction: Share of equity to deploy as *notional*, not as margin, in
            ``(0, 1]``. At ``0.1`` a 100,000 account takes a 10,000 position
            whatever leverage would permit, so raising leverage does not
            silently multiply every position.

    Example:
        >>> from aqrp.domain.enums import Side
        >>> from aqrp.engine.specs import TradingSpec
        >>> request = SizingRequest(
        ...     symbol="AAPL",
        ...     side=Side.BUY,
        ...     price=200.0,
        ...     spec=TradingSpec.equity("AAPL"),
        ...     equity=100_000.0,
        ...     free_margin=100_000.0,
        ... )
        >>> PercentEquitySizing(0.5).size(request).quantity
        250.0
    """

    fraction: float = 0.1

    def __post_init__(self) -> None:
        """Validate the fraction.

        Raises:
            RiskConfigurationError: If it lies outside ``(0, 1]``. A fraction
                above one is leverage expressed in the wrong place; it belongs
                on the instrument's terms where the margin check can see it.
        """
        _require_fraction("fraction", self.fraction)

    @property
    def name(self) -> str:
        """Return the sizer's short identifier."""
        return "percent_equity"

    def size(self, request: SizingRequest) -> SizingResult:
        """Return the quantity whose notional is the configured share.

        Args:
            request: The equity, the price and the contract size.

        Returns:
            The size, or unavailable when equity or price make it meaningless.
        """
        if request.equity <= 0:
            return SizingResult.unavailable(self.name, "equity is not positive")
        if request.unit_notional <= 0:
            return SizingResult.unavailable(self.name, "one contract has no value at this price")
        return SizingResult.of(
            request.equity * self.fraction / request.unit_notional, basis=self.name
        )

    def fingerprint(self) -> dict[str, object]:
        """Return the sizer's identity and parameters."""
        return {"sizer": self.name, "fraction": self.fraction}


@dataclass(frozen=True, slots=True)
class RiskPerTradeSizing:
    """Sizes so that reaching the stop loses a stated fraction of equity.

    The sizing most systematic rules are actually specified in, and the one that
    makes results comparable across instruments: two markets with different
    volatilities produce positions of different notional and the same risk.

    Attributes:
        risk_fraction: Fraction of equity to put at risk per trade, in
            ``(0, 1]``.

    Example:
        >>> from aqrp.domain.enums import Side
        >>> from aqrp.engine.specs import TradingSpec
        >>> request = SizingRequest(
        ...     symbol="ES",
        ...     side=Side.BUY,
        ...     price=5000.0,
        ...     spec=TradingSpec.futures("ES", tick_size=0.25, contract_size=50.0),
        ...     equity=100_000.0,
        ...     free_margin=100_000.0,
        ...     stop_loss=4980.0,
        ... )
        >>> RiskPerTradeSizing(0.01).size(request).quantity
        1.0
        >>> RiskPerTradeSizing(0.01).size(
        ...     SizingRequest(
        ...         symbol="ES",
        ...         side=Side.BUY,
        ...         price=5000.0,
        ...         spec=TradingSpec.futures("ES", tick_size=0.25, contract_size=50.0),
        ...         equity=100_000.0,
        ...         free_margin=100_000.0,
        ...     )
        ... ).reason
        'no stop loss was declared, so the loss on this trade is unbounded'
    """

    risk_fraction: float = 0.01

    def __post_init__(self) -> None:
        """Validate the risk fraction.

        Raises:
            RiskConfigurationError: If it lies outside ``(0, 1]``.
        """
        _require_fraction("risk_fraction", self.risk_fraction)

    @property
    def name(self) -> str:
        """Return the sizer's short identifier."""
        return "risk_per_trade"

    def size(self, request: SizingRequest) -> SizingResult:
        """Return the quantity risking the configured fraction.

        Args:
            request: The price, the stop, the equity and the contract size.

        Returns:
            ``equity * risk_fraction / (stop distance * contract size)``, or an
            unavailable result naming what was missing. It never falls back to a
            notional rule: a size that risks an unknown amount is the failure
            this sizer exists to prevent.
        """
        if request.equity <= 0:
            return SizingResult.unavailable(self.name, "equity is not positive")
        risk_per_unit = request.risk_per_unit
        if risk_per_unit is None:
            reason = (
                "no stop loss was declared, so the loss on this trade is unbounded"
                if request.stop_loss is None
                else "the stop loss sits at the entry price, which implies an unbounded size"
            )
            return SizingResult.unavailable(self.name, reason)
        money_at_risk = risk_per_unit * request.spec.contract_size
        if money_at_risk <= 0:
            return SizingResult.unavailable(
                self.name, "one contract risks nothing at this stop distance"
            )
        return SizingResult.of(request.equity * self.risk_fraction / money_at_risk, basis=self.name)

    def fingerprint(self) -> dict[str, object]:
        """Return the sizer's identity and parameters."""
        return {"sizer": self.name, "risk_fraction": self.risk_fraction}


def _require_positive(name: str, value: float) -> None:
    """Refuse a parameter that is not a positive, finite number.

    Args:
        name: The parameter's name, for the message.
        value: The supplied value.

    Raises:
        RiskConfigurationError: If the value is not usable.
    """
    if not math.isfinite(value) or value <= 0:
        message = "a sizing parameter must be a positive, finite number"
        raise RiskConfigurationError(message, context={"parameter": name, "value": repr(value)})


def _require_fraction(name: str, value: float) -> None:
    """Refuse a fraction outside ``(0, 1]``.

    Args:
        name: The parameter's name, for the message.
        value: The supplied value.

    Raises:
        RiskConfigurationError: If the value is outside the range or not finite.
    """
    if not math.isfinite(value) or not 0 < value <= 1:
        message = "a sizing fraction must lie in (0, 1]"
        raise RiskConfigurationError(message, context={"parameter": name, "value": repr(value)})
