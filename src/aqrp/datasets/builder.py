"""The builder: one specification, one source, one dataset.

Everything else in this package is a component. This is what a study calls::

    dataset = DatasetBuilder(spec).build(source)

    dataset.features()  # what a rule may read
    dataset.labels()  # what it may not
    dataset.usable()  # the rows a model may be fitted on
    dataset.segment(SplitRole.TEST)
    dataset.snapshot.to_json()  # and what exactly produced all of it

**The builder composes; it does not compute.** The read is the source's, the
adjustment arithmetic is Module 010's, the alignment is
:mod:`aqrp.datasets.alignment`'s, and every feature, indicator and label is
computed by Module 011's pipeline through Module 012's registry - one graph, one
composed warm-up, one byte-bounded cache, one leak check. There is no rolling
arithmetic in this file, no calendar, no adjustment factor and no indicator
recurrence, and there is an architecture test that reads this package's syntax
tree and says so.

**The order of the stages is the design.** Read, adjust, align, apply the
missing-data policy, restrict to open instants, compute, account for warm-up,
identify, split. Each depends on the one before it and on nothing after it:
adjusting after aligning would apply a split's factor to a row the instrument
did not trade, and computing before applying the missing-data policy would build
features over rows that a drop policy was about to remove.

**Labels are computed in the same pass as the features and separated by role.**
Not in a second pass, because two passes over one series is twice the work and
the second one is where a horizon quietly stops matching the one the
specification declared. The separation is the
:class:`~aqrp.datasets.columns.ColumnRole` assigned from the declaration, which
is derived from Module 011's registered family rather than from anything the
builder decides.

**A dataset whose split would leak is refused.** If a labelled dataset declares
a split whose purge is narrower than the label horizon, some training rows read
bars inside the following segment. That is not a warning: it is the leak the
purge exists to remove, it is invisible in every other artefact, and the build
raises rather than producing it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

import numpy as np

from aqrp.core.errors import PlatformError
from aqrp.datasets.alignment import AlignedPanel, align_series, apply_missing_policy
from aqrp.datasets.cache import cache_key
from aqrp.datasets.columns import ColumnSpec, DatasetSchema
from aqrp.datasets.dataset import Dataset
from aqrp.datasets.enums import ColumnRole
from aqrp.datasets.errors import AlignmentError, DatasetError, DatasetSpecError, SplitError
from aqrp.datasets.identity import derive_identity
from aqrp.datasets.manifest import DatasetManifest, ResearchSnapshot
from aqrp.datasets.source import AuxiliarySource
from aqrp.datasets.warmup import WarmupAccount
from aqrp.features.context import FeatureContext, TimeframeView
from aqrp.features.pipeline import FeaturePipeline, PipelineOptions
from aqrp.features.spec import FeatureKind
from aqrp.instruments.pipeline import prepare_equity

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

    from numpy.typing import NDArray

    from aqrp.datasets.cache import DatasetCache
    from aqrp.datasets.source import DatasetSource
    from aqrp.datasets.spec import DatasetSpec
    from aqrp.datasets.splits import SplitPlan
    from aqrp.domain.chunks import BarChunk
    from aqrp.features.cache import FeatureCache
    from aqrp.instruments.actions import ActionSchedule

__all__ = ["BuildOptions", "DatasetBuilder", "build_dataset"]

#: Characters a symbol may contribute to a column name. Everything else becomes
#: an underscore, so ``BRK.B`` namespaces its columns as ``BRK_B_close`` rather
#: than producing a name no database and no model input can carry.
_UNSAFE = re.compile(r"[^A-Za-z0-9]+")


@dataclass(frozen=True, slots=True)
class BuildOptions:
    """How a build executes, as distinct from what it produces.

    Nothing here changes a single value in the dataset; everything here changes
    what the build costs or what it retains. That separation is why the dataset's
    identity covers the specification and not these - two builds differing only
    in worker count must produce the same dataset, and an identity that said
    otherwise would defeat the cache for no reason.

    Attributes:
        workers: Threads Module 011 uses across independent feature levels.
        feature_cache: Module 011's byte-bounded column cache, shared across
            instruments of one build so that a reference series computed for two
            instruments is computed once.
        cache: The dataset cache to consult and populate. ``None`` disables it.
        retain_panel: Keep the aligned bars on the dataset. On by default,
            because a caller needing a :class:`~aqrp.domain.chunks.BarChunk` -
            a backtest, a chart, a quality check - otherwise has to rebuild.
        validate_features: Run Module 011's frame validation on each
            instrument's columns.

    Example:
        >>> BuildOptions().workers
        1
        >>> BuildOptions(workers=4, retain_panel=False).retain_panel
        False
    """

    workers: int = 1
    feature_cache: FeatureCache | None = None
    cache: DatasetCache | None = None
    retain_panel: bool = True
    validate_features: bool = True

    def __post_init__(self) -> None:
        """Validate the options.

        Raises:
            DatasetError: If the worker count is not positive.
        """
        if self.workers < 1:
            message = "a dataset build needs at least one worker"
            raise DatasetError(message, context={"workers": self.workers})

    def pipeline_options(self) -> PipelineOptions:
        """Return the Module 011 options this build runs its features under.

        Returns:
            Options that trim nothing and drop nothing. Warm-up trimming and
            label handling are this package's decisions, taken once over the
            assembled dataset rather than per instrument - trimming per
            instrument would give two instruments different row counts and there
            would be no panel left to align.
        """
        return PipelineOptions(
            workers=self.workers,
            trim_warmup=False,
            drop_labels=False,
            validate=self.validate_features,
            cache=self.feature_cache,
        )

    def describe(self) -> dict[str, Any]:
        """Return the options as a JSON-ready mapping."""
        return {
            "workers": self.workers,
            "feature_cached": self.feature_cache is not None,
            "dataset_cached": self.cache is not None,
            "retain_panel": self.retain_panel,
            "validate_features": self.validate_features,
        }


@dataclass(frozen=True, slots=True)
class DatasetBuilder:
    """Turns one specification and one source into one dataset.

    Attributes:
        spec: What to build.
        options: How to build it.

    Example:
        >>> import numpy as np
        >>> from datetime import UTC, datetime
        >>> from aqrp.datasets.enums import MissingPolicy
        >>> from aqrp.datasets.source import InMemorySource
        >>> from aqrp.datasets.spec import (
        ...     DatasetSpec,
        ...     IndicatorRequest,
        ...     LabelSpec,
        ...     MissingDataSpec,
        ... )
        >>> from aqrp.domain.chunks import BarChunk
        >>> stamps = np.arange(
        ...     np.datetime64("2026-01-01", "ns"),
        ...     np.datetime64("2026-07-01", "ns"),
        ...     np.timedelta64(1, "D"),
        ... )
        >>> close = 100.0 + np.sin(np.arange(len(stamps)) / 9.0)
        >>> chunk = BarChunk.from_arrays(
        ...     stamps, close, close + 0.5, close - 0.5, close, np.full(len(stamps), 10.0)
        ... )
        >>> source = InMemorySource(bars={("EURUSD", "1d"): chunk})
        >>> spec = DatasetSpec(
        ...     name="demo",
        ...     universe=("EURUSD",),
        ...     timeframe="1d",
        ...     start=datetime(2026, 1, 1, tzinfo=UTC),
        ...     end=datetime(2026, 7, 1, tzinfo=UTC),
        ...     source=source.identity,
        ...     missing=MissingDataSpec(policy=MissingPolicy.PRESERVE),
        ...     indicators=(IndicatorRequest.of("rsi", period=14),),
        ...     labels=(LabelSpec.of("labels.forward_return", horizon=5),),
        ... )
        >>> dataset = DatasetBuilder(spec).build(source)
        >>> dataset.labels()
        ('labels_forward_return_5',)
        >>> "labels_forward_return_5" in dataset.features()
        False
        >>> dataset.warmup.label_horizon
        5
    """

    spec: DatasetSpec
    options: BuildOptions = field(default_factory=BuildOptions)

    def with_options(self, options: BuildOptions) -> DatasetBuilder:
        """Return a builder that executes differently.

        Args:
            options: The new options.

        Returns:
            A new builder producing the same dataset.
        """
        return replace(self, options=options)

    def pipeline(self) -> FeaturePipeline:
        """Return the Module 011 pipeline that computes every declared column.

        Returns:
            One pipeline holding the indicators, the features and the labels, in
            that order, resolved against Module 012's registry - which *is*
            Module 011's with the indicator family in it, so a feature reading an
            indicator's output is an ordinary dependency rather than a bridge.

        Raises:
            NotFoundError: If a factory is not registered.
            DatasetSpecError: If the set does not plan - a duplicate column, an
                unsatisfied input, a cycle. Planned here rather than at build
                time, so a mistyped dataset fails before a hundred million bars
                have been read.
        """
        specs = (
            *(request.bind().spec() for request in self.spec.indicators),
            *self.spec.features,
            *(label.spec for label in self.spec.labels),
        )
        try:
            return FeaturePipeline(
                specs=specs,
                registry=self.spec.feature_registry(),
                options=self.options.pipeline_options(),
            )
        except PlatformError as error:
            message = "the declared feature, indicator and label set does not plan"
            raise DatasetSpecError(
                message,
                context={
                    "dataset": self.spec.name,
                    "reason": str(error),
                    "columns": len(specs),
                },
            ) from error

    def build(
        self,
        source: DatasetSource,
        *,
        actions: Mapping[str, ActionSchedule] | None = None,
        higher: Mapping[tuple[str, str], BarChunk] | None = None,
    ) -> Dataset:
        """Build the dataset.

        Args:
            source: Where the raw bars come from.
            actions: Corporate-action schedules by symbol, for the instruments
                the specification declares an adjustment for. The platform ships
                no vendor feed, so these are supplied rather than fetched.
            higher: Coarser series by ``(symbol, timeframe)``, for the
                multi-timeframe feature families. Read from the source when
                omitted and the source holds them.

        Returns:
            The dataset, with its schema, identity, manifest, snapshot, warm-up
            account and - when the specification declared one - its resolved
            split.

        Raises:
            DatasetSpecError: If an adjustment is declared for an instrument
                whose schedule was not supplied, or if a declared auxiliary
                column is not available.
            AlignmentError: If the instruments cannot be placed on one timeline.
            MissingDataError: If the data violates the declared missing-data
                policy.
            SplitError: If the declared split cannot be resolved, or if its
                purge is narrower than the label horizon.
            DatasetError: If an adjustment reports itself unusable while the
                specification requires usable adjustments.
        """
        key = cache_key(self.spec, source.identity)
        if self.options.cache is not None:
            cached = self.options.cache.get(key)
            if cached is not None:
                return cached

        raw, adjustments = self._read(source, actions or {})
        auxiliary = self._auxiliary(source)
        panel = align_series(
            raw,
            self.spec.alignment,
            universe=self.spec.universe,
            bar_columns=self.spec.bar_columns,
            auxiliary=auxiliary,
        )
        panel = self._restrict_to_open(panel)
        panel = apply_missing_policy(panel, self.spec.missing)

        columns, schema = self._compute(panel, source, higher)
        dataset = self._assemble(panel, columns, schema, source, adjustments)

        if self.options.cache is not None:
            self.options.cache.put(key, dataset)
        return dataset

    # -- stages ---------------------------------------------------------------

    def _read(
        self, source: DatasetSource, actions: Mapping[str, ActionSchedule]
    ) -> tuple[dict[str, BarChunk], tuple[dict[str, Any], ...]]:
        """Read every instrument and apply its declared adjustment.

        Args:
            source: Where the raw bars come from.
            actions: Corporate-action schedules by symbol.

        Returns:
            The bars by symbol, and one record per adjustment applied.

        Raises:
            DatasetSpecError: If an adjustment is declared for an instrument
                whose schedule was not supplied. Refused rather than skipped: a
                declared adjustment that silently did not happen leaves an
                uncorrected step in the series and a record claiming otherwise.
            DatasetError: If a preparation reports itself unusable while the
                specification requires usable adjustments.
        """
        supplied = {symbol.strip().upper(): schedule for symbol, schedule in actions.items()}
        bars: dict[str, BarChunk] = {}
        records: list[dict[str, Any]] = []

        for symbol in self.spec.universe:
            chunk = source.read(symbol, self.spec.timeframe, self.spec.start, self.spec.end)
            preparation = self.spec.adjustment.preparation(symbol)
            if preparation is None:
                bars[symbol] = chunk
                continue
            schedule = supplied.get(symbol)
            if schedule is None:
                message = "an adjustment is declared for an instrument with no supplied actions"
                raise DatasetSpecError(
                    message,
                    context={
                        "symbol": symbol,
                        "supplied": sorted(supplied),
                        "hint": "pass actions={symbol: ActionSchedule(...)} to build()",
                    },
                )
            result = prepare_equity(chunk, schedule, preparation)
            if self.spec.adjustment.require_usable and not result.is_usable:
                message = (
                    "an adjustment reported itself unusable and the dataset requires usable ones"
                )
                raise DatasetError(
                    message,
                    context={"symbol": symbol, "report": result.report.describe()},
                )
            bars[symbol] = result.chunk
            records.append({"symbol": symbol, **result.describe()})

        return (bars, tuple(records))

    def _auxiliary(self, source: DatasetSource) -> dict[str, dict[str, NDArray[np.float64]]]:
        """Read the declared vendor columns for every instrument.

        Args:
            source: Where the columns come from.

        Returns:
            Symbol to column name to values.

        Raises:
            DatasetSpecError: If the specification declares auxiliary columns
                and the source cannot supply them, or supplies only some. Both
                are refused rather than filled with ``nan``: a feature declaring
                an auxiliary column it never receives fails four layers later,
                and the message names the feature rather than the source.
        """
        wanted = self.spec.auxiliary_columns
        if not wanted:
            return {}
        if not isinstance(source, AuxiliarySource):
            message = "this dataset declares auxiliary columns and the source supplies none"
            raise DatasetSpecError(
                message,
                context={"columns": list(wanted), "source": source.identity.name},
            )
        collected: dict[str, dict[str, NDArray[np.float64]]] = {}
        for symbol in self.spec.universe:
            supplied = source.auxiliary(symbol, self.spec.timeframe, self.spec.start, self.spec.end)
            absent = sorted(set(wanted) - set(supplied))
            if absent:
                message = "the source does not supply every declared auxiliary column"
                raise DatasetSpecError(
                    message,
                    context={
                        "symbol": symbol,
                        "missing": absent,
                        "available": sorted(supplied),
                    },
                )
            collected[symbol] = {
                name: np.asarray(supplied[name], dtype=np.float64) for name in wanted
            }
        return collected

    def _restrict_to_open(self, panel: AlignedPanel) -> AlignedPanel:
        """Keep only the instants the declared market was open.

        Args:
            panel: The aligned panel.

        Returns:
            The panel, unchanged unless the specification asked for the
            restriction. Module 008's vectorised labelling supplies the mask, so
            a ten-million-row panel is filtered in a handful of binary searches
            rather than ten million engine queries.

        Raises:
            AlignmentError: If the restriction removes every row - which means
                the declared market and the declared instruments disagree, and
                is a configuration mistake rather than an empty dataset.
        """
        if not self.spec.sessions.restrict_to_open:
            return panel
        from aqrp.sessions.metadata import session_labels  # noqa: PLC0415 - optional path

        engine = self.spec.sessions.engine()
        if engine is None:  # pragma: no cover - SessionSpec refuses this combination
            return panel
        keep = session_labels(panel.timestamps, engine).is_open
        if not bool(keep.any()):
            message = "restricting to open instants removes every row of this dataset"
            raise AlignmentError(
                message,
                context={
                    "rows": len(panel),
                    "exchange": self.spec.sessions.exchange,
                    "asset_class": self.spec.sessions.asset_class,
                },
            )
        return panel if bool(keep.all()) else _take(panel, keep)

    def _compute(
        self,
        panel: AlignedPanel,
        source: DatasetSource,
        higher: Mapping[tuple[str, str], BarChunk] | None,
    ) -> tuple[dict[str, NDArray[np.float64]], DatasetSchema]:
        """Compute every declared column for every instrument.

        Args:
            panel: The aligned panel.
            source: The source, consulted for higher timeframes not supplied.
            higher: Coarser series by ``(symbol, timeframe)``.

        Returns:
            The columns and the schema describing them.

        Raises:
            DatasetSpecError: If two instruments' columns collide after
                namespacing, or if the set does not plan.
        """
        pipeline = self.pipeline()
        columns: dict[str, NDArray[np.float64]] = {}
        specs: list[ColumnSpec] = []
        label_names = {label.name for label in self.spec.labels}
        horizons = {label.name: label.reads_ahead for label in self.spec.labels}
        indicator_columns = {
            name for request in self.spec.indicators for name in request.bind().column_names()
        }
        digest = panel.fingerprint()

        for symbol in self.spec.universe:
            prefix = _prefix(symbol, multi=self.spec.is_multi_instrument)
            chunk = panel.chunk(symbol)
            context = self._context(panel, symbol, chunk, source, higher, digest)

            for name in self.spec.bar_columns:
                columns[f"{prefix}{name}"] = panel.bars[symbol][name]
                specs.append(
                    ColumnSpec(
                        name=f"{prefix}{name}",
                        role=ColumnRole.BAR,
                        recipe=name,
                        instrument=symbol,
                        summary=f"The bar's {name}.",
                    )
                )
            for name in self.spec.auxiliary_columns:
                columns[f"{prefix}{name}"] = panel.columns[symbol][name]
                specs.append(
                    ColumnSpec(
                        name=f"{prefix}{name}",
                        role=ColumnRole.AUXILIARY,
                        recipe=name,
                        instrument=symbol,
                        summary=f"Vendor column {name}, as supplied.",
                    )
                )

            columns[f"{prefix}present"] = panel.present[symbol].astype(np.float64)
            specs.append(
                ColumnSpec(
                    name=f"{prefix}present",
                    role=ColumnRole.PROVENANCE,
                    recipe="present",
                    instrument=symbol,
                    summary="Whether the source held a bar for this instrument at this instant.",
                )
            )

            result = pipeline.build(context)
            for name in result.names():
                metadata = result.frame.describe_column(name)
                role = _role(name, metadata.kind, indicator_columns, label_names)
                specs.append(
                    ColumnSpec(
                        name=f"{prefix}{name}",
                        role=role,
                        recipe=metadata.factory,
                        instrument=symbol,
                        params=metadata.params,
                        warmup=metadata.warmup,
                        horizon=horizons.get(name, 0) if role is ColumnRole.LABEL else 0,
                        dependencies=tuple(f"{prefix}{input_}" for input_ in metadata.inputs),
                        summary=metadata.summary,
                        fingerprint=metadata.spec_fingerprint,
                    )
                )
                columns[f"{prefix}{name}"] = result.frame[name]

        return (columns, DatasetSchema(columns=tuple(specs)))

    def _context(
        self,
        panel: AlignedPanel,
        symbol: str,
        chunk: BarChunk,
        source: DatasetSource,
        higher: Mapping[tuple[str, str], BarChunk] | None,
        digest: str,
    ) -> FeatureContext:
        """Assemble what Module 011 is allowed to read for one instrument.

        Args:
            panel: The aligned panel.
            symbol: The instrument the features describe.
            chunk: That instrument's aligned bars.
            source: The source, consulted for higher timeframes not supplied.
            higher: Coarser series by ``(symbol, timeframe)``.
            digest: The panel's content digest, computed once for the whole
                build rather than once per instrument.

        Returns:
            The context, carrying the other instruments as reference series, the
            declared coarser views, the timezone and the session engine. Its
            ``identity`` is the panel's content digest, so Module 011's cache
            keys on the bytes the dataset actually holds rather than on a
            shape-and-span approximation of them.
        """
        references = {other: panel.chunk(other) for other in self.spec.universe if other != symbol}
        return FeatureContext(
            chunk=chunk,
            columns=dict(panel.columns.get(symbol, {})),
            references=references,
            higher_timeframes=self._higher_views(symbol, source, higher),
            timezone=self.spec.sessions.timezone,
            engine=self.spec.sessions.engine(),
            identity=f"{digest}:{symbol}",
        )

    def _higher_views(
        self,
        symbol: str,
        source: DatasetSource,
        higher: Mapping[tuple[str, str], BarChunk] | None,
    ) -> dict[str, TimeframeView]:
        """Build the coarser views the multi-timeframe families read.

        Args:
            symbol: The instrument.
            source: The source, read when a series was not supplied.
            higher: Coarser series by ``(symbol, timeframe)``.

        Returns:
            Timeframe name to view. Each view's close instants are the coarse
            bar's own opening stamp plus the timeframe's nominal duration, which
            is what makes Module 011's alignment right-open and therefore
            look-ahead free: a one-minute bar at 10:00 sees the previous
            *completed* daily bar and not the one that closes at 22:00.

        Raises:
            DatasetSpecError: If a declared higher timeframe cannot be obtained.
        """
        from aqrp.domain.timeframe import Timeframe  # noqa: PLC0415 - optional path

        supplied = higher or {}
        views: dict[str, TimeframeView] = {}
        for name in self.spec.higher_timeframes:
            chunk = supplied.get((symbol, name))
            if chunk is None:
                try:
                    chunk = source.read(symbol, name, self.spec.start, self.spec.end)
                except PlatformError as error:
                    message = "a declared higher timeframe is not available for this instrument"
                    raise DatasetSpecError(
                        message,
                        context={"symbol": symbol, "timeframe": name, "reason": str(error)},
                    ) from error
            duration = np.timedelta64(Timeframe.parse(name).seconds, "s").astype("timedelta64[ns]")
            views[name] = TimeframeView(
                timeframe=name, chunk=chunk, closes=chunk.timestamps + duration
            )
        return views

    def _assemble(
        self,
        panel: AlignedPanel,
        columns: dict[str, NDArray[np.float64]],
        schema: DatasetSchema,
        source: DatasetSource,
        adjustments: tuple[dict[str, Any], ...],
    ) -> Dataset:
        """Apply the warm-up policy and build the identified, manifested dataset.

        Args:
            panel: The aligned panel.
            columns: Every computed column.
            schema: The schema describing them.
            source: The source that answered the reads.
            adjustments: One record per adjustment applied.

        Returns:
            The dataset.

        Raises:
            SplitError: If a declared split cannot be resolved, or if its purge
                is narrower than the label horizon.
        """
        horizon = self.spec.label_horizon
        per_column = {column.name: column.warmup for column in schema}
        raw_start = _instant(panel.timestamps, 0)
        raw_end = _instant(panel.timestamps, len(panel) - 1)

        trimmed = min(schema.warmup, len(panel)) if self.spec.warmup.removes_rows else 0
        if trimmed:
            panel = panel.slice(trimmed)
            columns = {name: values[trimmed:] for name, values in columns.items()}

        timestamps = panel.timestamps
        account = WarmupAccount.of(
            policy=self.spec.warmup,
            rows=int(timestamps.shape[0]),
            per_column=per_column,
            label_horizon=horizon,
            trimmed_rows=trimmed,
            raw_span=(raw_start, raw_end),
        )
        account = replace(
            account,
            effective_start=_instant(timestamps, account.effective_start_row),
            effective_end=_instant(timestamps, account.effective_stop_row - 1),
        )

        identity = derive_identity(self.spec, schema, panel.fingerprint())
        manifest = DatasetManifest(
            identity=identity,
            spec=self.spec.describe(),
            schema=schema.describe(),
            source=source.identity.describe(),
            alignment=panel.report.describe(),
            warmup=account.describe(),
            rows=int(timestamps.shape[0]),
        )
        snapshot = ResearchSnapshot(
            manifest=manifest,
            features=tuple(
                self.spec.feature_registry().get(spec.factory).describe()
                for spec in self.spec.features
            ),
            indicators=tuple(request.bind().metadata() for request in self.spec.indicators),
            labels=tuple(label.describe() for label in self.spec.labels),
            adjustments=adjustments,
        )

        dataset = Dataset(
            spec=self.spec,
            schema=schema,
            identity=identity,
            manifest=manifest,
            snapshot=snapshot,
            warmup=account,
            timestamps=timestamps,
            columns=columns,
            panel=panel if self.options.retain_panel else None,
        )
        return (
            dataset
            if self.spec.split is None
            else dataset.with_split(self._resolve_split(timestamps, horizon))
        )

    def _resolve_split(self, timestamps: NDArray[np.datetime64], horizon: int) -> SplitPlan:
        """Resolve the declared split, refusing one that would leak.

        Args:
            timestamps: The dataset's instants.
            horizon: How many bars ahead the furthest label reads.

        Returns:
            The resolved plan.

        Raises:
            SplitError: If the purge is narrower than the label horizon. Refused
                rather than warned about: some training rows would carry labels
                computed from bars inside the following segment, the model fitted
                on them has seen the evaluation period, and nothing in the
                resulting equity curve, metric or report shows it.
        """
        split = self.spec.split
        if split is None:  # pragma: no cover - guarded by the caller
            message = "no split was declared"
            raise SplitError(message, context={"dataset": self.spec.name})
        if horizon and not split.covers_horizon(horizon):
            message = "the split's purge is narrower than the label horizon and would leak"
            raise SplitError(
                message,
                context={
                    "purge_bars": split.purge_bars,
                    "label_horizon": horizon,
                    "hint": f"set purge_bars to at least {horizon}",
                },
            )
        return split.resolve(timestamps)


def build_dataset(
    spec: DatasetSpec,
    source: DatasetSource,
    *,
    options: BuildOptions | None = None,
    actions: Mapping[str, ActionSchedule] | None = None,
    higher: Mapping[tuple[str, str], BarChunk] | None = None,
) -> Dataset:
    """Build a dataset in one call.

    Args:
        spec: What to build.
        source: Where the raw bars come from.
        options: How to build it.
        actions: Corporate-action schedules by symbol.
        higher: Coarser series by ``(symbol, timeframe)``.

    Returns:
        The dataset.

    Raises:
        DatasetSpecError: If the declaration cannot be satisfied.
        AlignmentError: If the instruments cannot be placed on one timeline.
        MissingDataError: If the data violates the declared missing-data policy.
        SplitError: If a declared split cannot be resolved without leaking.
    """
    builder = DatasetBuilder(spec, options or BuildOptions())
    return builder.build(source, actions=actions, higher=higher)


def _prefix(symbol: str, *, multi: bool) -> str:
    """Return the column-name prefix for one instrument.

    Args:
        symbol: The instrument.
        multi: Whether the universe holds more than one.

    Returns:
        An empty string for a single-instrument dataset - prefixing one
        instrument's columns with its own symbol makes every downstream
        expression longer and clarifies nothing - and a sanitised
        ``SYMBOL_`` otherwise.
    """
    return f"{_UNSAFE.sub('_', symbol)}_" if multi else ""


def _role(
    name: str,
    kind: FeatureKind,
    indicator_columns: set[str],
    label_names: set[str],
) -> ColumnRole:
    """Decide what role a computed column carries.

    Args:
        name: The column name Module 011 produced.
        kind: The registered family of the factory that produced it.
        indicator_columns: The columns the declared indicators produce.
        label_names: The columns the declared labels produce.

    Returns:
        The role. A forward-looking family is a label *whatever the declaration
        said*, which is the belt to the specification's braces: the declaration
        refuses a label under ``features``, and this refuses to describe one as
        anything but a label even if it reached here.
    """
    if kind is FeatureKind.LABEL or name in label_names:
        return ColumnRole.LABEL
    if name in indicator_columns:
        return ColumnRole.INDICATOR
    return ColumnRole.FEATURE


def _take(panel: AlignedPanel, keep: NDArray[np.bool_]) -> AlignedPanel:
    """Return the rows a boolean mask selects from a panel.

    Args:
        panel: The panel.
        keep: One boolean per row.

    Returns:
        A new panel holding the selected rows. This copies, because a boolean
        selection must; a contiguous restriction takes
        :meth:`~aqrp.datasets.alignment.AlignedPanel.slice` instead and copies
        nothing.
    """
    return AlignedPanel(
        timestamps=panel.timestamps[keep],
        bars={
            symbol: {name: values[keep] for name, values in held.items()}
            for symbol, held in panel.bars.items()
        },
        present={symbol: mask[keep] for symbol, mask in panel.present.items()},
        report=panel.report,
        columns={
            symbol: {name: values[keep] for name, values in held.items()}
            for symbol, held in panel.columns.items()
        },
    )


def _instant(timestamps: NDArray[np.datetime64], row: int) -> datetime | None:
    """Return one row's instant as an aware UTC datetime.

    Args:
        timestamps: The dataset's instants.
        row: The row position.

    Returns:
        The instant, or ``None`` when the row is out of range.
    """
    from datetime import UTC, datetime as _datetime  # noqa: PLC0415 - narrow, local use

    if row < 0 or row >= timestamps.shape[0]:
        return None
    nanoseconds = int(timestamps[row].astype("datetime64[ns]").astype("int64"))
    return _datetime.fromtimestamp(nanoseconds / 1e9, tz=UTC)
