"""The feature pipeline: the one call, and the one record.

Everything else in the package is a component. This is what a study uses::

    pipeline = FeaturePipeline.of(
        "returns.log",
        ("volatility.atr", {"window": 14}),
        ("transform.zscore", {"window": 60}, ("volatility_atr_14",)),
    )
    result = pipeline.build(context)

    result.frame  # the columns
    result.frame.trimmed()  # without the warm-up nobody should model on
    result.validation  # what is wrong with them
    result.report.lines()  # what it cost
    pipeline.fingerprint()  # and the identity of this feature set

**Three execution modes, one answer.** Vectorised computes the whole series at
once; parallel computes each dependency level across threads; streaming computes
chunk by chunk with an overlap of the plan's warm-up. The first two produce
identical columns, and the test suite asserts it - a feature set whose values
depended on how many cores the machine had would make a result unreproducible on
a different machine, which is the same as unreproducible.

**The streaming mode's whole design is the overlap.** A rolling window at the
start of a chunk needs bars from the chunk before it, so each chunk is computed
with the previous ``warmup`` rows prepended and only its own rows are emitted.
For a feature with a bounded window that makes streaming *exact* rather than
approximate, which is what allows a ten-million-bar file to be featurised in
bounded memory without a footnote.

**A feature with unbounded memory is the documented exception.** An exponential
average, a running maximum and a cumulative sum depend on every earlier bar, so
no finite overlap reproduces them exactly - they converge geometrically instead.
Those definitions declare
:attr:`~aqrp.features.registry.FeatureDefinition.unbounded_memory`,
:attr:`FeaturePipeline.unbounded_features` lists them, and
:meth:`FeaturePipeline.stream` says so where a caller will read it. Naming them
is the honest alternative to a guarantee that quietly does not hold.

**Parallelism is across features, never within one.** A single column is one
NumPy reduction and splitting it would mean deciding where its windows fall,
which is the work. Levels are the unit, because features in one level share no
dependency - that is what :mod:`aqrp.features.graph` computes them for.

**The pipeline is fingerprinted, so a feature set is reproducible from a
record.** Two runs producing different columns must differ in something the
fingerprint covers, and if they do not, the fingerprint is what is wrong - which
is a bug with a location rather than a mystery.
"""

from __future__ import annotations

import time
from collections.abc import Mapping as MappingABC, Sequence as SequenceABC
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from functools import partial
from typing import TYPE_CHECKING, Any, Final

import numpy as np

from aqrp.core.errors import ValidationError
from aqrp.domain.chunks import concatenate
from aqrp.features.cache import FeatureCache, cache_key
from aqrp.features.frame import FeatureFrame, FeatureMetadata
from aqrp.features.graph import build_graph
from aqrp.features.registry import REGISTRY
from aqrp.features.spec import FeatureSpec
from aqrp.features.validation import FeatureValidation, validate_frame
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence

    from numpy.typing import NDArray

    from aqrp.domain.chunks import BarChunk
    from aqrp.features.context import FeatureContext
    from aqrp.features.graph import FeaturePlan
    from aqrp.features.registry import FeatureRegistry

__all__ = [
    "BuildReport",
    "FeaturePipeline",
    "FeatureResult",
    "PipelineOptions",
]

#: Rows per chunk in the streaming mode, when the caller states none. The same
#: figure :data:`aqrp.domain.chunks.DEFAULT_CHUNK_ROWS` uses, for the same
#: reason: large enough that per-chunk overhead disappears, small enough that a
#: hundred columns of one chunk stay in cache-friendly territory.
DEFAULT_STREAM_ROWS: Final[int] = 65_536

#: Below this many rows, the parallel mode runs serially. Thread hand-off costs
#: tens of microseconds and a NumPy reduction over a thousand rows costs less,
#: so parallelising a small series makes it slower - measurably, and in the
#: direction nobody expects.
_PARALLEL_MINIMUM_ROWS: Final[int] = 50_000


@dataclass(frozen=True, slots=True)
class PipelineOptions:
    """How a pipeline executes, as distinct from what it computes.

    Nothing here changes a feature's *value*; everything here changes what it
    costs. That separation is why the fingerprint covers the specifications and
    the registry and not these - two runs differing only in worker count must
    produce the same columns, and a fingerprint that said otherwise would defeat
    the cache for no reason.

    Attributes:
        workers: Threads used for the parallel mode. ``1`` runs serially.
        trim_warmup: Drop the leading rows no feature can fill, in the result.
        drop_labels: Remove forward-looking columns from the result. ``False``
            keeps them, which is what a caller building a training set wants;
            they are still flagged and still excluded from
            :meth:`~aqrp.features.frame.FeatureFrame.to_matrix`.
        validate: Run :func:`~aqrp.features.validation.validate_frame` on the
            result. On by default: a feature matrix's failures all look like
            correct feature matrices, so the check has to be the default rather
            than the diligent caller's extra step.
        cache: Reuse columns already computed for the same specification and
            input. ``None`` disables caching.
        dtype: Narrow the output columns. Every computation happens at
            ``float64`` whatever this says; narrowing is the last step.
        stream_rows: Rows per chunk in the streaming mode.

    Example:
        >>> PipelineOptions().workers
        1
        >>> PipelineOptions(workers=4).is_parallel
        True
    """

    workers: int = 1
    trim_warmup: bool = False
    drop_labels: bool = False
    validate: bool = True
    cache: FeatureCache | None = None
    dtype: str = "float64"
    stream_rows: int = DEFAULT_STREAM_ROWS

    def __post_init__(self) -> None:
        """Validate the options.

        Raises:
            ValidationError: If the worker count or the chunk size is not
                positive, or if the dtype is not a floating one. An integer
                feature column cannot hold the ``nan`` that marks warm-up, so
                every row of every window would silently become a zero.
        """
        if self.workers < 1:
            message = "a pipeline needs at least one worker"
            raise ValidationError(message, context={"workers": self.workers})
        if self.stream_rows < 1:
            message = "a streaming chunk must hold at least one row"
            raise ValidationError(message, context={"stream_rows": self.stream_rows})
        if np.dtype(self.dtype).kind != "f":
            message = "feature columns must be a floating dtype; warm-up is marked with nan"
            raise ValidationError(message, context={"dtype": self.dtype})

    @property
    def is_parallel(self) -> bool:
        """Return whether more than one worker is available."""
        return self.workers > 1

    def describe(self) -> dict[str, Any]:
        """Return the options as a JSON-ready mapping.

        Returns:
            Every field, with the cache reduced to whether one is present.
        """
        return {
            "workers": self.workers,
            "trim_warmup": self.trim_warmup,
            "drop_labels": self.drop_labels,
            "validate": self.validate,
            "cached": self.cache is not None,
            "dtype": self.dtype,
            "stream_rows": self.stream_rows,
        }


@dataclass(frozen=True, slots=True)
class BuildReport:
    """What a build cost.

    Attributes:
        rows: How many rows were computed.
        features: How many columns were produced.
        levels: How many dependency levels the plan had.
        seconds: Wall-clock duration.
        cache_hits: Columns served from the cache.
        cache_misses: Columns computed.
        bytes_held: What the resulting frame occupies.
        mode: Which execution mode ran.

    Example:
        >>> report = BuildReport(
        ...     rows=1000,
        ...     features=4,
        ...     levels=2,
        ...     seconds=0.1,
        ...     cache_hits=1,
        ...     cache_misses=3,
        ...     bytes_held=32000,
        ...     mode="vectorised",
        ... )
        >>> report.rows_per_second > 0
        True
    """

    rows: int
    features: int
    levels: int
    seconds: float
    cache_hits: int
    cache_misses: int
    bytes_held: int
    mode: str

    @property
    def rows_per_second(self) -> float:
        """Return the throughput, or zero when the build was instantaneous."""
        return self.rows / self.seconds if self.seconds > 0 else 0.0

    @property
    def values_per_second(self) -> float:
        """Return computed values per second - rows times columns.

        Returns:
            The figure to compare across feature sets of different widths.
            Rows per second alone rewards a pipeline for computing fewer
            features, which is not the property anyone is measuring.
        """
        return (self.rows * self.features) / self.seconds if self.seconds > 0 else 0.0

    def summary(self) -> str:
        """Return a one-line human rendering.

        Returns:
            The line a report prints.
        """
        return (
            f"{self.features} feature(s) over {self.rows} rows in {self.levels} level(s), "
            f"{self.mode}, {self.seconds * 1000:.1f} ms "
            f"({self.values_per_second / 1e6:.2f} M values/s), "
            f"{self.cache_hits} cache hit(s), {self.bytes_held / 1024 / 1024:.1f} MiB"
        )

    def describe(self) -> dict[str, Any]:
        """Return the report as a JSON-ready mapping.

        Returns:
            Every field, plus the derived rates.
        """
        return {
            "rows": self.rows,
            "features": self.features,
            "levels": self.levels,
            "seconds": self.seconds,
            "cache_hits": self.cache_hits,
            "cache_misses": self.cache_misses,
            "bytes_held": self.bytes_held,
            "mode": self.mode,
            "rows_per_second": self.rows_per_second,
            "values_per_second": self.values_per_second,
        }


@dataclass(frozen=True, slots=True)
class FeatureResult:
    """A built feature set and the complete account of how it was built.

    Attributes:
        frame: The columns.
        plan: The resolved, ordered specifications.
        report: What the build cost.
        validation: What is wrong with the columns.
        fingerprint: The identity of the pipeline that produced them.

    Example:
        >>> import numpy as np
        >>> from aqrp.features.graph import FeaturePlan
        >>> stamps = np.array([], dtype="datetime64[ns]")
        >>> result = FeatureResult(
        ...     frame=FeatureFrame.empty(stamps),
        ...     plan=FeaturePlan(order=(), levels=(), produces={}, warmup={}),
        ...     report=BuildReport(0, 0, 0, 0.0, 0, 0, 0, "vectorised"),
        ...     validation=FeatureValidation(findings=(), checks_run=7, columns=0),
        ...     fingerprint="abc",
        ... )
        >>> result.is_usable
        True
    """

    frame: FeatureFrame
    plan: FeaturePlan
    report: BuildReport
    validation: FeatureValidation
    fingerprint: str

    @property
    def is_usable(self) -> bool:
        """Return whether the validation found nothing fatal."""
        return self.validation.is_valid

    def names(self) -> tuple[str, ...]:
        """Return every column name, in computation order."""
        return self.frame.names()

    def matrix(self) -> NDArray[np.float64]:
        """Materialise the input columns as a two-dimensional array.

        Returns:
            A ``(rows, columns)`` array holding every column that is not a
            label.
        """
        return self.frame.to_matrix()

    def describe(self) -> dict[str, Any]:
        """Return the whole result as a JSON-ready mapping.

        Returns:
            The fingerprint, the plan, the frame, the report and the validation.
            What a run manifest embeds.
        """
        return {
            "fingerprint": self.fingerprint,
            "usable": self.is_usable,
            "plan": self.plan.describe(),
            "frame": self.frame.describe(),
            "report": self.report.describe(),
            "validation": self.validation.describe(),
        }

    def lines(self) -> list[str]:
        """Return the whole result as human-readable lines.

        Returns:
            The build report, the frame listing and the validation.
        """
        return [self.report.summary(), *self.frame.lines(), *self.validation.lines()]


#: What :meth:`FeaturePipeline.of` accepts: a factory name, a name and
#: parameters, or a name, parameters and inputs.
type SpecLike = (
    FeatureSpec | str | tuple[str, Mapping[str, Any]] | tuple[str, Mapping[str, Any], Sequence[str]]
)


@dataclass(frozen=True, slots=True)
class FeaturePipeline:
    """An ordered feature set, ready to build against any context.

    Attributes:
        specs: The specifications, in the order the caller gave them. The
            *computation* order is :attr:`plan`'s.
        registry: Where the factories are looked up.
        options: How the build executes.

    Example:
        >>> import numpy as np
        >>> from aqrp.domain.chunks import BarChunk
        >>> from aqrp.features.context import FeatureContext
        >>> stamps = np.arange(
        ...     np.datetime64("2026-01-01T00:00", "ns"),
        ...     np.datetime64("2026-01-01T02:00", "ns"),
        ...     np.timedelta64(1, "m"),
        ... )
        >>> close = np.linspace(100.0, 101.0, len(stamps))
        >>> chunk = BarChunk.from_arrays(
        ...     stamps, close, close + 0.1, close - 0.1, close, np.full(len(stamps), 10.0)
        ... )
        >>> pipeline = FeaturePipeline.of("returns.log", ("volatility.atr", {"window": 14}))
        >>> result = pipeline.build(FeatureContext(chunk=chunk))
        >>> result.names()
        ('returns_log_1', 'volatility_atr_14')
        >>> result.is_usable
        True
    """

    specs: tuple[FeatureSpec, ...]
    registry: FeatureRegistry = REGISTRY
    options: PipelineOptions = field(default_factory=PipelineOptions)

    def __post_init__(self) -> None:
        """Validate the pipeline by planning it.

        Raises:
            NotFoundError: If a specification names an unregistered factory.
            ValidationError: If two features produce one column, if an input is
                unsatisfied, or if the dependencies form a cycle. Planning here
                rather than at build time is what makes a mistyped feature set
                fail before a hundred million bars have been loaded.
        """
        build_graph(list(self.specs), self.registry)

    @classmethod
    def of(
        cls,
        *specs: SpecLike,
        registry: FeatureRegistry | None = None,
        options: PipelineOptions | None = None,
    ) -> FeaturePipeline:
        """Build a pipeline from a convenient shorthand.

        Args:
            *specs: A factory name, a ``(name, params)`` pair, a
                ``(name, params, inputs)`` triple, or a
                :class:`~aqrp.features.spec.FeatureSpec`.
            registry: Where the factories are looked up.
            options: How the build executes.

        Returns:
            The pipeline.

        Raises:
            ValidationError: If a shorthand entry has the wrong shape, or if the
                resulting set does not plan.
        """
        return cls(
            specs=tuple(_as_spec(entry) for entry in specs),
            registry=REGISTRY if registry is None else registry,
            options=PipelineOptions() if options is None else options,
        )

    def __len__(self) -> int:
        """Return how many specifications the pipeline holds."""
        return len(self.specs)

    def __iter__(self) -> Iterator[FeatureSpec]:
        """Iterate the specifications in the order given."""
        return iter(self.specs)

    @property
    def plan(self) -> FeaturePlan:
        """Return the resolved, ordered and levelled specifications.

        Returns:
            The plan. Recomputed on each access rather than cached, because it
            is milliseconds for a set of two hundred and caching it on a frozen
            dataclass would need a mutable field that the freeze exists to
            prevent.
        """
        return build_graph(list(self.specs), self.registry)

    @property
    def warmup(self) -> int:
        """Return the longest composed warm-up in the set."""
        return self.plan.longest_warmup

    @property
    def unbounded_features(self) -> tuple[str, ...]:
        """Return the features whose value depends on every earlier bar.

        Returns:
            The column names, sorted. Empty for a set that streams exactly; any
            entry is a feature whose streamed values converge geometrically to
            the whole-series ones rather than matching them, which is the one
            guarantee :meth:`stream` cannot make.
        """
        return tuple(
            sorted(
                spec.name
                for spec in self.plan.order
                if self.registry.get(spec.factory).unbounded_memory
            )
        )

    def with_options(self, options: PipelineOptions) -> FeaturePipeline:
        """Return a copy that executes differently.

        Args:
            options: The new options.

        Returns:
            A new pipeline computing the same values.
        """
        return replace(self, options=options)

    def extended(self, *specs: SpecLike) -> FeaturePipeline:
        """Return a copy with more features.

        Args:
            *specs: The features to add, in the same shorthand :meth:`of` takes.

        Returns:
            A new pipeline.

        Raises:
            ValidationError: If the extended set does not plan.
        """
        return replace(self, specs=(*self.specs, *(_as_spec(entry) for entry in specs)))

    def fingerprint(self) -> str:
        """Return a content digest of the feature set.

        Returns:
            A hex digest over every resolved specification, in computation
            order. Execution options are deliberately excluded: two runs
            differing only in worker count must produce the same columns, and a
            fingerprint that said otherwise would defeat the cache for no
            reason.
        """
        return hash_value([spec.describe() for spec in self.plan.order])

    def build(self, context: FeatureContext) -> FeatureResult:
        """Compute every feature over a whole series.

        Args:
            context: What the features read.

        Returns:
            The result.

        Raises:
            ValidationError: If a feature reads an auxiliary column the context
                does not carry, or if a factory returns a column of the wrong
                length. Both are checked before and after the computation
                respectively, so a misconfigured pipeline fails at once and a
                misbehaving factory is named.
        """
        started = time.perf_counter()
        plan = self.plan
        self._check_requirements(plan, context)
        parallel = self.options.is_parallel and len(context) >= _PARALLEL_MINIMUM_ROWS
        frame = (
            self._build_parallel(plan, context) if parallel else self._build_serial(plan, context)
        )
        return self._finish(frame, plan, started, "parallel" if parallel else "vectorised")

    def stream(
        self, chunks: Iterable[Any], template: FeatureContext | None = None
    ) -> Iterator[FeatureFrame]:
        """Compute features chunk by chunk, in bounded memory.

        Args:
            chunks: :class:`~aqrp.domain.chunks.BarChunk` values in time order.
            template: A context supplying the timezone, session engine and
                reference series; its own bars are ignored. ``None`` builds a
                bare context per chunk, which disables the session and
                cross-series families.

        Yields:
            One frame per input chunk, holding exactly that chunk's rows.

        Raises:
            ValidationError: If a chunk is out of order.

        Each chunk is computed with the previous ``warmup`` rows prepended and
        only its own rows are emitted, so a rolling window at a chunk boundary
        sees the bars it needs. For every feature with a bounded window that
        makes the streamed columns **identical** to the vectorised ones rather
        than approximately equal, which is what allows a ten-million-bar file to
        be featurised without a footnote.

        The features listed by :attr:`unbounded_features` are the exception and
        the reason that property exists: an exponential average depends on every
        earlier bar, so a finite overlap reproduces it only to within a
        geometrically decaying error. A study that needs those exactly builds
        the whole series.

        The first chunk has no history, so its leading rows are warm-up exactly
        as they would be in a whole-series build.
        """
        from aqrp.features.context import FeatureContext  # noqa: PLC0415 - avoids a cycle

        streaming = self.with_options(
            replace(self.options, validate=False, trim_warmup=False, drop_labels=False)
        )
        warmup = self.warmup
        carry: BarChunk | None = None
        for chunk in chunks:
            if not len(chunk):
                continue
            combined = (
                concatenate([carry.slice(max(0, len(carry) - warmup)), chunk])
                if carry is not None
                else chunk
            )
            offset = len(combined) - len(chunk)
            context = FeatureContext(
                chunk=combined,
                timezone="UTC" if template is None else template.timezone,
                engine=None if template is None else template.engine,
            )
            yield streaming.build(context).frame.slice(offset)
            carry = combined

    def _build_serial(self, plan: FeaturePlan, context: FeatureContext) -> FeatureFrame:
        """Compute every feature in dependency order, one at a time.

        Args:
            plan: The resolved plan.
            context: What the features read.

        Returns:
            The frame.
        """
        frame = FeatureFrame.empty(context.timestamps)
        for spec in plan.order:
            frame = self._apply(frame, spec, plan, context)
        return frame

    def _build_parallel(self, plan: FeaturePlan, context: FeatureContext) -> FeatureFrame:
        """Compute each dependency level across threads.

        Args:
            plan: The resolved plan.
            context: What the features read.

        Returns:
            The frame.

        Levels are the unit because features within one share no dependency -
        which is precisely what :mod:`aqrp.features.graph` computes them for.
        Results are collected in the plan's order rather than in completion
        order, so the frame is identical whatever the scheduler did.
        """
        frame = FeatureFrame.empty(context.timestamps)
        with ThreadPoolExecutor(max_workers=self.options.workers) as pool:
            for level in plan.levels:
                specs = [plan.order[index] for index in level]
                worker = partial(self._compute, frame=frame, context=context)
                computed = list(pool.map(worker, specs))
                for spec, outputs in zip(specs, computed, strict=True):
                    frame = self._attach(frame, spec, outputs, plan)
        return frame

    def _apply(
        self,
        frame: FeatureFrame,
        spec: FeatureSpec,
        plan: FeaturePlan,
        context: FeatureContext,
    ) -> FeatureFrame:
        """Compute one feature and attach its columns.

        Args:
            frame: The frame built so far.
            spec: The resolved specification.
            plan: The resolved plan.
            context: What the feature reads.

        Returns:
            A new frame.
        """
        return self._attach(frame, spec, self._compute(spec, frame=frame, context=context), plan)

    def _compute(
        self, spec: FeatureSpec, *, frame: FeatureFrame, context: FeatureContext
    ) -> dict[str, NDArray[np.float64]]:
        """Run one feature's function, consulting the cache.

        Args:
            spec: The resolved specification.
            frame: The frame built so far, holding this feature's inputs.
            context: What the feature reads.

        Returns:
            Output suffix to values.

        Raises:
            ValidationError: If the factory returns no primary output, or an
                output it did not declare.
        """
        definition = self.registry.get(spec.factory)
        cache = self.options.cache
        key = cache_key(spec, context) if cache is not None else ""
        if cache is not None and len(definition.outputs) == 1:
            cached = cache.get(key)
            if cached is not None:
                return {"": cached}

        outputs = definition.compute(_with_frame(context, frame), spec)
        declared = set(definition.outputs)
        produced = set(outputs)
        if produced != declared:
            message = "a feature returned outputs it did not declare"
            raise ValidationError(
                message,
                context={
                    "factory": spec.factory,
                    "declared": sorted(declared),
                    "returned": sorted(produced),
                },
            )
        if cache is not None and len(definition.outputs) == 1:
            cache.put(key, outputs[""])
        return outputs

    def _attach(
        self,
        frame: FeatureFrame,
        spec: FeatureSpec,
        outputs: dict[str, NDArray[np.float64]],
        plan: FeaturePlan,
    ) -> FeatureFrame:
        """Add a feature's outputs to the frame with their metadata.

        Args:
            frame: The frame built so far.
            spec: The resolved specification.
            outputs: What the function returned.
            plan: The resolved plan, for the composed warm-up.

        Returns:
            A new frame.

        Raises:
            ValidationError: If an output is the wrong length.

        The recorded warm-up is the larger of what the plan composed and what
        the column actually shows. The declaration is an author's claim; the
        ``nan`` prefix is a measurement, and trimming by the smaller of the two
        would leave partial values in front of a model.
        """
        definition = self.registry.get(spec.factory)
        for suffix in definition.outputs:
            values = outputs[suffix]
            name = f"{spec.name}{suffix}"
            if values.shape[0] != len(frame):
                message = "a feature returned a column of the wrong length"
                raise ValidationError(
                    message,
                    context={
                        "factory": spec.factory,
                        "column": name,
                        "rows": len(frame),
                        "length": int(values.shape[0]),
                    },
                )
            declared = plan.warmup.get(name, 0)
            frame = frame.with_column(
                values,
                FeatureMetadata.of(
                    spec,
                    kind=definition.kind,
                    warmup=max(declared, _measured_warmup(values)),
                    summary=definition.summary,
                    name=name,
                ),
            )
        return frame

    def _check_requirements(self, plan: FeaturePlan, context: FeatureContext) -> None:
        """Check that the context carries everything the plan reads.

        Args:
            plan: The resolved plan.
            context: What the features read.

        Raises:
            ValidationError: If an auxiliary column a feature declares is
                missing. Checked before any computation, so a pipeline built
                against the wrong context fails at once rather than four minutes
                in.
        """
        missing: dict[str, list[str]] = {}
        for spec in plan.order:
            for name in self.registry.get(spec.factory).requires:
                if name not in context.columns:
                    missing.setdefault(name, []).append(spec.name)
        if missing:
            message = "the context does not carry auxiliary columns these features need"
            raise ValidationError(
                message,
                context={
                    "missing": sorted(missing),
                    "required_by": {name: specs[:5] for name, specs in sorted(missing.items())},
                    "available": sorted(context.columns),
                },
            )

    def _finish(
        self, frame: FeatureFrame, plan: FeaturePlan, started: float, mode: str
    ) -> FeatureResult:
        """Apply the output options and assemble the result.

        Args:
            frame: The computed frame.
            plan: The resolved plan.
            started: When the build began.
            mode: Which execution mode ran.

        Returns:
            The result.
        """
        if self.options.drop_labels:
            frame = frame.without_labels()
        if self.options.trim_warmup:
            frame = frame.trimmed()
        if self.options.dtype != "float64":
            frame = frame.astype(self.options.dtype)

        statistics = self.options.cache.statistics() if self.options.cache else None
        report = BuildReport(
            rows=len(frame),
            features=len(frame.columns),
            levels=plan.depth,
            seconds=time.perf_counter() - started,
            cache_hits=statistics.hits if statistics else 0,
            cache_misses=statistics.misses if statistics else 0,
            bytes_held=frame.nbytes,
            mode=mode,
        )
        validation = (
            validate_frame(frame, expected_rows=len(frame))
            if self.options.validate
            else FeatureValidation(findings=(), checks_run=0, columns=len(frame.columns))
        )
        return FeatureResult(
            frame=frame,
            plan=plan,
            report=report,
            validation=validation,
            fingerprint=self.fingerprint(),
        )

    def describe(self) -> dict[str, Any]:
        """Return the pipeline as a JSON-ready mapping.

        Returns:
            The fingerprint, the plan and the options. What a run manifest
            records so that a feature set can be rebuilt exactly.
        """
        return {
            "fingerprint": self.fingerprint(),
            "features": len(self.specs),
            "warmup": self.warmup,
            "plan": self.plan.describe(),
            "options": self.options.describe(),
        }

    def lines(self) -> list[str]:
        """Return the pipeline as human-readable lines.

        Returns:
            A header, then one line per specification in computation order.
        """
        return [
            (
                f"pipeline {self.fingerprint()[:12]}: {len(self.specs)} feature(s), "
                f"warm-up {self.warmup}"
            ),
            *[f"  {spec}" for spec in self.plan.order],
        ]


def _as_spec(entry: object) -> FeatureSpec:
    """Coerce a shorthand entry into a specification.

    Args:
        entry: The entry. Typed as ``object`` rather than as :data:`SpecLike`,
            because this is the boundary at which an untyped caller's argument
            is checked: annotating it with the union would make the refusal
            below provably unreachable to a type checker and entirely reachable
            to everyone else.

    Returns:
        The specification.

    Raises:
        ValidationError: If the entry is not a name, a pair, a triple or a
            specification.
    """
    match entry:
        case FeatureSpec():
            return entry
        case str():
            return FeatureSpec.of(entry)
        case (str() as name, MappingABC() as params):
            return FeatureSpec.of(name, **dict(params))
        case (str() as name, MappingABC() as params, SequenceABC() as inputs):
            return FeatureSpec.of(name, inputs=tuple(inputs), **dict(params))
        case _:
            message = "a feature entry is a name, a (name, params) pair, a triple, or a FeatureSpec"
            raise ValidationError(message, context={"entry": repr(entry)[:120]})


def _measured_warmup(values: NDArray[np.float64]) -> int:
    """Return how many leading rows of a column are not finite.

    Args:
        values: The column.

    Returns:
        The index of the first finite value, or the column's length when there
        is none.
    """
    finite = np.flatnonzero(np.isfinite(values))
    return int(finite[0]) if finite.size else int(values.shape[0])


def _with_frame(context: FeatureContext, frame: FeatureFrame) -> FeatureContext:
    """Expose the frame's columns to a feature as auxiliary columns.

    Args:
        context: The base context.
        frame: The frame built so far.

    Returns:
        A context whose auxiliary columns include every feature computed so far,
        so a transform reads its input through the same
        :meth:`~aqrp.features.context.FeatureContext.column` call it would use
        for a vendor column. One accessor rather than two is what keeps a custom
        feature from having to know whether its input came from a file or from
        another feature.
    """
    if not frame.columns:
        return context
    return context.with_columns(frame.to_arrays())
