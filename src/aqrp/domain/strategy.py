"""Strategies, as specifications.

As with indicators and features, the domain models here are **specifications**,
not executable objects. A :class:`Strategy` describes a trading rule completely
enough to rebuild and re-run it; the protocol that turns bars into signals lives
in :mod:`aqrp.strategies` and arrives with Module 011.

That split is what makes a recorded result reproducible. A stored strategy
specification survives a refactor of the code that executes it, and its
:meth:`Strategy.fingerprint` answers the question every optimiser asks
constantly: *have we already evaluated this exact rule?*

:class:`StrategyTemplate` is the parameterised family a search explores.
Instantiating a template with a parameter set produces a concrete
:class:`Strategy`, and the template records how many parameters were free -
which is the input to the multiple-testing correction that decides whether the
best result found means anything.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, ClassVar

from aqrp.core.clock import ensure_utc
from aqrp.core.errors import ValidationError
from aqrp.core.identifiers import content_id
from aqrp.domain.base import DomainModel
from aqrp.domain.enums import SignalType, StrategyType
from aqrp.domain.features import Feature
from aqrp.domain.timeframe import Timeframe

__all__ = ["Strategy", "StrategyRule", "StrategyTemplate"]


@dataclass(frozen=True, slots=True, kw_only=True)
class StrategyRule(DomainModel):
    """One condition of a strategy and the signal it produces.

    Rules are declarative on purpose. A rule expressed as a stored condition
    can be inspected by the validation layer, rendered into a report, and
    translated into another language - the MetaTrader export in Module 025
    depends on exactly that. A rule expressed only as Python could do none of
    them.

    Attributes:
        name: Rule name; unique within a strategy.
        condition: The condition, as an expression over feature names.
        signal_type: What the rule emits when the condition holds.
        priority: Evaluation order; lower runs first. Rules that can fire on
            the same bar need a deterministic order, or a replay of the same
            data can produce different trades.
        enabled: Whether the rule participates. Kept rather than removed so an
            ablation study can disable one rule and still record the full
            specification.
        parameters: Rule parameters. Excluded from equality; identity is
            carried by ``parameter_digest``.
        parameter_digest: Content digest of ``parameters``.
        description: Human-readable summary for reports.

    Example:
        >>> rule = StrategyRule(
        ...     name="rsi_oversold",
        ...     condition="rsi_14 < oversold_level",
        ...     signal_type=SignalType.ENTRY_LONG,
        ...     parameters={"oversold_level": 30},
        ... )
        >>> rule.is_entry_rule
        True
        >>> sorted(rule.referenced_names)
        ['oversold_level', 'rsi_14']
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    name: str
    condition: str
    signal_type: SignalType
    priority: int = 0
    enabled: bool = True
    parameters: dict[str, Any] = field(default_factory=dict, compare=False)
    parameter_digest: str = ""
    description: str = ""

    def _normalise(self) -> None:
        """Canonicalise the name and condition, and digest the parameters."""
        object.__setattr__(self, "name", self.name.strip())
        object.__setattr__(self, "condition", " ".join(self.condition.split()))
        if not self.parameter_digest:
            object.__setattr__(self, "parameter_digest", _digest(self.parameters, prefix="rul"))

    def _validate(self) -> None:
        """Check that the rule names itself and states a condition.

        Raises:
            ValidationError: If the name or condition is empty. A rule with no
                condition always fires, which is never what the author meant.
        """
        if not self.name:
            message = "strategy rule name must not be empty"
            raise ValidationError(message, context={"signal_type": str(self.signal_type)})
        if not self.condition:
            message = "strategy rule must state a condition"
            raise ValidationError(message, context={"rule": self.name})

    @property
    def is_entry_rule(self) -> bool:
        """Return whether the rule opens or increases exposure."""
        return self.signal_type.is_entry

    @property
    def is_exit_rule(self) -> bool:
        """Return whether the rule closes or reduces exposure."""
        return self.signal_type.is_exit

    @property
    def referenced_names(self) -> frozenset[str]:
        """Return the identifiers the condition refers to.

        Returns:
            Every bare identifier in the condition, excluding Python keywords
            and boolean literals. Used by the validation layer to confirm that
            a strategy's rules only reference features it actually declares -
            a rule referring to a feature that is never computed silently never
            fires.
        """
        import keyword  # noqa: PLC0415 - only needed by this property
        import re  # noqa: PLC0415 - only needed by this property

        tokens = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", self.condition))
        return frozenset(
            token
            for token in tokens
            if not keyword.iskeyword(token) and token not in {"True", "False", "None", "and", "or"}
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class Strategy(DomainModel):
    """A complete, concrete trading rule specification.

    Attributes:
        identifier: Stable key; derived from the specification's content when
            omitted, so two structurally identical strategies share an id and
            an optimiser can detect that it has already evaluated one.
        name: Human-readable name.
        strategy_type: Which family the rule belongs to. Drives which
            validation gates and regime checks apply.
        version: Specification version, for a rule that is deliberately
            revised.
        rules: The rules, evaluated in priority order.
        features: Feature specifications the rules read.
        symbols: Instruments the strategy trades.
        timeframe: The bar interval it operates on.
        parameters: Strategy-level parameters. Excluded from equality;
            identity is carried by ``parameter_digest``.
        parameter_digest: Content digest of ``parameters``.
        free_parameter_count: How many parameters were free during the search
            that produced this specification. Recorded because it, not the
            number of evaluations, is what the multiple-testing correction
            needs.
        created_at: When the specification was produced, UTC.
        template_id: The template this was instantiated from, when it was.
        tags: Free-form labels.
        description: Human-readable summary.
        metadata: Free-form annotations; excluded from equality.

    Example:
        >>> rule = StrategyRule(
        ...     name="entry", condition="rsi_14 < 30", signal_type=SignalType.ENTRY_LONG
        ... )
        >>> strategy = Strategy(
        ...     name="RSI reversion",
        ...     strategy_type=StrategyType.MEAN_REVERSION,
        ...     rules=(rule,),
        ...     symbols=("EURUSD",),
        ...     timeframe=Timeframe.parse("1h"),
        ... )
        >>> strategy.identifier.startswith("stg-")
        True
        >>> len(strategy.entry_rules)
        1
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    name: str
    strategy_type: StrategyType
    rules: tuple[StrategyRule, ...] = ()
    features: tuple[Feature, ...] = ()
    symbols: tuple[str, ...] = ()
    timeframe: Timeframe | None = None
    parameters: dict[str, Any] = field(default_factory=dict, compare=False)
    parameter_digest: str = ""
    free_parameter_count: int = 0
    identifier: str = ""
    version: str = "1.0.0"
    created_at: datetime | None = None
    template_id: str = ""
    tags: tuple[str, ...] = ()
    description: str = ""
    metadata: dict[str, str] = field(default_factory=dict, compare=False)

    def _normalise(self) -> None:
        """Canonicalise names, symbols and timestamps, and derive the identity."""
        object.__setattr__(self, "name", self.name.strip())
        object.__setattr__(self, "symbols", tuple(s.strip().upper() for s in self.symbols))
        if self.created_at is not None:
            object.__setattr__(self, "created_at", ensure_utc(self.created_at))
        if not self.parameter_digest:
            object.__setattr__(self, "parameter_digest", _digest(self.parameters, prefix="stp"))
        if not self.identifier:
            object.__setattr__(self, "identifier", self._derive_identifier())

    def _validate(self) -> None:
        """Check names, rule uniqueness, feature uniqueness and leak freedom.

        Raises:
            ValidationError: If the name is empty, a rule or feature name
                repeats, the free parameter count is negative, or a non-label
                feature declares look-ahead. The last is checked here as well
                as on the feature itself, because a strategy is the unit an
                optimiser evaluates and a leak must not survive assembly.
        """
        if not self.name:
            message = "strategy name must not be empty"
            raise ValidationError(message, context={"type": str(self.strategy_type)})
        if self.free_parameter_count < 0:
            message = "free parameter count cannot be negative"
            raise ValidationError(
                message, context={"strategy": self.name, "count": self.free_parameter_count}
            )

        rule_names = [rule.name for rule in self.rules]
        if len(set(rule_names)) != len(rule_names):
            message = "strategy rule names must be unique"
            raise ValidationError(message, context={"strategy": self.name, "rules": rule_names})

        feature_names = [feature.name for feature in self.features]
        if len(set(feature_names)) != len(feature_names):
            message = "strategy feature names must be unique"
            raise ValidationError(
                message, context={"strategy": self.name, "features": feature_names}
            )

        leaking = [feature.name for feature in self.features if not feature.is_leak_free]
        if leaking:
            message = "strategy declares input features that read future bars"
            raise ValidationError(
                message, context={"strategy": self.name, "features": sorted(leaking)}
            )

    def _derive_identifier(self) -> str:
        """Derive a content-addressed strategy identifier.

        Returns:
            An identifier stable across processes for an identical
            specification. The name is deliberately excluded: renaming a
            strategy does not make it a different rule, and an optimiser must
            recognise the duplicate.
        """
        return content_id(
            {
                "strategy_type": str(self.strategy_type),
                "version": self.version,
                "rules": [
                    {
                        "name": rule.name,
                        "condition": rule.condition,
                        "signal_type": str(rule.signal_type),
                        "priority": rule.priority,
                        "enabled": rule.enabled,
                        "parameters": rule.parameter_digest,
                    }
                    for rule in sorted(self.rules, key=lambda item: (item.priority, item.name))
                ],
                "features": sorted(feature.identifier for feature in self.features),
                "symbols": sorted(self.symbols),
                "timeframe": self.timeframe.canonical if self.timeframe else None,
                "parameters": self.parameter_digest,
            },
            prefix="stg",
        )

    @property
    def entry_rules(self) -> tuple[StrategyRule, ...]:
        """Return the enabled entry rules, in evaluation order."""
        return self._ordered(lambda rule: rule.is_entry_rule)

    @property
    def exit_rules(self) -> tuple[StrategyRule, ...]:
        """Return the enabled exit rules, in evaluation order."""
        return self._ordered(lambda rule: rule.is_exit_rule)

    @property
    def warmup_periods(self) -> int:
        """Return the bars needed before the strategy can produce a signal.

        Returns:
            The largest warm-up among the declared features. A study that
            starts measuring before this has elapsed measures initialisation.
        """
        if not self.features:
            return 0
        return max(feature.total_warmup for feature in self.features)

    @property
    def is_multi_symbol(self) -> bool:
        """Return whether the strategy trades more than one instrument."""
        return len(self.symbols) > 1

    def undeclared_references(self) -> frozenset[str]:
        """Return rule references that no declared feature or parameter supplies.

        Returns:
            Identifiers a rule reads that the strategy does not provide. A
            non-empty result means at least one rule can never fire, which is a
            defect that otherwise shows up as a strategy that simply never
            trades.
        """
        supplied = (
            {feature.name for feature in self.features}
            | set(self.parameters)
            | {"open", "high", "low", "close", "volume"}
        )
        for rule in self.rules:
            supplied |= set(rule.parameters)
        referenced: set[str] = set()
        for rule in self.rules:
            referenced |= rule.referenced_names
        return frozenset(referenced - supplied)

    def _ordered(self, predicate: Any) -> tuple[StrategyRule, ...]:
        """Return enabled rules matching a predicate, in evaluation order.

        Args:
            predicate: Test applied to each rule.

        Returns:
            The matching rules sorted by priority then name, so that two runs
            over the same specification evaluate them identically.
        """
        return tuple(
            sorted(
                (rule for rule in self.rules if rule.enabled and predicate(rule)),
                key=lambda item: (item.priority, item.name),
            )
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class StrategyTemplate(DomainModel):
    """A parameterised family of strategies.

    A template is what an optimiser searches. It declares which parameters are
    free, which lets the platform record the search's dimensionality alongside
    its result - the number an honest multiple-testing correction needs, and
    the number most backtest reports omit.

    Attributes:
        template_id: Stable key; derived from content when omitted.
        name: Human-readable name.
        strategy_type: Family the instantiated strategies belong to.
        rules: Rule templates, whose conditions reference free parameters.
        features: Feature specifications the rules read.
        free_parameters: Names of the parameters a search may vary.
        defaults: Default values for the free parameters. Excluded from
            equality; identity is carried by ``defaults_digest``.
        defaults_digest: Content digest of ``defaults``.
        version: Template version.
        description: Human-readable summary.

    Example:
        >>> template = StrategyTemplate(
        ...     name="RSI reversion",
        ...     strategy_type=StrategyType.MEAN_REVERSION,
        ...     rules=(
        ...         StrategyRule(
        ...             name="entry",
        ...             condition="rsi_14 < oversold",
        ...             signal_type=SignalType.ENTRY_LONG,
        ...         ),
        ...     ),
        ...     free_parameters=("oversold",),
        ...     defaults={"oversold": 30},
        ... )
        >>> strategy = template.instantiate({"oversold": 25})
        >>> strategy.parameters["oversold"]
        25
        >>> strategy.free_parameter_count
        1
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    name: str
    strategy_type: StrategyType
    rules: tuple[StrategyRule, ...] = ()
    features: tuple[Feature, ...] = ()
    free_parameters: tuple[str, ...] = ()
    defaults: dict[str, Any] = field(default_factory=dict, compare=False)
    defaults_digest: str = ""
    template_id: str = ""
    version: str = "1.0.0"
    description: str = ""

    def _normalise(self) -> None:
        """Canonicalise the name and derive the digests and identity."""
        object.__setattr__(self, "name", self.name.strip())
        if not self.defaults_digest:
            object.__setattr__(self, "defaults_digest", _digest(self.defaults, prefix="tpl"))
        if not self.template_id:
            object.__setattr__(
                self,
                "template_id",
                content_id(
                    {
                        "name": self.name,
                        "strategy_type": str(self.strategy_type),
                        "version": self.version,
                        "rules": sorted(rule.condition for rule in self.rules),
                        "free_parameters": sorted(self.free_parameters),
                    },
                    prefix="tmpl",
                ),
            )

    def _validate(self) -> None:
        """Check the name, the free-parameter set and the defaults.

        Raises:
            ValidationError: If the name is empty, a free parameter is declared
                twice, or a default is supplied for a parameter that is not
                free. The last would silently do nothing during a search, which
                is exactly the kind of quiet mistake a long sweep hides.
        """
        if not self.name:
            message = "strategy template name must not be empty"
            raise ValidationError(message, context={"type": str(self.strategy_type)})
        if len(set(self.free_parameters)) != len(self.free_parameters):
            message = "free parameter names must be unique"
            raise ValidationError(
                message, context={"template": self.name, "parameters": list(self.free_parameters)}
            )
        unknown = set(self.defaults) - set(self.free_parameters)
        if unknown:
            message = "default supplied for a parameter that is not declared free"
            raise ValidationError(
                message,
                context={
                    "template": self.name,
                    "unknown": sorted(unknown),
                    "free": sorted(self.free_parameters),
                },
            )

    @property
    def dimensionality(self) -> int:
        """Return how many parameters a search over this template may vary."""
        return len(self.free_parameters)

    def instantiate(
        self,
        parameters: dict[str, Any],
        *,
        name: str = "",
        symbols: tuple[str, ...] = (),
        timeframe: Timeframe | None = None,
        created_at: datetime | None = None,
    ) -> Strategy:
        """Produce a concrete strategy from a parameter set.

        Args:
            parameters: Values for the free parameters. Missing entries fall
                back to the template's defaults.
            name: Name for the instantiated strategy; defaults to the
                template's.
            symbols: Instruments the strategy will trade.
            timeframe: Bar interval it will operate on.
            created_at: When the instantiation happened.

        Returns:
            The concrete strategy, carrying the template's identifier and the
            free-parameter count.

        Raises:
            ValidationError: If a parameter is supplied that the template does
                not declare free, or a free parameter has neither a supplied
                value nor a default. Both are refused rather than defaulted,
                because a search silently exploring a different space than the
                author intended is the hardest kind of error to notice.
        """
        unknown = set(parameters) - set(self.free_parameters)
        if unknown:
            message = "parameter is not declared free by this template"
            raise ValidationError(
                message,
                context={
                    "template": self.name,
                    "unknown": sorted(unknown),
                    "free": sorted(self.free_parameters),
                },
            )

        resolved = {**self.defaults, **parameters}
        missing = set(self.free_parameters) - set(resolved)
        if missing:
            message = "free parameter has neither a value nor a default"
            raise ValidationError(
                message, context={"template": self.name, "missing": sorted(missing)}
            )

        return Strategy(
            name=name or self.name,
            strategy_type=self.strategy_type,
            rules=self.rules,
            features=self.features,
            symbols=symbols,
            timeframe=timeframe,
            parameters=resolved,
            free_parameter_count=self.dimensionality,
            created_at=created_at,
            template_id=self.template_id,
            version=self.version,
            description=self.description,
        )


def _digest(parameters: dict[str, Any], *, prefix: str) -> str:
    """Return a content digest of a parameter mapping.

    Args:
        parameters: The parameters to digest.
        prefix: Short marker identifying what was digested.

    Returns:
        A stable identifier, or an empty string when there are no parameters.
    """
    if not parameters:
        return ""
    return content_id(dict(sorted(parameters.items())), prefix=prefix)
