"""The indicator contract: what every indicator must be able to say about itself.

An indicator is not a function that turns bars into numbers. A function cannot
be listed, searched, validated, serialised, cached or trimmed, and it cannot
tell a study whether it reads a future bar. So an indicator here is a
**definition** - a declaration of everything a caller or a tool needs to know -
plus the computation, and the two travel together::

    definition = INDICATORS.get("macd")
    definition.version  # '1.0.0'
    definition.schema.defaults()  # {'fast': 12, 'slow': 26, 'signal': 9, ...}
    definition.output_names()  # ('macd', 'signal', 'histogram')

    bound = definition.bind(fast=8, slow=21)
    bound.warmup  # derived, not written down
    bound.compute(context)  # {'': ..., '_signal': ..., '_histogram': ...}

**A definition is a declaration; a bound indicator is a decision.** The
definition says what the indicator accepts; binding it validates one particular
parameterisation and is what everything downstream carries. That split is why an
invalid parameter set fails at ``bind`` rather than four minutes into a
computation, and why a recorded study can carry the decision without the code.

**Warm-up is declared per output and derived from the parameters.** A MACD line
is defined before its signal line is, so the two carry different warm-ups; the
*indicator's* warm-up is the longest of them, because a row is usable only when
every one of its columns is. Nothing in the catalogue writes a warm-up as a
constant - see :mod:`aqrp.indicators.warmup`.

**Look-ahead is a declared class, not an assumption.** Every trading indicator
here is :attr:`LookAhead.CAUSAL`, and the declaration is checked against Module
011's structural rule: an indicator whose computation is registered under a
forward-looking feature kind cannot claim to be causal, and a causal one cannot
be registered under one. The claim is then *tested* rather than trusted, by
recomputing every indicator over a truncated prefix of a series and requiring
the overlap to agree.

**Streaming is classified honestly.** A bounded-window indicator recomputed over
a trailing buffer is exact; an exponentially smoothed one converges to the
whole-series answer rather than matching it; a running total is anchored to
wherever its series began and reproduces the *shape* of the whole-series answer
and not its level. Those are three different guarantees and
:class:`StreamingSemantics` names all three, because one word covering all of
them would be a guarantee that quietly does not hold for two of them.
"""

from __future__ import annotations

import enum
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, Protocol, runtime_checkable

from aqrp.core.errors import ValidationError
from aqrp.features.spec import FeatureKind, FeatureSpec, normalise_params
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    import numpy as np
    from numpy.typing import NDArray

    from aqrp.features.context import FeatureContext
    from aqrp.indicators.parameters import ParameterSchema

__all__ = [
    "INDICATOR_FAMILY",
    "BoundIndicator",
    "Indicator",
    "IndicatorCategory",
    "IndicatorDefinition",
    "IndicatorOutput",
    "IndicatorValues",
    "LookAhead",
    "StreamingSemantics",
]

#: The feature-registry family every indicator is registered under. Indicators
#: are registered as Module 011 features so that they are ordered, warmed up,
#: cached, validated and composed by the machinery that already does all five -
#: see `ADR-0015 <../../../docs/adr/0015-indicators-are-bound-features.md>`_. The
#: namespace is reserved so that an indicator can never collide with a feature,
#: and so ``aqrp features list --family indicator`` is an exact listing.
INDICATOR_FAMILY: Final[str] = "indicator"

#: An indicator name: lower case, letters, digits and underscores.
_NAME_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-z][a-z0-9_]*$")

#: A version: three dot-separated numbers. Not free text, because the registry's
#: replacement rule compares versions and a comparison of free text is a
#: comparison nobody can predict.
_VERSION_PATTERN: Final[re.Pattern[str]] = re.compile(r"^\d+\.\d+\.\d+$")

#: An output suffix: empty for the primary, or an underscore-led name.
_SUFFIX_PATTERN: Final[re.Pattern[str]] = re.compile(r"^_[a-z][a-z0-9_]*$")

type IndicatorValues = dict[str, NDArray[np.float64]]
"""What an indicator computes: output *suffix* to values.

The empty suffix is the primary output and takes the column's own name; any
other suffix is appended to it. The shape is Module 011's
:data:`~aqrp.features.registry.FeatureOutput`, unchanged, because an indicator's
result travels through Module 011's frame.
"""

type IndicatorFunction = Callable[[FeatureContext, "BoundIndicator"], IndicatorValues]
"""The signature every indicator implements."""

type WarmupFunction = Callable[["BoundIndicator"], int]
"""How an output's warm-up is derived from a bound parameterisation."""


class IndicatorCategory(enum.StrEnum):
    """What question an indicator answers.

    How a catalogue is browsed and how a study selects - "every volatility
    indicator", "the channel family". Distinct from
    :class:`~aqrp.features.spec.FeatureKind`, which records which *computation*
    family the indicator's arithmetic belongs to: an average true range is a
    volatility indicator computed by a volatility feature, and a Keltner channel
    is a channel indicator computed by one too.
    """

    TREND = "trend"
    """Direction and the smoothed level a direction is read from."""

    MOMENTUM = "momentum"
    """Speed, persistence and exhaustion of a move."""

    VOLATILITY = "volatility"
    """How far the price travelled, in price units or as a dispersion."""

    VOLUME = "volume"
    """Traded quantity, and what it implies about a move."""

    PRICE = "price"
    """Levels and ranges derived from one bar's four prices."""

    CHANNEL = "channel"
    """Bands and envelopes drawn around a level."""


class LookAhead(enum.StrEnum):
    """Whether an indicator may read a bar after the one it describes."""

    CAUSAL = "causal"
    """Reads bars up to and including ``t`` and no further. Every trading
    indicator must be this, and the sweep in the test suite proves it rather
    than trusting the declaration."""

    FORWARD_LOOKING = "forward_looking"
    """Reads bars after ``t``. Legitimate only for a diagnostic computed after
    the fact, never for anything a strategy consumes."""

    LABEL_GENERATING = "label_generating"
    """Reads bars after ``t`` *on purpose*, as a prediction target. Distinct
    from merely forward-looking because a label is meant to be one, and the
    distinction is what lets a pipeline exclude it from a model's inputs while
    keeping it in a training set."""

    @property
    def is_forward_looking(self) -> bool:
        """Return whether the class reads bars after the one it describes."""
        return self is not LookAhead.CAUSAL


class StreamingSemantics(enum.StrEnum):
    """What a chunked or bar-by-bar computation reproduces.

    Three answers rather than a boolean, because the three shipped shapes give
    three genuinely different guarantees and a single "supported" flag would be
    a promise that holds for one of them.
    """

    EXACT = "exact"
    """Every value depends on a bounded number of preceding bars, so a replay
    over a buffer at least that long reproduces the whole-series answer bar for
    bar."""

    CONVERGENT = "convergent"
    """An exponential recursion: the buffer's seed differs from the series'
    seed, and the disagreement decays geometrically in the length of the buffer.
    Close, never equal, and the difference is bounded and stated."""

    ANCHORED = "anchored"
    """A running total from a fixed origin - the start of the series, or the
    start of a session. A replay reproduces the *changes* and not the level,
    because the level is whatever accumulated before the buffer began."""


@dataclass(frozen=True, slots=True)
class IndicatorOutput:
    """One series an indicator produces.

    Attributes:
        name: The stable output name, such as ``signal``. Stable in the strong
            sense: it appears in column names, in metadata, in a cache key and
            in a recorded study, so changing it is a breaking change and needs a
            version bump.
        description: One sentence saying what the series measures.
        warmup: How many leading rows this particular output cannot fill,
            derived from the bound parameters.
        suffix: What is appended to the column's name. Empty for the primary
            output, which takes the name unchanged.
        dtype: The stored width. ``float64`` everywhere: an output narrowed
            before the last step loses digits that cannot be recovered, and an
            integer column cannot hold the ``nan`` that marks warm-up.
        look_ahead: Whether this output reads future bars. Declared per output
            rather than per indicator because a diagnostic output could differ
            from its siblings, and a class that could not express that would be
            recorded once and quietly assumed everywhere.

    Example:
        >>> output = IndicatorOutput(
        ...     name="signal",
        ...     description="Exponential average of the line.",
        ...     warmup=lambda bound: 33,
        ...     suffix="_signal",
        ... )
        >>> output.name, output.suffix, output.dtype
        ('signal', '_signal', 'float64')
    """

    name: str
    description: str
    warmup: WarmupFunction
    suffix: str = ""
    dtype: str = "float64"
    look_ahead: LookAhead = LookAhead.CAUSAL

    def __post_init__(self) -> None:
        """Validate the declaration.

        Raises:
            ValidationError: If the name is not a lower-case identifier, if the
                description is empty, or if a non-empty suffix is not an
                underscore-led identifier. The suffix shape is enforced because
                it is concatenated onto a column name, and a column name that is
                not an identifier breaks every consumer that treats it as one.
        """
        if not _NAME_PATTERN.match(self.name):
            message = "an indicator output name is lower case, letters, digits and underscores"
            raise ValidationError(message, context={"output": self.name})
        if not self.description.strip():
            message = "an indicator output needs a one-sentence description"
            raise ValidationError(message, context={"output": self.name})
        if self.suffix and not _SUFFIX_PATTERN.match(self.suffix):
            message = "a secondary output's suffix is an underscore followed by a name"
            raise ValidationError(message, context={"output": self.name, "suffix": self.suffix})

    @property
    def is_primary(self) -> bool:
        """Return whether this output takes the column's own name."""
        return not self.suffix

    def warmup_for(self, bound: BoundIndicator) -> int:
        """Return how many leading rows this output cannot fill.

        Args:
            bound: The bound parameterisation.

        Returns:
            The warm-up.

        Raises:
            ValidationError: If the derived warm-up is negative.
        """
        value = int(self.warmup(bound))
        if value < 0:
            message = "an indicator output's warm-up must not be negative"
            raise ValidationError(message, context={"output": self.name, "warmup": value})
        return value

    def describe(self, bound: BoundIndicator | None = None) -> dict[str, Any]:
        """Return the output as a JSON-ready mapping.

        Args:
            bound: A parameterisation to resolve the warm-up against. ``None``
                omits the warm-up, because it is not a property of the output
                alone.

        Returns:
            Every field a catalogue listing shows.
        """
        payload: dict[str, Any] = {
            "name": self.name,
            "description": self.description,
            "suffix": self.suffix,
            "dtype": self.dtype,
            "primary": self.is_primary,
            "look_ahead": self.look_ahead.value,
        }
        if bound is not None:
            payload["warmup"] = self.warmup_for(bound)
        return payload


@runtime_checkable
class Indicator(Protocol):
    """What every indicator exposes once it has been bound to parameters.

    The interface the rest of the platform programs against. A strategy, a
    report or a live engine holds one of these and needs nothing else: it can
    ask what the indicator is called, which version computed it, how many bars
    it must discard, which columns it will get, and for the values themselves.

    :class:`BoundIndicator` is the implementation; the protocol exists so that a
    consumer is not coupled to it, and so a deployment can supply its own
    without inheriting from anything.
    """

    @property
    def name(self) -> str:
        """Return the indicator's registry name."""
        ...

    @property
    def version(self) -> str:
        """Return the version of the convention that computed it."""
        ...

    @property
    def warmup(self) -> int:
        """Return how many leading bars are not yet meaningful."""
        ...

    def column_names(self) -> tuple[str, ...]:
        """Return the column names this parameterisation produces."""
        ...

    def compute(self, context: FeatureContext) -> IndicatorValues:
        """Return the values, keyed by output suffix."""
        ...

    def metadata(self) -> dict[str, Any]:
        """Return the machine-readable description of this parameterisation."""
        ...


@dataclass(frozen=True, slots=True)
class IndicatorDefinition:
    """A published indicator: its convention, its contract and its computation.

    Attributes:
        name: The registry name, such as ``rsi``.
        version: The version of the *convention*, not of the code. It changes
            when the numbers change - a different seeding rule, a different
            default - and not when the implementation is tidied, because a
            recorded study needs to know whether its values would be reproduced.
        category: What question the indicator answers.
        kind: Which of Module 011's computation families the arithmetic belongs
            to. Used to register the computation and to derive whether it reads
            the future.
        summary: One sentence describing what it measures.
        schema: The parameters it accepts, with their bounds and relations.
        outputs: The series it produces, primary first.
        compute: The computation. Receives the context and the bound
            parameterisation, returns output suffix to values.
        formula: The calculation, in one or two lines, as a reader would write
            it. Part of the published surface: an indicator whose formula is not
            stated cannot be checked against a reference.
        reference: Where the convention comes from - the author, the text, or
            the implementation that fixes it.
        reuses: The Module 011 kernels and features this indicator binds to.
            Machine-readable, and checked by an architecture test: the standing
            rule is that no statistical arithmetic is implemented here that
            Module 011 already implements, and this is what makes the claim
            inspectable rather than a promise.
        look_ahead: Whether the indicator may read a bar after ``t``.
        streaming: What a chunked or bar-by-bar computation reproduces.
        vectorised: Whether the whole series is computed in one pass. False
            would mean a per-bar Python loop, which nothing here is.
        deterministic: Whether the same input always produces the same output.
            False would mean the indicator sampled or read a clock, which
            nothing here does; it is declared so a study can assert it rather
            than assume it.
        requires: Auxiliary context columns the indicator reads.
        accepts_input: Whether the indicator can be applied to another column
            instead of to a price field, which is what makes ``RSI of an ATR``
            expressible without a special case.

    Example:
        >>> import numpy as np
        >>> from aqrp.features.spec import FeatureKind
        >>> from aqrp.indicators.parameters import Parameter, ParameterSchema
        >>> definition = IndicatorDefinition(
        ...     name="midpoint",
        ...     version="1.0.0",
        ...     category=IndicatorCategory.PRICE,
        ...     kind=FeatureKind.PRICE,
        ...     summary="Average of the bar's high and low.",
        ...     schema=ParameterSchema(),
        ...     outputs=(IndicatorOutput("midpoint", "The midpoint.", warmup=lambda bound: 0),),
        ...     compute=lambda context, bound: {"": (context.chunk.high + context.chunk.low) / 2.0},
        ...     formula="(high + low) / 2",
        ...     reference="Ordinary arithmetic.",
        ... )
        >>> definition.factory
        'indicator.midpoint'
        >>> definition.output_names()
        ('midpoint',)
        >>> definition.bind().warmup
        0
    """

    name: str
    version: str
    category: IndicatorCategory
    kind: FeatureKind
    summary: str
    schema: ParameterSchema
    outputs: tuple[IndicatorOutput, ...]
    compute: IndicatorFunction
    formula: str
    reference: str
    reuses: tuple[str, ...] = ()
    look_ahead: LookAhead = LookAhead.CAUSAL
    streaming: StreamingSemantics = StreamingSemantics.EXACT
    vectorised: bool = True
    deterministic: bool = True
    requires: tuple[str, ...] = ()
    accepts_input: bool = False

    def __post_init__(self) -> None:
        """Validate the definition.

        Raises:
            ValidationError: If the name or version is malformed, if the summary,
                formula or reference is empty, if the outputs are empty, do not
                begin with a primary, or repeat a name or a suffix, or if the
                declared look-ahead class disagrees with the feature kind the
                computation is registered under.

        The last check is the one with teeth. Module 011 derives
        ``leaks`` from the feature kind rather than from a flag an author can
        forget, so an indicator that declared itself causal while registering its
        computation as a label - or the reverse - would be described one way by
        the indicator registry and another way by the frame its values land in.
        """
        if not _NAME_PATTERN.match(self.name):
            message = "an indicator name is lower case, letters, digits and underscores"
            raise ValidationError(message, context={"indicator": self.name})
        if not _VERSION_PATTERN.match(self.version):
            message = "an indicator version is three dot-separated numbers"
            raise ValidationError(
                message, context={"indicator": self.name, "version": self.version}
            )
        for label, text in (
            ("summary", self.summary),
            ("formula", self.formula),
            ("reference", self.reference),
        ):
            if not text.strip():
                message = "an indicator must state its summary, its formula and its reference"
                raise ValidationError(message, context={"indicator": self.name, "missing": label})
        self._validate_outputs()
        if self.look_ahead.is_forward_looking != self.kind.is_forward_looking:
            message = "an indicator's look-ahead class disagrees with its computation family"
            raise ValidationError(
                message,
                context={
                    "indicator": self.name,
                    "look_ahead": self.look_ahead.value,
                    "kind": self.kind.value,
                },
            )

    def _validate_outputs(self) -> None:
        """Check the declared outputs.

        Raises:
            ValidationError: If there are none, if the first is not the primary,
                or if a name or suffix repeats.
        """
        if not self.outputs:
            message = "an indicator must declare at least one output"
            raise ValidationError(message, context={"indicator": self.name})
        if not self.outputs[0].is_primary:
            message = "an indicator's first output must be the primary one"
            raise ValidationError(
                message, context={"indicator": self.name, "first": self.outputs[0].name}
            )
        names = [output.name for output in self.outputs]
        suffixes = [output.suffix for output in self.outputs]
        if len(set(names)) != len(names) or len(set(suffixes)) != len(suffixes):
            message = "an indicator declares the same output twice"
            raise ValidationError(message, context={"indicator": self.name, "outputs": names})

    @property
    def factory(self) -> str:
        """Return the feature-registry factory name this indicator registers as."""
        return f"{INDICATOR_FAMILY}.{self.name}"

    @property
    def release(self) -> tuple[int, int, int]:
        """Return the version as a comparable triple.

        Returns:
            ``(major, minor, patch)``. What the registry's versioned replacement
            compares, so that ``1.10.0`` is above ``1.9.0`` rather than below it.
        """
        major, minor, patch = self.version.split(".")
        return (int(major), int(minor), int(patch))

    def output_names(self) -> tuple[str, ...]:
        """Return the stable output names, primary first."""
        return tuple(output.name for output in self.outputs)

    def suffixes(self) -> tuple[str, ...]:
        """Return the column suffixes, primary first."""
        return tuple(output.suffix for output in self.outputs)

    def output(self, name: str) -> IndicatorOutput:
        """Return one output declaration.

        Args:
            name: The stable output name.

        Returns:
            The declaration.

        Raises:
            ValidationError: If the indicator does not produce it, naming what
                it does produce.
        """
        for output in self.outputs:
            if output.name == name:
                return output
        message = "this indicator does not produce that output"
        raise ValidationError(
            message,
            context={"indicator": self.name, "output": name, "produces": list(self.output_names())},
        )

    def bind(self, **parameters: Any) -> BoundIndicator:
        """Bind the indicator to one parameterisation.

        Args:
            **parameters: The parameters. Every one the caller omits takes its
                published default.

        Returns:
            The bound indicator.

        Raises:
            ValidationError: If a parameter is undeclared, of the wrong type,
                outside its bounds, or in an incompatible combination.
        """
        return self.bind_values(parameters)

    def bind_values(
        self,
        parameters: Mapping[str, Any],
        *,
        inputs: tuple[str, ...] = (),
        alias: str = "",
    ) -> BoundIndicator:
        """Bind the indicator, optionally to another column and under a name.

        Args:
            parameters: The parameters.
            inputs: The column this indicator reads instead of a price field.
                One name; more are refused, because no shipped indicator
                combines two series and accepting a list would leave the extras
                silently unused.
            alias: The output column name, overriding the derived one.

        Returns:
            The bound indicator.

        Raises:
            ValidationError: If the parameters are invalid, or if an input is
                named for an indicator that cannot read one.
        """
        if inputs and not self.accepts_input:
            message = "this indicator reads the bars and cannot be applied to another column"
            raise ValidationError(message, context={"indicator": self.name, "inputs": list(inputs)})
        if len(inputs) > 1:
            message = "an indicator reads at most one input column"
            raise ValidationError(message, context={"indicator": self.name, "inputs": list(inputs)})
        return BoundIndicator(
            definition=self,
            parameters=normalise_params(self.schema.validate(parameters)),
            inputs=tuple(inputs),
            alias=alias,
        )

    def describe(self) -> dict[str, Any]:
        """Return the definition as a JSON-ready mapping.

        Returns:
            Everything the metadata contract requires: the identity, the
            category, the parameters, the outputs, the execution capabilities,
            the look-ahead class, what it reuses and where the convention comes
            from. The warm-up is absent because it is a property of a
            parameterisation; :meth:`BoundIndicator.metadata` carries it.
        """
        return {
            "name": self.name,
            "version": self.version,
            "factory": self.factory,
            "category": self.category.value,
            "computation_family": self.kind.value,
            "summary": self.summary,
            "formula": self.formula,
            "reference": self.reference,
            "parameters": self.schema.describe(),
            "outputs": [output.describe() for output in self.outputs],
            "look_ahead": self.look_ahead.value,
            "streaming": self.streaming.value,
            "vectorised": self.vectorised,
            "deterministic": self.deterministic,
            "accepts_input": self.accepts_input,
            "requires": list(self.requires),
            "reuses": list(self.reuses),
            "default_warmup": self.bind().warmup,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        parameters = ", ".join(
            f"{name}={value!r}" for name, value in sorted(self.schema.defaults().items())
        )
        return f"{self.name} {self.version} ({parameters}) - {self.summary}"


@dataclass(frozen=True, slots=True)
class BoundIndicator:
    """An indicator bound to one validated parameterisation.

    Satisfies :class:`Indicator`. This is what a study records, what a cache
    keys on and what a pipeline computes; the definition it points at is the
    published convention it is an instance of.

    Attributes:
        definition: The published indicator.
        parameters: The complete, validated parameters as sorted pairs. Sorted
            because a mapping is neither hashable nor order-stable, and two
            callers who named their parameters in different orders must produce
            one cache entry rather than two.
        inputs: The column this indicator reads instead of a price field.
        alias: The output column name, overriding the derived one.

    Example:
        >>> from aqrp.indicators import INDICATORS
        >>> bound = INDICATORS.bind("rsi", period=14)
        >>> bound.name, bound.version, bound.warmup
        ('rsi', '1.0.0', 14)
        >>> bound.column_names()
        ('indicator_rsi_14',)
        >>> isinstance(bound, Indicator)
        True
    """

    definition: IndicatorDefinition
    parameters: tuple[tuple[str, Any], ...] = ()
    inputs: tuple[str, ...] = ()
    alias: str = ""

    @property
    def name(self) -> str:
        """Return the indicator's registry name."""
        return self.definition.name

    @property
    def version(self) -> str:
        """Return the version of the convention that computes it."""
        return self.definition.version

    @property
    def category(self) -> IndicatorCategory:
        """Return what question the indicator answers."""
        return self.definition.category

    @property
    def warmup(self) -> int:
        """Return how many leading bars are not yet meaningful.

        Returns:
            The longest warm-up of any output, because a row is usable only when
            every one of its columns is. Derived from the parameters on every
            access - it is arithmetic over a handful of integers, and caching it
            on a frozen dataclass would need a mutable field the freeze exists
            to prevent.
        """
        return max(output.warmup_for(self) for output in self.definition.outputs)

    def value(self, key: str, default: Any = None) -> Any:
        """Return one parameter.

        Args:
            key: The parameter name.
            default: What to return when it is absent. Absence is only possible
                for a name the schema does not declare, because binding fills in
                every declared one.

        Returns:
            The value, or ``default``.
        """
        for name, value in self.parameters:
            if name == key:
                return value
        return default

    def integer(self, key: str) -> int:
        """Return one parameter as an integer.

        Args:
            key: The parameter name.

        Returns:
            The value.

        Raises:
            ValidationError: If the parameter is not declared. Reachable only by
                asking for a name the schema does not have, which is a bug in an
                indicator rather than in a caller.
        """
        self.definition.schema.get(key)
        return int(self.value(key))

    def real(self, key: str) -> float:
        """Return one parameter as a float.

        Args:
            key: The parameter name.

        Returns:
            The value.

        Raises:
            ValidationError: If the parameter is not declared.
        """
        self.definition.schema.get(key)
        return float(self.value(key))

    def text(self, key: str) -> str:
        """Return one parameter as a string.

        Args:
            key: The parameter name.

        Returns:
            The value.

        Raises:
            ValidationError: If the parameter is not declared.
        """
        self.definition.schema.get(key)
        return str(self.value(key))

    def as_dict(self) -> dict[str, Any]:
        """Return the parameters as a mapping.

        Returns:
            A new dictionary, so a caller cannot mutate the binding through it.
        """
        return dict(self.parameters)

    def spec(self) -> FeatureSpec:
        """Return the Module 011 specification this binding computes as.

        Returns:
            The specification. This is the bridge: an indicator *is* a feature
            with a bound parameterisation, so everything Module 011 does with a
            specification - order it, compose its warm-up, key a cache on it,
            check it for leakage - it does with an indicator unchanged.
        """
        return FeatureSpec(
            factory=self.definition.factory,
            params=self.parameters,
            inputs=self.inputs,
            alias=self.alias,
        )

    @property
    def column(self) -> str:
        """Return the primary output's column name."""
        return self.spec().name

    def column_names(self) -> tuple[str, ...]:
        """Return every column name this binding produces, primary first."""
        stem = self.column
        return tuple(f"{stem}{suffix}" for suffix in self.definition.suffixes())

    def column_for(self, output: str) -> str:
        """Return the column name of one named output.

        Args:
            output: The stable output name.

        Returns:
            The column name.

        Raises:
            ValidationError: If the indicator does not produce that output.
        """
        return f"{self.column}{self.definition.output(output).suffix}"

    def outputs(self) -> tuple[IndicatorOutput, ...]:
        """Return the output declarations, primary first."""
        return self.definition.outputs

    def compute(self, context: FeatureContext) -> IndicatorValues:
        """Compute the indicator over a series.

        Args:
            context: What the indicator reads - the bars, and any column already
                computed alongside them.

        Returns:
            Output suffix to values, one value per bar.

        Raises:
            ValidationError: If the computation returns an output it did not
                declare, or one of the wrong length. Both are checked here as
                well as by the pipeline, because an indicator can be computed
                directly and a wrong-length column is a misalignment nothing
                downstream can see.
            NotFoundError: If the indicator reads an input column the context
                does not carry.
        """
        values = self.definition.compute(context, self)
        declared = set(self.definition.suffixes())
        produced = set(values)
        if produced != declared:
            message = "an indicator returned outputs it did not declare"
            raise ValidationError(
                message,
                context={
                    "indicator": self.name,
                    "declared": sorted(declared),
                    "returned": sorted(produced),
                },
            )
        rows = len(context)
        for suffix, column in values.items():
            if column.shape[0] != rows:
                message = "an indicator returned a column of the wrong length"
                raise ValidationError(
                    message,
                    context={
                        "indicator": self.name,
                        "output": suffix or self.definition.outputs[0].name,
                        "bars": rows,
                        "length": int(column.shape[0]),
                    },
                )
        return values

    def fingerprint(self) -> str:
        """Return a content digest of this parameterisation.

        Returns:
            A hex digest over the name, the version, every parameter and every
            input. The version is inside it deliberately: two versions of one
            convention produce different numbers under the same name, and a
            digest that ignored the version would serve one study the other's
            values.
        """
        return hash_value(
            {
                "indicator": self.name,
                "version": self.version,
                "parameters": self.as_dict(),
                "inputs": list(self.inputs),
                "alias": self.alias,
            }
        )

    def metadata(self) -> dict[str, Any]:
        """Return the machine-readable description of this parameterisation.

        Returns:
            The definition's metadata, plus the resolved parameters, the derived
            per-output warm-ups, the column names and the fingerprint. What
            ``aqrp indicators inspect`` prints and what a run manifest embeds.
        """
        return {
            **self.definition.describe(),
            "parameters": self.as_dict(),
            "parameter_schema": self.definition.schema.describe(),
            "inputs": list(self.inputs),
            "outputs": [output.describe(self) for output in self.definition.outputs],
            "columns": list(self.column_names()),
            "warmup": self.warmup,
            "fingerprint": self.fingerprint(),
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        parameters = ", ".join(f"{key}={value!r}" for key, value in self.parameters)
        source = f" <- {', '.join(self.inputs)}" if self.inputs else ""
        return f"{self.column} = {self.name}@{self.version}({parameters}){source}"
