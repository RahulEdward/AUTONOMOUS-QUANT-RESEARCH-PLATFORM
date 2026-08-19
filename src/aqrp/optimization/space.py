"""The search space: what may vary, over which domain, and under which condition.

A search is only auditable if the set of things it could have tried is written
down. That is what a :class:`SearchSpace` is - a value, frozen and fingerprinted,
holding one :class:`ParameterSpec` per thing that varies, each with a stable
identifier, a kind, an explicit domain, an optional published default, its
activation conditions and its declared provenance.

**A domain is enumerated, never inferred.** An integer parameter carries its
bounds *and* its step. A real parameter without a step cannot be enumerated at
all, and asking it to be is refused rather than silently discretised - a grid over
a continuum is not a grid, and a module that invented sixteen points would be
choosing the search for its caller. A categorical parameter carries its choices; a
discrete one carries its values, which need not be evenly spaced.

**A conditional parameter is a declaration, not a feedback loop.** A condition
reads another *parameter's assigned value* and nothing else. There is no path from
a metric, a result or an outcome into an activation decision, so a space cannot
grow a branch because a branch did well. The dependency graph is checked for
cycles when the space is built, and the enumeration order is the topological one
with ties broken by identifier - which is what makes a grid's ordering the same on
every machine.

**A resolved configuration is fully explicit.** Every active parameter has a value
somebody supplied; every inactive parameter is *listed as inactive*, with nothing
substituted for it; and a value that came from a published default is recorded in
``defaulted`` rather than blended into the rest. There is no hidden default
anywhere: :meth:`SearchSpace.resolve` refuses an active parameter with no value
unless the caller explicitly asked for defaults to be filled, and says which ones
were.

**Nothing here measures anything.** The space has no access to a backtest, a
metric or a result; it enumerates and it samples, and both operations depend only
on the declaration and - for sampling - on a seed the caller supplied.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

from aqrp.optimization.enums import ConditionOperator, ParameterKind
from aqrp.optimization.errors import SearchSpaceError
from aqrp.robustness.enums import Provenance
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    import random
    from collections.abc import Iterator, Mapping, Sequence

__all__ = [
    "MAX_ENUMERATED_CONFIGURATIONS",
    "SPACE_ID_PREFIX",
    "Condition",
    "Configuration",
    "ParameterSpec",
    "SearchSpace",
]

#: Prefix on every search-space identifier.
SPACE_ID_PREFIX: Final[str] = "ss-"

#: How many configurations :meth:`SearchSpace.expand` will produce before it
#: refuses. A grid of ten parameters with ten values each is ten billion runs and
#: is a specification mistake rather than a study; refusing loudly at a stated
#: bound is kinder than filling a machine's memory. The bound is on the
#: *enumeration*, not on the budget, and a caller who means it raises it explicitly.
MAX_ENUMERATED_CONFIGURATIONS: Final[int] = 1_000_000

#: How many decimal places a real domain's grid points are rounded to. Without it,
#: ``0.1 + 0.1 + 0.1`` enumerates as ``0.30000000000000004`` and two runs over the
#: same declaration produce two different candidate identifiers.
_REAL_PLACES: Final[int] = 12


def _normalise_real(value: float) -> float:
    """Return a real grid point rounded to the declared precision.

    Args:
        value: The computed point.

    Returns:
        The value rounded to :data:`_REAL_PLACES` decimal places, so that the same
        declaration produces the same point - and therefore the same candidate
        identifier - on every machine.
    """
    return round(value, _REAL_PLACES)


@dataclass(frozen=True, slots=True, kw_only=True)
class Condition:
    """When a conditional parameter is active.

    Attributes:
        parameter_id: The parameter whose assigned value is read.
        operator: How the comparison is made.
        values: The values compared against, as JSON scalars.

    Example:
        >>> condition = Condition.equals("indicator", "ema")
        >>> condition.holds({"indicator": "ema"})
        True
        >>> condition.holds({"indicator": "sma"})
        False
        >>> condition.holds({})
        False
    """

    parameter_id: str
    operator: ConditionOperator
    values: tuple[Any, ...]

    def __post_init__(self) -> None:
        """Validate the condition.

        Raises:
            SearchSpaceError: If it names no parameter or compares against nothing.
        """
        if not self.parameter_id.strip():
            message = "a condition must name the parameter it reads"
            raise SearchSpaceError(message, context={"operator": str(self.operator)})
        if not self.values:
            message = "a condition must compare against at least one value"
            raise SearchSpaceError(message, context={"parameter": self.parameter_id})

    @classmethod
    def equals(cls, parameter_id: str, value: Any) -> Condition:
        """Return a condition satisfied when a parameter took one value.

        Args:
            parameter_id: The parameter read.
            value: The value it must have taken.

        Returns:
            The condition.
        """
        return cls(parameter_id=parameter_id, operator=ConditionOperator.EQUALS, values=(value,))

    @classmethod
    def not_equals(cls, parameter_id: str, value: Any) -> Condition:
        """Return a condition satisfied when a parameter took anything else.

        Args:
            parameter_id: The parameter read.
            value: The value it must not have taken.

        Returns:
            The condition.
        """
        return cls(
            parameter_id=parameter_id, operator=ConditionOperator.NOT_EQUALS, values=(value,)
        )

    @classmethod
    def one_of(cls, parameter_id: str, values: Sequence[Any]) -> Condition:
        """Return a condition satisfied when a parameter took one of several values.

        Args:
            parameter_id: The parameter read.
            values: The permitted values.

        Returns:
            The condition.
        """
        return cls(parameter_id=parameter_id, operator=ConditionOperator.IN, values=tuple(values))

    @classmethod
    def none_of(cls, parameter_id: str, values: Sequence[Any]) -> Condition:
        """Return a condition satisfied when a parameter took none of several values.

        Args:
            parameter_id: The parameter read.
            values: The excluded values.

        Returns:
            The condition.
        """
        return cls(
            parameter_id=parameter_id, operator=ConditionOperator.NOT_IN, values=tuple(values)
        )

    def holds(self, assignment: Mapping[str, Any]) -> bool:
        """Return whether the condition is satisfied by an assignment.

        Args:
            assignment: Parameter identifier to assigned value. A parameter that is
                itself inactive is absent.

        Returns:
            Whether the condition holds. An assignment that does not hold the named
            parameter never satisfies a condition - including a negated one, because
            "the mode was not X" is a claim about a mode that was chosen, and a
            parameter nobody assigned did not take a value at all.
        """
        if self.parameter_id not in assignment:
            return False
        found = assignment[self.parameter_id]
        if self.operator is ConditionOperator.EQUALS:
            return bool(found == self.values[0])
        if self.operator is ConditionOperator.NOT_EQUALS:
            return bool(found != self.values[0])
        if self.operator is ConditionOperator.IN:
            return any(found == value for value in self.values)
        return all(found != value for value in self.values)

    def describe(self) -> dict[str, Any]:
        """Return the condition as a JSON-ready mapping.

        Returns:
            The parameter, the operator and the values.
        """
        return {
            "parameter_id": self.parameter_id,
            "operator": str(self.operator),
            "values": list(self.values),
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        rendered = ", ".join(repr(value) for value in self.values)
        return f"{self.parameter_id} {self.operator.value} {rendered}"


@dataclass(frozen=True, slots=True, kw_only=True)
class ParameterSpec:
    """One dimension of a search space, completely declared.

    Attributes:
        parameter_id: A stable identifier. It is the key in every resolved
            configuration, in every candidate identity and in every record, so it is
            never renamed.
        kind: What kind of value the parameter holds.
        low: The inclusive lower bound, for an integer or real parameter.
        high: The inclusive upper bound, for an integer or real parameter.
        step: The spacing between enumerable points. Required for an integer
            parameter (one by default) and optional for a real one, which cannot be
            enumerated without it.
        values: The permitted values, for a categorical or discrete parameter.
        default: The published default, meaningful only when ``has_default``.
        has_default: Whether a default was published. Separate from ``default``
            because ``None`` is a value a caller may legitimately publish, and a
            search space that could not tell the two apart would fill in a default
            nobody stated.
        description: One sentence saying what the parameter controls.
        activation: The conditions under which the parameter is active. Empty for an
            unconditional parameter, and every condition must hold for a conditional
            one.
        provenance: Where the domain came from. Recorded rather than assumed, for
            the reason Module 020 records it on a perturbation: a domain narrowed
            after seeing which values did well is indistinguishable, in every
            artefact, from one somebody wrote down in advance.

    Example:
        >>> period = ParameterSpec.integer("period", low=10, high=30, step=10)
        >>> period.enumerate()
        (10, 20, 30)
        >>> period.cardinality()
        3
        >>> ParameterSpec.categorical("source", ("close", "hl2")).enumerate()
        ('close', 'hl2')
    """

    parameter_id: str
    kind: ParameterKind
    low: float | None = None
    high: float | None = None
    step: float | None = None
    values: tuple[Any, ...] = ()
    default: Any = None
    has_default: bool = False
    description: str = ""
    activation: tuple[Condition, ...] = ()
    provenance: Provenance = Provenance.UNDECLARED

    def __post_init__(self) -> None:
        """Validate the declaration.

        Raises:
            SearchSpaceError: If the identifier is empty, the bounds are inverted or
                missing, the step is not positive, or a set-valued kind declares no
                values.
        """
        if not self.parameter_id.strip():
            message = "a search-space parameter must carry a stable identifier"
            raise SearchSpaceError(message, context={"kind": str(self.kind)})
        if self.kind in {ParameterKind.INTEGER, ParameterKind.REAL}:
            self._validate_range()
        elif self.kind in {ParameterKind.CATEGORICAL, ParameterKind.DISCRETE}:
            self._validate_values()
        if self.has_default:
            self.validate(self.default)

    def _validate_range(self) -> None:
        """Validate a numeric domain.

        Raises:
            SearchSpaceError: If a bound is missing, the bounds are inverted, the
                step is not positive, or an integer step does not divide the range.
        """
        context = {"parameter": self.parameter_id, "low": self.low, "high": self.high}
        if self.low is None or self.high is None:
            message = "a numeric search-space parameter must declare both bounds"
            raise SearchSpaceError(message, context=context)
        if not (math.isfinite(self.low) and math.isfinite(self.high)):
            message = "a numeric search-space parameter must declare finite bounds"
            raise SearchSpaceError(message, context=context)
        if self.low > self.high:
            message = "a search-space parameter's lower bound must not exceed its upper bound"
            raise SearchSpaceError(message, context=context)
        if self.step is not None and self.step <= 0:
            message = "a search-space step must be positive"
            raise SearchSpaceError(message, context={**context, "step": self.step})
        if self.kind is ParameterKind.INTEGER and self.step is None:
            message = "an integer search-space parameter must declare its step"
            raise SearchSpaceError(message, context=context)

    def _validate_values(self) -> None:
        """Validate a set-valued domain.

        Raises:
            SearchSpaceError: If the domain is empty or holds a duplicate. A
                duplicate is refused rather than de-duplicated, because a domain
                stating a value twice is a declaration mistake and silently
                collapsing it would change how many configurations the caller
                believes were tried.
        """
        context = {"parameter": self.parameter_id, "values": list(self.values)}
        if not self.values:
            message = "a categorical or discrete search-space parameter must declare its values"
            raise SearchSpaceError(message, context=context)
        rendered = [repr(value) for value in self.values]
        if len(set(rendered)) != len(rendered):
            message = "a search-space domain must not declare the same value twice"
            raise SearchSpaceError(message, context=context)

    @classmethod
    def integer(
        cls,
        parameter_id: str,
        *,
        low: int,
        high: int,
        step: int = 1,
        default: int | None = None,
        description: str = "",
        provenance: Provenance = Provenance.UNDECLARED,
    ) -> ParameterSpec:
        """Declare a whole-number parameter.

        Args:
            parameter_id: The stable identifier.
            low: The inclusive lower bound.
            high: The inclusive upper bound.
            step: The spacing between enumerable points.
            default: The published default, when there is one.
            description: One sentence saying what it controls.
            provenance: Where the domain came from.

        Returns:
            The declaration.
        """
        return cls(
            parameter_id=parameter_id,
            kind=ParameterKind.INTEGER,
            low=float(low),
            high=float(high),
            step=float(step),
            default=default,
            has_default=default is not None,
            description=description,
            provenance=provenance,
        )

    @classmethod
    def real(
        cls,
        parameter_id: str,
        *,
        low: float,
        high: float,
        step: float | None = None,
        default: float | None = None,
        description: str = "",
        provenance: Provenance = Provenance.UNDECLARED,
    ) -> ParameterSpec:
        """Declare a real-valued parameter.

        Args:
            parameter_id: The stable identifier.
            low: The inclusive lower bound.
            high: The inclusive upper bound.
            step: The spacing between enumerable points. Without it the parameter
                can be sampled and cannot be enumerated, which is refused rather
                than discretised.
            default: The published default, when there is one.
            description: One sentence saying what it controls.
            provenance: Where the domain came from.

        Returns:
            The declaration.
        """
        return cls(
            parameter_id=parameter_id,
            kind=ParameterKind.REAL,
            low=float(low),
            high=float(high),
            step=None if step is None else float(step),
            default=default,
            has_default=default is not None,
            description=description,
            provenance=provenance,
        )

    @classmethod
    def categorical(
        cls,
        parameter_id: str,
        values: Sequence[str],
        *,
        default: str = "",
        description: str = "",
        provenance: Provenance = Provenance.UNDECLARED,
    ) -> ParameterSpec:
        """Declare a named-choice parameter.

        Args:
            parameter_id: The stable identifier.
            values: The permitted names, in the order they are enumerated.
            default: The published default, empty when there is none.
            description: One sentence saying what it controls.
            provenance: Where the domain came from.

        Returns:
            The declaration.
        """
        return cls(
            parameter_id=parameter_id,
            kind=ParameterKind.CATEGORICAL,
            values=tuple(values),
            default=default,
            has_default=bool(default),
            description=description,
            provenance=provenance,
        )

    @classmethod
    def discrete(
        cls,
        parameter_id: str,
        values: Sequence[float],
        *,
        default: float | None = None,
        description: str = "",
        provenance: Provenance = Provenance.UNDECLARED,
    ) -> ParameterSpec:
        """Declare a parameter over explicitly listed numbers.

        Args:
            parameter_id: The stable identifier.
            values: The permitted values, in the order they are enumerated. They
                need not be evenly spaced - which is the whole point of the kind.
            default: The published default, when there is one.
            description: One sentence saying what it controls.
            provenance: Where the domain came from.

        Returns:
            The declaration.
        """
        return cls(
            parameter_id=parameter_id,
            kind=ParameterKind.DISCRETE,
            values=tuple(values),
            default=default,
            has_default=default is not None,
            description=description,
            provenance=provenance,
        )

    @classmethod
    def boolean(
        cls,
        parameter_id: str,
        *,
        default: bool | None = None,
        description: str = "",
        provenance: Provenance = Provenance.UNDECLARED,
    ) -> ParameterSpec:
        """Declare a switch.

        Args:
            parameter_id: The stable identifier.
            default: The published default, when there is one.
            description: One sentence saying what it controls.
            provenance: Where the domain came from.

        Returns:
            The declaration. Its domain is exactly ``(False, True)``, enumerated in
            that order.
        """
        return cls(
            parameter_id=parameter_id,
            kind=ParameterKind.BOOLEAN,
            values=(False, True),
            default=default,
            has_default=default is not None,
            description=description,
            provenance=provenance,
        )

    def when(self, *conditions: Condition) -> ParameterSpec:
        """Return a copy that is active only under the given conditions.

        Args:
            *conditions: The conditions, every one of which must hold.

        Returns:
            A new declaration. The original is unchanged, because a parameter
            specification is a value.

        Example:
            >>> period = ParameterSpec.integer("period", low=5, high=15, step=5)
            >>> conditional = period.when(Condition.equals("indicator", "ema"))
            >>> conditional.is_active({"indicator": "ema"})
            True
            >>> conditional.is_active({"indicator": "sma"})
            False
            >>> period.is_active({})
            True
        """
        return ParameterSpec(
            parameter_id=self.parameter_id,
            kind=self.kind,
            low=self.low,
            high=self.high,
            step=self.step,
            values=self.values,
            default=self.default,
            has_default=self.has_default,
            description=self.description,
            activation=(*self.activation, *conditions),
            provenance=self.provenance,
        )

    @property
    def is_conditional(self) -> bool:
        """Return whether the parameter's activation depends on another."""
        return bool(self.activation)

    def depends_on(self) -> tuple[str, ...]:
        """Return the parameters this one's activation reads, in sorted order."""
        return tuple(sorted({condition.parameter_id for condition in self.activation}))

    def is_active(self, assignment: Mapping[str, Any]) -> bool:
        """Return whether the parameter is active under an assignment.

        Args:
            assignment: Parameter identifier to assigned value.

        Returns:
            ``True`` when every declared condition holds, and always for an
            unconditional parameter.
        """
        return all(condition.holds(assignment) for condition in self.activation)

    def enumerate(self) -> tuple[Any, ...]:
        """Return every value in the domain, in enumeration order.

        Returns:
            The values. Integer and stepped real domains are walked from the lower
            bound; categorical, discrete and boolean domains are returned in the
            order they were declared.

        Raises:
            SearchSpaceError: If the domain is a real interval with no step. A
                continuum has no enumeration, and inventing one would mean this
                module choosing the resolution of somebody else's search.
        """
        if self.kind is ParameterKind.INTEGER:
            low, high, step = int(self.low or 0), int(self.high or 0), int(self.step or 1)
            return tuple(range(low, high + 1, step))
        if self.kind is ParameterKind.REAL:
            if self.step is None:
                message = "a real search-space parameter cannot be enumerated without a step"
                raise SearchSpaceError(
                    message,
                    context={
                        "parameter": self.parameter_id,
                        "hint": "declare step=..., or search it with a stochastic searcher",
                    },
                )
            return self._enumerate_real(self.low or 0.0, self.high or 0.0, self.step)
        return self.values

    @staticmethod
    def _enumerate_real(low: float, high: float, step: float) -> tuple[float, ...]:
        """Return the grid points of a stepped real domain.

        Args:
            low: The inclusive lower bound.
            high: The inclusive upper bound.
            step: The spacing.

        Returns:
            The points, each rounded to the declared precision, walked from the
            lower bound and never exceeding the upper one.
        """
        count = math.floor((high - low) / step + 1e-9) + 1
        return tuple(_normalise_real(low + index * step) for index in range(max(count, 1)))

    def cardinality(self) -> int | None:
        """Return how many values the domain holds.

        Returns:
            The count, or ``None`` for a real interval with no step - which holds
            infinitely many and is reported as unknown rather than as a number.
        """
        if self.kind is ParameterKind.REAL and self.step is None:
            return None
        return len(self.enumerate())

    def sample(self, rng: random.Random) -> Any:
        """Draw one value from the domain.

        Args:
            rng: The caller's generator, seeded by the engine from the run's
                recorded seed.

        Returns:
            The drawn value. Every kind consumes exactly one ``random()`` draw and
            maps it onto the domain arithmetically, rather than calling
            ``choice`` or ``randrange``: the mapping is then a property of this
            module rather than of a standard-library implementation detail, and the
            same seed reproduces the same candidates across Python versions.
        """
        draw = rng.random()
        if self.kind is ParameterKind.REAL and self.step is None:
            low, high = self.low or 0.0, self.high or 0.0
            return _normalise_real(low + draw * (high - low))
        domain = self.enumerate()
        index = min(int(draw * len(domain)), len(domain) - 1)
        return domain[index]

    def validate(self, value: Any) -> Any:
        """Check one value against the domain.

        Args:
            value: The candidate value.

        Returns:
            The value, normalised - an integer parameter returns an ``int``, a real
            one a rounded ``float`` - so that two assignments differing only in
            Python type produce one candidate identifier rather than two.

        Raises:
            SearchSpaceError: If the value is of the wrong type, outside the
                bounds, off the declared step or absent from the declared values.
                Refused rather than clamped or coerced, for the reason Module 016
                refuses a parameter outside its bounds: a study that silently
                searched a domain nobody declared is a study whose record is wrong.
        """
        if self.kind is ParameterKind.BOOLEAN:
            if not isinstance(value, bool):
                self._refuse("a boolean parameter takes only True or False", value)
            return value
        if self.kind is ParameterKind.CATEGORICAL:
            if not isinstance(value, str) or value not in self.values:
                self._refuse("this value is not one of the declared choices", value)
            return value
        if self.kind is ParameterKind.DISCRETE:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                self._refuse("a discrete parameter takes a number", value)
            if not any(value == declared for declared in self.values):
                self._refuse("this value is not one of the declared values", value)
            return value
        return self._validate_numeric(value)

    def _validate_numeric(self, value: Any) -> Any:
        """Check a value against a numeric domain.

        Args:
            value: The candidate value.

        Returns:
            The normalised value.

        Raises:
            SearchSpaceError: If it is not a number, is not finite, lies outside the
                bounds, or - for an integer parameter - is off the declared step.
        """
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            self._refuse("a numeric parameter takes a number", value)
        number = float(value)
        if not math.isfinite(number):
            self._refuse("a numeric parameter takes a finite number", value)
        low, high = self.low or 0.0, self.high or 0.0
        if number < low or number > high:
            self._refuse("this value lies outside the declared bounds", value)
        if self.kind is ParameterKind.INTEGER:
            if number != int(number):
                self._refuse("an integer parameter takes a whole number", value)
            step = int(self.step or 1)
            if (int(number) - int(low)) % step:
                self._refuse("this value is off the declared step", value)
            return int(number)
        return _normalise_real(number)

    def _refuse(self, message: str, value: Any) -> None:
        """Raise a refusal naming the parameter, the value and the domain.

        Args:
            message: What is wrong.
            value: The value that was offered.

        Raises:
            SearchSpaceError: Always.
        """
        raise SearchSpaceError(
            message,
            context={
                "parameter": self.parameter_id,
                "kind": str(self.kind),
                "value": repr(value),
                "domain": self.domain_summary(),
            },
        )

    def domain_summary(self) -> str:
        """Return a one-line rendering of the domain.

        Returns:
            A bounded interval with its step, or the declared values.
        """
        if self.kind in {ParameterKind.INTEGER, ParameterKind.REAL}:
            step = "" if self.step is None else f" step {self.step:g}"
            return f"[{self.low:g}, {self.high:g}]{step}"
        return ", ".join(repr(value) for value in self.values)

    def fingerprint(self) -> str:
        """Return the digest identifying this declaration.

        Returns:
            A hex digest over the identifier, the kind, the whole domain, the
            default, the activation conditions and the provenance. The description
            is excluded: rewording a sentence must not change a candidate identity.
        """
        return hash_value(
            {
                "parameter_id": self.parameter_id,
                "kind": str(self.kind),
                "low": self.low,
                "high": self.high,
                "step": self.step,
                "values": [repr(value) for value in self.values],
                "default": repr(self.default) if self.has_default else None,
                "activation": [condition.describe() for condition in self.activation],
                "provenance": str(self.provenance),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the declaration as a JSON-ready mapping.

        Returns:
            Every field, plus the cardinality and the fingerprint.
        """
        return {
            "parameter_id": self.parameter_id,
            "kind": str(self.kind),
            "domain": self.domain_summary(),
            "low": self.low,
            "high": self.high,
            "step": self.step,
            "values": list(self.values),
            "default": self.default if self.has_default else None,
            "has_default": self.has_default,
            "description": self.description,
            "conditional": self.is_conditional,
            "activation": [condition.describe() for condition in self.activation],
            "depends_on": list(self.depends_on()),
            "provenance": str(self.provenance),
            "cardinality": self.cardinality(),
            "fingerprint": self.fingerprint(),
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        conditional = f" when {' and '.join(str(item) for item in self.activation)}"
        return (
            f"{self.parameter_id}: {self.kind.value} {self.domain_summary()}"
            f"{conditional if self.activation else ''}"
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class Configuration:
    """One fully resolved point in a search space.

    Attributes:
        space_id: Which space it was resolved against.
        values: Active parameter identifier to value, in identifier order.
        inactive: The parameters whose conditions did not hold, sorted. Listed
            rather than omitted: "this run had no EMA period" and "this run had an
            EMA period nobody recorded" are different facts, and only one of them is
            reproducible.
        defaulted: The parameters that took their published default because the
            caller asked for defaults to be filled, sorted. Recorded because a value
            nobody supplied is not the same evidence as one somebody chose.

    Example:
        >>> space = SearchSpace(
        ...     parameters=(ParameterSpec.integer("period", low=10, high=30, step=10),)
        ... )
        >>> configuration = space.resolve({"period": 20})
        >>> configuration["period"]
        20
        >>> configuration.inactive
        ()
    """

    space_id: str
    values: dict[str, Any] = field(default_factory=dict)
    inactive: tuple[str, ...] = ()
    defaulted: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Put the values into identifier order, so two orders fingerprint alike."""
        object.__setattr__(self, "values", dict(sorted(self.values.items())))

    def __len__(self) -> int:
        """Return how many active parameters the configuration holds."""
        return len(self.values)

    def __contains__(self, parameter_id: object) -> bool:
        """Return whether a parameter is active in this configuration."""
        return parameter_id in self.values

    def __getitem__(self, parameter_id: str) -> Any:
        """Return one parameter's value.

        Args:
            parameter_id: The identifier.

        Returns:
            The value.

        Raises:
            SearchSpaceError: If the parameter is not active here. Refused rather
                than returning ``None``, because a strategy reading a parameter its
                own configuration excluded is a bug that must not run.
        """
        if parameter_id not in self.values:
            message = "this parameter is not active in this configuration"
            raise SearchSpaceError(
                message,
                context={
                    "parameter": parameter_id,
                    "active": sorted(self.values),
                    "inactive": list(self.inactive),
                },
            )
        return self.values[parameter_id]

    def get(self, parameter_id: str, fallback: Any = None) -> Any:
        """Return one parameter's value, or a caller-supplied fallback.

        Args:
            parameter_id: The identifier.
            fallback: What to return when the parameter is not active. Supplied by
                the caller at the call site, where it is visible, rather than taken
                from the declaration.

        Returns:
            The value or the fallback.
        """
        return self.values.get(parameter_id, fallback)

    def as_dict(self) -> dict[str, Any]:
        """Return the active values as a plain mapping, in identifier order."""
        return dict(self.values)

    def fingerprint(self) -> str:
        """Return the digest identifying this configuration.

        Returns:
            A hex digest over the space, the active values, the inactive parameters
            and the defaulted ones.
        """
        return hash_value(
            {
                "space_id": self.space_id,
                "values": {key: repr(value) for key, value in self.values.items()},
                "inactive": list(self.inactive),
                "defaulted": list(self.defaulted),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the configuration as a JSON-ready mapping."""
        return {
            "space_id": self.space_id,
            "values": dict(self.values),
            "inactive": list(self.inactive),
            "defaulted": list(self.defaulted),
            "fingerprint": self.fingerprint(),
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        rendered = ", ".join(f"{key}={value!r}" for key, value in self.values.items())
        return rendered or "(no active parameter)"


@dataclass(frozen=True, slots=True, kw_only=True)
class SearchSpace:
    """Everything a search is permitted to vary, and nothing else.

    Attributes:
        parameters: The declarations, in identifier order.
        name: A short human name for the space.
        provenance: Where the space as a whole came from.

    Example:
        >>> space = SearchSpace(
        ...     parameters=(
        ...         ParameterSpec.categorical("indicator", ("ema", "sma")),
        ...         ParameterSpec.integer("period", low=10, high=20, step=10).when(
        ...             Condition.equals("indicator", "ema")
        ...         ),
        ...     )
        ... )
        >>> space.cardinality()
        3
        >>> [str(item) for item in space.expand()]
        ["indicator='ema', period=10", "indicator='ema', period=20", "indicator='sma'"]
    """

    parameters: tuple[ParameterSpec, ...] = ()
    name: str = ""
    provenance: Provenance = Provenance.UNDECLARED

    def __post_init__(self) -> None:
        """Validate the space and put it into canonical order.

        Raises:
            SearchSpaceError: If two parameters share an identifier, a condition
                names a parameter nobody declared, or the conditions form a cycle.
        """
        ordered = tuple(sorted(self.parameters, key=lambda item: item.parameter_id))
        identifiers = [item.parameter_id for item in ordered]
        if len(set(identifiers)) != len(identifiers):
            message = "two search-space parameters share an identifier"
            raise SearchSpaceError(message, context={"parameters": identifiers})
        declared = set(identifiers)
        for parameter in ordered:
            unknown = [name for name in parameter.depends_on() if name not in declared]
            if unknown:
                message = "a condition names a parameter the search space does not declare"
                raise SearchSpaceError(
                    message,
                    context={"parameter": parameter.parameter_id, "unknown": unknown},
                )
            if parameter.parameter_id in parameter.depends_on():
                message = "a parameter's activation cannot read the parameter itself"
                raise SearchSpaceError(message, context={"parameter": parameter.parameter_id})
        object.__setattr__(self, "parameters", ordered)
        self.order()

    def __len__(self) -> int:
        """Return how many parameters the space declares."""
        return len(self.parameters)

    def __iter__(self) -> Iterator[ParameterSpec]:
        """Iterate the parameters in identifier order."""
        return iter(self.parameters)

    def __contains__(self, parameter_id: object) -> bool:
        """Return whether the space declares a parameter."""
        return any(item.parameter_id == parameter_id for item in self.parameters)

    @property
    def space_id(self) -> str:
        """Return the space's deterministic identifier.

        Returns:
            The fingerprint under the ``ss-`` prefix. Two spaces declaring the same
            parameters over the same domains under the same conditions share it,
            whatever order they were written in.
        """
        return f"{SPACE_ID_PREFIX}{self.fingerprint()}"

    def get(self, parameter_id: str) -> ParameterSpec | None:
        """Return one declaration.

        Args:
            parameter_id: The identifier.

        Returns:
            The declaration, or ``None`` when the space does not hold it.
        """
        for parameter in self.parameters:
            if parameter.parameter_id == parameter_id:
                return parameter
        return None

    def require(self, parameter_id: str) -> ParameterSpec:
        """Return one declaration, refusing an unknown identifier.

        Args:
            parameter_id: The identifier.

        Returns:
            The declaration.

        Raises:
            SearchSpaceError: If the space does not declare it, listing what it
                does declare.
        """
        found = self.get(parameter_id)
        if found is None:
            message = "this search space does not declare that parameter"
            raise SearchSpaceError(
                message,
                context={
                    "parameter": parameter_id,
                    "declared": [item.parameter_id for item in self.parameters],
                },
            )
        return found

    def order(self) -> tuple[ParameterSpec, ...]:
        """Return the parameters in dependency order.

        Returns:
            A topological ordering in which every parameter follows the ones its
            activation reads, with ties broken by identifier. This is the order a
            grid nests its loops in and a sampler draws in, so it is what makes both
            reproducible: a declaration order that changed the candidate sequence
            would make two identical studies produce two different records.

        Raises:
            SearchSpaceError: If the conditions form a cycle.
        """
        remaining = {item.parameter_id: item for item in self.parameters}
        placed: dict[str, ParameterSpec] = {}
        ordered: list[ParameterSpec] = []
        while remaining:
            ready = [
                item
                for key, item in sorted(remaining.items())
                if all(name in placed for name in item.depends_on())
            ]
            if not ready:
                message = "the search space's conditional parameters form a cycle"
                raise SearchSpaceError(message, context={"unresolved": sorted(remaining)})
            for item in ready:
                ordered.append(item)
                placed[item.parameter_id] = item
                del remaining[item.parameter_id]
        return tuple(ordered)

    def active_parameters(self, assignment: Mapping[str, Any]) -> tuple[ParameterSpec, ...]:
        """Return the parameters active under an assignment, in dependency order.

        Args:
            assignment: Parameter identifier to assigned value.

        Returns:
            The active declarations.
        """
        return tuple(item for item in self.order() if item.is_active(assignment))

    def resolve(self, values: Mapping[str, Any], *, fill_defaults: bool = False) -> Configuration:
        """Turn an assignment into a fully explicit configuration.

        Args:
            values: Parameter identifier to value.
            fill_defaults: Whether an active parameter with no supplied value may
                take its published default. ``False`` by default, so that a missing
                value is a refusal rather than a silent substitution; when ``True``,
                every parameter that took its default is listed in
                :attr:`Configuration.defaulted`.

        Returns:
            The configuration: the active values, the inactive parameters and the
            defaulted ones, with nothing implicit left.

        Raises:
            SearchSpaceError: If the assignment names a parameter the space does
                not declare, supplies a value for a parameter its own conditions
                exclude, omits a value for an active parameter, or offers a value
                the domain refuses.

        Example:
            >>> space = SearchSpace(
            ...     parameters=(
            ...         ParameterSpec.categorical("mode", ("fast", "slow")),
            ...         ParameterSpec.integer("window", low=2, high=8, step=2).when(
            ...             Condition.equals("mode", "slow")
            ...         ),
            ...     )
            ... )
            >>> resolved = space.resolve({"mode": "fast"})
            >>> resolved.as_dict(), resolved.inactive
            ({'mode': 'fast'}, ('window',))
        """
        unknown = [key for key in values if key not in self]
        if unknown:
            message = "the assignment names a parameter the search space does not declare"
            raise SearchSpaceError(
                message,
                context={
                    "unknown": sorted(unknown),
                    "declared": [item.parameter_id for item in self.parameters],
                },
            )
        resolved: dict[str, Any] = {}
        inactive: list[str] = []
        defaulted: list[str] = []
        for parameter in self.order():
            name = parameter.parameter_id
            if not parameter.is_active(resolved):
                if name in values:
                    message = "a value was supplied for a parameter its own conditions exclude"
                    raise SearchSpaceError(
                        message,
                        context={
                            "parameter": name,
                            "activation": [item.describe() for item in parameter.activation],
                        },
                    )
                inactive.append(name)
                continue
            if name in values:
                resolved[name] = parameter.validate(values[name])
                continue
            if fill_defaults and parameter.has_default:
                resolved[name] = parameter.validate(parameter.default)
                defaulted.append(name)
                continue
            message = "no value was supplied for an active search-space parameter"
            raise SearchSpaceError(
                message,
                context={
                    "parameter": name,
                    "has_default": parameter.has_default,
                    "hint": "supply the value, or resolve with fill_defaults=True",
                },
            )
        return Configuration(
            space_id=self.space_id,
            values=resolved,
            inactive=tuple(inactive),
            defaulted=tuple(defaulted),
        )

    def expand(self, *, limit: int = MAX_ENUMERATED_CONFIGURATIONS) -> Iterator[Configuration]:
        """Enumerate every configuration the space contains, in deterministic order.

        Args:
            limit: How many configurations to produce before refusing.

        Yields:
            Each configuration exactly once. Parameters are nested in dependency
            order, each domain is walked in its declared order, and a conditional
            parameter is enumerated only inside the branches where it is active - so
            a space with a conditional parameter produces fewer configurations than
            the product of its domains, and every one of them is reachable.

        Raises:
            SearchSpaceError: If the enumeration exceeds ``limit``, or if a real
                parameter with no step is active in any branch. Both are refusals
                rather than truncations: a grid silently cut short is a grid whose
                recorded coverage is wrong.
        """
        for produced, assignment in enumerate(self._walk(self.order(), {}), start=1):
            if produced > limit:
                message = "this search space enumerates more configurations than the stated limit"
                raise SearchSpaceError(
                    message,
                    context={
                        "limit": limit,
                        "hint": "narrow the domains, raise the limit, or use a stochastic searcher",
                    },
                )
            yield self.resolve(assignment)

    def _walk(
        self, parameters: Sequence[ParameterSpec], assignment: dict[str, Any]
    ) -> Iterator[dict[str, Any]]:
        """Recursively assign the parameters in dependency order.

        Args:
            parameters: The remaining parameters, in dependency order.
            assignment: What has been assigned so far.

        Yields:
            One complete assignment per branch of the space.
        """
        if not parameters:
            yield dict(assignment)
            return
        head, rest = parameters[0], parameters[1:]
        if not head.is_active(assignment):
            yield from self._walk(rest, assignment)
            return
        for value in head.enumerate():
            assignment[head.parameter_id] = value
            yield from self._walk(rest, assignment)
        assignment.pop(head.parameter_id, None)

    def cardinality(self, *, limit: int = MAX_ENUMERATED_CONFIGURATIONS) -> int | None:
        """Return how many configurations the space contains.

        Args:
            limit: How many to count before giving up.

        Returns:
            The exact count, or ``None`` when the space cannot be enumerated -
            because a real parameter has no step, or because it exceeds the limit.
            ``None`` rather than an estimate: a number a caller could quote as the
            search's coverage must be one, not an approximation of one.
        """
        try:
            return sum(1 for _ in self.expand(limit=limit))
        except SearchSpaceError:
            return None

    def sample(self, rng: random.Random) -> Configuration:
        """Draw one configuration from the space.

        Args:
            rng: The caller's generator, seeded by the engine from the run's
                recorded seed.

        Returns:
            The configuration. Parameters are drawn in dependency order, and an
            inactive parameter consumes no draw - so the sequence a seed produces
            depends on the space's declaration and on nothing else.
        """
        assignment: dict[str, Any] = {}
        for parameter in self.order():
            if parameter.is_active(assignment):
                assignment[parameter.parameter_id] = parameter.sample(rng)
        return self.resolve(assignment)

    def conditional_parameters(self) -> tuple[ParameterSpec, ...]:
        """Return the parameters whose activation depends on another."""
        return tuple(item for item in self.parameters if item.is_conditional)

    def fingerprint(self) -> str:
        """Return the digest identifying this space.

        Returns:
            A hex digest over every parameter's fingerprint, in identifier order,
            plus the space's provenance. The name is excluded, so that renaming a
            space does not invalidate every candidate identity derived from it.
        """
        return hash_value(
            {
                "parameters": [item.fingerprint() for item in self.parameters],
                "provenance": str(self.provenance),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the space as a JSON-ready mapping."""
        return {
            "space_id": self.space_id,
            "name": self.name,
            "provenance": str(self.provenance),
            "parameter_count": len(self.parameters),
            "conditional_count": len(self.conditional_parameters()),
            "cardinality": self.cardinality(),
            "order": [item.parameter_id for item in self.order()],
            "parameters": [item.describe() for item in self.parameters],
        }

    def lines(self) -> tuple[str, ...]:
        """Return one line per parameter, for a terminal."""
        return tuple(str(item) for item in self.order())

    def __str__(self) -> str:
        """Return a compact human rendering."""
        label = self.name or self.space_id
        return f"{label} ({len(self.parameters)} parameter(s))"
