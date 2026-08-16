"""The dataset specification: everything that decides what a dataset contains.

This is the value a study records. Two builds whose specifications fingerprint
identically, against sources whose identities fingerprint identically, must
produce identical datasets; if they do not, the specification is what is wrong,
which is a bug with a location rather than a mystery.

**Nothing important is inferred.** There is no default missing-data policy, no
default alignment for a multi-instrument universe and no default adjustment. A
study that has not decided what to do about a gap has not decided what its
dataset is, and guessing on its behalf produces a number describing a dataset
nobody chose. What *is* defaulted is deliberately inconsequential: the bar
columns, the warm-up policy's *recording* behaviour, and the specification's own
version.

**The specification is declarative, and it is checked at construction.** A
feature naming an unregistered factory, a label whose factory is not in the
label family, a forward fill permitted for a price column, a reference
instrument outside the universe - each is refused before a single bar is read.
A specification that cannot be built is a record of an experiment that never
happened.

**Feature and label are separated here, before any data exists.** The
declaration has two fields, :attr:`DatasetSpec.features` and
:attr:`DatasetSpec.labels`, and each is validated against Module 011's registry:
a factory in the ``LABEL`` family is refused in the first and required in the
second. There is no way to declare a forward-looking column as an ordinary
feature, which is the structural half of the guarantee
:mod:`aqrp.datasets.columns` completes.

**Adjustment is declared, never performed here.** :class:`AdjustmentSpec`
records which Module 010 preparation applies to which instrument; the arithmetic
is Module 010's and this package does not reimplement a single line of it. The
corporate actions themselves must be *supplied* to the builder - the platform
ships no vendor feed, and an unsupplied action is a series with an uncorrected
step that nothing can detect.
"""

from __future__ import annotations

from collections.abc import Mapping as MappingABC, Sequence as SequenceABC
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from aqrp.core.clock import ensure_utc
from aqrp.core.errors import NotFoundError
from aqrp.datasets.enums import AlignmentPolicy, MissingPolicy, WarmupPolicy
from aqrp.datasets.errors import DatasetSpecError
from aqrp.features.spec import FeatureKind, FeatureSpec, normalise_params
from aqrp.indicators.registry import INDICATORS
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence
    from datetime import datetime

    from aqrp.datasets.source import SourceIdentity
    from aqrp.datasets.splits import SplitSpec
    from aqrp.features.registry import FeatureDefinition, FeatureRegistry
    from aqrp.indicators.contract import BoundIndicator
    from aqrp.indicators.registry import IndicatorRegistry
    from aqrp.instruments.pipeline import PreparationSpec
    from aqrp.sessions.calendars import TradingCalendar
    from aqrp.sessions.engine import SessionEngine

__all__ = [
    "DEFAULT_BAR_COLUMNS",
    "PRICE_COLUMNS",
    "AdjustmentSpec",
    "AlignmentSpec",
    "DatasetSpec",
    "IndicatorRequest",
    "LabelSpec",
    "MissingDataSpec",
    "SessionSpec",
]

#: The bar columns a dataset carries unless it says otherwise. Volume is
#: included because a dataset that omitted it would silently disable every
#: volume feature, and the omission would show up as a missing column three
#: layers away from the specification that caused it.
DEFAULT_BAR_COLUMNS: tuple[str, ...] = ("open", "high", "low", "close", "volume")

#: The columns a forward fill may never be permitted for. A forward-filled close
#: is a trade at a price nobody quoted, on a bar the venue was closed for, and it
#: is indistinguishable in a chart from a real quiet period.
PRICE_COLUMNS: frozenset[str] = frozenset({"open", "high", "low", "close"})


@dataclass(frozen=True, slots=True)
class IndicatorRequest:
    """One Module 012 convention a dataset declares.

    Held as a request rather than as a bound indicator so that the specification
    stays a plain value: a binding holds a reference to a registry entry, and a
    specification holding one could not be recorded, compared or rebuilt after
    the process that made it ended.

    Attributes:
        name: The indicator's registry name.
        params: The parameters, as sorted pairs. Build with :meth:`of`.
        inputs: Names of the columns the indicator reads instead of the bars.
        alias: The output column stem, overriding the derived one.

    Example:
        >>> request = IndicatorRequest.of("rsi", period=14)
        >>> request.name, request.value("period")
        ('rsi', 14)
        >>> request == IndicatorRequest.of("rsi", period=14)
        True
    """

    name: str
    params: tuple[tuple[str, Any], ...] = ()
    inputs: tuple[str, ...] = ()
    alias: str = ""

    @classmethod
    def of(
        cls,
        name: str,
        *,
        inputs: Iterable[str] = (),
        alias: str = "",
        **params: Any,
    ) -> IndicatorRequest:
        """Build a request from keyword parameters.

        Args:
            name: The indicator's registry name.
            inputs: Names of the columns it reads instead of the bars.
            alias: The output column stem.
            **params: The indicator's parameters.

        Returns:
            The request, with parameters normalised so that two requests for one
            indicator are equal whatever order the keywords were written in.
        """
        return cls(
            name=name,
            params=normalise_params(params),
            inputs=tuple(inputs),
            alias=alias,
        )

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

    def bind(self, registry: IndicatorRegistry | None = None) -> BoundIndicator:
        """Resolve the request against the indicator registry.

        Args:
            registry: Where the indicator is looked up; the platform registry
                when omitted.

        Returns:
            The binding, from which the warm-up, the columns and the fingerprint
            - including the *convention's version* - are read.

        Raises:
            NotFoundError: If the indicator is not registered.
            ValidationError: If the parameters are not ones it accepts.
        """
        target = INDICATORS if registry is None else registry
        return target.get(self.name).bind_values(
            dict(self.params), inputs=self.inputs, alias=self.alias
        )

    def describe(self) -> dict[str, Any]:
        """Return the request as a JSON-ready mapping.

        Returns:
            Every field that changes the column it produces.
        """
        return {
            "name": self.name,
            "params": dict(self.params),
            "inputs": list(self.inputs),
            "alias": self.alias,
        }


@dataclass(frozen=True, slots=True)
class LabelSpec:
    """One forward-looking column a dataset declares.

    A label is an ordinary Module 011 feature from the ``labels`` family. What
    this wrapper adds is the *declaration*: a label is named in its own field of
    the specification, is validated to be in the label family, and publishes the
    horizon an embargo has to be sized from.

    Attributes:
        spec: The underlying feature specification.
        horizon: How many bars ahead the label reads; derived from the
            specification's ``horizon`` parameter when zero.

    Example:
        >>> label = LabelSpec.of("labels.forward_return", horizon=5)
        >>> label.name
        'labels_forward_return_5'
        >>> label.reads_ahead
        5
    """

    spec: FeatureSpec
    horizon: int = 0

    def __post_init__(self) -> None:
        """Check that the specification names a label.

        Raises:
            DatasetSpecError: If the factory is not registered, or is registered
                under a family that is not ``LABEL``. This is the structural
                half of the feature/label separation: a column that reads five
                bars ahead cannot be declared as anything but a label, so it
                cannot reach a feature matrix by accident.
        """
        definition = _definition(self.spec.factory, "label")
        if definition.kind is not FeatureKind.LABEL:
            message = "a dataset label must come from the label family"
            raise DatasetSpecError(
                message,
                context={"factory": self.spec.factory, "kind": definition.kind.value},
            )
        if self.horizon < 0:
            message = "a label horizon must not be negative"
            raise DatasetSpecError(
                message, context={"factory": self.spec.factory, "horizon": self.horizon}
            )

    @classmethod
    def of(cls, factory: str, *, alias: str = "", **params: Any) -> LabelSpec:
        """Build a label from a factory name and parameters.

        Args:
            factory: The label factory, such as ``labels.forward_return``.
            alias: The output column name.
            **params: The factory's parameters, typically ``horizon``.

        Returns:
            The label specification.

        Raises:
            DatasetSpecError: If the factory is not a registered label.
        """
        return cls(spec=FeatureSpec.of(factory, alias=alias, **params))

    @property
    def name(self) -> str:
        """Return the output column name."""
        return self.spec.name

    @property
    def reads_ahead(self) -> int:
        """Return how many bars ahead the label reads.

        Returns:
            The explicit :attr:`horizon` when one was given, otherwise the
            specification's ``horizon`` parameter, otherwise the registered
            default, otherwise one. A label whose horizon cannot be established
            still reports at least one bar, because a forward-looking column
            with a declared horizon of zero would size an embargo to nothing.
        """
        if self.horizon:
            return self.horizon
        declared = self.spec.value("horizon")
        if isinstance(declared, int) and declared > 0:
            return declared
        default = _definition(self.spec.factory, "label").defaults.get("horizon")
        return default if isinstance(default, int) and default > 0 else 1

    def describe(self) -> dict[str, Any]:
        """Return the label as a JSON-ready mapping.

        Returns:
            The specification and the resolved horizon.
        """
        return {**self.spec.describe(), "horizon": self.reads_ahead}


@dataclass(frozen=True, slots=True)
class AlignmentSpec:
    """How several instruments are put onto one timeline.

    Attributes:
        policy: Which instants become rows.
        reference: The instrument whose instants are the rows, for
            :attr:`~aqrp.datasets.enums.AlignmentPolicy.REFERENCE`.

    Example:
        >>> AlignmentSpec(policy=AlignmentPolicy.INTERSECTION).reference
        ''
        >>> AlignmentSpec(policy=AlignmentPolicy.REFERENCE, reference="EURUSD").reference
        'EURUSD'
    """

    policy: AlignmentPolicy = AlignmentPolicy.UNION
    reference: str = ""

    def __post_init__(self) -> None:
        """Validate the alignment.

        Raises:
            DatasetSpecError: If a reference alignment names no instrument, or a
                non-reference alignment names one. The second is refused rather
                than ignored: a specification carrying a reference that nothing
                reads is a specification whose author believed something else was
                happening.
        """
        wants_reference = self.policy is AlignmentPolicy.REFERENCE
        if wants_reference and not self.reference.strip():
            message = "a reference alignment must name the instrument whose instants are the rows"
            raise DatasetSpecError(message, context={"policy": self.policy.value})
        if not wants_reference and self.reference:
            message = "only a reference alignment may name a reference instrument"
            raise DatasetSpecError(
                message, context={"policy": self.policy.value, "reference": self.reference}
            )

    def describe(self) -> dict[str, Any]:
        """Return the alignment as a JSON-ready mapping."""
        return {"policy": self.policy.value, "reference": self.reference}


@dataclass(frozen=True, slots=True)
class MissingDataSpec:
    """What the dataset does with a value the source did not supply.

    Attributes:
        policy: The rule applied.
        fill_columns: The columns a forward fill is permitted for. Empty under
            every policy but :attr:`~aqrp.datasets.enums.MissingPolicy.FORWARD_FILL`,
            and never a price under any of them.
        required_columns: The columns :attr:`~aqrp.datasets.enums.MissingPolicy.REJECT`
            and :attr:`~aqrp.datasets.enums.MissingPolicy.DROP_ROWS` judge a row
            by; every bar column when empty.
        max_missing_fraction: The share of rows a policy may remove or leave
            missing before the dataset reports itself unusable. ``1.0`` disables
            the check without disabling the count.

    Example:
        >>> MissingDataSpec(policy=MissingPolicy.PRESERVE).policy.invents_data
        False
        >>> spec = MissingDataSpec(
        ...     policy=MissingPolicy.FORWARD_FILL, fill_columns=("open_interest",)
        ... )
        >>> spec.permits_fill("open_interest"), spec.permits_fill("close")
        (True, False)
    """

    policy: MissingPolicy
    fill_columns: tuple[str, ...] = ()
    required_columns: tuple[str, ...] = ()
    max_missing_fraction: float = 1.0

    def __post_init__(self) -> None:
        """Validate the policy.

        Raises:
            DatasetSpecError: If a fill is permitted for a price column, if fill
                columns are named under a policy that does not fill, if a
                forward fill names no columns, or if the fraction is outside
                ``[0, 1]``. Naming no columns is refused because a blanket
                forward fill is precisely the operation that must never be
                expressible: the policy exists so that filling is *narrow* and
                recorded, not so that it is convenient.
        """
        forbidden = sorted(PRICE_COLUMNS.intersection(self.fill_columns))
        if forbidden:
            message = "a forward fill is never permitted for a price column"
            raise DatasetSpecError(message, context={"columns": forbidden})
        if self.fill_columns and self.policy is not MissingPolicy.FORWARD_FILL:
            message = "fill columns may only be named under the forward-fill policy"
            raise DatasetSpecError(
                message,
                context={"policy": self.policy.value, "columns": list(self.fill_columns)},
            )
        if self.policy is MissingPolicy.FORWARD_FILL and not self.fill_columns:
            message = "a forward fill must name the columns it is permitted for"
            raise DatasetSpecError(message, context={"policy": self.policy.value})
        if not 0.0 <= self.max_missing_fraction <= 1.0:
            message = "the missing-data ceiling must be a fraction between zero and one"
            raise DatasetSpecError(
                message, context={"max_missing_fraction": self.max_missing_fraction}
            )

    def permits_fill(self, column: str) -> bool:
        """Return whether a column may be forward-filled.

        Args:
            column: The column name.

        Returns:
            ``True`` only under the forward-fill policy and only for a column
            the specification named.
        """
        return self.policy is MissingPolicy.FORWARD_FILL and column in self.fill_columns

    def judges(self, columns: Sequence[str]) -> tuple[str, ...]:
        """Return the columns a completeness check applies to.

        Args:
            columns: The dataset's bar columns.

        Returns:
            The declared required columns, or every bar column when none were
            declared.
        """
        return self.required_columns or tuple(columns)

    def describe(self) -> dict[str, Any]:
        """Return the policy as a JSON-ready mapping."""
        return {
            "policy": self.policy.value,
            "invents_data": self.policy.invents_data,
            "fill_columns": list(self.fill_columns),
            "required_columns": list(self.required_columns),
            "max_missing_fraction": self.max_missing_fraction,
        }


@dataclass(frozen=True, slots=True)
class AdjustmentSpec:
    """Which Module 010 preparation applies to which instrument.

    Attributes:
        preparations: One :class:`~aqrp.instruments.pipeline.PreparationSpec`
            per instrument that needs adjusting, keyed by its own symbol.
        require_usable: Refuse the dataset when a preparation reports itself
            unusable - an action the engine could not correct, or a validation
            failure. On by default, because an uncorrected corporate action
            produces a series with a step in it that looks entirely ordinary.

    Example:
        >>> AdjustmentSpec().is_empty
        True
        >>> AdjustmentSpec().describe()["preparations"]
        {}
    """

    preparations: tuple[PreparationSpec, ...] = ()
    require_usable: bool = True

    def __post_init__(self) -> None:
        """Validate the preparations.

        Raises:
            DatasetSpecError: If two preparations name one instrument. Refused
                rather than resolved by order: two adjustment policies for one
                series is a declaration mistake, and the second silently winning
                is how a study reports the wrong adjustment method.
        """
        seen: set[str] = set()
        for preparation in self.preparations:
            symbol = preparation.symbol.strip().upper()
            if symbol in seen:
                message = "two adjustment preparations name the same instrument"
                raise DatasetSpecError(message, context={"symbol": symbol})
            seen.add(symbol)

    @property
    def is_empty(self) -> bool:
        """Return whether no instrument is adjusted."""
        return not self.preparations

    def symbols(self) -> tuple[str, ...]:
        """Return every instrument that is adjusted, sorted."""
        return tuple(sorted(spec.symbol.strip().upper() for spec in self.preparations))

    def preparation(self, symbol: str) -> PreparationSpec | None:
        """Return the preparation for an instrument.

        Args:
            symbol: The instrument.

        Returns:
            The preparation, or ``None`` when the instrument is used as printed.
        """
        wanted = symbol.strip().upper()
        for preparation in self.preparations:
            if preparation.symbol.strip().upper() == wanted:
                return preparation
        return None

    def describe(self) -> dict[str, Any]:
        """Return the adjustment as a JSON-ready mapping."""
        return {
            "require_usable": self.require_usable,
            "preparations": {
                preparation.symbol.strip().upper(): preparation.describe()
                for preparation in sorted(
                    self.preparations, key=lambda spec: spec.symbol.strip().upper()
                )
            },
        }


@dataclass(frozen=True, slots=True)
class SessionSpec:
    """Which clock, calendar and sessions the dataset is reckoned against.

    Held as names rather than as objects, because a specification that carried a
    live :class:`~aqrp.sessions.engine.SessionEngine` could not be recorded,
    compared or rebuilt in another process. :meth:`engine` and :meth:`calendar`
    resolve the names through Module 008 at build time.

    Attributes:
        timezone: The zone the time and session feature families reckon local
            dates in.
        exchange: A venue code, such as ``XNYS``. Produces an engine covering
            that venue's phases.
        asset_class: An asset-class name, such as ``fx`` or ``crypto``, for a
            universe with no single venue.
        restrict_to_open: Keep only the instants at which the engine reports the
            market open. Off by default: a dataset silently missing every
            after-hours bar is a dataset whose sample nobody chose.

    Example:
        >>> SessionSpec().engine() is None
        True
        >>> SessionSpec(exchange="XNYS").calendar().code
        'XNYS'
    """

    timezone: str = "UTC"
    exchange: str = ""
    asset_class: str = ""
    restrict_to_open: bool = False

    def __post_init__(self) -> None:
        """Normalise the names and check the combination.

        Raises:
            DatasetSpecError: If the rows are to be restricted to open instants
                but nothing names a market. Refused rather than treated as a
                no-op: a specification asking for open bars and receiving all of
                them has changed the sample without changing what it recorded.
        """
        object.__setattr__(self, "exchange", self.exchange.strip().upper())
        object.__setattr__(self, "asset_class", self.asset_class.strip().lower())
        if self.restrict_to_open and not (self.exchange or self.asset_class):
            message = "restricting a dataset to open instants needs an exchange or an asset class"
            raise DatasetSpecError(message, context={"timezone": self.timezone})

    @property
    def is_declared(self) -> bool:
        """Return whether the specification names a market at all."""
        return bool(self.exchange or self.asset_class)

    def engine(self) -> SessionEngine | None:
        """Resolve the Module 008 session engine.

        Returns:
            The engine, or ``None`` when no market was named - which disables
            the session and time feature families rather than making them wrong.

        Raises:
            NotFoundError: If the venue is unknown.
            ValidationError: If an exchange-traded asset class is named without
                a venue.
        """
        from aqrp.domain.enums import AssetClass  # noqa: PLC0415 - resolved at build time
        from aqrp.sessions.engine import SessionEngine  # noqa: PLC0415 - same

        if self.exchange:
            family = AssetClass(self.asset_class) if self.asset_class else None
            return SessionEngine.for_exchange(self.exchange, family)
        if self.asset_class:
            return SessionEngine.for_asset_class(AssetClass(self.asset_class))
        return None

    def calendar(self) -> TradingCalendar | None:
        """Resolve the Module 008 trading calendar.

        Returns:
            The venue's calendar, or ``None`` when no venue was named.

        Raises:
            NotFoundError: If the venue is unknown.
        """
        from aqrp.sessions.calendars import get_calendar  # noqa: PLC0415 - resolved at build time

        return get_calendar(self.exchange) if self.exchange else None

    def describe(self) -> dict[str, Any]:
        """Return the session configuration as a JSON-ready mapping."""
        return {
            "timezone": self.timezone,
            "exchange": self.exchange,
            "asset_class": self.asset_class,
            "restrict_to_open": self.restrict_to_open,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class DatasetSpec:
    """Everything that decides what a research dataset contains.

    Attributes:
        name: A human name for the dataset. Part of the identity, because two
            datasets built from one configuration for two different studies are
            two datasets in every record that matters.
        universe: The instruments, in the order the study named them.
        timeframe: The canonical base timeframe, such as ``1h``.
        start: Inclusive lower bound of the requested coverage, timezone-aware.
        end: Exclusive upper bound, timezone-aware.
        source: What the raw bars came from.
        missing: What to do about values the source did not supply.
        alignment: How several instruments become one timeline.
        sessions: Which clock, calendar and sessions the dataset is reckoned in.
        adjustment: Which Module 010 preparation applies to which instrument.
        bar_columns: Which of the six OHLCV columns to carry.
        auxiliary_columns: Vendor columns to carry alongside them.
        higher_timeframes: Coarser views of the same instruments, made available
            to the multi-timeframe feature families. Aligned by Module 011
            without look-ahead.
        features: Module 011 features, none of which may be forward-looking.
        indicators: Module 012 conventions.
        labels: Forward-looking columns, declared as such.
        warmup: What happens to the rows before every column is valid.
        split: The chronological split, when the study declares one.
        version: The specification's own version, bumped by a study when it
            changes what a name means.
        notes: Anything a reader would want that the fields do not carry.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.datasets.source import SourceIdentity
        >>> spec = DatasetSpec(
        ...     name="eurusd-daily",
        ...     universe=("EURUSD",),
        ...     timeframe="1d",
        ...     start=datetime(2020, 1, 1, tzinfo=UTC),
        ...     end=datetime(2021, 1, 1, tzinfo=UTC),
        ...     source=SourceIdentity(name="fixture"),
        ...     missing=MissingDataSpec(policy=MissingPolicy.PRESERVE),
        ...     indicators=(IndicatorRequest.of("rsi", period=14),),
        ...     labels=(LabelSpec.of("labels.forward_return", horizon=5),),
        ... )
        >>> spec.label_horizon
        5
        >>> spec.dataset_id().startswith("ds-")
        True
        >>> spec.fingerprint() == spec.fingerprint()
        True
    """

    name: str
    universe: tuple[str, ...]
    timeframe: str
    start: datetime
    end: datetime
    source: SourceIdentity
    missing: MissingDataSpec
    alignment: AlignmentSpec = field(default_factory=AlignmentSpec)
    sessions: SessionSpec = field(default_factory=SessionSpec)
    adjustment: AdjustmentSpec = field(default_factory=AdjustmentSpec)
    bar_columns: tuple[str, ...] = DEFAULT_BAR_COLUMNS
    auxiliary_columns: tuple[str, ...] = ()
    higher_timeframes: tuple[str, ...] = ()
    features: tuple[FeatureSpec, ...] = ()
    indicators: tuple[IndicatorRequest, ...] = ()
    labels: tuple[LabelSpec, ...] = ()
    warmup: WarmupPolicy = WarmupPolicy.MARK
    split: SplitSpec | None = None
    version: str = "1.0.0"
    notes: str = ""

    def __post_init__(self) -> None:
        """Normalise and validate the whole specification.

        Raises:
            DatasetSpecError: If the name is empty, the universe is empty or
                holds a duplicate, the range is inverted, a bar column is not
                one of the six, a feature names an unregistered factory or a
                forward-looking one, a reference instrument is outside the
                universe, or a higher timeframe repeats the base one.
        """
        object.__setattr__(self, "name", self.name.strip())
        object.__setattr__(self, "timeframe", self.timeframe.strip())
        object.__setattr__(
            self, "universe", tuple(symbol.strip().upper() for symbol in self.universe)
        )
        object.__setattr__(self, "start", ensure_utc(self.start))
        object.__setattr__(self, "end", ensure_utc(self.end))

        self._validate_identity()
        self._validate_columns()
        self._validate_universe_references()
        self._validate_features()

    def _validate_identity(self) -> None:
        """Check the name, the timeframe, the universe and the coverage.

        Raises:
            DatasetSpecError: If the name or the timeframe is empty, the universe
                is empty or names an instrument twice, or the coverage ends
                before it starts.
        """
        if not self.name:
            message = "a dataset specification needs a name"
            raise DatasetSpecError(message, context={"notes": self.notes})
        if not self.timeframe:
            message = "a dataset specification needs a timeframe"
            raise DatasetSpecError(message, context={"name": self.name})
        if not self.universe:
            message = "a dataset specification needs at least one instrument"
            raise DatasetSpecError(message, context={"name": self.name})
        if len(set(self.universe)) != len(self.universe):
            message = "a dataset universe must not name an instrument twice"
            raise DatasetSpecError(
                message, context={"name": self.name, "universe": list(self.universe)}
            )
        if self.end <= self.start:
            message = "a dataset's coverage ends before it starts"
            raise DatasetSpecError(
                message,
                context={
                    "name": self.name,
                    "start": self.start.isoformat(),
                    "end": self.end.isoformat(),
                },
            )

    def _validate_columns(self) -> None:
        """Check the bar columns and the declared higher timeframes.

        Raises:
            DatasetSpecError: If a bar column is not one of the six the
                platform's bar carries, if no bar column is carried at all, or
                if a higher timeframe repeats the base one.
        """
        unknown = sorted(set(self.bar_columns) - set(DEFAULT_BAR_COLUMNS))
        if unknown:
            message = "a bar column must be one of the six the platform's bar carries"
            raise DatasetSpecError(
                message, context={"columns": unknown, "available": list(DEFAULT_BAR_COLUMNS)}
            )
        if not self.bar_columns:
            message = "a dataset must carry at least one bar column"
            raise DatasetSpecError(message, context={"name": self.name})

        repeated = sorted(set(self.higher_timeframes) & {self.timeframe})
        if repeated:
            message = "a higher timeframe must be coarser than the base timeframe"
            raise DatasetSpecError(
                message, context={"timeframe": self.timeframe, "repeated": repeated}
            )

    def _validate_universe_references(self) -> None:
        """Check that everything naming an instrument names one in the universe.

        Raises:
            DatasetSpecError: If a reference alignment or an adjustment names an
                instrument the universe does not hold. Refused rather than
                ignored: a specification adjusting a symbol it never loads is a
                specification whose author believed something else was happening.
        """
        if (
            self.alignment.policy is AlignmentPolicy.REFERENCE
            and self.alignment.reference.strip().upper() not in self.universe
        ):
            message = "a reference instrument must be part of the universe"
            raise DatasetSpecError(
                message,
                context={
                    "reference": self.alignment.reference,
                    "universe": list(self.universe),
                },
            )

        outside = sorted(set(self.adjustment.symbols()) - set(self.universe))
        if outside:
            message = "an adjustment names an instrument outside the universe"
            raise DatasetSpecError(
                message, context={"symbols": outside, "universe": list(self.universe)}
            )

    def _validate_features(self) -> None:
        """Check that every declared feature is registered and not a label.

        Raises:
            DatasetSpecError: If a feature names an unregistered factory, or
                names one in the ``LABEL`` family. The second is the half of the
                feature/label separation that lives on the *feature* side: a
                forward-looking factory declared under ``features`` would produce
                a column indistinguishable from a predictor, and a model fitted
                on it would report its own target back as accuracy.
        """
        for spec in self.features:
            definition = _definition(spec.factory, "feature")
            if definition.kind is FeatureKind.LABEL:
                message = "a forward-looking factory must be declared as a label, not a feature"
                raise DatasetSpecError(
                    message,
                    context={"factory": spec.factory, "kind": definition.kind.value},
                )

    @property
    def label_horizon(self) -> int:
        """Return how many bars ahead the furthest label reads.

        Returns:
            Zero for a dataset with no labels. The figure a purge between two
            chronological segments must be at least as wide as, and the number
            of tail rows no label can fill.
        """
        return max((label.reads_ahead for label in self.labels), default=0)

    @property
    def is_multi_instrument(self) -> bool:
        """Return whether the universe names more than one instrument."""
        return len(self.universe) > 1

    @property
    def has_labels(self) -> bool:
        """Return whether the dataset carries any forward-looking column."""
        return bool(self.labels)

    def column_names(self) -> tuple[str, ...]:
        """Return every column the specification declares, in declaration order.

        Returns:
            Bar columns, auxiliary columns, indicator columns, feature columns
            and label columns. Names only - the roles, warm-ups and horizons are
            :class:`~aqrp.datasets.columns.DatasetSchema`'s, built by the
            builder because a warm-up cannot be known without the registry.
        """
        indicator_columns = tuple(
            name for request in self.indicators for name in request.bind().column_names()
        )
        return (
            *self.bar_columns,
            *self.auxiliary_columns,
            *indicator_columns,
            *(spec.name for spec in self.features),
            *(label.name for label in self.labels),
        )

    def feature_registry(self) -> FeatureRegistry:
        """Return the registry every declared computation resolves against.

        Returns:
            Module 012's feature registry, which *is* Module 011's with the
            indicator family registered into it
            (`ADR-0015 <../../../docs/adr/0015-indicators-are-bound-features.md>`_).
            One registry rather than two is what lets an indicator, a feature
            and a label be ordered by a single dependency graph.
        """
        return INDICATORS.features

    def with_split(self, split: SplitSpec) -> DatasetSpec:
        """Return a copy carrying a split specification.

        Args:
            split: The chronological split.

        Returns:
            A new specification. The split is part of the identity, because two
            studies reporting on differently purged test segments are not
            comparable.
        """
        return replace(self, split=split)

    def with_source(self, source: SourceIdentity) -> DatasetSpec:
        """Return a copy naming a different source.

        Args:
            source: The source identity.

        Returns:
            A new specification.
        """
        return replace(self, source=source)

    def narrowed(self, start: datetime, end: datetime) -> DatasetSpec:
        """Return a copy over a shorter coverage.

        Args:
            start: Inclusive lower bound, timezone-aware.
            end: Exclusive upper bound, timezone-aware.

        Returns:
            A new specification, and therefore a different dataset identity -
            which is correct: a dataset over four years and the same recipe over
            two are not the same dataset, and a cache that treated them as one
            would serve the wrong sample.

        Raises:
            DatasetSpecError: If the range is inverted.
        """
        return replace(self, start=start, end=end)

    def fingerprint(self) -> str:
        """Return a content digest of the whole specification.

        Returns:
            A hex digest over every field that changes what the dataset
            contains, including the indicator *conventions'* versions - so a
            change to what ``RSI(14)`` means changes the dataset, exactly as it
            changes a Module 016 strategy.
        """
        return hash_value(self.describe())

    def dataset_id(self) -> str:
        """Return the dataset's configuration-derived identifier.

        Returns:
            A content-addressed identifier prefixed ``ds-``. Derived from the
            configuration and the source's identity, never from a clock: two
            datasets built a year apart from one specification and one source
            have one identifier, and a dataset built at the same instant from a
            different feature set has another.
        """
        from aqrp.core.identifiers import content_id  # noqa: PLC0415 - keeps the graph shallow

        return content_id(self.describe(), prefix="ds")

    def describe(self) -> dict[str, Any]:
        """Return the specification as a JSON-ready mapping.

        Returns:
            Every field that changes what the dataset contains. Keys are in a
            fixed order and every collection is either declaration-ordered or
            sorted, so the rendering - and therefore the fingerprint - does not
            depend on a dictionary's iteration order.
        """
        return {
            "name": self.name,
            "version": self.version,
            "universe": list(self.universe),
            "timeframe": self.timeframe,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "source": self.source.describe(),
            "bar_columns": list(self.bar_columns),
            "auxiliary_columns": list(self.auxiliary_columns),
            "higher_timeframes": list(self.higher_timeframes),
            "alignment": self.alignment.describe(),
            "missing": self.missing.describe(),
            "sessions": self.sessions.describe(),
            "adjustment": self.adjustment.describe(),
            "indicators": [
                {**request.describe(), "fingerprint": request.bind().fingerprint()}
                for request in self.indicators
            ],
            "features": [spec.describe() for spec in self.features],
            "labels": [label.describe() for label in self.labels],
            "label_horizon": self.label_horizon,
            "warmup": self.warmup.value,
            "split": None if self.split is None else self.split.describe(),
            "notes": self.notes,
        }

    def lines(self) -> list[str]:
        """Return the specification as human-readable lines.

        Returns:
            A header, then one line per declared group.
        """
        columns = self.column_names()
        adjusted = "none" if self.adjustment.is_empty else ", ".join(self.adjustment.symbols())
        return [
            f"dataset {self.name} v{self.version} [{self.dataset_id()}]",
            f"  source: {self.source}",
            f"  universe: {', '.join(self.universe)} at {self.timeframe}",
            f"  coverage: {self.start.date()} .. {self.end.date()}",
            f"  alignment: {self.alignment.policy.value}"
            + (f" on {self.alignment.reference}" if self.alignment.reference else ""),
            f"  missing: {self.missing.policy.value}"
            + (" [INVENTS DATA]" if self.missing.policy.invents_data else ""),
            f"  adjustment: {adjusted}",
            (
                f"  columns: {len(columns)} declared, {len(self.labels)} label(s), "
                f"horizon {self.label_horizon}"
            ),
            f"  warm-up policy: {self.warmup.value}",
            *(
                [f"  split: {', '.join(role.value for role in self.split.roles)}"]
                if self.split is not None
                else []
            ),
        ]


def _definition(factory: str, kind: str) -> FeatureDefinition:
    """Look one factory up in the registry every declaration resolves against.

    Args:
        factory: The factory name.
        kind: What the caller was declaring, for the error message.

    Returns:
        The registered definition.

    Raises:
        DatasetSpecError: If the factory is not registered. Raised as a
            specification error rather than passed through as a lookup failure,
            because from a study's point of view a misspelt factory is a mistake
            in its declaration and not a missing key somewhere in the platform.
    """
    try:
        return INDICATORS.features.get(factory)
    except NotFoundError as error:
        message = f"a dataset {kind} names a factory nobody registered"
        raise DatasetSpecError(
            message, context={"factory": factory, "declared_as": kind}
        ) from error


def as_feature_specs(entries: Iterable[Any]) -> tuple[FeatureSpec, ...]:
    """Coerce a shorthand sequence into feature specifications.

    Args:
        entries: A factory name, a ``(name, params)`` pair, a
            ``(name, params, inputs)`` triple, or a
            :class:`~aqrp.features.spec.FeatureSpec`.

    Returns:
        The specifications, in the order given.

    Raises:
        DatasetSpecError: If an entry has none of those shapes.

    The same shorthand :meth:`~aqrp.features.pipeline.FeaturePipeline.of`
    accepts, reimplemented here only because the failure has to be a dataset
    specification error - a caller declaring a dataset should not have to learn
    that its feature list is validated by another package.
    """
    resolved: list[FeatureSpec] = []
    for entry in entries:
        match entry:
            case FeatureSpec():
                resolved.append(entry)
            case str():
                resolved.append(FeatureSpec.of(entry))
            case (str() as name, MappingABC() as params):
                resolved.append(FeatureSpec.of(name, **dict(params)))
            case (str() as name, MappingABC() as params, SequenceABC() as inputs):
                resolved.append(FeatureSpec.of(name, inputs=tuple(inputs), **dict(params)))
            case _:
                message = "a feature entry is a name, a (name, params) pair, a triple, or a spec"
                raise DatasetSpecError(message, context={"entry": repr(entry)[:120]})
    return tuple(resolved)
