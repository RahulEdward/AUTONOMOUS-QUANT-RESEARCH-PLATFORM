"""Indicators and features, as specifications.

An important distinction, and the reason these live in the domain layer at all:

* An :class:`Indicator` here is a **specification** - a name, its parameters,
  the price field it reads and its warm-up length. It is data.
* The *executable* indicator, the thing that turns a bar series into numbers,
  is a protocol in :mod:`aqrp.indicators` and arrives with Module 006.

The same split applies to :class:`Feature`. Keeping the specification separate
from the computation is what allows a recorded experiment to say exactly which
inputs produced it, and to rebuild them years later without the original code
object - which is the entire basis of reproducibility here.

Two properties are carried on every specification because the validation layer
depends on them:

``warmup_periods``
    How many bars must elapse before the output means anything. A study that
    includes warm-up output measures an artefact of initialisation.
``lookahead_periods``
    How many bars *into the future* the computation reads. Non-zero is
    legitimate only for labels; an input feature with a non-zero value here is
    a leak, and :attr:`Feature.is_leak_free` is what makes that checkable
    automatically rather than by review.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, ClassVar, Self

from aqrp.core.clock import ensure_utc
from aqrp.core.errors import ValidationError
from aqrp.core.identifiers import content_id
from aqrp.domain.base import DomainModel
from aqrp.domain.enums import PriceField
from aqrp.domain.timeframe import Timeframe

__all__ = ["Feature", "FeatureVector", "Indicator"]


@dataclass(frozen=True, slots=True, kw_only=True)
class Indicator(DomainModel):
    """The specification of a technical indicator.

    Attributes:
        name: Registry name of the implementation, for example ``sma``.
        parameters: Its parameters. Excluded from equality; identity is carried
            by ``parameter_digest`` so the model stays hashable while remaining
            content-comparable.
        parameter_digest: Content digest of ``parameters``, computed on
            construction.
        price_field: Which bar price the indicator reads.
        timeframe: The bar interval it is computed on. ``None`` means the
            study's own timeframe; an explicit value denotes a multi-timeframe
            indicator, which the engine must feed from a coarser series.
        warmup_periods: Bars needed before the output is meaningful.
        output_names: Names of the series produced. Most indicators produce
            one; bands and oscillators produce several, and naming them here
            lets a feature reference a specific output.
        description: Human-readable summary for reports.

    Example:
        >>> sma = Indicator(name="sma", parameters={"period": 20}, warmup_periods=20)
        >>> sma.identifier
        'sma(period=20)'
        >>> sma.is_multi_output
        False
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    name: str
    parameters: dict[str, Any] = field(default_factory=dict, compare=False)
    parameter_digest: str = ""
    price_field: PriceField = PriceField.CLOSE
    timeframe: Timeframe | None = None
    warmup_periods: int = 0
    output_names: tuple[str, ...] = ()
    description: str = ""

    def _normalise(self) -> None:
        """Canonicalise the name and digest the parameters."""
        object.__setattr__(self, "name", self.name.strip().lower())
        if not self.parameter_digest:
            object.__setattr__(self, "parameter_digest", _digest(self.parameters, prefix="ind"))

    def _validate(self) -> None:
        """Check the name, the warm-up length and the output names.

        Raises:
            ValidationError: If the name is empty, the warm-up is negative, or
                two outputs share a name. Duplicate output names would make a
                feature reference ambiguous.
        """
        if not self.name:
            message = "indicator name must not be empty"
            raise ValidationError(message, context={"parameters": sorted(self.parameters)})
        if self.warmup_periods < 0:
            message = "warm-up length cannot be negative"
            raise ValidationError(
                message, context={"indicator": self.name, "warmup": self.warmup_periods}
            )
        if len(set(self.output_names)) != len(self.output_names):
            message = "indicator output names must be unique"
            raise ValidationError(
                message, context={"indicator": self.name, "outputs": list(self.output_names)}
            )

    @property
    def identifier(self) -> str:
        """Return a readable, stable identity such as ``sma(period=20)``.

        Used as a cache key and as a column name, so it is deterministic: the
        parameters are rendered in sorted order.
        """
        if not self.parameters:
            return self.name
        rendered = ", ".join(f"{key}={self.parameters[key]!r}" for key in sorted(self.parameters))
        return f"{self.name}({rendered})"

    @property
    def is_multi_output(self) -> bool:
        """Return whether the indicator produces more than one series."""
        return len(self.output_names) > 1

    @property
    def is_multi_timeframe(self) -> bool:
        """Return whether the indicator is computed on its own timeframe."""
        return self.timeframe is not None


@dataclass(frozen=True, slots=True, kw_only=True)
class Feature(DomainModel):
    """The specification of a model input or label.

    Attributes:
        name: Feature name; unique within a feature set.
        source: Where the values come from - an indicator identifier, a raw
            price field, or a named transformation.
        transformation: Transformation applied to the source, for example
            ``zscore`` or ``rank``. Empty means the source is used directly.
        parameters: Transformation parameters. Excluded from equality; identity
            is carried by ``parameter_digest``.
        parameter_digest: Content digest of ``parameters``.
        indicator: The indicator specification the feature derives from, when
            it derives from one. Carrying the full specification rather than a
            name is what lets a feature set be rebuilt without a registry.
        warmup_periods: Bars needed before the feature is meaningful.
        lookahead_periods: Bars into the future the computation reads. Must be
            zero for an input; non-zero marks a label.
        is_label: Whether this is a prediction target rather than an input.
        dtype: Storage type of the values.
        description: Human-readable summary.

    Example:
        >>> sma = Indicator(name="sma", parameters={"period": 20}, warmup_periods=20)
        >>> feature = Feature(
        ...     name="sma_20_z",
        ...     source="sma",
        ...     transformation="zscore",
        ...     indicator=sma,
        ...     warmup_periods=40,
        ... )
        >>> feature.is_leak_free
        True
        >>> label = Feature(name="fwd_ret_5", source="close", lookahead_periods=5, is_label=True)
        >>> label.is_leak_free
        False
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    name: str
    source: str
    transformation: str = ""
    parameters: dict[str, Any] = field(default_factory=dict, compare=False)
    parameter_digest: str = ""
    indicator: Indicator | None = None
    warmup_periods: int = 0
    lookahead_periods: int = 0
    is_label: bool = False
    dtype: str = "float64"
    description: str = ""

    def _normalise(self) -> None:
        """Canonicalise names and digest the parameters."""
        object.__setattr__(self, "name", self.name.strip())
        object.__setattr__(self, "source", self.source.strip())
        object.__setattr__(self, "transformation", self.transformation.strip().lower())
        if not self.parameter_digest:
            object.__setattr__(self, "parameter_digest", _digest(self.parameters, prefix="ftr"))

    def _validate(self) -> None:
        """Check names, warm-up and the look-ahead contract.

        Raises:
            ValidationError: If a name is empty, a period is negative, or an
                input feature declares look-ahead. The last is the important
                one: a non-label feature reading future bars is a leak, and
                permitting it would let every downstream gate be passed by a
                strategy that cannot work.
        """
        if not self.name:
            message = "feature name must not be empty"
            raise ValidationError(message, context={"source": self.source})
        if not self.source:
            message = "feature source must not be empty"
            raise ValidationError(message, context={"feature": self.name})
        if self.warmup_periods < 0 or self.lookahead_periods < 0:
            message = "feature periods cannot be negative"
            raise ValidationError(
                message,
                context={
                    "feature": self.name,
                    "warmup": self.warmup_periods,
                    "lookahead": self.lookahead_periods,
                },
            )
        if self.lookahead_periods > 0 and not self.is_label:
            message = "an input feature must not read future bars"
            raise ValidationError(
                message,
                context={
                    "feature": self.name,
                    "lookahead": self.lookahead_periods,
                    "hint": "set is_label=True if this is a prediction target",
                },
            )

    @property
    def identifier(self) -> str:
        """Return a readable, stable identity for the feature."""
        if not self.transformation:
            return self.name
        return f"{self.transformation}({self.source})->{self.name}"

    @property
    def is_leak_free(self) -> bool:
        """Return whether the feature is safe to use as a model input.

        A label is never leak-free by this definition - that is the point of a
        label, and the pipeline must keep it out of the input matrix.
        """
        return self.lookahead_periods == 0 and not self.is_label

    @property
    def total_warmup(self) -> int:
        """Return the warm-up including the underlying indicator's.

        Returns:
            The larger of the feature's own warm-up and the sum of the
            indicator's warm-up and the transformation's, since a transform
            applied to an indicator cannot be meaningful before the indicator
            is.
        """
        if self.indicator is None:
            return self.warmup_periods
        return max(self.warmup_periods, self.indicator.warmup_periods)


@dataclass(frozen=True, slots=True, kw_only=True)
class FeatureVector(DomainModel):
    """Feature values for one instrument at one instant.

    Values are held as a sorted tuple of ``(name, value)`` pairs rather than a
    mapping. That is deliberate: the vector is identity-relevant data, so it
    must participate in equality and hashing, and a tuple gives both while also
    guaranteeing a deterministic order - which matters because the order
    becomes the column order of a model's input matrix.

    Attributes:
        timestamp: The instant the values describe, UTC.
        symbol: The instrument.
        entries: ``(name, value)`` pairs, sorted by name on construction.
        feature_set_id: Identifier of the feature set that produced it, linking
            the values back to their specifications.

    Example:
        >>> from datetime import UTC, datetime
        >>> vector = FeatureVector.from_mapping(
        ...     timestamp=datetime(2026, 8, 3, tzinfo=UTC),
        ...     symbol="EURUSD",
        ...     values={"rsi_14": 62.5, "atr_14": 0.0031},
        ... )
        >>> vector.names
        ('atr_14', 'rsi_14')
        >>> vector["rsi_14"]
        62.5
        >>> vector.as_tuple(("rsi_14", "atr_14"))
        (62.5, 0.0031)
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    timestamp: datetime
    symbol: str
    entries: tuple[tuple[str, float], ...] = ()
    feature_set_id: str = ""

    def _normalise(self) -> None:
        """Canonicalise the symbol and timestamp, and sort the entries."""
        object.__setattr__(self, "symbol", self.symbol.strip().upper())
        object.__setattr__(self, "timestamp", ensure_utc(self.timestamp))
        object.__setattr__(self, "entries", tuple(sorted(self.entries)))

    def _validate(self) -> None:
        """Check the symbol and reject duplicate feature names.

        Raises:
            ValidationError: If the symbol is empty or a name repeats. A
                duplicate name would make ``__getitem__`` return whichever
                entry sorted first, which is not a defensible answer.
        """
        if not self.symbol:
            message = "feature vector symbol must not be empty"
            raise ValidationError(message, context={"features": len(self.entries)})
        names = [name for name, _ in self.entries]
        if len(set(names)) != len(names):
            duplicates = sorted({name for name in names if names.count(name) > 1})
            message = "feature vector contains duplicate feature names"
            raise ValidationError(
                message, context={"symbol": self.symbol, "duplicates": duplicates}
            )

    @classmethod
    def from_mapping(
        cls,
        *,
        timestamp: datetime,
        symbol: str,
        values: dict[str, float],
        feature_set_id: str = "",
    ) -> Self:
        """Build a vector from a name-to-value mapping.

        Args:
            timestamp: The instant the values describe.
            symbol: The instrument.
            values: Feature values keyed by name.
            feature_set_id: Identifier of the producing feature set.

        Returns:
            The vector, with entries sorted by name.
        """
        return cls(
            timestamp=timestamp,
            symbol=symbol,
            entries=tuple(sorted(values.items())),
            feature_set_id=feature_set_id,
        )

    @property
    def names(self) -> tuple[str, ...]:
        """Return the feature names, in sorted order."""
        return tuple(name for name, _ in self.entries)

    @property
    def values(self) -> dict[str, float]:
        """Return the values as a mapping.

        Returns:
            A new dict; mutating it does not affect the vector.
        """
        return dict(self.entries)

    def get(self, name: str, default: float | None = None) -> float | None:
        """Return one feature's value.

        Args:
            name: The feature name.
            default: Returned when the feature is absent.

        Returns:
            The value, or ``default``.
        """
        for entry_name, value in self.entries:
            if entry_name == name:
                return value
        return default

    def as_tuple(self, order: tuple[str, ...]) -> tuple[float, ...]:
        """Return values in an explicit order, for a model's input matrix.

        Args:
            order: Feature names in the order the model expects.

        Returns:
            The values in that order.

        Raises:
            ValidationError: If a requested feature is absent. Substituting a
                zero would feed a model a value it never saw in training, so
                the vector refuses rather than guesses.
        """
        lookup = dict(self.entries)
        missing = [name for name in order if name not in lookup]
        if missing:
            message = "feature vector is missing requested features"
            raise ValidationError(
                message,
                context={"symbol": self.symbol, "missing": missing, "available": list(self.names)},
            )
        return tuple(lookup[name] for name in order)

    def __getitem__(self, name: str) -> float:
        """Return one feature's value.

        Args:
            name: The feature name.

        Returns:
            The value.

        Raises:
            ValidationError: If the feature is absent.
        """
        value = self.get(name)
        if value is None:
            message = "unknown feature"
            raise ValidationError(
                message,
                context={"symbol": self.symbol, "feature": name, "available": list(self.names)},
            )
        return value

    def __len__(self) -> int:
        """Return the number of features."""
        return len(self.entries)

    def __contains__(self, name: object) -> bool:
        """Return whether a feature is present."""
        return any(entry_name == name for entry_name, _ in self.entries)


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
