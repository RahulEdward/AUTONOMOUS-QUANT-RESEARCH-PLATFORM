"""Indicator parameters: typed, bounded, and checked against each other.

An indicator's parameters are the part of it a study actually varies, and they
are the part a study most often gets wrong. A Bollinger band computed with a
multiplier of ``-2`` is a band drawn inside out; a MACD whose fast period
exceeds its slow one is a MACD with its sign reversed; a fourteen-period average
asked for over thirteen bars is a column of ``nan`` nobody investigates.

None of those raises anywhere else in the platform, so they are refused here::

    schema = ParameterSchema(
        parameters=(
            Parameter.integer("fast", 12, "Length of the fast average.", minimum=1),
            Parameter.integer("slow", 26, "Length of the slow average.", minimum=1),
        ),
        constraints=(Constraint.ordered("fast", "slow", reason="a fast average must be shorter"),),
    )
    schema.validate({"fast": 26, "slow": 12})  # ValidationError

**Nothing is silently corrected.** A multiplier of ``-2`` is not clamped to
``2`` and a period of ``0`` is not promoted to ``1``. A study that reported one
parameterisation and computed another is worse than a study that failed, because
only one of the two is visible.

**A parameter the schema does not declare is refused too.** ``perid=14`` that
silently used the default is the same failure in a different disguise, and it is
the one a typo produces. The check lives here as well as in Module 011's
:meth:`~aqrp.features.registry.FeatureDefinition.resolve`, because an indicator
can be bound directly without going through a pipeline.

**Types are checked, not coerced.** The one exception is an integral ``float``
where an integer is wanted: ``14.0`` and ``14`` denote the same period, and JSON
has no integer type, so refusing the first would make every stored specification
unreadable. ``14.5`` is refused, because that is a value change rather than a
representation.
"""

from __future__ import annotations

import enum
import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.core.errors import ValidationError

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

__all__ = [
    "Constraint",
    "Parameter",
    "ParameterSchema",
    "ParameterType",
    "Relation",
]


class ParameterType(enum.StrEnum):
    """What kind of value a parameter holds.

    Four kinds rather than arbitrary Python types: every indicator parameter in
    the catalogue is a window length, a multiplier, a named choice or a switch,
    and a schema that could express anything could not be rendered in a table or
    validated from JSON.
    """

    INTEGER = "integer"
    """A whole number - a period, a horizon, a bin count."""

    REAL = "real"
    """A finite real number - a standard-deviation multiplier, a threshold."""

    TEXT = "text"
    """One of a stated set of names - a price source, an estimator."""

    FLAG = "flag"
    """A switch. Rare deliberately: a boolean parameter that changes the
    *formula* is two indicators wearing one name."""


class Relation(enum.StrEnum):
    """How two parameters must compare."""

    LESS_THAN = "less_than"
    """The left parameter must be strictly below the right one."""

    LESS_OR_EQUAL = "less_or_equal"
    """The left parameter must not exceed the right one."""

    DIFFERENT = "different"
    """The two parameters must not be equal."""


@dataclass(frozen=True, slots=True)
class Parameter:
    """One typed, bounded indicator parameter.

    Attributes:
        name: The parameter name, as a caller writes it.
        kind: What sort of value it holds.
        default: The published default. Part of the convention: an indicator
            whose default is not the one practitioners mean by its name is an
            indicator under the wrong name.
        description: One sentence saying what it controls.
        minimum: Smallest permitted value, inclusive. Ignored for text and flags.
        maximum: Largest permitted value, inclusive.
        choices: Permitted values, for a text parameter.

    Example:
        >>> period = Parameter.integer("period", 14, "Averaging length.", minimum=1)
        >>> period.validate(20)
        20
        >>> period.validate(14.0)  # an integral float is a representation, not a value
        14
    """

    name: str
    kind: ParameterType
    default: Any
    description: str
    minimum: float | None = None
    maximum: float | None = None
    choices: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Validate the declaration itself.

        Raises:
            ValidationError: If the name or description is empty, if a text
                parameter states no choices, if the bounds are inverted, or if
                the declared default does not satisfy the declaration. The last
                is the one that matters: a default outside its own bounds is a
                schema that refuses its own indicator, and it would otherwise be
                discovered by whoever first omitted the parameter.
        """
        if not self.name.strip():
            message = "an indicator parameter needs a name"
            raise ValidationError(message, context={"kind": self.kind.value})
        if not self.description.strip():
            message = "an indicator parameter needs a one-sentence description"
            raise ValidationError(message, context={"parameter": self.name})
        if self.kind is ParameterType.TEXT and not self.choices:
            message = "a text parameter must state its permitted values"
            raise ValidationError(message, context={"parameter": self.name})
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            message = "a parameter's minimum must not exceed its maximum"
            raise ValidationError(
                message,
                context={"parameter": self.name, "minimum": self.minimum, "maximum": self.maximum},
            )
        self.validate(self.default)

    @classmethod
    def integer(
        cls,
        name: str,
        default: int,
        description: str,
        *,
        minimum: int = 1,
        maximum: int | None = None,
    ) -> Parameter:
        """Declare a whole-number parameter.

        Args:
            name: The parameter name.
            default: The published default.
            description: What it controls.
            minimum: Smallest permitted value; one by default, because almost
                every integer parameter here is a window length and a zero-length
                window is the commonest way to produce an empty column.
            maximum: Largest permitted value.

        Returns:
            The parameter.
        """
        return cls(
            name=name,
            kind=ParameterType.INTEGER,
            default=default,
            description=description,
            minimum=float(minimum),
            maximum=None if maximum is None else float(maximum),
        )

    @classmethod
    def real(
        cls,
        name: str,
        default: float,
        description: str,
        *,
        minimum: float | None = None,
        maximum: float | None = None,
    ) -> Parameter:
        """Declare a real-valued parameter.

        Args:
            name: The parameter name.
            default: The published default.
            description: What it controls.
            minimum: Smallest permitted value.
            maximum: Largest permitted value.

        Returns:
            The parameter.
        """
        return cls(
            name=name,
            kind=ParameterType.REAL,
            default=default,
            description=description,
            minimum=minimum,
            maximum=maximum,
        )

    @classmethod
    def text(
        cls, name: str, default: str, description: str, *, choices: tuple[str, ...]
    ) -> Parameter:
        """Declare a named-choice parameter.

        Args:
            name: The parameter name.
            default: The published default.
            description: What it controls.
            choices: The permitted values.

        Returns:
            The parameter.
        """
        return cls(
            name=name,
            kind=ParameterType.TEXT,
            default=default,
            description=description,
            choices=choices,
        )

    @classmethod
    def flag(cls, name: str, default: bool, description: str) -> Parameter:  # noqa: FBT001 - the declared default of a switch is data, not a call-site trap
        """Declare a switch.

        Args:
            name: The parameter name.
            default: The published default.
            description: What it controls.

        Returns:
            The parameter.
        """
        return cls(name=name, kind=ParameterType.FLAG, default=default, description=description)

    def validate(self, value: Any) -> Any:
        """Check one value against this declaration and return it.

        Args:
            value: The caller's value.

        Returns:
            The value, narrowed to the declared type. An integral ``float`` is
            returned as an ``int``; nothing else changes.

        Raises:
            ValidationError: If the value is of the wrong type, outside the
                declared bounds, or not among the declared choices. Refused
                rather than clamped: a study that reported one parameterisation
                and computed another is worse than one that failed.
        """
        match self.kind:
            case ParameterType.INTEGER:
                return self._bounded(_as_integer(self.name, value))
            case ParameterType.REAL:
                return self._bounded(_as_real(self.name, value))
            case ParameterType.FLAG:
                if not isinstance(value, bool):
                    message = "this indicator parameter is a switch"
                    raise ValidationError(
                        message,
                        context={"parameter": self.name, "type": type(value).__name__},
                    )
                return value
            case ParameterType.TEXT:
                return self._chosen(value)

    def _bounded(self, value: float) -> Any:
        """Check a number against the declared bounds.

        Args:
            value: The number.

        Returns:
            The number.

        Raises:
            ValidationError: If it falls outside the bounds.
        """
        if self.minimum is not None and value < self.minimum:
            message = "this indicator parameter is below its permitted minimum"
            raise ValidationError(
                message,
                context={"parameter": self.name, "value": value, "minimum": self.minimum},
            )
        if self.maximum is not None and value > self.maximum:
            message = "this indicator parameter is above its permitted maximum"
            raise ValidationError(
                message,
                context={"parameter": self.name, "value": value, "maximum": self.maximum},
            )
        return value

    def _chosen(self, value: Any) -> str:
        """Check a value against the declared choices.

        Args:
            value: The caller's value.

        Returns:
            The chosen name.

        Raises:
            ValidationError: If it is not a string, or not one of the choices.
        """
        if not isinstance(value, str):
            message = "this indicator parameter is one of a stated set of names"
            raise ValidationError(
                message,
                context={
                    "parameter": self.name,
                    "type": type(value).__name__,
                    "choices": list(self.choices),
                },
            )
        if value not in self.choices:
            message = "this indicator parameter does not accept that value"
            raise ValidationError(
                message,
                context={"parameter": self.name, "value": value, "choices": list(self.choices)},
            )
        return value

    def describe(self) -> dict[str, Any]:
        """Return the declaration as a JSON-ready mapping.

        Returns:
            Every field that constrains a value.
        """
        return {
            "name": self.name,
            "type": self.kind.value,
            "default": self.default,
            "description": self.description,
            "minimum": self.minimum,
            "maximum": self.maximum,
            "choices": list(self.choices),
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        if self.kind is ParameterType.TEXT:
            span = "|".join(self.choices)
        elif self.minimum is None and self.maximum is None:
            span = self.kind.value
        else:
            low = "-inf" if self.minimum is None else _number(self.minimum)
            high = "inf" if self.maximum is None else _number(self.maximum)
            span = f"[{low}, {high}]"
        return f"{self.name}={self.default!r} ({span})"


@dataclass(frozen=True, slots=True)
class Constraint:
    """A rule two parameters must satisfy together.

    Attributes:
        left: The first parameter's name.
        right: The second parameter's name.
        relation: How they must compare.
        reason: Why, in one sentence. Carried into the error, because
            "fast < slow" tells a caller what is wrong and not why it matters.

    Example:
        >>> rule = Constraint.ordered("fast", "slow", reason="a fast average must be shorter")
        >>> rule.check({"fast": 12, "slow": 26}) is None
        True
    """

    left: str
    right: str
    relation: Relation
    reason: str

    def __post_init__(self) -> None:
        """Validate the declaration.

        Raises:
            ValidationError: If either name is empty, if they are the same, or
                if no reason is given.
        """
        if not self.left.strip() or not self.right.strip():
            message = "a parameter constraint names two parameters"
            raise ValidationError(message, context={"left": self.left, "right": self.right})
        if self.left == self.right:
            message = "a parameter constraint must relate two different parameters"
            raise ValidationError(message, context={"parameter": self.left})
        if not self.reason.strip():
            message = "a parameter constraint must say why it exists"
            raise ValidationError(message, context={"left": self.left, "right": self.right})

    @classmethod
    def ordered(cls, left: str, right: str, *, reason: str) -> Constraint:
        """Require one parameter to be strictly below another.

        Args:
            left: The parameter that must be smaller.
            right: The parameter that must be larger.
            reason: Why the ordering matters.

        Returns:
            The constraint.
        """
        return cls(left=left, right=right, relation=Relation.LESS_THAN, reason=reason)

    def check(self, values: Mapping[str, Any]) -> None:
        """Check a complete parameter set against this rule.

        Args:
            values: Every validated parameter.

        Raises:
            ValidationError: If the rule is violated, or if either parameter is
                absent - a constraint naming a parameter the schema does not
                declare is a schema bug, and passing silently would leave the
                rule permanently unenforced.
        """
        for name in (self.left, self.right):
            if name not in values:
                message = "a parameter constraint names a parameter the schema does not declare"
                raise ValidationError(
                    message, context={"parameter": name, "declared": sorted(values)}
                )
        left = values[self.left]
        right = values[self.right]
        satisfied = {
            Relation.LESS_THAN: left < right,
            Relation.LESS_OR_EQUAL: left <= right,
            Relation.DIFFERENT: left != right,
        }[self.relation]
        if not satisfied:
            message = "these indicator parameters are an incompatible combination"
            raise ValidationError(
                message,
                context={
                    "left": f"{self.left}={left!r}",
                    "right": f"{self.right}={right!r}",
                    "relation": self.relation.value,
                    "reason": self.reason,
                },
            )

    def describe(self) -> dict[str, Any]:
        """Return the constraint as a JSON-ready mapping.

        Returns:
            The two names, the relation and the reason.
        """
        return {
            "left": self.left,
            "right": self.right,
            "relation": self.relation.value,
            "reason": self.reason,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        symbol = {
            Relation.LESS_THAN: "<",
            Relation.LESS_OR_EQUAL: "<=",
            Relation.DIFFERENT: "!=",
        }[self.relation]
        return f"{self.left} {symbol} {self.right} - {self.reason}"


@dataclass(frozen=True, slots=True)
class ParameterSchema:
    """Every parameter an indicator accepts, and the rules relating them.

    Attributes:
        parameters: The declarations, in the order they are rendered.
        constraints: Rules that involve more than one parameter.

    Example:
        >>> schema = ParameterSchema(
        ...     parameters=(
        ...         Parameter.integer("fast", 12, "Fast length."),
        ...         Parameter.integer("slow", 26, "Slow length."),
        ...     ),
        ...     constraints=(Constraint.ordered("fast", "slow", reason="fast must be shorter"),),
        ... )
        >>> schema.defaults()
        {'fast': 12, 'slow': 26}
        >>> schema.validate({"slow": 30})
        {'fast': 12, 'slow': 30}
    """

    parameters: tuple[Parameter, ...] = ()
    constraints: tuple[Constraint, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        """Validate the schema.

        Raises:
            ValidationError: If two parameters share a name, or if a constraint
                names one that is not declared.
        """
        names = [parameter.name for parameter in self.parameters]
        if len(set(names)) != len(names):
            message = "an indicator declares the same parameter twice"
            raise ValidationError(message, context={"parameters": sorted(names)})
        declared = set(names)
        for constraint in self.constraints:
            unknown = {constraint.left, constraint.right} - declared
            if unknown:
                message = "a parameter constraint names an undeclared parameter"
                raise ValidationError(
                    message, context={"unknown": sorted(unknown), "declared": sorted(declared)}
                )

    def __len__(self) -> int:
        """Return how many parameters the schema declares."""
        return len(self.parameters)

    def __iter__(self) -> Iterator[Parameter]:
        """Iterate the declarations in their stated order."""
        return iter(self.parameters)

    def __contains__(self, name: object) -> bool:
        """Return whether a parameter is declared."""
        return any(parameter.name == name for parameter in self.parameters)

    def names(self) -> tuple[str, ...]:
        """Return the declared parameter names, in their stated order."""
        return tuple(parameter.name for parameter in self.parameters)

    def get(self, name: str) -> Parameter:
        """Return one declaration.

        Args:
            name: The parameter name.

        Returns:
            The declaration.

        Raises:
            ValidationError: If it is not declared, naming what is.
        """
        for parameter in self.parameters:
            if parameter.name == name:
                return parameter
        message = "this indicator does not accept that parameter"
        raise ValidationError(message, context={"parameter": name, "declared": list(self.names())})

    def defaults(self) -> dict[str, Any]:
        """Return every parameter at its published default.

        Returns:
            A new mapping, so a caller cannot mutate the schema through it.
        """
        return {parameter.name: parameter.default for parameter in self.parameters}

    def validate(self, values: Mapping[str, Any]) -> dict[str, Any]:
        """Check a caller's parameters and fill in the ones they omitted.

        Args:
            values: What the caller supplied. Every declared parameter absent
                from it takes its published default.

        Returns:
            The complete, validated parameter set, in the schema's own order -
            so two callers who named their parameters in different orders
            produce the same mapping and the same fingerprint.

        Raises:
            ValidationError: If a parameter is not declared, is of the wrong
                type, falls outside its bounds, or if a constraint is violated.
                Nothing is corrected.
        """
        unknown = sorted(set(values) - set(self.names()))
        if unknown:
            message = "these parameters are not declared by this indicator"
            raise ValidationError(
                message, context={"unknown": unknown, "declared": list(self.names())}
            )
        resolved = {
            parameter.name: parameter.validate(values.get(parameter.name, parameter.default))
            for parameter in self.parameters
        }
        for constraint in self.constraints:
            constraint.check(resolved)
        return resolved

    def describe(self) -> dict[str, Any]:
        """Return the schema as a JSON-ready mapping.

        Returns:
            Every declaration and every constraint.
        """
        return {
            "parameters": [parameter.describe() for parameter in self.parameters],
            "constraints": [constraint.describe() for constraint in self.constraints],
        }

    def lines(self) -> list[str]:
        """Return the schema as human-readable lines.

        Returns:
            One line per parameter, then one per constraint.
        """
        return [
            *[f"  {parameter}" for parameter in self.parameters],
            *[f"  ! {constraint}" for constraint in self.constraints],
        ]


def _as_integer(name: str, value: Any) -> int:
    """Coerce a value to an integer parameter.

    Args:
        name: The parameter name, for the error.
        value: The caller's value.

    Returns:
        The integer.

    Raises:
        ValidationError: If the value is a boolean, a non-integral float, or
            anything that is not a number. An integral float is accepted because
            JSON has no integer type and a stored specification round-trips
            ``14`` as ``14.0``; ``14.5`` is refused, because that is a different
            period rather than a different spelling of one.
    """
    if isinstance(value, bool):
        message = "this indicator parameter is a whole number, not a switch"
        raise ValidationError(message, context={"parameter": name, "value": value})
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float) and math.isfinite(value) and float(value).is_integer():
        return int(value)
    message = "this indicator parameter is a whole number"
    raise ValidationError(
        message, context={"parameter": name, "value": repr(value), "type": type(value).__name__}
    )


def _as_real(name: str, value: Any) -> float:
    """Coerce a value to a real parameter.

    Args:
        name: The parameter name, for the error.
        value: The caller's value.

    Returns:
        The number.

    Raises:
        ValidationError: If the value is a boolean, not a number, or not finite.
            An infinite multiplier produces a band at infinity, which is a column
            of infinities every later feature inherits.
    """
    if isinstance(value, bool) or not isinstance(value, int | float):
        message = "this indicator parameter is a number"
        raise ValidationError(
            message,
            context={"parameter": name, "value": repr(value), "type": type(value).__name__},
        )
    number = float(value)
    if not math.isfinite(number):
        message = "this indicator parameter must be finite"
        raise ValidationError(message, context={"parameter": name, "value": repr(value)})
    return number


def _number(value: float) -> str:
    """Render a bound for a human.

    Args:
        value: The bound.

    Returns:
        An integer where the value is whole, otherwise a short decimal.
    """
    return str(int(value)) if float(value).is_integer() else f"{value:g}"
