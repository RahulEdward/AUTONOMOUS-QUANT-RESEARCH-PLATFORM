"""The one contract every strategy satisfies.

Two required members and five optional hooks. The split is deliberate and it is
the same one Module 013 makes: a required surface that stays small enough to
implement in a dozen lines, and hooks that a rule takes only if it needs them.
The runner calls what is there and records which hooks it found, because a run
in which ``on_fill`` existed and a run in which it did not are different runs.

Required
    ``spec`` - the :class:`~aqrp.strategies.spec.StrategySpec` declaring the
    universe, the parameters, the dependencies and the warm-up.

    ``on_bar(context)`` - the decision, taken once per replay instant, after the
    bar has completed. Under Module 013's default timing whatever it asks for
    becomes live on the *next* bar, which is what makes the timing honest.

Optional
    ``initialize(context)`` - before the first bar.

    ``on_fill(context, fill)`` - one executed leg. A rule must never assume an
    intent was filled; this is how it finds out that one was.

    ``on_position_update(context, update)`` - exposure moved.

    ``on_session(context, event)`` - a Module 008 session boundary, for a rule
    that declared a session calendar.

    ``finalize(context)`` - after the last bar. Intents emitted here cannot
    execute - there is no bar left - and the runner says so rather than dropping
    them silently.

Everything here is a :class:`~typing.Protocol`. An implementation inherits
nothing and imports nothing at runtime: a dataclass, a closure-carrying object
and a twenty-line test double are all strategies if they have the members.
:func:`validate_strategy` checks that once, before the run, and names every
missing member - rather than failing on bar one with an ``AttributeError`` that
names the first.

**Nothing in this contract can search.** There is no method that returns another
strategy, another parameterisation or a score, and no hook that is handed a
result, a benchmark or a peer. A rule can only answer "what do I want to do
now?" - and an architecture test reads this module's source to keep it that way.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from aqrp.strategies.errors import StrategyDefinitionError

if TYPE_CHECKING:
    from aqrp.engine.orders import Fill
    from aqrp.strategies.context import DecisionContext
    from aqrp.strategies.events import PositionUpdate, SessionEvent
    from aqrp.strategies.spec import StrategySpec

__all__ = [
    "OPTIONAL_HOOKS",
    "REQUIRED_MEMBERS",
    "Strategy",
    "StrategyLifecycle",
    "describe_strategy",
    "validate_strategy",
]

#: Members every strategy must have, checked before a run starts.
REQUIRED_MEMBERS: tuple[str, ...] = ("spec", "on_bar")

#: Hooks a strategy may have, in the order the runner calls them across a run's
#: lifetime. Absent ones are simply not called, and the run's manifest records
#: which were found.
OPTIONAL_HOOKS: tuple[str, ...] = (
    "initialize",
    "on_fill",
    "on_position_update",
    "on_session",
    "finalize",
)


@runtime_checkable
class Strategy(Protocol):
    """A rule that turns what is knowable now into what it wants to do.

    The whole contract. A rule holds no reference to the engine, the order book,
    the account or the run's result; it reads
    :class:`~aqrp.strategies.context.DecisionContext` and emits intents through
    it.
    """

    @property
    def spec(self) -> StrategySpec:
        """Return the declaration: universe, parameters, dependencies, warm-up."""
        ...

    def on_bar(self, context: DecisionContext) -> None:
        """Decide, given what is knowable at this bar.

        Args:
            context: What is knowable now, and the surface for emitting intents.
                Reading beyond the current bar raises
                :class:`~aqrp.engine.errors.LookaheadError`; reading an
                undeclared instrument or column raises as well.
        """
        ...


@runtime_checkable
class StrategyLifecycle(Protocol):
    """Hooks a strategy may implement in addition to :meth:`Strategy.on_bar`.

    Separate from :class:`Strategy` so the required surface stays two members. A
    rule implements any subset; the runner calls what is there.
    """

    def initialize(self, context: DecisionContext) -> None:
        """Prepare, before the first bar.

        Args:
            context: The context, positioned before the replay starts. Market
                data is not readable yet, by construction, so this is for
                seeding state rather than for looking at prices.
        """
        ...

    def on_fill(self, context: DecisionContext, fill: Fill) -> None:
        """React to one executed leg.

        Args:
            context: What is knowable now. The position snapshots have been
                refreshed; the account snapshot is the one from this bar's mark,
                taken before the fill.
            fill: The leg, with its costs broken out.
        """
        ...

    def on_position_update(self, context: DecisionContext, update: PositionUpdate) -> None:
        """React to exposure having moved.

        Args:
            context: What is knowable now.
            update: What the exposure was, what it is, and what moved it.
        """
        ...

    def on_session(self, context: DecisionContext, event: SessionEvent) -> None:
        """React to a Module 008 session boundary.

        Args:
            context: What is knowable now.
            event: Which sessions opened and closed at this bar.
        """
        ...

    def finalize(self, context: DecisionContext) -> None:
        """Clean up, after the last bar.

        Args:
            context: The context at the final bar. Intents emitted here are not
                executed - there is no bar left to execute them on - and the
                runner records a warning rather than dropping them silently.
        """
        ...


def validate_strategy(candidate: object) -> None:
    """Check an object against the strategy protocol before a run starts.

    Args:
        candidate: The object submitted as a strategy.

    Raises:
        StrategyDefinitionError: If any required member is missing, if ``spec``
            is not a :class:`~aqrp.strategies.spec.StrategySpec`, or if
            ``on_bar`` is not callable. Every failure is listed at once, so an
            unrunnable strategy fails in the first millisecond rather than on
            the first bar.

    Example:
        >>> from aqrp.strategies.parameters import ParameterSchema
        >>> from aqrp.strategies.spec import StrategySpec
        >>> class Rule:
        ...     spec = StrategySpec.of(
        ...         strategy_id="demo",
        ...         version="1.0.0",
        ...         universe=("X",),
        ...         schema=ParameterSchema(),
        ...     )
        ...
        ...     def on_bar(self, context): ...
        >>> validate_strategy(Rule())
        >>> validate_strategy(object())
        Traceback (most recent call last):
            ...
        aqrp.strategies.errors.StrategyDefinitionError: object does not satisfy the strategy ...
    """
    from aqrp.strategies.spec import StrategySpec  # noqa: PLC0415 - avoids an import cycle

    missing = [member for member in REQUIRED_MEMBERS if not hasattr(candidate, member)]
    if missing:
        message = "object does not satisfy the strategy protocol"
        raise StrategyDefinitionError(
            message,
            context={
                "type": type(candidate).__name__,
                "missing": missing,
                "required": list(REQUIRED_MEMBERS),
            },
        )
    spec = candidate.spec  # type: ignore[attr-defined]
    if not isinstance(spec, StrategySpec):
        message = "a strategy's spec must be a StrategySpec"
        raise StrategyDefinitionError(
            message, context={"type": type(candidate).__name__, "found": type(spec).__name__}
        )
    if not callable(candidate.on_bar):  # type: ignore[attr-defined]
        message = "a strategy's on_bar must be callable"
        raise StrategyDefinitionError(message, context={"type": type(candidate).__name__})


def describe_strategy(strategy: object) -> dict[str, Any]:
    """Return what a run manifest records about a strategy.

    Args:
        strategy: The strategy, already validated.

    Returns:
        Its declaration, its class, and the optional hooks it implements. The
        hook list is part of the record because a run in which ``on_fill``
        existed and a run in which it did not are different runs.

    Example:
        >>> from aqrp.strategies.parameters import ParameterSchema
        >>> from aqrp.strategies.spec import StrategySpec
        >>> class Rule:
        ...     spec = StrategySpec.of(
        ...         strategy_id="demo",
        ...         version="1.0.0",
        ...         universe=("X",),
        ...         schema=ParameterSchema(),
        ...     )
        ...
        ...     def on_bar(self, context): ...
        ...     def finalize(self, context): ...
        >>> describe_strategy(Rule())["hooks"]
        ['finalize']
    """
    spec = getattr(strategy, "spec", None)
    return {
        "class": type(strategy).__name__,
        "module": type(strategy).__module__,
        "hooks": [hook for hook in OPTIONAL_HOOKS if callable(getattr(strategy, hook, None))],
        "spec": spec.describe() if spec is not None and hasattr(spec, "describe") else {},
    }
