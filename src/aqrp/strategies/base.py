"""The two shapes a strategy is usually written in.

Neither is required. The contract is
:class:`~aqrp.strategies.protocol.Strategy`, and a bare object with a ``spec``
and an ``on_bar`` satisfies it. These exist because writing the declaration by
hand for every rule is the kind of boilerplate that gets copied wrong, and
because the second of them enforces the separation the module is built around.

:class:`BaseStrategy` builds the specification from class-level declarations and
the caller's parameters, validates them, and owns exactly one piece of mutable
state - a :class:`~aqrp.strategies.state.StrategyState`. A subclass implements
``on_bar`` and does whatever it likes.

:class:`SignalStrategy` goes further. A subclass implements ``decide``, which
returns a :class:`~aqrp.strategies.enums.Signal` for one instrument and *cannot*
emit an order: it is handed the context but the framework, not the rule, turns
its conclusion into a request through a
:class:`~aqrp.strategies.translation.SignalTranslator`. That is the signal/intent
split expressed as a type rather than as a convention, and it is why the same
rule can be run at two sizings, with two bracket policies, without editing a
line of it.

**The universe is always the caller's.** Neither class has a default instrument,
and no instrument name appears anywhere in this package. A rule written against
one market and silently evaluated on another is a result about nothing, so the
universe is a required argument.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any, ClassVar

from aqrp.strategies.parameters import ParameterSchema, StrategyParameters
from aqrp.strategies.spec import Dependencies, StrategySpec
from aqrp.strategies.state import StrategyState
from aqrp.strategies.translation import TargetPositionTranslator

if TYPE_CHECKING:
    from collections.abc import Sequence

    from aqrp.strategies.context import DecisionContext
    from aqrp.strategies.enums import Signal
    from aqrp.strategies.translation import SignalTranslator

__all__ = ["BaseStrategy", "SignalStrategy"]


class BaseStrategy(ABC):
    """A strategy that builds its own specification from class declarations.

    Subclasses set the class variables, override :meth:`declare` if they have
    dependencies, and implement :meth:`on_bar`.

    Attributes:
        state: The rule's own state, and the only place it may keep any. A
            subclass that stashed a mutable attribute on ``self`` instead would
            have state a snapshot cannot capture.

    Example:
        >>> from aqrp.strategies.parameters import Parameter, ParameterSchema
        >>> class HoldEverything(BaseStrategy):
        ...     STRATEGY_ID = "hold_everything"
        ...     VERSION = "1.0.0"
        ...     SUMMARY = "Does nothing at all."
        ...     PARAMETERS = ParameterSchema(
        ...         parameters=(Parameter.integer("period", 20, "Unused window."),)
        ...     )
        ...
        ...     def on_bar(self, context): ...
        >>> rule = HoldEverything(universe=("eurusd",), period=30)
        >>> rule.spec.universe
        ('EURUSD',)
        >>> rule.parameters.integer("period")
        30
        >>> rule.spec.identity.label
        'hold_everything@1.0.0'
    """

    #: A stable lowercase slug identifying the rule.
    STRATEGY_ID: ClassVar[str] = ""

    #: The revision of the rule's *code*. Bumped when the logic changes: a
    #: parameter fingerprint cannot see a rewritten comparison.
    VERSION: ClassVar[str] = ""

    #: One sentence saying what the rule does.
    SUMMARY: ClassVar[str] = ""

    #: The parameters the rule accepts, typed, bounded and defaulted.
    PARAMETERS: ClassVar[ParameterSchema] = ParameterSchema()

    #: The :class:`~aqrp.domain.enums.AssetClass` whose Module 008 sessions the
    #: rule is aware of, empty when it is not session-aware.
    SESSION_CALENDAR: ClassVar[str] = ""

    __slots__ = ("_spec", "state")

    def __init__(self, *, universe: Sequence[str], **parameters: Any) -> None:
        """Build the specification and the state.

        Args:
            universe: The instruments this rule trades. Required: there is no
                default instrument anywhere in this package.
            **parameters: The rule's parameters. Every declared parameter
                omitted here takes its published default.

        Raises:
            StrategyParameterError: If a parameter is undeclared, of the wrong
                type, outside its bounds, or violates a constraint.
            StrategyDefinitionError: If the identifier or version is malformed,
                the universe is empty or holds a duplicate, or the declared
                dependencies are invalid.
        """
        bound = StrategyParameters.of(self.PARAMETERS, parameters)
        self._spec = StrategySpec(
            strategy_id=self.STRATEGY_ID,
            version=self.VERSION,
            summary=self.SUMMARY,
            universe=tuple(universe),
            parameters=bound,
            dependencies=self.declare(bound),
            session_calendar=self.SESSION_CALENDAR,
        )
        self.state = StrategyState()

    def declare(self, parameters: StrategyParameters) -> Dependencies:
        """Return the indicators and features this rule reads.

        Args:
            parameters: The bound, validated parameterisation. Dependencies are
                declared *from* the parameters rather than as class data,
                because a twenty-period average and a thirty-period one are
                different dependencies of the same rule.

        Returns:
            The declaration. Empty by default: a rule that reads nothing but
            raw bars declares nothing.
        """
        del parameters
        return Dependencies()

    @property
    def spec(self) -> StrategySpec:
        """Return the declaration: universe, parameters, dependencies, warm-up."""
        return self._spec

    @property
    def parameters(self) -> StrategyParameters:
        """Return the bound, validated parameterisation."""
        return self._spec.parameters

    @property
    def strategy_id(self) -> str:
        """Return the rule's identifier."""
        return self._spec.strategy_id

    @property
    def version(self) -> str:
        """Return the rule's code version."""
        return self._spec.version

    def reset(self) -> None:
        """Return the rule to the state a freshly constructed one has.

        Called between walk-forward folds and between runs. A subclass keeping
        state anywhere but :attr:`state` must override this - and should
        instead not keep state anywhere but :attr:`state`.
        """
        self.state.reset()

    @abstractmethod
    def on_bar(self, context: DecisionContext) -> None:
        """Decide, given what is knowable at this bar.

        Args:
            context: What is knowable now, and the surface for emitting intents.
                The runner calls this only once every declared dependency is
                warm, so a rule never has to test for ``nan`` on its own
                columns.
        """

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"{type(self).__name__}({self._spec.identity}, {self.parameters})"


class SignalStrategy(BaseStrategy):
    """A rule that concludes, and lets the framework express the conclusion.

    A subclass implements :meth:`decide`, which answers one question about one
    instrument and returns a :class:`~aqrp.strategies.enums.Signal`. It has no
    way to emit an order, because it is the translator that turns a conclusion
    into a request - so the rule cannot accidentally couple its logic to a size,
    a bracket or an order type.

    Attributes:
        translator: How a conclusion becomes a request.

    Example:
        >>> from aqrp.strategies.enums import Signal
        >>> class AlwaysLong(SignalStrategy):
        ...     STRATEGY_ID = "always_long"
        ...     VERSION = "1.0.0"
        ...     SUMMARY = "Holds a long position at all times."
        ...
        ...     def decide(self, context, symbol):
        ...         return Signal.LONG
        >>> rule = AlwaysLong(universe=("X",))
        >>> rule.spec.warmup
        0
        >>> rule.translator.name
        'target_position'
    """

    __slots__ = ("translator",)

    def __init__(
        self,
        *,
        universe: Sequence[str],
        translator: SignalTranslator | None = None,
        **parameters: Any,
    ) -> None:
        """Build the specification, the state and the translation policy.

        Args:
            universe: The instruments this rule trades.
            translator: How a conclusion becomes a request. The default holds
                the position a signal names, sized by the run's own configured
                sizer and with no bracket - the policy that adds nothing the
                rule did not ask for.
            **parameters: The rule's parameters.

        Raises:
            StrategyParameterError: If a parameter is invalid.
            StrategyDefinitionError: If the declaration is invalid.
        """
        super().__init__(universe=universe, **parameters)
        self.translator: SignalTranslator = (
            translator if translator is not None else TargetPositionTranslator()
        )

    @abstractmethod
    def decide(self, context: DecisionContext, symbol: str) -> Signal:
        """Return this rule's conclusion about one instrument at this bar.

        Args:
            context: What is knowable now. Every declared dependency is warm and
                finite for this instrument by the time this is called.
            symbol: The instrument being judged, always one the rule declared.

        Returns:
            The conclusion. :attr:`~aqrp.strategies.enums.Signal.HOLD` states no
            opinion and changes nothing, which is different from
            :attr:`~aqrp.strategies.enums.Signal.FLAT` - a target of no
            exposure, which closes a position.
        """

    def on_bar(self, context: DecisionContext) -> None:
        """Draw a conclusion per instrument and translate them into requests.

        Args:
            context: What is knowable now.

        Instruments are visited in the declared universe's sorted order, so a
        multi-instrument run emits intents in the same order every time - which
        is what makes two runs of one request fill in the same order.

        An instrument that did not print a bar at this instant, or whose
        declared columns are not yet finite, is skipped rather than judged on a
        stale price.
        """
        drawn = []
        for symbol in context.symbols:
            if not context.has_bar(symbol) or not context.is_ready(symbol):
                continue
            conclusion = self.decide(context, symbol)
            drawn.append(context.signal(conclusion, symbol))
            self.state.record_signal(symbol, conclusion)
        for intent in self.translator.translate(drawn, context):
            context.emit(intent)
