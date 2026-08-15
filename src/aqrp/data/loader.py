"""The market data loader.

The orchestrator. It resolves a spec, picks a reader, streams chunks, profiles
them as they pass, reports progress, honours cancellation, checkpoints for
resume, and produces a report describing everything it did and every assumption
it made.

**Streaming is the only mode.** :meth:`DataLoader.stream` is the primitive;
:meth:`DataLoader.load` concatenates it for callers whose data fits in memory
and who have said so by calling the method that says so. There is no accidental
path to materialising forty gigabytes.

**Parallelism is across sources, never within one.** A single delimited file
cannot be split without knowing where its rows begin, and guessing at that
truncates a row at every boundary. A directory of four hundred monthly files
parallelises perfectly, which is the shape market data actually arrives in.
Threads rather than processes: the readers spend their time in I/O and in NumPy,
both of which release the GIL, and processes would pay to pickle every chunk.

**Nothing is silently accepted.** A load whose rejection rate exceeds its
threshold fails, naming the dominant rejection kind. A load whose dialect could
not be determined fails before reading a row. Both are recoverable by an
operator supplying what the sniffer could not infer, and neither produces a
plausible-looking wrong answer.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aqrp.core.errors import DataIntegrityError, ValidationError
from aqrp.data.detection import SourceFormat
from aqrp.data.profile import DatasetProfiler, merge_profiles
from aqrp.data.progress import NullProgress, ProgressSnapshot
from aqrp.data.readers.base import RejectionLog
from aqrp.data.readers.columnar import ColumnarReader
from aqrp.data.readers.delimited import DelimitedReader
from aqrp.data.readers.relational import RelationalReader
from aqrp.data.spec import LoadSpec, resolve_spec
from aqrp.domain.chunks import DEFAULT_CHUNK_ROWS, concatenate
from aqrp.observability.logging.adapters import get_logger
from aqrp.observability.logging.middleware import LoggingMiddleware

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from aqrp.data.cache import ChunkCache
    from aqrp.data.checkpoint import CheckpointStore
    from aqrp.data.profile import DatasetProfile
    from aqrp.data.progress import CancellationToken, ProgressReporter
    from aqrp.data.readers.base import BarReader
    from aqrp.domain.chunks import BarChunk

__all__ = ["DataLoader", "LoadOptions", "LoadReport"]

_LOGGER = get_logger("aqrp.data.loader")

#: Rejection rate above which a load fails rather than returning. A file where
#: one row in a hundred cannot be parsed is a file that was misread, not a file
#: with a few bad rows - and returning 99% of a misread file is the worst
#: outcome available, because it looks like success.
DEFAULT_MAX_REJECTION_RATE = 0.01


@dataclass(frozen=True, slots=True)
class LoadOptions:
    """How a load should behave.

    Attributes:
        rows_per_chunk: Target rows per emitted chunk.
        max_rows: Stop after this many rows, or ``0`` for all. For sampling a
            large file without reading it.
        max_rejection_rate: Fraction of rows that may be rejected before the
            load fails.
        require_confident_spec: Refuse to read a source whose dialect or date
            order could not be determined. On by default in a research context
            and worth turning off only when an operator has looked at the file.
        require_sorted: Fail when bars arrive out of order. Off by default
            because sorting is the quality engine's job; on when a caller is
            writing straight to storage and cannot re-sort later.
        parallel_workers: Threads used when loading several sources. ``1``
            loads serially, which is what a single file gets regardless.
        use_cache: Serve from and populate the chunk cache.
        resume: Read a checkpoint and skip what is already done.
        checkpoint_every_rows: Rows between checkpoints, or ``0`` to disable.

    Example:
        >>> options = LoadOptions(max_rows=1000, use_cache=False)
        >>> options.rows_per_chunk > 0
        True
    """

    rows_per_chunk: int = DEFAULT_CHUNK_ROWS
    max_rows: int = 0
    max_rejection_rate: float = DEFAULT_MAX_REJECTION_RATE
    require_confident_spec: bool = True
    require_sorted: bool = False
    parallel_workers: int = 1
    use_cache: bool = True
    resume: bool = False
    checkpoint_every_rows: int = 0

    def __post_init__(self) -> None:
        """Validate the options.

        Raises:
            ValidationError: If a numeric option is outside its range.
        """
        if self.rows_per_chunk < 1:
            message = "rows per chunk must be positive"
            raise ValidationError(message, context={"rows_per_chunk": self.rows_per_chunk})
        if not 0.0 <= self.max_rejection_rate <= 1.0:
            message = "rejection rate must be a fraction between 0 and 1"
            raise ValidationError(message, context={"max_rejection_rate": self.max_rejection_rate})
        if self.parallel_workers < 1:
            message = "worker count must be at least 1"
            raise ValidationError(message, context={"parallel_workers": self.parallel_workers})


@dataclass(slots=True)
class LoadReport:
    """What a load did.

    Attributes:
        specs: The resolved spec for each source.
        profile: What the data looked like.
        rejections: What could not be used.
        seconds: Wall time.
        sources: How many sources were read.
        cache_hits: Sources served from cache.
        resumed_rows: Rows skipped because a checkpoint said they were done.
        cancelled: Whether the load stopped early on request.
        warnings: Things worth an operator's attention that did not stop the
            load - an unconfident dialect, an ambiguous date order, a high but
            tolerable rejection rate.
    """

    specs: list[LoadSpec] = field(default_factory=list)
    profile: DatasetProfile | None = None
    rejections: RejectionLog = field(default_factory=RejectionLog)
    seconds: float = 0.0
    sources: int = 0
    cache_hits: int = 0
    resumed_rows: int = 0
    cancelled: bool = False
    warnings: list[str] = field(default_factory=list)

    @property
    def rows(self) -> int:
        """Return how many bars were produced."""
        return self.profile.rows if self.profile else 0

    @property
    def is_clean(self) -> bool:
        """Return whether the load found nothing worth reporting.

        Returns:
            ``True`` when nothing was rejected and no warnings were raised.
        """
        return not self.rejections.total and not self.warnings

    def describe(self) -> dict[str, Any]:
        """Return the report as a JSON-ready mapping.

        Returns:
            Everything the load decided, measured and could not use.
        """
        return {
            "sources": self.sources,
            "rows": self.rows,
            "seconds": round(self.seconds, 3),
            "rows_per_second": round(self.rows / self.seconds, 1) if self.seconds > 0 else 0.0,
            "cache_hits": self.cache_hits,
            "resumed_rows": self.resumed_rows,
            "cancelled": self.cancelled,
            "warnings": list(self.warnings),
            "rejections": self.rejections.describe(),
            "profile": self.profile.describe() if self.profile else None,
            "specs": [spec.describe() for spec in self.specs],
        }

    def summary(self) -> str:
        """Return a one-line human summary."""
        parts = [f"{self.rows:,} bars from {self.sources} source(s) in {self.seconds:.1f}s"]
        if self.rejections.total:
            parts.append(self.rejections.summary())
        if self.cache_hits:
            parts.append(f"{self.cache_hits} cache hit(s)")
        if self.warnings:
            parts.append(f"{len(self.warnings)} warning(s)")
        return "; ".join(parts)


class DataLoader:
    r"""Loads market data from any supported source.

    Args:
        options: How the load should behave.
        cache: Chunk cache; one is created when omitted and caching is on.
        checkpoints: Checkpoint store, needed for resume.
        progress: Where to report progress.
        clock: The instant a future-dated bar is measured against. Injected so
            a test is not bound to the wall clock.

    Example:
        >>> import tempfile
        >>> from pathlib import Path
        >>> with tempfile.TemporaryDirectory() as tmp:
        ...     path = Path(tmp) / "eurusd_h1.csv"
        ...     _ = path.write_text(
        ...         "Date,Open,High,Low,Close,Volume\n"
        ...         "2026-08-03 00:00,1.085,1.087,1.084,1.086,120\n"
        ...         "2026-08-03 01:00,1.086,1.089,1.085,1.088,140\n",
        ...         encoding="utf-8",
        ...     )
        ...     loader = DataLoader(LoadOptions(use_cache=False))
        ...     chunk, report = loader.load(path)
        ...     len(chunk), report.rejections.total
        (2, 0)
    """

    __slots__ = ("_cache", "_checkpoints", "_clock", "_options", "_progress")

    def __init__(
        self,
        options: LoadOptions | None = None,
        *,
        cache: ChunkCache | None = None,
        checkpoints: CheckpointStore | None = None,
        progress: ProgressReporter | None = None,
        clock: datetime | None = None,
    ) -> None:
        """Initialise the loader."""
        self._options = options or LoadOptions()
        self._cache = cache
        self._checkpoints = checkpoints
        self._progress: ProgressReporter = progress or NullProgress()
        self._clock = clock

    @property
    def options(self) -> LoadOptions:
        """Return the options this loader runs under."""
        return self._options

    # -- single source ---------------------------------------------------------

    def stream(
        self,
        source: Path | str | LoadSpec,
        *,
        token: CancellationToken | None = None,
        report: LoadReport | None = None,
        **spec_options: Any,
    ) -> Iterator[BarChunk]:
        """Stream one source as chunks.

        Args:
            source: A path, or a pre-resolved spec.
            token: Cooperative cancellation.
            report: A report to accumulate into. One is created when omitted,
                but a caller that wants the report must pass one - a generator
                cannot return a value and be iterated lazily at the same time.
            **spec_options: Passed to :func:`~aqrp.data.spec.resolve_spec` when
                ``source`` is a path.

        Yields:
            Chunks in source order.

        Raises:
            ValidationError: If the source cannot be read, or if the spec is
                not confident and confidence is required.
            DataIntegrityError: If too many rows were rejected, or if bars
                arrive out of order and ordering is required.
            LoadCancelled: If the token is cancelled.
        """
        spec = source if isinstance(source, LoadSpec) else resolve_spec(source, **spec_options)
        accumulator = report if report is not None else LoadReport()
        yield from self._stream_spec(spec, accumulator, token)

    def load(
        self,
        source: Path | str | LoadSpec,
        *,
        token: CancellationToken | None = None,
        **spec_options: Any,
    ) -> tuple[BarChunk, LoadReport]:
        """Load one source into memory.

        Args:
            source: A path, or a pre-resolved spec.
            token: Cooperative cancellation.
            **spec_options: Passed to :func:`~aqrp.data.spec.resolve_spec`.

        Returns:
            The bars and the report.

        Raises:
            ValidationError: If the source cannot be read.
            DataIntegrityError: If too many rows were rejected.
            LoadCancelled: If the token is cancelled.

        Materialises everything. Correct for a file that fits and wrong for one
        that does not, which is why it is a separate method a caller has to
        choose: :meth:`stream` is the one that scales.
        """
        report = LoadReport()
        started = time.perf_counter()
        chunks = list(self.stream(source, token=token, report=report, **spec_options))
        report.seconds = time.perf_counter() - started
        if report.profile is not None:
            report.profile.seconds = report.seconds
        return concatenate(chunks), report

    # -- several sources -------------------------------------------------------

    def load_many(
        self,
        sources: Sequence[Path | str | LoadSpec],
        *,
        token: CancellationToken | None = None,
        **spec_options: Any,
    ) -> tuple[list[BarChunk], LoadReport]:
        """Load several sources, in parallel when configured.

        Args:
            sources: Paths or specs, in the order their data belongs.
            token: Cooperative cancellation.
            **spec_options: Passed to :func:`~aqrp.data.spec.resolve_spec`.

        Returns:
            One chunk per source, in the given order, and a combined report.

        Raises:
            ValidationError: If a source cannot be read.
            DataIntegrityError: If a source rejects too many rows.
            LoadCancelled: If the token is cancelled.

        Results come back in *source order* regardless of completion order.
        A directory of monthly files must concatenate chronologically, and
        letting the scheduler decide would produce a series whose disordering
        is discovered much later by a statistic that is quietly wrong.
        """
        if not sources:
            return [], LoadReport()

        started = time.perf_counter()
        middleware = LoggingMiddleware(_LOGGER)
        with middleware.operation("load_many", sources=len(sources)):
            if self._options.parallel_workers == 1 or len(sources) == 1:
                results = [self._load_one(source, token, spec_options) for source in sources]
            else:
                workers = min(self._options.parallel_workers, len(sources))
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    results = list(
                        pool.map(
                            lambda source: self._load_one(source, token, spec_options), sources
                        )
                    )

        chunks = [chunk for chunk, _ in results]
        combined = self._combine([report for _, report in results])
        combined.seconds = time.perf_counter() - started
        if combined.profile is not None:
            combined.profile.seconds = combined.seconds

        _LOGGER.info("load complete", extra={"summary": combined.summary()})
        return chunks, combined

    def load_directory(
        self,
        directory: Path | str,
        *,
        pattern: str = "*",
        token: CancellationToken | None = None,
        **spec_options: Any,
    ) -> tuple[list[BarChunk], LoadReport]:
        """Load every matching file in a directory.

        Args:
            directory: Where to look.
            pattern: A glob, applied to file names.
            token: Cooperative cancellation.
            **spec_options: Passed to :func:`~aqrp.data.spec.resolve_spec`.

        Returns:
            One chunk per file, sorted by file name, and a combined report.

        Raises:
            ValidationError: If the directory does not exist or matches
                nothing.

        Sorted by name because vendors name files so that lexical order is
        chronological order - ``EURUSD_2020_01.csv`` before
        ``EURUSD_2020_02.csv``. When it is not, the caller passes an explicit
        list.
        """
        root = Path(directory)
        if not root.is_dir():
            message = "source directory does not exist"
            raise ValidationError(message, context={"directory": str(root)})

        files = sorted(path for path in root.glob(pattern) if path.is_file())
        if not files:
            message = "no files matched in the source directory"
            raise ValidationError(message, context={"directory": str(root), "pattern": pattern})

        return self.load_many(files, token=token, **spec_options)

    # -- internals -------------------------------------------------------------

    def _load_one(
        self,
        source: Path | str | LoadSpec,
        token: CancellationToken | None,
        spec_options: dict[str, Any],
    ) -> tuple[BarChunk, LoadReport]:
        """Load one source for :meth:`load_many`.

        Args:
            source: The source.
            token: Cooperative cancellation.
            spec_options: Spec resolution options.

        Returns:
            The bars and this source's report.
        """
        report = LoadReport()
        spec = source if isinstance(source, LoadSpec) else resolve_spec(source, **spec_options)
        chunks = list(self._stream_spec(spec, report, token))
        return concatenate(chunks), report

    def _stream_spec(
        self,
        spec: LoadSpec,
        report: LoadReport,
        token: CancellationToken | None,
    ) -> Iterator[BarChunk]:
        """Stream one resolved spec, profiling and checkpointing as it goes.

        Args:
            spec: The resolved spec.
            report: The report to accumulate into.
            token: Cooperative cancellation.

        Yields:
            Chunks in source order.

        Raises:
            ValidationError: If the spec is not confident and confidence is
                required.
            DataIntegrityError: If too many rows were rejected, or if bars
                arrive out of order and ordering is required.
        """
        self._require_confidence(spec)
        report.specs.append(spec)
        report.sources += 1
        report.warnings.extend(spec.concerns)

        cached = self._from_cache(spec, report)
        if cached is not None:
            yield from cached
            return

        skip_rows = self._resume_point(spec, report)
        reader = self._reader(spec, skip_rows)
        info = reader.inspect()

        profiler = DatasetProfiler()
        started = time.perf_counter()
        self._progress.start(f"loading {spec.path.name}", info.estimated_rows, "rows")

        produced: list[BarChunk] = []
        rows = 0
        rows_since_checkpoint = 0
        previous_end: datetime | None = None

        for chunk in reader.read(rows_per_chunk=self._options.rows_per_chunk, token=token):
            if not chunk:
                continue
            self._check_ordering(chunk, previous_end, spec)
            previous_end = chunk.end

            profiler.observe(chunk)
            rows += len(chunk)
            rows_since_checkpoint += len(chunk)

            if self._options.use_cache:
                produced.append(chunk)

            self._progress.advance(
                ProgressSnapshot(
                    completed=rows,
                    total=info.estimated_rows,
                    elapsed_seconds=time.perf_counter() - started,
                    stage="loading",
                )
            )
            self._maybe_checkpoint(spec, rows, profiler, reader, rows_since_checkpoint)
            if self._checkpoints and self._checkpoints.should_write(rows_since_checkpoint):
                rows_since_checkpoint = 0

            yield chunk

        elapsed = time.perf_counter() - started
        profile = profiler.finish(seconds=elapsed)
        report.profile = profile
        report.rejections.merge(reader.rejections)
        report.resumed_rows += skip_rows
        report.seconds = max(report.seconds, elapsed)

        self._progress.finish(
            ProgressSnapshot(completed=rows, total=rows, elapsed_seconds=elapsed, stage="loaded")
        )
        self._check_rejections(reader.rejections, spec, report)
        self._store(spec, produced, report)
        self._clear_checkpoint(spec)

        _LOGGER.info(
            "source loaded",
            extra={
                "path": str(spec.path),
                "rows": rows,
                "seconds": round(elapsed, 3),
                "rejected": reader.rejections.total,
                "summary": profile.summary(),
            },
        )

    def _require_confidence(self, spec: LoadSpec) -> None:
        """Refuse a spec that was resolved by guessing.

        Args:
            spec: The spec.

        Raises:
            ValidationError: If the spec is not confident and confidence is
                required. The error names every assumption, because each one is
                individually correctable by an operator who knows the vendor.
        """
        if not self._options.require_confident_spec or spec.is_confident:
            return
        message = "refusing to load a source that could not be read confidently"
        raise ValidationError(
            message,
            context={
                "path": str(spec.path),
                "concerns": list(spec.concerns),
                "assumptions": list(spec.assumptions),
                "dialect_confidence": spec.dialect.confidence,
                "remedy": "supply the source timezone, date order or column mapping explicitly",
            },
        )

    def _reader(self, spec: LoadSpec, skip_rows: int) -> BarReader:
        """Build the reader for a source.

        Args:
            spec: The resolved spec.
            skip_rows: Rows to discard, for a resumed load.

        Returns:
            The reader.

        Raises:
            ValidationError: If the format has no reader.
        """
        common: dict[str, Any] = {
            "now": self._clock,
            "max_rows": self._options.max_rows,
            "skip_rows": skip_rows,
        }
        source_format = spec.dialect.source_format

        if source_format in SourceFormat.COLUMNAR:
            return ColumnarReader(spec.path, source_format, spec.mapping, **common)
        if source_format in (SourceFormat.SQLITE, SourceFormat.POSTGRES):
            return RelationalReader(spec.path, spec.table, spec.mapping, dsn=spec.dsn, **common)
        if source_format in SourceFormat.TEXT:
            return DelimitedReader(
                spec.path, spec.dialect, spec.mapping, spec.timestamp_format, **common
            )

        message = "no reader for this source format"
        raise ValidationError(
            message, context={"format": source_format, "supported": list(SourceFormat.ALL)}
        )

    def _check_ordering(
        self, chunk: BarChunk, previous_end: datetime | None, spec: LoadSpec
    ) -> None:
        """Fail a load whose bars arrive out of order, when required.

        Args:
            chunk: The chunk just read.
            previous_end: The last timestamp of the previous chunk.
            spec: The spec, for the error context.

        Raises:
            DataIntegrityError: If ordering is required and was violated.

        Off by default: disordering is a *finding* the quality engine
        classifies and repairs. On when a caller is streaming straight into
        storage, where there is no later opportunity to sort.
        """
        if not self._options.require_sorted:
            return
        if not chunk.is_sorted or (
            previous_end is not None and chunk.start and chunk.start < previous_end
        ):
            message = "source bars are not in ascending time order"
            raise DataIntegrityError(
                message,
                context={
                    "path": str(spec.path),
                    "chunk_start": chunk.start.isoformat() if chunk.start else None,
                    "previous_end": previous_end.isoformat() if previous_end else None,
                },
            )

    def _check_rejections(
        self, rejections: RejectionLog, spec: LoadSpec, report: LoadReport
    ) -> None:
        """Fail a load that rejected too much of its source.

        Args:
            rejections: What the reader could not use.
            spec: The spec, for the error context.
            report: The report, for the warning.

        Raises:
            DataIntegrityError: If the rejection rate exceeds the threshold.

        A rate above the threshold means the file was *misread*, not that it
        had a few bad rows - and returning the 99% that parsed is the worst
        available outcome, because it looks like success. The dominant kind is
        named, because it is almost always the actual cause.
        """
        if not rejections.total:
            return

        # Anything non-zero is worth an operator's eye even when tolerable.
        report.warnings.append(f"{spec.path.name}: {rejections.summary()}")

        if rejections.rate <= self._options.max_rejection_rate:
            return

        dominant = rejections.dominant_kind
        message = "too many rows could not be read"
        raise DataIntegrityError(
            message,
            context={
                "path": str(spec.path),
                "rate": round(rejections.rate, 6),
                "threshold": self._options.max_rejection_rate,
                "dominant": dominant.value if dominant else None,
                "samples": rejections.samples.get(dominant, []) if dominant else [],
                "remedy": "check the delimiter, decimal separator and date order",
            },
        )

    def _from_cache(self, spec: LoadSpec, report: LoadReport) -> list[BarChunk] | None:
        """Return a cached load, if there is one.

        Args:
            spec: The spec.
            report: The report to record the hit in.

        Returns:
            The cached chunks, or ``None``.
        """
        cache = self._cache
        if not self._options.use_cache or cache is None:
            return None

        entry = cache.get(spec)
        if entry is None:
            return None

        report.cache_hits += 1
        report.profile = entry.profile
        _LOGGER.debug("served from cache", extra={"path": str(spec.path), "rows": entry.rows})
        return entry.chunks

    def _store(self, spec: LoadSpec, chunks: list[BarChunk], report: LoadReport) -> None:
        """Populate the cache with a completed load.

        Args:
            spec: The spec.
            chunks: The chunks produced.
            report: The report, for the profile.
        """
        cache = self._cache
        if not self._options.use_cache or cache is None or not chunks or report.profile is None:
            return
        cache.put(spec, chunks, report.profile)

    def _resume_point(self, spec: LoadSpec, report: LoadReport) -> int:
        """Return how many rows a resumed load should skip.

        Args:
            spec: The spec.
            report: The report, for the warning when a checkpoint is refused.

        Returns:
            Rows to skip, ``0`` when not resuming.
        """
        store = self._checkpoints
        if not self._options.resume or store is None:
            return 0

        checkpoint = store.read(spec.fingerprint())
        if checkpoint is None:
            return 0

        usable, reason = checkpoint.applies_to(spec)
        if not usable:
            report.warnings.append(f"{spec.path.name}: checkpoint ignored - {reason}")
            _LOGGER.warning(
                "checkpoint does not apply", extra={"path": str(spec.path), "reason": reason}
            )
            return 0

        _LOGGER.info("resuming load", extra={"path": str(spec.path), "reason": reason})
        return checkpoint.rows_written

    def _maybe_checkpoint(
        self,
        spec: LoadSpec,
        rows: int,
        profiler: DatasetProfiler,
        reader: BarReader,
        rows_since_last: int,
    ) -> None:
        """Write a checkpoint if enough rows have passed.

        Args:
            spec: The spec.
            rows: Rows flushed so far.
            profiler: The running profile, for the last timestamp.
            reader: The reader, for the rejection count.
            rows_since_last: Rows since the previous checkpoint.

        Written *after* the chunk was flushed, never before: a checkpoint
        claiming rows that were not emitted would make a resume skip them.
        """
        store = self._checkpoints
        if store is None or not self._options.checkpoint_every_rows:
            return
        if not store.should_write(rows_since_last):
            return
        store.write(
            spec.fingerprint(),
            store.snapshot(
                spec,
                rows=rows,
                chunks=profiler.profile.chunks,
                last_timestamp=profiler.profile.end,
                rejected=reader.rejections.total,
            ),
        )

    def _clear_checkpoint(self, spec: LoadSpec) -> None:
        """Delete a completed load's checkpoint.

        Args:
            spec: The spec.

        Part of the success path rather than a cleanup task: a stale checkpoint
        left behind would make the *next* load of the same file skip most of
        it, which is the worst failure this design could have.
        """
        if self._checkpoints is not None and self._options.checkpoint_every_rows:
            self._checkpoints.clear(spec.fingerprint())

    @staticmethod
    def _combine(reports: list[LoadReport]) -> LoadReport:
        """Fold per-source reports into one.

        Args:
            reports: One per source.

        Returns:
            The combined report.
        """
        combined = LoadReport()
        for report in reports:
            combined.specs.extend(report.specs)
            combined.sources += report.sources
            combined.cache_hits += report.cache_hits
            combined.resumed_rows += report.resumed_rows
            combined.cancelled = combined.cancelled or report.cancelled
            combined.warnings.extend(report.warnings)
            combined.rejections.merge(report.rejections)
        combined.profile = merge_profiles(
            [report.profile for report in reports if report.profile is not None]
        )
        return combined


def load_bars(
    source: Path | str,
    *,
    options: LoadOptions | None = None,
    **spec_options: Any,
) -> tuple[BarChunk, LoadReport]:
    """Load one source with default machinery.

    Args:
        source: The file to load.
        options: How the load should behave.
        **spec_options: Passed to :func:`~aqrp.data.spec.resolve_spec`.

    Returns:
        The bars and the report.

    Raises:
        ValidationError: If the source cannot be read.
        DataIntegrityError: If too many rows were rejected.

    A convenience for a script or a notebook. Anything long-running should
    construct a :class:`DataLoader` so it can supply progress, cancellation and
    a cache.
    """
    return DataLoader(options or LoadOptions(use_cache=False)).load(source, **spec_options)


def utc_now() -> datetime:
    """Return the current instant in UTC.

    Returns:
        An aware datetime.
    """
    return datetime.now(tz=UTC)
