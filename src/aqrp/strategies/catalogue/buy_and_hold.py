"""Buy and hold: the simplest rule that trades at all.

Its job here is not to make money. It is the control that proves the engine
does what the rest of the catalogue assumes: one entry, held to the end, with
the result's return equal to the instrument's return less costs. A framework in
which buy-and-hold does not reproduce the underlying is a framework whose every
other number is suspect.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar

from aqrp.strategies.base import SignalStrategy
from aqrp.strategies.enums import Signal
from aqrp.strategies.parameters import ParameterSchema
from aqrp.strategies.registry import register_strategy

if TYPE_CHECKING:
    from aqrp.strategies.context import DecisionContext

__all__ = ["BuyAndHold"]


@register_strategy
class BuyAndHold(SignalStrategy):
    """Holds a long position in every declared instrument, from the first bar.

    No parameters, no indicators and no warm-up: the target is long, always, so
    the translator emits one entry per instrument on the first bar and nothing
    afterwards.

    **Not a claim about profitability.** It is a reference fixture, and whether
    holding an instrument was a good idea is a question about the instrument.

    Example:
        >>> rule = BuyAndHold(universe=("X", "Y"))
        >>> rule.spec.warmup
        0
        >>> rule.spec.universe
        ('X', 'Y')
    """

    STRATEGY_ID: ClassVar[str] = "buy_and_hold"
    VERSION: ClassVar[str] = "1.0.0"
    SUMMARY: ClassVar[str] = "Holds a long position in every declared instrument."
    PARAMETERS: ClassVar[ParameterSchema] = ParameterSchema()

    __slots__ = ()

    def decide(self, context: DecisionContext, symbol: str) -> Signal:
        """Return the constant long target.

        Args:
            context: What is knowable now. Unused: the rule reads nothing.
            symbol: The instrument being judged. Unused, for the same reason.

        Returns:
            :attr:`~aqrp.strategies.enums.Signal.LONG`, on every bar. The
            translator turns that into one entry while the instrument is flat
            and into nothing once it is not, so the position is opened once and
            held.
        """
        del context, symbol
        return Signal.LONG
