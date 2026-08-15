"""Turning a decision to trade into a quantity.

Sizing is separate from the rule that produced the signal, and the separation is
load-bearing. A strategy that emitted its own sizes could route around every
risk control; two rules sized differently are not comparable even when their
signals agree bar for bar; and the single largest determinant of a backtest's
headline return is usually the sizer rather than the rule.

Every sizer here returns an **unsigned** quantity and may return zero. Zero is a
decision - "not at this price, with this account" - and the engine records it as
a rejection rather than discarding it, because a rule whose orders are silently
never sized looks identical to a rule that never signals.

Module 015 owns portfolio-level sizing, where the account's own state is in
hand: :class:`~aqrp.portfolio.sizing.PortfolioSizer` returns a *result* rather
than a bare number, because "no size" and "a size of zero" are different answers
and only one of them is a decision. These are the per-order shapes an engine
needs to run at all.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.core.errors import ValidationError

if TYPE_CHECKING:
    from aqrp.engine.specs import SizingContext

__all__ = ["FixedFractionSizer", "FixedQuantitySizer", "RiskPerTradeSizer", "SuggestedSizer"]


@dataclass(frozen=True, slots=True)
class FixedQuantitySizer:
    """Always trades the same size.

    Attributes:
        quantity: The size, in contracts or lots.

    Example:
        >>> from aqrp.domain.enums import Side
        >>> from aqrp.engine.specs import SizingContext, TradingSpec
        >>> context = SizingContext(
        ...     symbol="EURUSD",
        ...     side=Side.BUY,
        ...     price=1.1,
        ...     spec=TradingSpec.forex("EURUSD"),
        ...     equity=10_000.0,
        ...     free_margin=10_000.0,
        ... )
        >>> FixedQuantitySizer(quantity=0.5).size(context)
        0.5
    """

    quantity: float = 1.0

    def __post_init__(self) -> None:
        """Validate the size.

        Raises:
            ValidationError: If it is not a positive, finite number.
        """
        if not math.isfinite(self.quantity) or self.quantity <= 0:
            message = "fixed quantity must be a positive, finite number"
            raise ValidationError(message, context={"quantity": repr(self.quantity)})

    @property
    def name(self) -> str:
        """Return the sizer's short identifier."""
        return "fixed_quantity"

    def size(self, context: SizingContext) -> float:
        """Return the configured quantity.

        Args:
            context: The account and instrument. Unused.

        Returns:
            The fixed size.
        """
        del context
        return self.quantity

    def fingerprint(self) -> dict[str, Any]:
        """Return the sizer's identity and parameters."""
        return {"sizer": self.name, "quantity": self.quantity}


@dataclass(frozen=True, slots=True)
class SuggestedSizer:
    """Uses the size the strategy proposed, falling back to a default.

    The sizer for a study whose rule genuinely owns its sizing - a rule
    replicating a published system, say - where imposing a sizer would change
    the thing being tested.

    Attributes:
        fallback: Size to use when the strategy proposed none.

    Example:
        >>> from aqrp.domain.enums import Side
        >>> from aqrp.engine.specs import SizingContext, TradingSpec
        >>> context = SizingContext(
        ...     symbol="ES",
        ...     side=Side.BUY,
        ...     price=5000.0,
        ...     spec=TradingSpec.futures("ES", tick_size=0.25, contract_size=50.0),
        ...     equity=100_000.0,
        ...     free_margin=100_000.0,
        ...     suggested_quantity=3.0,
        ... )
        >>> SuggestedSizer().size(context)
        3.0
    """

    fallback: float = 1.0

    @property
    def name(self) -> str:
        """Return the sizer's short identifier."""
        return "suggested"

    def size(self, context: SizingContext) -> float:
        """Return the strategy's proposed size.

        Args:
            context: Carries ``suggested_quantity``.

        Returns:
            The proposal, or the fallback when there was none.
        """
        if context.suggested_quantity is None:
            return self.fallback
        return max(0.0, context.suggested_quantity)

    def fingerprint(self) -> dict[str, Any]:
        """Return the sizer's identity and parameters."""
        return {"sizer": self.name, "fallback": self.fallback}


@dataclass(frozen=True, slots=True)
class FixedFractionSizer:
    """Commits a fixed fraction of equity as notional.

    Attributes:
        fraction: Share of equity to deploy as *notional*, not as margin. At
            ``0.1`` a 100,000 account takes a 10,000 position, whatever leverage
            permits - so raising leverage does not silently multiply the size.

    Example:
        >>> from aqrp.domain.enums import Side
        >>> from aqrp.engine.specs import SizingContext, TradingSpec
        >>> context = SizingContext(
        ...     symbol="AAPL",
        ...     side=Side.BUY,
        ...     price=200.0,
        ...     spec=TradingSpec.equity("AAPL"),
        ...     equity=100_000.0,
        ...     free_margin=100_000.0,
        ... )
        >>> FixedFractionSizer(fraction=0.5).size(context)
        250.0
    """

    fraction: float = 0.1

    def __post_init__(self) -> None:
        """Validate the fraction.

        Raises:
            ValidationError: If it is outside ``(0, 1]``. A fraction above one
                is leverage expressed in the wrong place, and it belongs on the
                instrument's ``leverage`` where the margin check can see it.
        """
        if not math.isfinite(self.fraction) or not 0 < self.fraction <= 1:
            message = "equity fraction must lie in (0, 1]"
            raise ValidationError(message, context={"fraction": repr(self.fraction)})

    @property
    def name(self) -> str:
        """Return the sizer's short identifier."""
        return "fixed_fraction"

    def size(self, context: SizingContext) -> float:
        """Return the quantity whose notional is the configured fraction.

        Args:
            context: The price, the equity and the instrument's contract size.

        Returns:
            The quantity, or ``0.0`` when equity or price make it meaningless.
        """
        unit_notional = context.price * context.spec.contract_size
        if unit_notional <= 0 or context.equity <= 0:
            return 0.0
        return (context.equity * self.fraction) / unit_notional

    def fingerprint(self) -> dict[str, Any]:
        """Return the sizer's identity and parameters."""
        return {"sizer": self.name, "fraction": self.fraction}


@dataclass(frozen=True, slots=True)
class RiskPerTradeSizer:
    """Sizes so that reaching the stop loses a fixed fraction of equity.

    The sizing most systematic rules are actually specified in, and the one that
    makes results across instruments comparable: two markets with different
    volatilities produce positions of different notional and the same risk.

    It requires a stop. Without one the loss on the trade is unbounded, so there
    is no size that risks a fixed fraction, and the sizer returns zero rather
    than inventing a distance. A strategy that wants this sizer must declare its
    stops, which is a discipline rather than a limitation.

    Attributes:
        risk_fraction: Fraction of equity to put at risk per trade.
        fallback: Size to use when no stop was declared. ``0.0`` declines the
            trade, which is the safe default.

    Example:
        >>> from aqrp.domain.enums import Side
        >>> from aqrp.engine.specs import SizingContext, TradingSpec
        >>> context = SizingContext(
        ...     symbol="ES",
        ...     side=Side.BUY,
        ...     price=5000.0,
        ...     spec=TradingSpec.futures("ES", tick_size=0.25, contract_size=50.0),
        ...     equity=100_000.0,
        ...     free_margin=100_000.0,
        ...     stop_loss=4980.0,
        ... )
        >>> RiskPerTradeSizer(risk_fraction=0.01).size(context)
        1.0
    """

    risk_fraction: float = 0.01
    fallback: float = 0.0

    def __post_init__(self) -> None:
        """Validate the risk fraction.

        Raises:
            ValidationError: If it is outside ``(0, 1]``.
        """
        if not math.isfinite(self.risk_fraction) or not 0 < self.risk_fraction <= 1:
            message = "risk fraction must lie in (0, 1]"
            raise ValidationError(message, context={"risk_fraction": repr(self.risk_fraction)})

    @property
    def name(self) -> str:
        """Return the sizer's short identifier."""
        return "risk_per_trade"

    def size(self, context: SizingContext) -> float:
        """Return the quantity risking the configured fraction.

        Args:
            context: The price, the stop, the equity and the contract size.

        Returns:
            ``equity * risk_fraction / (stop distance * contract size)``, or the
            fallback when no usable stop was declared.
        """
        risk_per_unit = context.risk_per_unit
        if risk_per_unit is None or context.equity <= 0:
            return self.fallback
        money_at_risk_per_contract = risk_per_unit * context.spec.contract_size
        if money_at_risk_per_contract <= 0:
            return self.fallback
        return (context.equity * self.risk_fraction) / money_at_risk_per_contract

    def fingerprint(self) -> dict[str, Any]:
        """Return the sizer's identity and parameters."""
        return {"sizer": self.name, "risk_fraction": self.risk_fraction, "fallback": self.fallback}
