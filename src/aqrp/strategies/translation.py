"""Turning a conclusion into a request, by one stated rule.

A rule concludes ``LONG``. What that becomes depends on what is already held, on
how the study wants positions sized, and on whether a bracket is attached - and
none of those are things the rule concluded. Separating them is what lets two
rules with identical signals be compared, and what lets one rule be run at two
sizings without editing a line of it.

:class:`TargetPositionTranslator` implements the obvious policy, and states it
exhaustively rather than leaving it to be inferred:

===============  ===================  ==============================================
Signal           Currently            Emitted
===============  ===================  ==============================================
``HOLD``         anything             nothing
``LONG``         flat                 one entry, buy
``LONG``         long                 nothing - already at the target
``LONG``         short                a reduce-only close, then one entry, buy
``SHORT``        flat                 one entry, sell
``SHORT``        short                nothing
``SHORT``        long                 a reduce-only close, then one entry, sell
``FLAT``         flat                 nothing
``FLAT``         long or short        one reduce-only close
``EXIT``         flat                 nothing
``EXIT``         long or short        one reduce-only close, and nothing more this bar
===============  ===================  ==============================================

Two details in that table are decisions rather than conveniences.

**A reversal is two intents, not one.** A single opposing order sized to exceed
the holding would also reverse the position, and Module 013 would net it
correctly - but the close and the entry would then share one size, so the new
position's size would be a function of the old one. Two intents keep the exit at
exactly what is held and the entry at exactly what the sizing instruction asks
for, and the ledger shows both.

**``EXIT`` ends the bar for its instrument.** It is an instruction rather than a
target, so nothing after it in the same bar can re-enter. Without that, a rule
that concluded ``EXIT`` and then ``LONG`` on one bar would produce a round trip
that never existed at any tradeable price.

Nothing here decides *whether* to trade, and nothing here reads market data
beyond the reference price the signal already carries.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from aqrp.domain.enums import ExitReason, Side
from aqrp.engine.orders import OrderPurpose
from aqrp.strategies.errors import StrategyDefinitionError
from aqrp.strategies.intents import OrderIntent, SizingInstruction

if TYPE_CHECKING:
    from collections.abc import Sequence

    from aqrp.engine.positions import TrailingStop
    from aqrp.strategies.context import DecisionContext
    from aqrp.strategies.signals import StrategySignal

__all__ = ["SignalTranslator", "TargetPositionTranslator"]


@runtime_checkable
class SignalTranslator(Protocol):
    """Turns the conclusions drawn on one bar into the requests they imply.

    The whole bar at once rather than one signal at a time, because the policy
    for a second conclusion about an instrument depends on the first - which is
    what makes :attr:`~aqrp.strategies.enums.Signal.EXIT` terminal.
    """

    @property
    def name(self) -> str:
        """Return a short identifier, recorded in the run's record."""
        ...

    def translate(
        self, signals: Sequence[StrategySignal], context: DecisionContext
    ) -> tuple[OrderIntent, ...]:
        """Return the requests a bar's conclusions imply.

        Args:
            signals: The conclusions drawn on this bar, in the order drawn.
            context: What is knowable now, for the current exposure.

        Returns:
            The requests, in the order they should be submitted.
        """
        ...

    def fingerprint(self) -> dict[str, Any]:
        """Return the translator's identity and parameters."""
        ...


@dataclass(frozen=True, slots=True, kw_only=True)
class TargetPositionTranslator:
    """Holds the position a signal names, with a stated bracket and sizing.

    Attributes:
        sizing: The basis every entry is sized on. Deferred by default, which
            leaves the size to the run's own configured sizer.
        stop_loss_fraction: Distance from the reference price to the protective
            stop, as a fraction of that price. ``None`` attaches no stop.
        take_profit_fraction: Distance to the target, on the same terms.
        trailing: Trailing stop attached to every entry, if any.
        exit_reason: What a close produced by this translator is recorded as.

    There is deliberately no cooldown, no minimum holding period and no
    re-entry filter here. Each of those is a *rule's* decision - it changes what
    the rule concludes, not how a conclusion is expressed - and
    :class:`~aqrp.strategies.state.StrategyState` carries a cooldown for a rule
    that wants one. A translator that suppressed entries would make two rules
    with identical signals produce different trades for a reason neither of them
    stated.

    The fractions are of the *reference price the signal carried* - the close of
    the bar the rule saw. The fill happens at the next bar's open, so the
    realised distance differs by the overnight gap, and that is the honest
    treatment: a stop placed from a price nobody could have traded at would make
    every backtest's risk look tighter than it was.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.strategies.intents import SizingInstruction
        >>> translator = TargetPositionTranslator(
        ...     sizing=SizingInstruction.percent_equity(0.1),
        ...     stop_loss_fraction=0.02,
        ...     take_profit_fraction=0.04,
        ... )
        >>> translator.name
        'target_position'
        >>> translator.fingerprint()["stop_loss_fraction"]
        0.02
    """

    sizing: SizingInstruction = field(default_factory=SizingInstruction.deferred)
    stop_loss_fraction: float | None = None
    take_profit_fraction: float | None = None
    trailing: TrailingStop | None = None
    exit_reason: ExitReason = ExitReason.SIGNAL

    def __post_init__(self) -> None:
        """Validate the policy.

        Raises:
            StrategyDefinitionError: If a fraction lies outside ``(0, 1)``, or
                if risk-per-trade sizing was asked for with no stop fraction to
                measure the risk against.
        """
        for name, value in (
            ("stop_loss_fraction", self.stop_loss_fraction),
            ("take_profit_fraction", self.take_profit_fraction),
        ):
            if value is not None and not 0 < value < 1:
                message = "a protective distance must be a fraction in (0, 1)"
                raise StrategyDefinitionError(
                    message, context={"parameter": name, "value": repr(value)}
                )
        if self.sizing.method.requires_stop and self.stop_loss_fraction is None:
            message = "risk-per-trade sizing needs a stop distance to measure the risk against"
            raise StrategyDefinitionError(
                message,
                context={
                    "sizing": self.sizing.describe(),
                    "hint": "set stop_loss_fraction, or size on another basis",
                },
            )

    @property
    def name(self) -> str:
        """Return the translator's short identifier."""
        return "target_position"

    def translate(
        self, signals: Sequence[StrategySignal], context: DecisionContext
    ) -> tuple[OrderIntent, ...]:
        """Return the requests a bar's conclusions imply.

        Args:
            signals: The conclusions drawn on this bar, in the order drawn.
            context: What is knowable now, for the current exposure.

        Returns:
            The requests, in submission order. An instrument that reached an
            :attr:`~aqrp.strategies.enums.Signal.EXIT` produces nothing further
            on this bar.
        """
        emitted: list[OrderIntent] = []
        finished: set[str] = set()
        for signal in signals:
            if signal.instrument in finished:
                continue
            emitted.extend(self._for_signal(signal, context))
            if signal.signal.is_terminal:
                finished.add(signal.instrument)
        return tuple(emitted)

    def fingerprint(self) -> dict[str, Any]:
        """Return the translator's identity and parameters."""
        return {
            "translator": self.name,
            "sizing": self.sizing.describe(),
            "stop_loss_fraction": self.stop_loss_fraction,
            "take_profit_fraction": self.take_profit_fraction,
            "trailing": None
            if self.trailing is None
            else {
                "distance": self.trailing.distance,
                "relative": self.trailing.relative,
                "activation": self.trailing.activation,
            },
            "exit_reason": str(self.exit_reason),
        }

    # -- internals -------------------------------------------------------------

    def _for_signal(
        self, signal: StrategySignal, context: DecisionContext
    ) -> tuple[OrderIntent, ...]:
        """Return the requests one conclusion implies.

        Args:
            signal: The conclusion.
            context: What is knowable now.

        Returns:
            Zero, one or two requests, per the table in the module docstring.
        """
        held = context.quantity(signal.instrument)
        target = signal.signal.target_sign
        if target is None:
            return ()
        if target == 0:
            return () if held == 0 else (self._close(signal, held),)
        if held != 0 and (held > 0) == (target > 0):
            return ()
        entry = self._entry(signal, Side.BUY if target > 0 else Side.SELL)
        if held == 0:
            return (entry,)
        return (self._close(signal, held), entry)

    def _close(self, signal: StrategySignal, held: float) -> OrderIntent:
        """Return the reduce-only request that flattens an instrument.

        Args:
            signal: The conclusion that asked for it.
            held: The signed size currently held.

        Returns:
            The request, sized at exactly what is held so nothing is left
            behind, and carrying no protective levels - protection belongs to
            the position an entry opened, not to its close.
        """
        return OrderIntent.create(
            strategy_id=signal.strategy_id,
            strategy_version=signal.strategy_version,
            timestamp=signal.timestamp,
            instrument=signal.instrument,
            side=Side.SELL if held > 0 else Side.BUY,
            sizing=SizingInstruction.fixed_quantity(abs(held)),
            reduce_only=True,
            purpose=OrderPurpose.EXIT,
            exit_reason=self.exit_reason,
            reason=signal.reason or f"target {signal.signal}",
            signal_id=signal.signal_id,
        )

    def _entry(self, signal: StrategySignal, side: Side) -> OrderIntent:
        """Return the request that establishes the target exposure.

        Args:
            signal: The conclusion that asked for it.
            side: The direction that establishes the target.

        Returns:
            The request, with the configured sizing basis and bracket.
        """
        stop, target = self._levels(signal, side)
        return OrderIntent.create(
            strategy_id=signal.strategy_id,
            strategy_version=signal.strategy_version,
            timestamp=signal.timestamp,
            instrument=signal.instrument,
            side=side,
            sizing=self.sizing,
            stop_loss=stop,
            take_profit=target,
            trailing=self.trailing,
            purpose=OrderPurpose.ENTRY,
            reason=signal.reason or f"target {signal.signal}",
            signal_id=signal.signal_id,
        )

    def _levels(self, signal: StrategySignal, side: Side) -> tuple[float | None, float | None]:
        """Return the protective levels for an entry.

        Args:
            signal: The conclusion, carrying the reference price.
            side: The direction.

        Returns:
            ``(stop_loss, take_profit)``, each ``None`` when no fraction was
            configured or the signal carried no reference price. ``None`` rather
            than a guessed level: a stop invented from a price the rule never
            saw is a stop nobody asked for.
        """
        price = signal.reference_price
        if price is None:
            return None, None
        sign = 1.0 if side is Side.BUY else -1.0
        stop = (
            price * (1.0 - sign * self.stop_loss_fraction)
            if self.stop_loss_fraction is not None
            else None
        )
        target = (
            price * (1.0 + sign * self.take_profit_fraction)
            if self.take_profit_fraction is not None
            else None
        )
        return stop, target
