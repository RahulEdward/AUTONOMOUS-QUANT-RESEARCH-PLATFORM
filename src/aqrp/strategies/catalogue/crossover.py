"""A moving-average crossover, at two fixed and documented lengths.

The rule the whole industry writes first, and the one worth having in a
reference catalogue for exactly that reason: everybody knows what it should do,
so a framework that makes it do something else is visibly wrong.

**Its parameters are fixed, published and never searched.** Ten and thirty are
the defaults because they are the ones most texts use, not because they were
found to work. Nothing in this package tries nine, eleven, twenty-nine or
thirty-one, and nothing here reports which pair did better - that is Module 020's
subject and it is forbidden to reach into this one.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar

from aqrp.indicators import INDICATORS
from aqrp.strategies.base import SignalStrategy
from aqrp.strategies.enums import Signal
from aqrp.strategies.parameters import Constraint, Parameter, ParameterSchema
from aqrp.strategies.registry import register_strategy
from aqrp.strategies.spec import Dependencies

if TYPE_CHECKING:
    from aqrp.strategies.context import DecisionContext
    from aqrp.strategies.parameters import StrategyParameters

__all__ = ["MovingAverageCrossover"]


@register_strategy
class MovingAverageCrossover(SignalStrategy):
    """Targets long above the slow average and short below it.

    The comparison is on *levels*, not on a crossing event, and the two are the
    same rule: the translator acts only when the target changes, so the entry
    happens on the bar the relation flips and nothing happens on the bars
    between. Writing it as a level comparison means the rule needs no history of
    its own and no memory of which side it was on, so its warm-up is exactly the
    slow average's.

    Both averages come from Module 012's ``sma`` convention. There is no
    rolling arithmetic in this module, and an architecture test reads the source
    to keep it that way.

    Parameters:
        fast: Length of the fast simple moving average. Default 10.
        slow: Length of the slow simple moving average. Default 30. Must be
            longer than ``fast``; a "crossover" of two equal averages never
            crosses.

    Example:
        >>> rule = MovingAverageCrossover(universe=("X",))
        >>> rule.spec.warmup
        29
        >>> rule.spec.dependencies.indicator_columns()
        ('indicator_sma_10', 'indicator_sma_30')
        >>> MovingAverageCrossover(universe=("X",), fast=30, slow=10)
        Traceback (most recent call last):
            ...
        aqrp.strategies.errors.StrategyParameterError: a strategy parameter was refused ...
    """

    STRATEGY_ID: ClassVar[str] = "ma_crossover"
    VERSION: ClassVar[str] = "1.0.0"
    SUMMARY: ClassVar[str] = "Long while the fast average is above the slow one, short below."
    PARAMETERS: ClassVar[ParameterSchema] = ParameterSchema(
        parameters=(
            Parameter.integer("fast", 10, "Length of the fast simple moving average.", minimum=1),
            Parameter.integer("slow", 30, "Length of the slow simple moving average.", minimum=2),
        ),
        constraints=(
            Constraint.ordered(
                "fast",
                "slow",
                reason="two averages of equal length never cross",
            ),
        ),
    )

    __slots__ = ("_fast_column", "_slow_column")

    def declare(self, parameters: StrategyParameters) -> Dependencies:
        """Bind the two averages this rule reads.

        Args:
            parameters: The bound parameterisation.

        Returns:
            The two Module 012 ``sma`` bindings. Their column names are cached
            on the instance, so reading them per bar costs a slot lookup rather
            than a tuple walk.
        """
        fast = INDICATORS.bind("sma", period=parameters.integer("fast"))
        slow = INDICATORS.bind("sma", period=parameters.integer("slow"))
        self._fast_column = fast.column_names()[0]
        self._slow_column = slow.column_names()[0]
        return Dependencies(indicators=(fast, slow))

    def decide(self, context: DecisionContext, symbol: str) -> Signal:
        """Return the target implied by the two averages.

        Args:
            context: What is knowable now. Both averages are finite by the time
                this is called.
            symbol: The instrument being judged.

        Returns:
            :attr:`~aqrp.strategies.enums.Signal.LONG` while the fast average is
            above the slow one, :attr:`~aqrp.strategies.enums.Signal.SHORT`
            while it is below, and :attr:`~aqrp.strategies.enums.Signal.HOLD` on
            the measure-zero bar where they are exactly equal - which states no
            opinion rather than closing a position over a rounding tie.
        """
        fast = context.indicator_value(self._fast_column, symbol)
        slow = context.indicator_value(self._slow_column, symbol)
        if fast > slow:
            return Signal.LONG
        if fast < slow:
            return Signal.SHORT
        return Signal.HOLD
