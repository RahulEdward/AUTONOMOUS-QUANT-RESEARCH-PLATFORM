"""An RSI mean-reversion rule, with a cooldown, at fixed documented levels.

The fourth reference rule, and the one that exercises the parts the other three
do not: an explicit exit condition distinct from a flat target, and state that
survives between bars. It is here to prove that
:class:`~aqrp.strategies.state.StrategyState` round-trips through a snapshot and
that :attr:`~aqrp.strategies.enums.Signal.EXIT` behaves as an instruction rather
than a target - not to suggest that buying oversold readings is a living.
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

__all__ = ["RsiMeanReversion"]


@register_strategy
class RsiMeanReversion(SignalStrategy):
    """Buys oversold readings, sells overbought ones, and waits after an exit.

    Three states and one piece of memory:

    * relative strength at or below ``oversold`` targets long;
    * at or above ``overbought`` targets short;
    * anything between is an **exit** if a position is open, and nothing if not.

    An exit starts a cooldown of ``cooldown`` bars during which the rule holds
    no exposure whatever the reading says. The cooldown lives in
    :class:`~aqrp.strategies.state.StrategyState`, which is the only place this
    rule keeps anything - so a snapshot captures it, and a run resumed from one
    waits out exactly the bars a continuous run would have.

    Relative strength is Module 012's ``rsi`` convention: fourteen periods on a
    Wilder average seeded from a simple mean. There is no rolling arithmetic in
    this module.

    Parameters:
        period: Length of the relative-strength window. Default 14, the
            published convention.
        oversold: Reading at or below which the rule targets long. Default 30.0.
        overbought: Reading at or above which the rule targets short. Default
            70.0. Must exceed ``oversold``; inverted levels would make the two
            conditions overlap and the first test would silently win.
        cooldown: Bars to hold no exposure after an exit. Default 0, which is
            no cooldown - a waiting period is a judgement about a market and
            this catalogue makes none.

    Example:
        >>> rule = RsiMeanReversion(universe=("X",), cooldown=3)
        >>> rule.spec.warmup
        14
        >>> rule.spec.dependencies.indicator_columns()
        ('indicator_rsi_14',)
        >>> RsiMeanReversion(universe=("X",), oversold=80.0, overbought=20.0)
        Traceback (most recent call last):
            ...
        aqrp.strategies.errors.StrategyParameterError: a strategy parameter was refused ...
    """

    STRATEGY_ID: ClassVar[str] = "rsi_mean_reversion"
    VERSION: ClassVar[str] = "1.0.0"
    SUMMARY: ClassVar[str] = "Long when relative strength is oversold, short when overbought."
    PARAMETERS: ClassVar[ParameterSchema] = ParameterSchema(
        parameters=(
            Parameter.integer("period", 14, "Length of the relative-strength window.", minimum=2),
            Parameter.real(
                "oversold",
                30.0,
                "Reading at or below which the rule targets long.",
                minimum=0.0,
                maximum=100.0,
            ),
            Parameter.real(
                "overbought",
                70.0,
                "Reading at or above which the rule targets short.",
                minimum=0.0,
                maximum=100.0,
            ),
            Parameter.integer("cooldown", 0, "Bars to hold no exposure after an exit.", minimum=0),
        ),
        constraints=(
            Constraint.ordered(
                "oversold",
                "overbought",
                reason="inverted levels would make both conditions true at once",
            ),
        ),
    )

    __slots__ = ("_column", "_cooldown", "_overbought", "_oversold")

    def declare(self, parameters: StrategyParameters) -> Dependencies:
        """Bind the relative-strength convention this rule reads.

        Args:
            parameters: The bound parameterisation.

        Returns:
            The single Module 012 ``rsi`` binding.
        """
        strength = INDICATORS.bind("rsi", period=parameters.integer("period"))
        self._column = strength.column_names()[0]
        self._oversold = parameters.real("oversold")
        self._overbought = parameters.real("overbought")
        self._cooldown = parameters.integer("cooldown")
        return Dependencies(indicators=(strength,))

    def decide(self, context: DecisionContext, symbol: str) -> Signal:
        """Return the target, or the instruction to leave, for one instrument.

        Args:
            context: What is knowable now. Relative strength is finite by the
                time this is called.
            symbol: The instrument being judged.

        Returns:
            :attr:`~aqrp.strategies.enums.Signal.LONG` when oversold,
            :attr:`~aqrp.strategies.enums.Signal.SHORT` when overbought,
            :attr:`~aqrp.strategies.enums.Signal.EXIT` on the bar a position
            leaves the band, and :attr:`~aqrp.strategies.enums.Signal.HOLD`
            otherwise. ``EXIT`` rather than ``FLAT`` because leaving the band is
            this rule's own exit condition firing, and an instruction ends the
            bar for its instrument - so the rule cannot leave and re-enter
            inside one bar.
        """
        if context.state.is_cooling(symbol):
            return Signal.HOLD if context.is_flat(symbol) else Signal.EXIT
        strength = context.indicator_value(self._column, symbol)
        if strength <= self._oversold:
            return Signal.LONG
        if strength >= self._overbought:
            return Signal.SHORT
        if context.is_flat(symbol):
            return Signal.HOLD
        context.state.start_cooldown(symbol, self._cooldown)
        return Signal.EXIT
