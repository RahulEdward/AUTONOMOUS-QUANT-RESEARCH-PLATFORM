"""The indicator pipeline: one call, computing a set of indicators together.

The thing a study uses::

    pipeline = IndicatorPipeline.of(
        "rsi",
        ("macd", {"fast": 8, "slow": 21}),
        ("bollinger_bands", {"period": 20}),
    )
    result = pipeline.build(FeatureContext(chunk=bars))

    result.values("rsi")  # by indicator name
    result.values("macd", "histogram")  # by indicator and output
    result.frame.trimmed()  # without the warm-up nobody should model on
    pipeline.fingerprint()  # the identity of this indicator set

**It is a Module 011 pipeline underneath, and says so.** Every indicator is
registered as a feature, so :meth:`IndicatorPipeline.features` returns an
ordinary :class:`~aqrp.features.pipeline.FeaturePipeline` and everything that
package does - the dependency ordering, the composed warm-up, the three
execution modes, the byte-bounded cache, the frame validation, the leak check -
applies unchanged. This class adds the two things a *set of indicators*
needs and a set of features does not: binding by indicator name rather than by
factory, and reading a result back by output name rather than by column.

**Composition is not a feature of this class; it is a property of the design.**
An indicator that reads another column takes it as an input, so ``EMA of an
ATR``, ``RSI of a MACD histogram`` and ``z-score of an RSI`` are ordinary
entries. Mixing indicators with Module 011 features needs no bridge at all -
:meth:`features` returns a pipeline that
:meth:`~aqrp.features.pipeline.FeaturePipeline.extended` accepts feature
specifications, and a feature pipeline accepts an indicator's factory name
directly::

    FeaturePipeline.of(
        ("indicator.atr", {"period": 14}),
        ("transform.zscore", {"window": 60}, ("indicator_atr_14",)),
    )

**Streaming reuses Module 011's chunked path**, whose exactness guarantee holds
for the bounded-window indicators and is documented not to for the rest.
:attr:`IndicatorPipeline.inexact_indicators` names them, which is the same
honesty :attr:`~aqrp.features.pipeline.FeaturePipeline.unbounded_features`
practises one level down.
"""

from __future__ import annotations

from collections.abc import Mapping as MappingABC, Sequence as SequenceABC
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from aqrp.core.errors import ValidationError
from aqrp.features.pipeline import FeaturePipeline, PipelineOptions
from aqrp.indicators.contract import BoundIndicator, StreamingSemantics
from aqrp.indicators.registry import INDICATORS
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence

    import numpy as np
    from numpy.typing import NDArray

    from aqrp.features.context import FeatureContext
    from aqrp.features.frame import FeatureFrame
    from aqrp.features.pipeline import BuildReport
    from aqrp.features.validation import FeatureValidation
    from aqrp.indicators.registry import IndicatorRegistry

__all__ = [
    "IndicatorPipeline",
    "IndicatorResult",
]

#: What :meth:`IndicatorPipeline.of` accepts: an indicator name, a name and
#: parameters, a name with parameters and an input column, or a binding.
type IndicatorLike = (
    BoundIndicator
    | str
    | tuple[str, Mapping[str, Any]]
    | tuple[str, Mapping[str, Any], Sequence[str]]
)


@dataclass(frozen=True, slots=True)
class IndicatorResult:
    """A computed indicator set and the account of how it was computed.

    Attributes:
        frame: The columns, with Module 011's metadata on each.
        bindings: The bound indicators, in computation order.
        report: What the build cost.
        validation: What is wrong with the columns.
        fingerprint: The identity of the indicator set that produced them.

    Example:
        >>> import numpy as np
        >>> from aqrp.domain.chunks import BarChunk
        >>> from aqrp.features.context import FeatureContext
        >>> from aqrp.indicators import IndicatorPipeline
        >>> stamps = np.arange(
        ...     np.datetime64("2026-01-01T00:00", "ns"),
        ...     np.datetime64("2026-01-01T04:00", "ns"),
        ...     np.timedelta64(1, "m"),
        ... )
        >>> close = 100.0 + np.sin(np.arange(len(stamps)) / 9.0)
        >>> chunk = BarChunk.from_arrays(
        ...     stamps, close, close + 0.2, close - 0.2, close, np.full(len(stamps), 10.0)
        ... )
        >>> result = IndicatorPipeline.of("rsi", "macd").build(FeatureContext(chunk=chunk))
        >>> result.names()
        ('indicator_rsi_14', 'indicator_macd_12_9_26', 'indicator_macd_12_9_26_signal', \
'indicator_macd_12_9_26_histogram')
        >>> float(np.nanmax(result.values("rsi"))) <= 100.0
        True
    """

    frame: FeatureFrame
    bindings: tuple[BoundIndicator, ...]
    report: BuildReport
    validation: FeatureValidation
    fingerprint: str

    @property
    def is_usable(self) -> bool:
        """Return whether the validation found nothing fatal."""
        return self.validation.is_valid

    @property
    def warmup(self) -> int:
        """Return the longest warm-up of any column in the set."""
        return self.frame.warmup

    def names(self) -> tuple[str, ...]:
        """Return every column name, in computation order."""
        return self.frame.names()

    def binding(self, indicator: str) -> BoundIndicator:
        """Return one bound indicator by name.

        Args:
            indicator: The indicator's registry name.

        Returns:
            The binding.

        Raises:
            ValidationError: If the set holds no such indicator, or holds more
                than one binding of it. Two bindings of one name is legitimate -
                a fast and a slow RSI - and asking for "the" RSI of such a set is
                a question with no answer, so it is refused rather than resolved
                by order.
        """
        matches = [binding for binding in self.bindings if binding.name == indicator]
        if not matches:
            message = "this indicator set does not hold that indicator"
            raise ValidationError(
                message,
                context={
                    "indicator": indicator,
                    "available": sorted({binding.name for binding in self.bindings}),
                },
            )
        if len(matches) > 1:
            message = "this indicator set holds more than one binding of that indicator"
            raise ValidationError(
                message,
                context={
                    "indicator": indicator,
                    "columns": [binding.column for binding in matches],
                    "hint": "read it by column name, or give each binding an alias",
                },
            )
        return matches[0]

    def values(self, indicator: str, output: str = "") -> NDArray[np.float64]:
        """Return one indicator's values by name.

        Args:
            indicator: The indicator's registry name.
            output: Which output; the primary one when empty.

        Returns:
            The column.

        Raises:
            ValidationError: If the set does not hold the indicator, holds it
                twice, or the indicator does not produce that output.
            NotFoundError: If the column is absent from the frame, which happens
                only when the options dropped it.
        """
        binding = self.binding(indicator)
        column = binding.column if not output else binding.column_for(output)
        return self.frame[column]

    def metadata(self) -> list[dict[str, Any]]:
        """Return every binding's machine-readable description.

        Returns:
            One mapping per indicator, in computation order.
        """
        return [binding.metadata() for binding in self.bindings]

    def describe(self) -> dict[str, Any]:
        """Return the whole result as a JSON-ready mapping.

        Returns:
            The fingerprint, the bindings, the frame, the report and the
            validation. What a run manifest embeds.
        """
        return {
            "fingerprint": self.fingerprint,
            "usable": self.is_usable,
            "warmup": self.warmup,
            "indicators": self.metadata(),
            "frame": self.frame.describe(),
            "report": self.report.describe(),
            "validation": self.validation.describe(),
        }

    def lines(self) -> list[str]:
        """Return the whole result as human-readable lines.

        Returns:
            The build report, one line per indicator, then the validation.
        """
        return [
            self.report.summary(),
            *[f"  {binding}" for binding in self.bindings],
            *self.validation.lines(),
        ]


@dataclass(frozen=True, slots=True)
class IndicatorPipeline:
    """A set of indicators, ready to compute against any series.

    Attributes:
        bindings: The bound indicators, in the order the caller gave them. The
            *computation* order is the underlying feature plan's.
        registry: Where the indicators are looked up.
        options: How the build executes. Module 011's options, unchanged: an
            indicator set that executed differently from a feature set would be
            two execution models to keep in step.

    Example:
        >>> from aqrp.indicators import IndicatorPipeline
        >>> pipeline = IndicatorPipeline.of("sma", ("ema", {"period": 50}))
        >>> pipeline.warmup
        49
        >>> pipeline.columns()
        ('indicator_sma_20', 'indicator_ema_50')
    """

    bindings: tuple[BoundIndicator, ...]
    registry: IndicatorRegistry = INDICATORS
    options: PipelineOptions = field(default_factory=PipelineOptions)

    def __post_init__(self) -> None:
        """Validate the set by planning it.

        Raises:
            ValidationError: If two indicators produce one column, if an input
                is unsatisfied, or if the dependencies form a cycle. Planned
                here rather than at build time, so a mistyped set fails before a
                hundred million bars have been loaded.
        """
        self.features()

    @classmethod
    def of(
        cls,
        *entries: IndicatorLike,
        registry: IndicatorRegistry | None = None,
        options: PipelineOptions | None = None,
    ) -> IndicatorPipeline:
        """Build a pipeline from a convenient shorthand.

        Args:
            *entries: An indicator name, a ``(name, params)`` pair, a
                ``(name, params, inputs)`` triple, or a
                :class:`~aqrp.indicators.contract.BoundIndicator`.
            registry: Where the indicators are looked up.
            options: How the build executes.

        Returns:
            The pipeline.

        Raises:
            NotFoundError: If an entry names an unregistered indicator.
            ValidationError: If an entry has the wrong shape, if its parameters
                are invalid, or if the resulting set does not plan.
        """
        target = INDICATORS if registry is None else registry
        return cls(
            bindings=tuple(_as_binding(entry, target) for entry in entries),
            registry=target,
            options=PipelineOptions() if options is None else options,
        )

    def __len__(self) -> int:
        """Return how many indicators the set holds."""
        return len(self.bindings)

    def __iter__(self) -> Iterator[BoundIndicator]:
        """Iterate the bindings in the order given."""
        return iter(self.bindings)

    def features(self) -> FeaturePipeline:
        """Return the Module 011 pipeline that actually computes this set.

        Returns:
            The feature pipeline. The seam a caller reaches for to mix
            indicators with features, to stream, or to do anything Module 011
            does that this class does not wrap - which is deliberate: wrapping
            all of it would be a second pipeline to keep in step.
        """
        return FeaturePipeline(
            specs=tuple(binding.spec() for binding in self.bindings),
            registry=self.registry.features,
            options=self.options,
        )

    @property
    def warmup(self) -> int:
        """Return the longest composed warm-up in the set."""
        return self.features().warmup

    @property
    def inexact_indicators(self) -> tuple[str, ...]:
        """Return the indicators a chunked build cannot reproduce exactly.

        Returns:
            The names, sorted, of every indicator whose streaming semantics are
            not :attr:`~aqrp.indicators.contract.StreamingSemantics.EXACT`.
            Empty for a set that streams exactly; any entry is an indicator
            whose streamed values converge to the whole-series ones or are
            anchored to wherever the stream began. Naming them is the honest
            alternative to a guarantee that quietly does not hold.
        """
        return tuple(
            sorted(
                {
                    binding.name
                    for binding in self.bindings
                    if binding.definition.streaming is not StreamingSemantics.EXACT
                }
            )
        )

    def columns(self) -> tuple[str, ...]:
        """Return every column name the set produces, in the order given."""
        return tuple(name for binding in self.bindings for name in binding.column_names())

    def with_options(self, options: PipelineOptions) -> IndicatorPipeline:
        """Return a copy that executes differently.

        Args:
            options: The new options.

        Returns:
            A new pipeline computing the same values.
        """
        return replace(self, options=options)

    def extended(self, *entries: IndicatorLike) -> IndicatorPipeline:
        """Return a copy with more indicators.

        Args:
            *entries: The indicators to add, in the shorthand :meth:`of` takes.

        Returns:
            A new pipeline.

        Raises:
            ValidationError: If the extended set does not plan.
        """
        return replace(
            self,
            bindings=(
                *self.bindings,
                *(_as_binding(entry, self.registry) for entry in entries),
            ),
        )

    def fingerprint(self) -> str:
        """Return a content digest of the indicator set.

        Returns:
            A hex digest over every binding's own fingerprint, in the order
            given. Each of those covers the indicator's *version*, so a set
            recorded today and rebuilt after a convention changes produces a
            different digest rather than silently different numbers.
        """
        return hash_value([binding.fingerprint() for binding in self.bindings])

    def build(self, context: FeatureContext) -> IndicatorResult:
        """Compute every indicator over a whole series.

        Args:
            context: What the indicators read.

        Returns:
            The result.

        Raises:
            ValidationError: If an indicator reads an auxiliary column the
                context does not carry, or returns a column of the wrong length.
        """
        built = self.features().build(context)
        order = {spec.name: index for index, spec in enumerate(built.plan.order)}
        ordered = tuple(sorted(self.bindings, key=lambda binding: order[binding.column]))
        return IndicatorResult(
            frame=built.frame,
            bindings=ordered,
            report=built.report,
            validation=built.validation,
            fingerprint=self.fingerprint(),
        )

    def stream(
        self, chunks: Iterable[Any], template: FeatureContext | None = None
    ) -> Iterator[FeatureFrame]:
        """Compute the set chunk by chunk, in bounded memory.

        Args:
            chunks: :class:`~aqrp.domain.chunks.BarChunk` values in time order.
            template: A context supplying the timezone and session engine; its
                own bars are ignored.

        Yields:
            One frame per input chunk, holding exactly that chunk's rows.

        Module 011's chunked path, unchanged: each chunk is computed with the
        previous ``warmup`` rows prepended and only its own rows emitted, which
        makes every bounded-window indicator's streamed values *identical* to
        its whole-series ones. :attr:`inexact_indicators` names the exceptions,
        and :class:`~aqrp.indicators.streaming.IndicatorStream` is the
        bar-at-a-time path for a live engine.
        """
        return self.features().stream(chunks, template)

    def describe(self) -> dict[str, Any]:
        """Return the pipeline as a JSON-ready mapping.

        Returns:
            The fingerprint, every binding's metadata, the warm-up, the columns
            and the execution options.
        """
        return {
            "fingerprint": self.fingerprint(),
            "indicators": len(self.bindings),
            "warmup": self.warmup,
            "columns": list(self.columns()),
            "inexact_streaming": list(self.inexact_indicators),
            "metadata": [binding.metadata() for binding in self.bindings],
            "options": self.options.describe(),
        }

    def lines(self) -> list[str]:
        """Return the pipeline as human-readable lines.

        Returns:
            A header, then one line per binding.
        """
        return [
            (
                f"indicators {self.fingerprint()[:12]}: {len(self.bindings)} indicator(s), "
                f"warm-up {self.warmup}"
            ),
            *[f"  {binding}" for binding in self.bindings],
        ]


def _as_binding(entry: object, registry: IndicatorRegistry) -> BoundIndicator:
    """Coerce a shorthand entry into a bound indicator.

    Args:
        entry: The entry. Typed as ``object`` rather than as
            :data:`IndicatorLike`, because this is the boundary at which an
            untyped caller's argument is checked: annotating it with the union
            would make the refusal below provably unreachable to a type checker
            and entirely reachable to everyone else.
        registry: Where the indicators are looked up.

    Returns:
        The binding.

    Raises:
        NotFoundError: If the entry names an unregistered indicator.
        ValidationError: If the entry is not a name, a pair, a triple or a
            binding, or if its parameters are invalid.
    """
    match entry:
        case BoundIndicator():
            return entry
        case str():
            return registry.bind(entry)
        case (str() as name, MappingABC() as parameters):
            return registry.get(name).bind_values(parameters)
        case (str() as name, MappingABC() as parameters, SequenceABC() as inputs):
            return registry.get(name).bind_values(parameters, inputs=tuple(inputs))
        case _:
            message = (
                "an indicator entry is a name, a (name, params) pair, a triple, or a BoundIndicator"
            )
            raise ValidationError(message, context={"entry": repr(entry)[:120]})
