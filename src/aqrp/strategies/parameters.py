"""Typed strategy parameters, and what they are never allowed to become.

A strategy parameter is the same kind of object an indicator parameter is: a
name, a type, a published default, bounds, a sentence saying what it controls,
and sometimes a rule relating it to another one. Module 012 already declares
that object, validates it and renders it, so this module **reuses it** rather
than growing a second one. :class:`~aqrp.indicators.parameters.Parameter`,
:class:`~aqrp.indicators.parameters.ParameterSchema`,
:class:`~aqrp.indicators.parameters.Constraint` and their enumerations are
re-exported here so that a strategy author imports from one place; they are the
same classes, not parallel ones, and a schema built for an indicator is a valid
strategy schema.

What this module adds is the *bound* half: :class:`StrategyParameters`, a frozen,
hashable, fingerprintable record of one complete validated parameterisation. It
is what a strategy's identity is computed from, and it is why two configurations
of the same rule are two different strategies rather than one strategy that
behaved differently.

**Nothing here searches, and nothing here corrects.** ``period = 20`` means
exactly twenty. A parameter outside its bounds is refused rather than clamped, a
parameter of the wrong type is refused rather than coerced, and an undeclared
parameter is refused rather than ignored. There is no method on any object in
this module that returns a *different* parameterisation, no range, no grid, no
neighbourhood and no sampler - a parameter space is Module 020's subject and it
is deliberately not expressible here.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.core.errors import ValidationError
from aqrp.indicators.parameters import (
    Constraint,
    Parameter,
    ParameterSchema,
    ParameterType,
    Relation,
)
from aqrp.strategies.errors import StrategyParameterError
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

__all__ = [
    "Constraint",
    "Parameter",
    "ParameterSchema",
    "ParameterType",
    "Relation",
    "StrategyParameters",
]


@dataclass(frozen=True, slots=True)
class StrategyParameters:
    """One complete, validated parameterisation of one strategy.

    Attributes:
        schema: The declaration every value here satisfies.
        values: The complete parameter set as sorted pairs. Sorted because a
            mapping is neither hashable nor order-stable, and two callers who
            named their parameters in different orders must produce one identity
            rather than two.

    Example:
        >>> schema = ParameterSchema(
        ...     parameters=(
        ...         Parameter.integer("fast", 10, "Fast length."),
        ...         Parameter.integer("slow", 30, "Slow length."),
        ...     ),
        ...     constraints=(Constraint.ordered("fast", "slow", reason="fast must be shorter"),),
        ... )
        >>> bound = StrategyParameters.of(schema, {"slow": 40})
        >>> bound.integer("fast"), bound.integer("slow")
        (10, 40)
        >>> bound.as_dict()
        {'fast': 10, 'slow': 40}
        >>> bound.fingerprint() == StrategyParameters.of(schema, {"slow": 40}).fingerprint()
        True
        >>> bound.fingerprint() == StrategyParameters.of(schema, {"slow": 41}).fingerprint()
        False
    """

    schema: ParameterSchema
    values: tuple[tuple[str, Any], ...] = ()

    @classmethod
    def of(cls, schema: ParameterSchema, values: Mapping[str, Any]) -> StrategyParameters:
        """Validate a caller's parameters against a schema and bind them.

        Args:
            schema: The declaration.
            values: What the caller supplied. Every declared parameter absent
                from it takes its published default.

        Returns:
            The complete, validated parameterisation.

        Raises:
            StrategyParameterError: If a parameter is not declared, is of the
                wrong type, falls outside its bounds, or violates a constraint.
                Nothing is corrected: the whole value of a typed parameter is
                that ``period = 20`` cannot quietly become nineteen.

        Example:
            >>> schema = ParameterSchema(
            ...     parameters=(Parameter.integer("period", 20, "Window.", minimum=2),)
            ... )
            >>> StrategyParameters.of(schema, {"period": 1})
            Traceback (most recent call last):
                ...
            aqrp.strategies.errors.StrategyParameterError: a strategy parameter was refused ...
        """
        try:
            resolved = schema.validate(values)
        except ValidationError as exc:
            message = "a strategy parameter was refused"
            raise StrategyParameterError(
                message,
                context={
                    "declared": list(schema.names()),
                    "supplied": sorted(values),
                    **exc.context,
                },
                cause=exc,
            ) from exc
        return cls(schema=schema, values=tuple(sorted(resolved.items())))

    def __len__(self) -> int:
        """Return how many parameters are bound."""
        return len(self.values)

    def __iter__(self) -> Iterator[str]:
        """Iterate the parameter names in sorted order."""
        return iter(name for name, _ in self.values)

    def __contains__(self, name: object) -> bool:
        """Return whether a parameter is bound."""
        return any(bound == name for bound, _ in self.values)

    def __getitem__(self, name: str) -> Any:
        """Return one parameter's value.

        Args:
            name: The parameter name.

        Returns:
            The bound value.

        Raises:
            StrategyParameterError: If the strategy does not declare it, naming
                what it does declare.
        """
        for bound, value in self.values:
            if bound == name:
                return value
        message = "this strategy does not declare that parameter"
        raise StrategyParameterError(
            message, context={"parameter": name, "declared": list(self.schema.names())}
        )

    def integer(self, name: str) -> int:
        """Return one parameter as an integer.

        Args:
            name: The parameter name.

        Returns:
            The value.

        Raises:
            StrategyParameterError: If the strategy does not declare it.
        """
        return int(self[name])

    def real(self, name: str) -> float:
        """Return one parameter as a float.

        Args:
            name: The parameter name.

        Returns:
            The value.

        Raises:
            StrategyParameterError: If the strategy does not declare it.
        """
        return float(self[name])

    def text(self, name: str) -> str:
        """Return one parameter as a string.

        Args:
            name: The parameter name.

        Returns:
            The value.

        Raises:
            StrategyParameterError: If the strategy does not declare it.
        """
        return str(self[name])

    def flag(self, name: str) -> bool:
        """Return one parameter as a boolean.

        Args:
            name: The parameter name.

        Returns:
            The value.

        Raises:
            StrategyParameterError: If the strategy does not declare it.
        """
        return bool(self[name])

    def as_dict(self) -> dict[str, Any]:
        """Return the parameters as a mapping.

        Returns:
            A new dictionary in sorted order, so a caller cannot mutate the
            binding through it.
        """
        return dict(self.values)

    def fingerprint(self) -> str:
        """Return the digest identifying this parameterisation.

        Returns:
            A hex digest over the sorted name-value pairs. Two parameterisations
            that differ anywhere produce different digests, which is what makes
            "the same strategy at different settings" two identifiable things
            rather than one ambiguous one.
        """
        return hash_value({"parameters": [list(pair) for pair in self.values]})

    def describe(self) -> dict[str, Any]:
        """Return the declaration and the bound values, JSON-ready.

        Returns:
            The schema's description, the bound values and their fingerprint -
            everything a record needs to reconstruct this parameterisation.
        """
        return {
            "schema": self.schema.describe(),
            "values": dict(self.values),
            "fingerprint": self.fingerprint(),
        }

    def lines(self) -> list[str]:
        """Return the bound parameters as human-readable lines.

        Returns:
            One line per parameter, in sorted order.
        """
        return [f"  {name} = {value!r}" for name, value in self.values]

    def __str__(self) -> str:
        """Return a compact rendering, as a caller would have written it."""
        return ", ".join(f"{name}={value!r}" for name, value in self.values)
