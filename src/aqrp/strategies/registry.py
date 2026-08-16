"""Name-to-implementation lookup, and deliberately nothing more.

A registry is what lets a run be reconstructed from a record: a stored result
names ``ma_crossover`` at version ``1.0.0`` with a parameter fingerprint, and
:meth:`StrategyRegistry.create` turns that back into the object that produced it.
Without one, reproducing a six-month-old result means finding the module the
author happened to put the class in.

**It is a lookup, not a catalogue of candidates.** There is no ranking, no
scoring, no filtering by performance, no sampling, no iteration over
parameterisations and no notion of a "best" entry. The registry cannot be
enumerated in any order but the one its names sort in, because an order is the
first half of a selection and a selection with no record is the failure the
platform's boundaries exist to prevent. Choosing *which* strategy to run is a
caller's act; choosing it automatically is Modules 019 and 022, which are
numbered above this one and forbidden to it.

**Registration is by class, not by instance.** A registered strategy is a
*family* - the rule at whatever parameters a caller supplies - and an instance
is one member of it. Registering instances would make the registry a store of
configurations, which is an experiment record's job and Module 022's.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.strategies.errors import StrategyDefinitionError
from aqrp.strategies.identity import validate_identifier
from aqrp.strategies.parameters import ParameterSchema

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from aqrp.strategies.protocol import Strategy

__all__ = ["STRATEGIES", "StrategyEntry", "StrategyRegistry", "register_strategy"]

#: Human-readable output. Aliased because :meth:`StrategyRegistry.list` shadows
#: the builtin inside the class body, so ``list[str]`` there would name the
#: method rather than the type.
Lines = list[str]


@dataclass(frozen=True, slots=True, kw_only=True)
class StrategyEntry:
    """One registered strategy family.

    Attributes:
        strategy_id: The stable slug the family is looked up by.
        version: The revision of its code.
        summary: One sentence saying what it does.
        parameters: The parameters it accepts.
        factory: The class, called with a universe and parameters to build one
            member of the family.
    """

    strategy_id: str
    version: str
    summary: str
    parameters: ParameterSchema
    factory: type[Any]

    def create(self, *, universe: Sequence[str], **parameters: Any) -> Strategy:
        """Build one member of this family.

        Args:
            universe: The instruments to trade.
            **parameters: The rule's parameters; every one omitted takes its
                published default.

        Returns:
            The strategy.

        Raises:
            StrategyParameterError: If a parameter is invalid.
            StrategyDefinitionError: If the declaration is invalid.
        """
        built: Strategy = self.factory(universe=universe, **parameters)
        return built

    def describe(self) -> dict[str, Any]:
        """Return the entry as a JSON-ready mapping."""
        return {
            "strategy_id": self.strategy_id,
            "version": self.version,
            "summary": self.summary,
            "parameters": self.parameters.describe(),
            "class": self.factory.__name__,
            "module": self.factory.__module__,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.strategy_id}@{self.version} - {self.summary}"


class StrategyRegistry:
    """Every strategy family the platform can name.

    Example:
        >>> from aqrp.strategies.base import SignalStrategy
        >>> from aqrp.strategies.enums import Signal
        >>> class Demo(SignalStrategy):
        ...     STRATEGY_ID = "demo_rule"
        ...     VERSION = "1.0.0"
        ...     SUMMARY = "A demonstration rule."
        ...
        ...     def decide(self, context, symbol):
        ...         return Signal.HOLD
        >>> registry = StrategyRegistry()
        >>> registry.register(Demo)
        >>> registry.list()
        ('demo_rule',)
        >>> registry.create("demo_rule", universe=("X",)).spec.identity.label
        'demo_rule@1.0.0'
    """

    __slots__ = ("_entries",)

    def __init__(self) -> None:
        """Create an empty registry."""
        self._entries: dict[str, StrategyEntry] = {}

    def __len__(self) -> int:
        """Return how many families are registered."""
        return len(self._entries)

    def __contains__(self, strategy_id: object) -> bool:
        """Return whether a family is registered."""
        return strategy_id in self._entries

    def __iter__(self) -> Iterator[StrategyEntry]:
        """Iterate the entries in sorted identifier order.

        Sorted rather than in registration order: an iteration order that
        depended on which modules had been imported would make a caller's choice
        depend on an import.
        """
        return iter(self._entries[name] for name in sorted(self._entries))

    def register(self, factory: type[Any], *, replace: bool = False) -> None:
        """Register a strategy class.

        Args:
            factory: The class. It must carry ``STRATEGY_ID``, ``VERSION`` and
                ``PARAMETERS``, which :class:`~aqrp.strategies.base.BaseStrategy`
                declares.
            replace: Whether to replace an existing registration. ``False`` by
                default: two rules quietly sharing an identifier would make
                every stored result naming it ambiguous.

        Raises:
            StrategyDefinitionError: If the class does not carry the required
                declarations, if the identifier or version is malformed, or if
                the identifier is already registered and ``replace`` is false.
        """
        strategy_id = str(getattr(factory, "STRATEGY_ID", "") or "")
        version = str(getattr(factory, "VERSION", "") or "")
        validate_identifier(strategy_id, field="strategy_id")
        validate_identifier(version, field="version")
        schema = getattr(factory, "PARAMETERS", None)
        if not isinstance(schema, ParameterSchema):
            message = "a registered strategy must declare a ParameterSchema"
            raise StrategyDefinitionError(
                message,
                context={"strategy_id": strategy_id, "class": factory.__name__},
            )
        if strategy_id in self._entries and not replace:
            existing = self._entries[strategy_id]
            message = "a strategy with this identifier is already registered"
            raise StrategyDefinitionError(
                message,
                context={
                    "strategy_id": strategy_id,
                    "registered": existing.factory.__name__,
                    "offered": factory.__name__,
                    "hint": "pass replace=True to supersede it deliberately",
                },
            )
        self._entries[strategy_id] = StrategyEntry(
            strategy_id=strategy_id,
            version=version,
            summary=str(getattr(factory, "SUMMARY", "") or ""),
            parameters=schema,
            factory=factory,
        )

    def unregister(self, strategy_id: str) -> StrategyEntry:
        """Remove a registration and return it.

        Args:
            strategy_id: The family's identifier.

        Returns:
            The removed entry.

        Raises:
            StrategyDefinitionError: If it is not registered.
        """
        entry = self._entries.pop(strategy_id, None)
        if entry is None:
            raise self._unknown(strategy_id)
        return entry

    def get(self, strategy_id: str) -> StrategyEntry:
        """Return one registration.

        Args:
            strategy_id: The family's identifier.

        Returns:
            The entry.

        Raises:
            StrategyDefinitionError: If it is not registered, naming what is.
        """
        entry = self._entries.get(strategy_id)
        if entry is None:
            raise self._unknown(strategy_id)
        return entry

    def create(self, strategy_id: str, *, universe: Sequence[str], **parameters: Any) -> Strategy:
        """Build one member of a registered family.

        Args:
            strategy_id: The family's identifier.
            universe: The instruments to trade.
            **parameters: The rule's parameters.

        Returns:
            The strategy.

        Raises:
            StrategyDefinitionError: If the family is not registered.
            StrategyParameterError: If a parameter is invalid.
        """
        return self.get(strategy_id).create(universe=universe, **parameters)

    def list(self) -> tuple[str, ...]:
        """Return every registered identifier, sorted."""
        return tuple(sorted(self._entries))

    def describe(self) -> dict[str, Any]:
        """Return every registration as a JSON-ready mapping."""
        return {"strategies": [entry.describe() for entry in self]}

    def lines(self) -> Lines:
        """Return every registration as human-readable lines."""
        return [f"  {entry}" for entry in self]

    def _unknown(self, strategy_id: str) -> StrategyDefinitionError:
        """Return the failure for an identifier nobody registered.

        Args:
            strategy_id: What was asked for.

        Returns:
            The error, ready to raise.
        """
        message = "no strategy is registered under that identifier"
        return StrategyDefinitionError(
            message, context={"strategy_id": strategy_id, "registered": list(self.list())}
        )

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"StrategyRegistry({len(self._entries)} strategies)"


#: The platform's registry. The reference catalogue registers into it on import
#: of :mod:`aqrp.strategies.catalogue`; a deployment registers its own rules the
#: same way, through :func:`register_strategy`.
STRATEGIES = StrategyRegistry()


def register_strategy(factory: type[Any]) -> type[Any]:
    """Register a strategy class in :data:`STRATEGIES` and return it.

    Args:
        factory: The class.

    Returns:
        The same class, so this reads as a decorator.

    Raises:
        StrategyDefinitionError: If the declaration is invalid or the identifier
            is already taken.

    Example:
        >>> from aqrp.strategies.base import SignalStrategy
        >>> from aqrp.strategies.enums import Signal
        >>> @register_strategy
        ... class Example(SignalStrategy):
        ...     STRATEGY_ID = "example_rule"
        ...     VERSION = "1.0.0"
        ...     SUMMARY = "Registered on import."
        ...
        ...     def decide(self, context, symbol):
        ...         return Signal.HOLD
        >>> "example_rule" in STRATEGIES
        True
        >>> _ = STRATEGIES.unregister("example_rule")
    """
    STRATEGIES.register(factory)
    return factory
