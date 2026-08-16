"""A rate-of-change momentum rule, at one fixed and documented length.

Present in the catalogue because it exercises something the crossover does not:
a *threshold* around zero, and therefore a third state. A rule with a dead band
spends most of its bars flat, which is what proves that the translator emits
nothing when the target has not changed and that a flat target closes a position
exactly once rather than every bar.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar

from aqrp.indicators import INDICATORS
from aqrp.strategies.base import SignalStrategy
from aqrp.strategies.enums import Signal
from aqrp.strategies.parameters import Parameter, ParameterSchema
from aqrp.strategies.registry import register_strategy
from aqrp.strategies.spec import Dependencies

if TYPE_CHECKING:
    from aqrp.strategies.context import DecisionContext
    from aqrp.strategies.parameters import StrategyParameters

__all__ = ["MomentumRoc"]


@register_strategy
class MomentumRoc(SignalStrategy):
    """Targets long on strong positive momentum, short on strong negative.

    Momentum is Module 012's ``roc`` convention, which reports the change over
    the period as a **percentage** - so a threshold of ``1.0`` means one per
    cent over the period, not one hundredth. The dead band is symmetric: inside
    it the rule holds no exposure.

    Parameters:
        period: Length of the rate-of-change window, in bars. Default 20.
        threshold: Magnitude, in per cent, that momentum must exceed before the
            rule takes a side. Default 0.0, which removes the dead band and
            makes the rule take a side on every bar - stated as the default
            because a non-zero band is a judgement about a market and this
            catalogue makes none.

    Example:
        >>> rule = MomentumRoc(universe=("X",), period=10, threshold=2.0)
        >>> rule.spec.warmup
        10
        >>> rule.spec.dependencies.indicator_columns()
        ('indicator_roc_10',)
    """

    STRATEGY_ID: ClassVar[str] = "momentum_roc"
    VERSION: ClassVar[str] = "1.0.0"
    SUMMARY: ClassVar[str] = (
        "Long on positive rate of change, short on negative, flat inside a band."
    )
    PARAMETERS: ClassVar[ParameterSchema] = ParameterSchema(
        parameters=(
            Parameter.integer("period", 20, "Length of the rate-of-change window.", minimum=1),
            Parameter.real(
                "threshold",
                0.0,
                "Momentum magnitude, in per cent, required before taking a side.",
                minimum=0.0,
            ),
        )
    )

    __slots__ = ("_column", "_threshold")

    def declare(self, parameters: StrategyParameters) -> Dependencies:
        """Bind the rate-of-change convention this rule reads.

        Args:
            parameters: The bound parameterisation.

        Returns:
            The single Module 012 ``roc`` binding.
        """
        momentum = INDICATORS.bind("roc", period=parameters.integer("period"))
        self._column = momentum.column_names()[0]
        self._threshold = parameters.real("threshold")
        return Dependencies(indicators=(momentum,))

    def decide(self, context: DecisionContext, symbol: str) -> Signal:
        """Return the target implied by momentum and the dead band.

        Args:
            context: What is knowable now. The rate of change is finite by the
                time this is called.
            symbol: The instrument being judged.

        Returns:
            :attr:`~aqrp.strategies.enums.Signal.LONG` above ``+threshold``,
            :attr:`~aqrp.strategies.enums.Signal.SHORT` below ``-threshold``,
            and :attr:`~aqrp.strategies.enums.Signal.FLAT` inside the band -
            ``FLAT`` rather than ``HOLD``, because inside the band the rule has
            an opinion and the opinion is "hold nothing".
        """
        momentum = context.indicator_value(self._column, symbol)
        if momentum > self._threshold:
            return Signal.LONG
        if momentum < -self._threshold:
            return Signal.SHORT
        return Signal.FLAT
