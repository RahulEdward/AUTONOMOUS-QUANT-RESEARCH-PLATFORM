"""Signals: what a strategy decided, and why.

A signal is the strategy's output and the engine's input. Modelling it
explicitly - rather than having strategies emit orders directly - buys three
things the platform depends on:

* **Auditability.** Every decision is a record with a timestamp, a strength and
  the features that produced it. "Why did it buy here?" is answerable from
  storage rather than from a debugger.
* **Separation of decision from execution.** Position sizing, risk limits and
  order routing apply *after* the signal. A strategy that emitted orders
  directly could bypass all three.
* **Validation.** Because a signal states which price field it read and when,
  the validation layer can prove automatically that a rule is executable in
  real time, instead of leaving it to review.

:class:`EntrySignal` and :class:`ExitSignal` are separate types because the
validation rules differ: an entry rule must be computable from information
available at the signal's timestamp, while an exit rule may legitimately
reference a level established when the position was opened.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import ClassVar

from aqrp.core.clock import ensure_utc
from aqrp.core.errors import ValidationError
from aqrp.core.identifiers import content_id
from aqrp.domain.base import DomainModel
from aqrp.domain.enums import ExitReason, PriceField, Side, SignalType

__all__ = ["EntrySignal", "ExitSignal", "Signal"]


@dataclass(frozen=True, slots=True, kw_only=True)
class Signal(DomainModel):
    """A decision produced by a strategy at an instant.

    Attributes:
        signal_type: What the signal instructs.
        timestamp: When the decision was made, UTC. This is the instant the
            validation layer checks the rule's inputs against.
        symbol: The instrument the decision concerns.
        strength: How strong the decision is, in ``[0, 1]``. Distinct from
            confidence: a strong signal may be uncertain, and an optimiser that
            conflates the two will size positions wrongly.
        confidence: How much the strategy trusts the decision, in ``[0, 1]``.
        price_field: Which bar price the rule read. Recorded because a rule
            reading anything but the open cannot act within the same bar.
        reference_price: The price at which the decision was taken.
        strategy_id: Which strategy produced it.
        rationale: Short human-readable reason, for the research narrative.
        features: Feature values that produced the decision, keyed by name.
            Excluded from equality; the digest below carries their identity.
        features_digest: Content digest of ``features``, computed on
            construction. Gives the model a content-based equality and hash
            without forcing the feature mapping into an awkward shape.

    Example:
        >>> from datetime import UTC, datetime
        >>> signal = Signal(
        ...     signal_type=SignalType.ENTRY_LONG,
        ...     timestamp=datetime(2026, 8, 3, tzinfo=UTC),
        ...     symbol="EURUSD",
        ...     strength=0.8,
        ...     confidence=0.6,
        ... )
        >>> signal.is_actionable
        True
        >>> signal.side
        <Side.BUY: 'buy'>
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    signal_type: SignalType
    timestamp: datetime
    symbol: str
    strength: float = 1.0
    confidence: float = 1.0
    price_field: PriceField = PriceField.CLOSE
    reference_price: float | None = None
    strategy_id: str = ""
    rationale: str = ""
    features: dict[str, float] = field(default_factory=dict, compare=False)
    features_digest: str = ""

    def _normalise(self) -> None:
        """Canonicalise the symbol and timestamp, and digest the features."""
        object.__setattr__(self, "symbol", self.symbol.strip().upper())
        object.__setattr__(self, "timestamp", ensure_utc(self.timestamp))
        if not self.features_digest:
            object.__setattr__(self, "features_digest", _digest_features(self.features))

    def _validate(self) -> None:
        """Check the symbol, the bounded scores and the reference price.

        Raises:
            ValidationError: If the symbol is empty, a score falls outside
                ``[0, 1]``, or the reference price is not positive. Unbounded
                strength would make signals from two strategies
                incomparable, which is the whole point of normalising them.
        """
        if not self.symbol:
            message = "signal symbol must not be empty"
            raise ValidationError(message, context={"signal_type": str(self.signal_type)})
        for name, score in (("strength", self.strength), ("confidence", self.confidence)):
            if not 0.0 <= score <= 1.0:
                message = "signal score must lie in [0, 1]"
                raise ValidationError(
                    message, context={"symbol": self.symbol, "field": name, "value": score}
                )
        if self.reference_price is not None and self.reference_price <= 0:
            message = "signal reference price must be positive"
            raise ValidationError(
                message, context={"symbol": self.symbol, "price": self.reference_price}
            )

    @property
    def side(self) -> Side | None:
        """Return the order side this signal implies, when it implies one."""
        return self.signal_type.side

    @property
    def is_actionable(self) -> bool:
        """Return whether the signal carries enough conviction to act on.

        Both scores must be non-zero: a decision with zero confidence is an
        abstention, and acting on one is how a strategy accumulates trades it
        never meant to take.
        """
        return self.strength > 0.0 and self.confidence > 0.0

    @property
    def conviction(self) -> float:
        """Return ``strength * confidence`` - the combined sizing input."""
        return self.strength * self.confidence

    @property
    def is_same_bar_executable(self) -> bool:
        """Return whether the rule could be acted on within its own bar.

        A rule reading anything but the open needs the bar to have completed,
        so acting on it at that bar's price is look-ahead bias. The validation
        layer reads this rather than inspecting strategy source.
        """
        return not self.price_field.is_known_only_at_close


@dataclass(frozen=True, slots=True, kw_only=True)
class EntrySignal(Signal):
    """A decision to open or increase exposure.

    Attributes:
        suggested_quantity: Size the strategy proposes. Advisory: position
            sizing and risk limits are applied afterwards, and may reduce or
            refuse it.
        stop_loss: Protective level to attach to the resulting position.
        take_profit: Profit target to attach.
        max_holding_period_seconds: Time stop, when the rule declares one.

    Example:
        >>> from datetime import UTC, datetime
        >>> entry = EntrySignal(
        ...     signal_type=SignalType.ENTRY_LONG,
        ...     timestamp=datetime(2026, 8, 3, tzinfo=UTC),
        ...     symbol="EURUSD",
        ...     reference_price=1.0850,
        ...     stop_loss=1.0800,
        ...     take_profit=1.0950,
        ... )
        >>> round(entry.risk_reward_ratio, 1)
        2.0
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    suggested_quantity: float | None = None
    stop_loss: float | None = None
    take_profit: float | None = None
    max_holding_period_seconds: int | None = None

    def _validate(self) -> None:
        """Check entry-specific fields on top of the base checks.

        Raises:
            ValidationError: If the signal type is not an entry, a level is not
                positive, or a protective level sits on the wrong side of the
                reference price.
        """
        # Called explicitly rather than through zero-argument `super()`:
        # `@dataclass(slots=True)` returns a *new* class object, so the
        # `__class__` cell `super()` closes over no longer names the class in
        # this instance's MRO and the call raises TypeError.
        Signal._validate(self)  # noqa: SLF001 - explicit parent hook; see the note above

        if not self.signal_type.is_entry:
            message = "EntrySignal requires an entry signal type"
            raise ValidationError(
                message, context={"symbol": self.symbol, "signal_type": str(self.signal_type)}
            )
        if self.suggested_quantity is not None and self.suggested_quantity <= 0:
            message = "suggested quantity must be positive"
            raise ValidationError(
                message, context={"symbol": self.symbol, "quantity": self.suggested_quantity}
            )
        if self.max_holding_period_seconds is not None and self.max_holding_period_seconds <= 0:
            message = "maximum holding period must be positive"
            raise ValidationError(
                message,
                context={"symbol": self.symbol, "seconds": self.max_holding_period_seconds},
            )

        side = self.side
        if self.reference_price is None or side is None:
            return

        if self.stop_loss is not None:
            wrong = (
                self.stop_loss >= self.reference_price
                if side is Side.BUY
                else self.stop_loss <= self.reference_price
            )
            if wrong:
                message = "stop loss is on the wrong side of the reference price"
                raise ValidationError(
                    message,
                    context={
                        "symbol": self.symbol,
                        "side": str(side),
                        "reference_price": self.reference_price,
                        "stop_loss": self.stop_loss,
                    },
                )

        if self.take_profit is not None:
            wrong = (
                self.take_profit <= self.reference_price
                if side is Side.BUY
                else self.take_profit >= self.reference_price
            )
            if wrong:
                message = "take profit is on the wrong side of the reference price"
                raise ValidationError(
                    message,
                    context={
                        "symbol": self.symbol,
                        "side": str(side),
                        "reference_price": self.reference_price,
                        "take_profit": self.take_profit,
                    },
                )

    @property
    def risk_reward_ratio(self) -> float:
        """Return reward divided by risk, from the declared levels.

        Returns:
            The ratio, or ``0.0`` when the signal does not declare both levels
            and a reference price. Zero means *unknown*, and a caller filtering
            on a minimum ratio must treat it as such rather than as a bad
            trade - which is why the levels are validated at construction.
        """
        if self.reference_price is None or self.stop_loss is None or self.take_profit is None:
            return 0.0
        risk = abs(self.reference_price - self.stop_loss)
        if risk == 0:
            return 0.0
        return abs(self.take_profit - self.reference_price) / risk


@dataclass(frozen=True, slots=True, kw_only=True)
class ExitSignal(Signal):
    """A decision to close or reduce exposure.

    Attributes:
        exit_reason: Why the strategy is exiting. Recorded on the resulting
            trade, where the mix of reasons is diagnostic.
        fraction: How much of the position to close, in ``(0, 1]``. ``1.0``
            closes it entirely.
        position_id: The position being closed, when the strategy tracks
            positions individually rather than netting.

    Example:
        >>> from datetime import UTC, datetime
        >>> exit_signal = ExitSignal(
        ...     signal_type=SignalType.EXIT_LONG,
        ...     timestamp=datetime(2026, 8, 3, tzinfo=UTC),
        ...     symbol="EURUSD",
        ...     exit_reason=ExitReason.TAKE_PROFIT,
        ...     fraction=0.5,
        ... )
        >>> exit_signal.is_full_exit
        False
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    exit_reason: ExitReason = ExitReason.SIGNAL
    fraction: float = 1.0
    position_id: str = ""

    def _validate(self) -> None:
        """Check exit-specific fields on top of the base checks.

        Raises:
            ValidationError: If the signal type is not an exit, or the fraction
                lies outside ``(0, 1]``. A zero fraction is an instruction to
                do nothing, which is better expressed by not emitting a signal.
        """
        # See EntrySignal._validate for why this is not zero-argument `super()`.
        Signal._validate(self)  # noqa: SLF001 - explicit parent hook; see the note above

        if not self.signal_type.is_exit:
            message = "ExitSignal requires an exit signal type"
            raise ValidationError(
                message, context={"symbol": self.symbol, "signal_type": str(self.signal_type)}
            )
        if not 0.0 < self.fraction <= 1.0:
            message = "exit fraction must lie in (0, 1]"
            raise ValidationError(
                message, context={"symbol": self.symbol, "fraction": self.fraction}
            )

    @property
    def is_full_exit(self) -> bool:
        """Return whether the whole position is to be closed."""
        return self.fraction >= 1.0


def _digest_features(features: dict[str, float]) -> str:
    """Return a content digest of a feature mapping.

    Args:
        features: Feature values keyed by name.

    Returns:
        A stable identifier, or an empty string when there are no features -
        so that a signal without features does not carry a meaningless digest.
    """
    if not features:
        return ""
    return content_id(dict(sorted(features.items())), prefix="fts")
