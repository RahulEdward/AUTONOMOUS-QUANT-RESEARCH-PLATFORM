"""Limits an order must pass before it reaches the book.

Risk controls are applied by the engine after sizing and before submission.
There is no path from a strategy to the order book that skips them, which is the
whole point: a limit a strategy can choose to respect is not a limit.

Each control answers one question and returns a
:class:`~aqrp.engine.enums.RejectionReason` or ``None``. They compose through
:class:`RiskControls`, which applies them in the order given and stops at the
first refusal - so the reason recorded is the first limit breached rather than
an arbitrary one.

**A refusal is data.** It is recorded in the order ledger and counted in the
result. A strategy whose orders are mostly refused has told the researcher
something important, and an engine that dropped the refusals silently would
present that strategy as one that simply traded less.

Module 015 owns risk as a *subject*: portfolio heat, correlation limits, grouped
exposure, drawdown and daily-loss circuit breakers, and the risk states they
produce. It satisfies :class:`~aqrp.engine.protocols.RiskControl` like anything
here, so a portfolio-level gate composes into the same
:class:`RiskControls`. What is in this module is the per-order gate an engine
cannot run without.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.core.errors import ValidationError
from aqrp.engine.enums import RejectionReason

if TYPE_CHECKING:
    from collections.abc import Sequence

    from aqrp.engine.specs import RiskContext

__all__ = [
    "MarginCheck",
    "MaxDrawdownLimit",
    "MaxLeverageLimit",
    "MaxOpenPositions",
    "MaxPositionSize",
    "RiskControls",
]


@dataclass(frozen=True, slots=True)
class MarginCheck:
    """Refuses an order the account cannot fund.

    Always applied, and applied last among the built-ins, because it is the only
    control whose refusal is a fact about the account rather than a policy: an
    order that would consume more margin than exists does not get refused by a
    broker, it gets *rejected by the exchange*, and a backtest in which it fills
    is describing a market that does not exist.

    Attributes:
        buffer: Fraction of free margin to hold back. ``0.0`` permits an order
            that consumes the last currency unit of margin, which is arithmetic
            rather than a plausible account.

    Example:
        >>> from aqrp.domain.enums import Side
        >>> from aqrp.engine.specs import RiskContext, TradingSpec
        >>> spec = TradingSpec.futures("ES", tick_size=0.25, contract_size=50.0)
        >>> context = RiskContext(
        ...     symbol="ES",
        ...     side=Side.BUY,
        ...     quantity=10.0,
        ...     price=5000.0,
        ...     spec=spec,
        ...     equity=100_000.0,
        ...     balance=100_000.0,
        ...     free_margin=100_000.0,
        ...     used_margin=0.0,
        ...     open_positions=0,
        ... )
        >>> MarginCheck().check(context)
        <RejectionReason.INSUFFICIENT_MARGIN: 'insufficient_margin'>
    """

    buffer: float = 0.0

    @property
    def name(self) -> str:
        """Return the control's short identifier."""
        return "margin"

    def check(self, context: RiskContext) -> RejectionReason | None:
        """Refuse an order that exceeds available margin.

        Args:
            context: The order and the account.

        Returns:
            The rejection reason, or ``None``. An order that *reduces* exposure
            is always allowed through: refusing a close because the account is
            short of margin is how a backtest holds a losing position forever.
        """
        if not context.increases_exposure:
            return None
        required = context.spec.margin_required(context.quantity, context.price)
        available = context.free_margin * (1.0 - self.buffer)
        if required > available:
            return RejectionReason.INSUFFICIENT_MARGIN
        return None

    def fingerprint(self) -> dict[str, Any]:
        """Return the control's identity and parameters."""
        return {"control": self.name, "buffer": self.buffer}


@dataclass(frozen=True, slots=True)
class MaxPositionSize:
    """Caps the absolute size held in one instrument.

    Attributes:
        quantity: Largest signed size, unsigned, that may be held.

    Example:
        >>> from aqrp.domain.enums import Side
        >>> from aqrp.engine.specs import RiskContext, TradingSpec
        >>> context = RiskContext(
        ...     symbol="EURUSD",
        ...     side=Side.BUY,
        ...     quantity=2.0,
        ...     price=1.1,
        ...     spec=TradingSpec.forex("EURUSD"),
        ...     equity=1e6,
        ...     balance=1e6,
        ...     free_margin=1e6,
        ...     used_margin=0.0,
        ...     open_positions=1,
        ...     current_quantity=1.0,
        ... )
        >>> MaxPositionSize(quantity=2.0).check(context)
        <RejectionReason.RISK_LIMIT: 'risk_limit'>
    """

    quantity: float

    def __post_init__(self) -> None:
        """Validate the cap.

        Raises:
            ValidationError: If it is not positive and finite.
        """
        _require_positive("maximum position size", self.quantity)

    @property
    def name(self) -> str:
        """Return the control's short identifier."""
        return "max_position_size"

    def check(self, context: RiskContext) -> RejectionReason | None:
        """Refuse an order that would breach the cap.

        Args:
            context: The order and the current holding.

        Returns:
            The rejection reason, or ``None``.
        """
        if not context.increases_exposure:
            return None
        resulting = abs(context.current_quantity + context.quantity * context.side.sign)
        if resulting > self.quantity + _TOLERANCE:
            return RejectionReason.RISK_LIMIT
        return None

    def fingerprint(self) -> dict[str, Any]:
        """Return the control's identity and parameters."""
        return {"control": self.name, "quantity": self.quantity}


@dataclass(frozen=True, slots=True)
class MaxOpenPositions:
    """Caps how many instruments may be held at once.

    Attributes:
        count: Largest number of simultaneously open positions.
    """

    count: int

    def __post_init__(self) -> None:
        """Validate the cap.

        Raises:
            ValidationError: If it is not a positive integer.
        """
        if self.count < 1:
            message = "maximum open positions must be at least one"
            raise ValidationError(message, context={"count": self.count})

    @property
    def name(self) -> str:
        """Return the control's short identifier."""
        return "max_open_positions"

    def check(self, context: RiskContext) -> RejectionReason | None:
        """Refuse an order that would open one position too many.

        Args:
            context: The order and the book.

        Returns:
            The rejection reason, or ``None``. Adding to an instrument already
            held is permitted: it opens no new position.
        """
        if not context.increases_exposure or context.current_quantity != 0:
            return None
        if context.open_positions >= self.count:
            return RejectionReason.RISK_LIMIT
        return None

    def fingerprint(self) -> dict[str, Any]:
        """Return the control's identity and parameters."""
        return {"control": self.name, "count": self.count}


@dataclass(frozen=True, slots=True)
class MaxLeverageLimit:
    """Caps gross notional as a multiple of equity.

    Distinct from the margin check: margin asks whether the account *can* fund
    the position, this asks whether it *should*. An account at thirty times
    leverage is fully funded right up to the moment it is not.

    Attributes:
        multiple: Largest gross notional divided by equity.
    """

    multiple: float

    def __post_init__(self) -> None:
        """Validate the cap.

        Raises:
            ValidationError: If it is not positive and finite.
        """
        _require_positive("maximum leverage", self.multiple)

    @property
    def name(self) -> str:
        """Return the control's short identifier."""
        return "max_leverage"

    def check(self, context: RiskContext) -> RejectionReason | None:
        """Refuse an order that would breach the leverage cap.

        Args:
            context: The order and the book.

        Returns:
            The rejection reason, or ``None``.
        """
        if not context.increases_exposure:
            return None
        if context.equity <= 0:
            return RejectionReason.RISK_LIMIT
        added = context.spec.notional(context.price, context.quantity)
        if (context.gross_exposure + added) / context.equity > self.multiple + _TOLERANCE:
            return RejectionReason.RISK_LIMIT
        return None

    def fingerprint(self) -> dict[str, Any]:
        """Return the control's identity and parameters."""
        return {"control": self.name, "multiple": self.multiple}


@dataclass(frozen=True, slots=True)
class MaxDrawdownLimit:
    """Stops new exposure once the account is far enough below its peak.

    A circuit breaker rather than a position limit. It does not close what is
    open - liquidating on a drawdown threshold is a strategy decision and
    belongs in the strategy - it refuses to add.

    Attributes:
        fraction: Drawdown from the running peak equity, in ``(0, 1]``, past
            which new exposure is refused.
    """

    fraction: float

    def __post_init__(self) -> None:
        """Validate the threshold.

        Raises:
            ValidationError: If it is outside ``(0, 1]``.
        """
        if not math.isfinite(self.fraction) or not 0 < self.fraction <= 1:
            message = "drawdown limit must lie in (0, 1]"
            raise ValidationError(message, context={"fraction": repr(self.fraction)})

    @property
    def name(self) -> str:
        """Return the control's short identifier."""
        return "max_drawdown"

    def check(self, context: RiskContext) -> RejectionReason | None:
        """Refuse new exposure past the drawdown threshold.

        Args:
            context: The order and the account's drawdown.

        Returns:
            The rejection reason, or ``None``.
        """
        if not context.increases_exposure:
            return None
        if context.drawdown >= self.fraction:
            return RejectionReason.RISK_LIMIT
        return None

    def fingerprint(self) -> dict[str, Any]:
        """Return the control's identity and parameters."""
        return {"control": self.name, "fraction": self.fraction}


@dataclass(frozen=True, slots=True)
class RiskControls:
    """A sequence of controls, applied in order.

    Attributes:
        controls: The controls, applied left to right. The first refusal wins
            and is the reason recorded, so ordering them from most specific to
            most general produces the most informative ledger.

    Example:
        >>> from aqrp.domain.enums import Side
        >>> from aqrp.engine.specs import RiskContext, TradingSpec
        >>> controls = RiskControls.of(MaxOpenPositions(count=1), MarginCheck())
        >>> context = RiskContext(
        ...     symbol="EURUSD",
        ...     side=Side.BUY,
        ...     quantity=0.1,
        ...     price=1.1,
        ...     spec=TradingSpec.forex("EURUSD"),
        ...     equity=10_000.0,
        ...     balance=10_000.0,
        ...     free_margin=10_000.0,
        ...     used_margin=0.0,
        ...     open_positions=1,
        ... )
        >>> controls.check(context)
        <RejectionReason.RISK_LIMIT: 'risk_limit'>
    """

    controls: tuple[Any, ...] = ()

    @classmethod
    def of(cls, *controls: Any) -> RiskControls:
        """Build a set of controls.

        Args:
            *controls: The controls, in application order.

        Returns:
            The composed control.
        """
        return cls(controls=tuple(controls))

    @classmethod
    def default(cls) -> RiskControls:
        """Return the controls every run gets unless it says otherwise.

        Returns:
            A margin check and nothing else. Margin is arithmetic; every other
            limit is a policy, and imposing an unrequested policy would change
            the rule being tested.
        """
        return cls(controls=(MarginCheck(),))

    def check(self, context: RiskContext) -> RejectionReason | None:
        """Apply every control until one refuses.

        Args:
            context: The order and the account.

        Returns:
            The first refusal, or ``None`` when all pass.
        """
        for control in self.controls:
            reason: RejectionReason | None = control.check(context)
            if reason is not None:
                return reason
        return None

    def fingerprint(self) -> list[dict[str, Any]]:
        """Return every control's identity, in application order.

        Returns:
            A JSON-serialisable list. Order is significant and is preserved: two
            runs with the same controls in a different order can produce
            different rejection reasons for the same order.
        """
        return [_fingerprint_of(control) for control in self.controls]

    def names(self) -> tuple[str, ...]:
        """Return the controls' identifiers, in application order."""
        return tuple(
            str(getattr(control, "name", type(control).__name__)) for control in self.controls
        )


def compose(*groups: Sequence[Any]) -> RiskControls:
    """Concatenate several control sequences into one.

    Args:
        *groups: Sequences of controls.

    Returns:
        One composed control preserving the given order.
    """
    return RiskControls(controls=tuple(control for group in groups for control in group))


def _fingerprint_of(control: Any) -> dict[str, Any]:
    """Return a control's fingerprint, falling back to its class name.

    Args:
        control: The risk control.

    Returns:
        Its ``fingerprint()``, or a mapping naming its class when it publishes
        none - so a third-party control still leaves a trace in the manifest.
    """
    fingerprint = getattr(control, "fingerprint", None)
    if callable(fingerprint):
        result = fingerprint()
        if isinstance(result, dict):
            return dict(result)
    return {"control": type(control).__name__}


def _require_positive(name: str, value: float) -> None:
    """Refuse a limit that is not a positive, finite number.

    Args:
        name: The parameter's name, for the message.
        value: The supplied value.

    Raises:
        ValidationError: If the value is not positive and finite.
    """
    if not math.isfinite(value) or value <= 0:
        message = "risk limits must be positive, finite numbers"
        raise ValidationError(message, context={"parameter": name, "value": repr(value)})


#: Comparison tolerance for limits, so a size that equals the cap exactly is not
#: refused by a rounding error in the last bit of a float.
_TOLERANCE = 1e-9
