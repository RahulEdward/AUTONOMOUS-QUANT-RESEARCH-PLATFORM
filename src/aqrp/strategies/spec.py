"""What a strategy declares about itself, before it is asked anything.

A rule that is only a function is unrunnable in a research programme. Nobody can
say which indicators to build for it, how many leading bars its answers are
meaningless on, which instruments it applies to, or whether the result on disk
came from this version of it. :class:`StrategySpec` is that declaration, and
everything in the module depends on it: the runner builds the columns from it,
gates warm-up on it, restricts the context to it, and puts its identity in the
run manifest.

**Dependencies are declared, not discovered.** A rule names the Module 012
indicators and Module 011 features it reads. It does not compute them - there is
no rolling arithmetic anywhere in this package, and an architecture test reads
the source to keep it that way - and it cannot read a column it did not declare,
because :class:`~aqrp.strategies.context.DecisionContext` refuses one.

**Warm-up is composed, never written down.** It is the longest of the declared
indicators' warm-ups, the declared features' warm-up and the rule's own stated
history requirement. An author who wrote ``warmup = 30`` beside a two-hundred
period average would be wrong silently and in the profitable direction, because
the first hundred and seventy decisions would be taken on ``nan``.

**A specification is a value.** Frozen, hashable, fingerprinted. Two
specifications that differ anywhere - one parameter, one instrument, one
indicator version - are two different strategies with two different identities.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.features.spec import FeatureSpec
from aqrp.indicators.contract import BoundIndicator
from aqrp.strategies.errors import StrategyDefinitionError, UniverseError
from aqrp.strategies.identity import StrategyIdentity, normalise_universe, validate_identifier
from aqrp.strategies.parameters import ParameterSchema, StrategyParameters
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = ["Dependencies", "StrategySpec"]


@dataclass(frozen=True, slots=True, kw_only=True)
class Dependencies:
    """The inputs a strategy declares, and the warm-up they compose to.

    Attributes:
        indicators: Module 012 conventions, already bound to their parameters.
            Bound rather than named, because ``rsi`` is not a dependency and
            ``rsi(period=14)`` is: the warm-up, the column name and the identity
            all follow from the parameters.
        features: Module 011 specifications. One column each, named by
            :attr:`~aqrp.features.spec.FeatureSpec.name`; a feature producing
            several columns is declared once per column with an alias.
        history: How many completed bars the rule needs before its own logic is
            meaningful, independent of any indicator. A rule comparing this
            close with the previous one declares ``1``.

    Example:
        >>> from aqrp.indicators import INDICATORS
        >>> deps = Dependencies(
        ...     indicators=(INDICATORS.bind("sma", period=10), INDICATORS.bind("sma", period=30)),
        ...     history=1,
        ... )
        >>> deps.warmup
        29
        >>> deps.indicator_columns()
        ('indicator_sma_10', 'indicator_sma_30')
    """

    indicators: tuple[BoundIndicator, ...] = ()
    features: tuple[FeatureSpec, ...] = ()
    history: int = 0

    def __post_init__(self) -> None:
        """Validate the declaration.

        Raises:
            StrategyDefinitionError: If a dependency is of the wrong type, if
                two dependencies would produce the same column - which would
                make one of them silently unreachable - or if the history
                requirement is negative.
        """
        # Annotated as `object` so the guard survives type narrowing: the point
        # of it is a caller who did *not* type-check, and mypy would otherwise
        # prove the branch unreachable and stop compiling it.
        declared_indicators: tuple[object, ...] = self.indicators
        for indicator in declared_indicators:
            if not isinstance(indicator, BoundIndicator):
                message = "a declared indicator must be bound through the Module 012 registry"
                raise StrategyDefinitionError(
                    message,
                    context={"found": type(indicator).__name__, "hint": "use INDICATORS.bind(...)"},
                )
        declared_features: tuple[object, ...] = self.features
        for feature in declared_features:
            if not isinstance(feature, FeatureSpec):
                message = "a declared feature must be a Module 011 FeatureSpec"
                raise StrategyDefinitionError(
                    message,
                    context={"found": type(feature).__name__, "hint": "use FeatureSpec.of(...)"},
                )
        if self.history < 0:
            message = "a strategy cannot require a negative number of prior bars"
            raise StrategyDefinitionError(message, context={"history": self.history})
        columns = [*self.indicator_columns(), *self.feature_columns()]
        if len(set(columns)) != len(columns):
            message = "two declared dependencies produce the same column"
            raise StrategyDefinitionError(message, context={"columns": sorted(columns)})

    @property
    def warmup(self) -> int:
        """Return the first replay index at which every dependency is ready.

        Returns:
            The longest of the declared indicators' warm-ups, the features'
            composed warm-up and the rule's own history requirement. Composed
            here rather than stated by an author, for the reason the module
            docstring gives.
        """
        longest = self.history
        for indicator in self.indicators:
            longest = max(longest, indicator.warmup)
        if self.features:
            from aqrp.features import FeaturePipeline  # noqa: PLC0415 - heavy import, on demand

            longest = max(longest, FeaturePipeline.of(*self.features).warmup)
        return longest

    def indicator_columns(self) -> tuple[str, ...]:
        """Return every column the declared indicators produce, in order."""
        return tuple(column for indicator in self.indicators for column in indicator.column_names())

    def feature_columns(self) -> tuple[str, ...]:
        """Return every column the declared features produce, in order."""
        return tuple(feature.name for feature in self.features)

    def is_empty(self) -> bool:
        """Return whether the rule reads nothing but raw bars."""
        return not self.indicators and not self.features

    def fingerprint(self) -> str:
        """Return the digest identifying this dependency set.

        Returns:
            A hex digest over each indicator's name, **version** and parameters,
            each feature's fingerprint, and the history requirement. The
            indicator version is inside it deliberately: Module 012 versions its
            conventions so that a change to what "RSI(14)" means is visible, and
            a strategy identity that ignored it would let a rule become a
            different rule without anybody editing it.
        """
        return hash_value(
            {
                "indicators": [
                    {
                        "name": indicator.name,
                        "version": indicator.version,
                        "parameters": indicator.as_dict(),
                        "columns": list(indicator.column_names()),
                    }
                    for indicator in self.indicators
                ],
                "features": [feature.fingerprint() for feature in self.features],
                "history": self.history,
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the declaration as a JSON-ready mapping."""
        return {
            "indicators": [
                {
                    "name": indicator.name,
                    "version": indicator.version,
                    "parameters": indicator.as_dict(),
                    "warmup": indicator.warmup,
                    "columns": list(indicator.column_names()),
                }
                for indicator in self.indicators
            ],
            "features": [feature.describe() for feature in self.features],
            "history": self.history,
            "warmup": self.warmup,
            "fingerprint": self.fingerprint(),
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class StrategySpec:
    """One strategy configuration, completely declared.

    Attributes:
        strategy_id: A stable lowercase slug.
        version: The revision of the rule's code.
        summary: One sentence saying what the rule does.
        universe: The instruments it trades, canonical and sorted.
        parameters: The bound, validated parameterisation.
        dependencies: The indicators and features it reads.
        session_calendar: The Module 008 asset class whose sessions the rule is
            aware of, empty when it is not session-aware. Named rather than
            built here, because Module 008 owns calendars and a second
            implementation of one is the failure that module exists to prevent.

    Example:
        >>> from aqrp.indicators import INDICATORS
        >>> from aqrp.strategies.parameters import Parameter, ParameterSchema
        >>> schema = ParameterSchema(parameters=(Parameter.integer("period", 10, "Window."),))
        >>> spec = StrategySpec.of(
        ...     strategy_id="demo",
        ...     version="1.0.0",
        ...     summary="A demonstration rule.",
        ...     universe=("eurusd",),
        ...     schema=schema,
        ...     values={"period": 20},
        ...     dependencies=Dependencies(indicators=(INDICATORS.bind("sma", period=20),)),
        ... )
        >>> spec.universe
        ('EURUSD',)
        >>> spec.warmup
        19
        >>> spec.identity.label
        'demo@1.0.0'
        >>> spec.trades("EURUSD"), spec.trades("GBPUSD")
        (True, False)
    """

    strategy_id: str
    version: str
    summary: str = ""
    universe: tuple[str, ...]
    parameters: StrategyParameters
    dependencies: Dependencies = field(default_factory=Dependencies)
    session_calendar: str = ""

    def __post_init__(self) -> None:
        """Validate the specification.

        Raises:
            StrategyDefinitionError: If the identifier or the version is
                malformed, or the universe is empty or holds a duplicate.
        """
        validate_identifier(self.strategy_id, field="strategy_id")
        validate_identifier(self.version, field="version")
        object.__setattr__(self, "universe", normalise_universe(self.universe))

    @classmethod
    def of(
        cls,
        *,
        strategy_id: str,
        version: str,
        summary: str = "",
        universe: Sequence[str],
        schema: ParameterSchema | None = None,
        values: Mapping[str, Any] | None = None,
        dependencies: Dependencies | None = None,
        session_calendar: str = "",
    ) -> StrategySpec:
        """Build a specification, validating the parameters against the schema.

        Args:
            strategy_id: A stable lowercase slug.
            version: The revision of the rule's code.
            summary: One sentence saying what the rule does.
            universe: The instruments it trades.
            schema: The parameter declaration; an empty schema when omitted.
            values: The caller's parameters; every declared parameter absent
                from them takes its published default.
            dependencies: The indicators and features the rule reads.
            session_calendar: The Module 008 asset class whose sessions the rule
                is aware of.

        Returns:
            The specification.

        Raises:
            StrategyParameterError: If a parameter is undeclared, of the wrong
                type, outside its bounds, or violates a constraint.
            StrategyDefinitionError: If any other part of the declaration is
                invalid.
        """
        declaration = schema if schema is not None else ParameterSchema()
        return cls(
            strategy_id=strategy_id,
            version=version,
            summary=summary,
            universe=tuple(universe),
            parameters=StrategyParameters.of(declaration, values or {}),
            dependencies=dependencies if dependencies is not None else Dependencies(),
            session_calendar=session_calendar,
        )

    @property
    def identity(self) -> StrategyIdentity:
        """Return what identifies this configuration, reproducibly."""
        return StrategyIdentity(
            strategy_id=self.strategy_id,
            version=self.version,
            parameters=self.parameters.fingerprint(),
            universe=self.universe,
            dependencies=self.dependencies.fingerprint(),
        )

    @property
    def warmup(self) -> int:
        """Return the first replay index at which the rule may decide."""
        return self.dependencies.warmup

    @property
    def is_multi_instrument(self) -> bool:
        """Return whether the declared universe holds more than one instrument."""
        return len(self.universe) > 1

    def trades(self, symbol: str) -> bool:
        """Return whether an instrument is in the declared universe.

        Args:
            symbol: The instrument.

        Returns:
            Whether the rule declared it.
        """
        return symbol.strip().upper() in self.universe

    def require(self, symbol: str) -> str:
        """Return an instrument's canonical symbol, refusing an undeclared one.

        Args:
            symbol: The instrument.

        Returns:
            The canonical symbol.

        Raises:
            UniverseError: If the rule did not declare it, naming what it did.
        """
        canonical = symbol.strip().upper()
        if canonical not in self.universe:
            message = "this strategy did not declare that instrument"
            raise UniverseError(
                message,
                context={
                    "strategy_id": self.strategy_id,
                    "symbol": canonical,
                    "universe": list(self.universe),
                },
            )
        return canonical

    def indicator_entries(self) -> tuple[BoundIndicator, ...]:
        """Return the declared indicators, for a Module 013 request.

        Returns:
            The bound indicators, in declaration order. Handed straight to
            :class:`~aqrp.engine.request.BacktestRequest`, so the columns a run
            builds are exactly the ones the rule declared - no more, which would
            cost time, and no fewer, which would fail on the first bar.
        """
        return self.dependencies.indicators

    def feature_entries(self) -> tuple[FeatureSpec, ...]:
        """Return the declared features, for a Module 013 request."""
        return self.dependencies.features

    def validate_data(self, symbols: Sequence[str]) -> None:
        """Check that a run's data covers the declared universe.

        Args:
            symbols: The instruments the run carries.

        Raises:
            StrategyDefinitionError: If any declared instrument is missing.
                Refused before the run starts: a multi-instrument rule silently
                given one instrument produces a result that is not the rule.

        Example:
            >>> from aqrp.strategies.parameters import ParameterSchema
            >>> spec = StrategySpec.of(
            ...     strategy_id="pair",
            ...     version="1.0.0",
            ...     universe=("A", "B"),
            ...     schema=ParameterSchema(),
            ... )
            >>> spec.validate_data(["A"])
            Traceback (most recent call last):
                ...
            aqrp.strategies.errors.StrategyDefinitionError: the run does not carry every ...
        """
        available = {symbol.strip().upper() for symbol in symbols}
        missing = sorted(set(self.universe) - available)
        if missing:
            message = "the run does not carry every instrument this strategy declared"
            raise StrategyDefinitionError(
                message,
                context={
                    "strategy_id": self.strategy_id,
                    "missing": missing,
                    "universe": list(self.universe),
                    "available": sorted(available),
                },
            )

    def describe(self) -> dict[str, Any]:
        """Return the whole declaration as a JSON-ready mapping.

        Returns:
            Identity, universe, parameters, dependencies and warm-up -
            everything a run manifest, a report and a stored record need to say
            which rule produced a number.
        """
        return {
            "identity": self.identity.describe(),
            "summary": self.summary,
            "universe": list(self.universe),
            "parameters": self.parameters.describe(),
            "dependencies": self.dependencies.describe(),
            "warmup": self.warmup,
            "session_calendar": self.session_calendar,
        }

    def lines(self) -> list[str]:
        """Return the declaration as human-readable lines."""
        return [
            f"{self.identity}",
            *([f"  {self.summary}"] if self.summary else []),
            f"  universe: {', '.join(self.universe)}",
            f"  warmup: {self.warmup} bar(s)",
            *self.parameters.lines(),
            *[f"  indicator {indicator}" for indicator in self.dependencies.indicators],
            *[f"  feature {feature}" for feature in self.dependencies.features],
        ]

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.identity} on {', '.join(self.universe)}"
