"""The feature specification: what to compute, from what, with which parameters.

A feature is not a column of numbers. It is a *recipe* that produces one, and
the recipe is the thing a study has to record - because a column of numbers
cannot be checked, cannot be rebuilt, and cannot be compared with the column
another study called by the same name.

So :class:`FeatureSpec` is the unit everything here moves::

    FeatureSpec.of("returns.log", window=1)
    FeatureSpec.of("statistical.zscore", inputs=("returns_log_1",), window=20)

Three properties make it work as a record.

**It is fingerprinted.** :meth:`FeatureSpec.fingerprint` digests the factory
name, every parameter and every input, so two specs that compute the same thing
have the same digest and two that do not, do not. That digest is what the cache
keys on and what a run manifest stores.

**It is hashable and frozen.** Parameters live in a sorted tuple of pairs rather
than a dictionary, because a dictionary is neither. The ordering is normalised
at construction, so ``of("x", a=1, b=2)`` and ``of("x", b=2, a=1)`` are the same
spec and not two cache entries for one computation.

**Its name is derived, not invented.** A spec with no alias names itself after
its factory and parameters - ``volatility.atr`` at window 14 becomes
``volatility_atr_14`` - so a pipeline built from a list of factories produces
columns whose names say what they are. An alias overrides it where a study has
its own vocabulary.

**Inputs are names, not objects.** A spec that consumes another feature names
it, and :mod:`aqrp.features.graph` resolves the ordering. Holding a reference
instead would make a spec un-serialisable and would let two pipelines share a
half-computed column.
"""

from __future__ import annotations

import enum
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from aqrp.core.errors import ValidationError
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

__all__ = [
    "FeatureKind",
    "FeatureSpec",
    "normalise_params",
]

#: Characters permitted in a feature column name. Restricted because these names
#: become dictionary keys, column headers, file-name fragments and - eventually -
#: model input names, and a name that survives all four is a name made of
#: letters, digits and underscores.
_NAME_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")

#: Characters permitted in a factory name: the same, plus dots for the family
#: prefix that groups a catalogue.
_FACTORY_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")

#: Only numeric parameters reach a derived column name. A boolean or a string in
#: a column name makes it unreadable, and the fingerprint carries them anyway -
#: the name is for a human and the digest is for the machine.


class FeatureKind(enum.StrEnum):
    """What family a feature belongs to.

    Families are how a study selects - "every volatility feature", "no
    correlation features" - and how a report groups. They carry no behaviour
    beyond :attr:`is_cross_sectional`, which is the one distinction the pipeline
    itself has to act on.
    """

    PRICE = "price"
    """Levels and transformations of them: typical price, log price, position
    within a range."""

    RETURN = "return"
    """Changes in price: simple, logarithmic, rolling, overnight, intraday."""

    VOLATILITY = "volatility"
    """Dispersion of returns or of the bar's own range: realised, Parkinson,
    Garman-Klass, Rogers-Satchell, Yang-Zhang, true range."""

    MOMENTUM = "momentum"
    """Persistence and speed of directional movement, and its rate of change."""

    TREND = "trend"
    """Direction and quality of a fitted path: slope, curvature, fit quality,
    distance from a moving level."""

    VOLUME = "volume"
    """Traded quantity and what it implies: relative volume, on-balance volume,
    volume-weighted price distance."""

    RANGE = "range"
    """The shape of the bar itself: range, body, wicks, position of the close."""

    GAP = "gap"
    """Discontinuity between one bar's close and the next bar's open."""

    SESSION = "session"
    """Which part of the trading day a bar sits in, and how far through it."""

    TIME = "time"
    """Where a bar sits in the calendar, encoded so that a model can use it -
    cyclically, never as an ordinal."""

    REGIME = "regime"
    """A classification of the current market state, as a number a model can
    condition on."""

    LIQUIDITY = "liquidity"
    """How much it costs to trade: spread, turnover, price impact per unit of
    volume."""

    STATISTICAL = "statistical"
    """Distribution-shape measures over a window: mean, median, dispersion,
    skewness, kurtosis, entropy, rank."""

    CORRELATION = "correlation"
    """Dependence between series or between a series and its own past."""

    TRANSFORM = "transform"
    """A reshaping of an existing feature: scaling, winsorisation, ranking,
    missing-value handling."""

    LAG = "lag"
    """A feature shifted into the past. Always safe."""

    LABEL = "label"
    """A feature shifted into the *future*. The one place look-ahead is
    legitimate, isolated so that it is also the only place it can occur - a
    pipeline refuses to feed a label into an input by default."""

    CUSTOM = "custom"
    """Anything a deployment registers itself."""

    @property
    def is_forward_looking(self) -> bool:
        """Return whether the family reads bars after the one it labels."""
        return self is FeatureKind.LABEL


def normalise_params(
    params: Mapping[str, Any] | Iterable[tuple[str, Any]],
) -> tuple[tuple[str, Any], ...]:
    """Return parameters as a sorted, hashable tuple of pairs.

    Args:
        params: The parameters, as a mapping or as pairs.

    Returns:
        The pairs, sorted by key, with list and set values converted to tuples
        and frozensets so the result is hashable.

    Raises:
        ValidationError: If a value cannot be made hashable. A parameter that
            cannot be hashed cannot be part of a cache key, and a feature whose
            parameters are not part of its cache key is a feature that returns
            another parameterisation's answer.

    Example:
        >>> normalise_params({"b": 2, "a": 1})
        (('a', 1), ('b', 2))
        >>> normalise_params({"windows": [5, 10]})
        (('windows', (5, 10)),)
    """
    pairs = params.items() if hasattr(params, "items") else params
    normalised: list[tuple[str, Any]] = []
    for key, value in pairs:
        normalised.append((key, _hashable(key, value)))
    return tuple(sorted(normalised, key=lambda pair: pair[0]))


def _hashable(key: str, value: Any) -> Any:
    """Convert a parameter value into a hashable equivalent.

    Args:
        key: The parameter name, for the error message.
        value: The value.

    Returns:
        The value, with sequences converted to tuples and sets to frozensets.

    Raises:
        ValidationError: If the result is still unhashable.
    """
    if isinstance(value, list):
        converted: Any = tuple(_hashable(key, item) for item in value)
    elif isinstance(value, set):
        converted = frozenset(_hashable(key, item) for item in value)
    elif isinstance(value, dict):
        converted = tuple(sorted((name, _hashable(key, item)) for name, item in value.items()))
    else:
        converted = value
    try:
        hash(converted)
    except TypeError as error:
        message = "a feature parameter must be hashable"
        raise ValidationError(
            message, context={"parameter": key, "type": type(value).__name__}
        ) from error
    return converted


@dataclass(frozen=True, slots=True)
class FeatureSpec:
    """One feature to compute: which factory, with which parameters, from what.

    Attributes:
        factory: The registered factory name, ``family.feature``.
        params: Parameters, as sorted pairs. Build with :meth:`of` rather than
            passing this directly; the ordering is what makes two equivalent
            specs equal.
        inputs: Names of other features this one consumes. Empty means it reads
            the bars directly.
        alias: The output column name, overriding the derived one.

    Example:
        >>> spec = FeatureSpec.of("volatility.atr", window=14)
        >>> spec.name
        'volatility_atr_14'
        >>> spec.value("window")
        14
        >>> derived = FeatureSpec.of("transform.zscore", inputs=("volatility_atr_14",), window=60)
        >>> derived.inputs
        ('volatility_atr_14',)
        >>> FeatureSpec.of("returns.log", window=1) == FeatureSpec.of("returns.log", window=1)
        True
    """

    factory: str
    params: tuple[tuple[str, Any], ...] = ()
    inputs: tuple[str, ...] = ()
    alias: str = ""

    def __post_init__(self) -> None:
        """Validate the specification.

        Raises:
            ValidationError: If the factory name is not ``family.feature`` in
                lower case, if an alias is not a usable column name, or if an
                input name is empty. The factory pattern is enforced because the
                family prefix is what a catalogue groups on and what a study
                selects by; a factory called ``atr`` would be unfindable in a
                registry of two hundred.
        """
        if not _FACTORY_PATTERN.match(self.factory):
            message = "a feature factory is named family.feature, in lower case"
            raise ValidationError(message, context={"factory": self.factory})
        if self.alias and not _NAME_PATTERN.match(self.alias):
            message = "a feature alias must be a letter followed by letters, digits or underscores"
            raise ValidationError(message, context={"alias": self.alias})
        for name in self.inputs:
            if not _NAME_PATTERN.match(name):
                message = "a feature input must be a valid column name"
                raise ValidationError(message, context={"factory": self.factory, "input": name})

    @classmethod
    def of(
        cls,
        factory: str,
        *,
        inputs: Iterable[str] = (),
        alias: str = "",
        **params: Any,
    ) -> FeatureSpec:
        """Build a specification from keyword parameters.

        Args:
            factory: The registered factory name.
            inputs: Names of other features this one consumes.
            alias: The output column name, overriding the derived one.
            **params: The factory's parameters.

        Returns:
            The specification, with parameters normalised.

        Raises:
            ValidationError: If the specification is invalid.
        """
        return cls(
            factory=factory,
            params=normalise_params(params),
            inputs=tuple(inputs),
            alias=alias,
        )

    @property
    def family(self) -> str:
        """Return the factory's family prefix."""
        return self.factory.split(".", 1)[0]

    @property
    def name(self) -> str:
        """Return the output column name.

        Returns:
            The alias when there is one, otherwise a name derived from the
            factory and its numeric parameters - ``volatility.atr`` at window 14
            becomes ``volatility_atr_14``. Non-numeric parameters are omitted
            from the name and carried by the fingerprint, because a boolean in a
            column name makes it unreadable and the digest is what has to be
            exact.
        """
        if self.alias:
            return self.alias
        stem = self.factory.replace(".", "_")
        numbers = [
            _format_number(value)
            for _, value in self.params
            if isinstance(value, int | float) and not isinstance(value, bool)
        ]
        return "_".join([stem, *numbers]) if numbers else stem

    def value(self, key: str, default: Any = None) -> Any:
        """Return one parameter.

        Args:
            key: The parameter name.
            default: What to return when it is absent.

        Returns:
            The value, or ``default``.
        """
        for name, value in self.params:
            if name == key:
                return value
        return default

    def as_dict(self) -> dict[str, Any]:
        """Return the parameters as a mapping.

        Returns:
            A new dictionary, so a caller cannot mutate the spec through it.
        """
        return dict(self.params)

    def with_params(self, **params: Any) -> FeatureSpec:
        """Return a copy with parameters replaced or added.

        Args:
            **params: The parameters to set.

        Returns:
            A new spec. The alias is *not* carried over when it was derived,
            because a derived name that no longer matches its parameters is
            worse than no name at all.
        """
        merged = {**self.as_dict(), **params}
        return FeatureSpec(
            factory=self.factory,
            params=normalise_params(merged),
            inputs=self.inputs,
            alias=self.alias,
        )

    def with_alias(self, alias: str) -> FeatureSpec:
        """Return a copy under a different output name.

        Args:
            alias: The new name.

        Returns:
            A new spec.
        """
        return FeatureSpec(
            factory=self.factory, params=self.params, inputs=self.inputs, alias=alias
        )

    def fingerprint(self) -> str:
        """Return a content digest of the specification.

        Returns:
            A hex digest over the factory, every parameter and every input. What
            the cache keys on, and what a run manifest records so that a feature
            set can be rebuilt bit-identically.
        """
        return hash_value(self.describe())

    def describe(self) -> dict[str, Any]:
        """Return the specification as a JSON-ready mapping.

        Returns:
            Every field that changes the output.
        """
        return {
            "factory": self.factory,
            "name": self.name,
            "params": {key: _jsonable(value) for key, value in self.params},
            "inputs": list(self.inputs),
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        arguments = ", ".join(f"{key}={value!r}" for key, value in self.params)
        source = f" <- {', '.join(self.inputs)}" if self.inputs else ""
        return f"{self.name} = {self.factory}({arguments}){source}"


def _format_number(value: float) -> str:
    """Render a numeric parameter for a derived column name.

    Args:
        value: The number.

    Returns:
        The integer form where the value is whole, otherwise a decimal with the
        point replaced by ``p`` - ``0.5`` becomes ``0p5``, because a dot in a
        column name breaks every downstream tool that treats it as a namespace
        separator.
    """
    if isinstance(value, int) or float(value).is_integer():
        return str(int(value))
    return f"{value:g}".replace(".", "p").replace("-", "m")


def _jsonable(value: Any) -> Any:
    """Convert a normalised parameter value into a JSON-ready one.

    Args:
        value: The value.

    Returns:
        Tuples and frozensets rendered as lists, everything else unchanged.
    """
    if isinstance(value, tuple):
        return [_jsonable(item) for item in value]
    if isinstance(value, frozenset):
        return sorted(_jsonable(item) for item in value)
    return value
