"""Market data loading.

Turns whatever a vendor supplied into validated bars, and says exactly what it
had to assume to do so.

Ten formats, three readers, one contract:

============  ==================================================================
Reader        Formats
============  ==================================================================
Delimited     CSV, TSV, MetaTrader, TradingView, custom OHLCV, JSON Lines,
              any of those inside ZIP or gzip
Columnar      Parquet, Feather
Relational    SQLite, PostgreSQL
============  ==================================================================

Getting started::

    from aqrp.data import DataLoader, LoadOptions

    loader = DataLoader(LoadOptions(rows_per_chunk=100_000))
    for chunk in loader.stream("datasets/EURUSD_M5.csv"):
        ...  # a columnar block of bars; never the whole file

    bars, report = loader.load("datasets/EURUSD_M5.csv")
    print(report.summary())

Four properties shape everything here:

**Streaming is the only mode.** :meth:`~aqrp.data.loader.DataLoader.stream` is
the primitive. :meth:`~aqrp.data.loader.DataLoader.load` materialises, and is a
separate method so that doing it is a decision rather than an accident.

**Columns, not objects.** A :class:`~aqrp.domain.chunks.BarChunk` holds six NumPy
arrays. A hundred million bars is 4.8 GB that way and roughly 25 GB as
:class:`~aqrp.domain.market_data.Bar` instances.

**Guess, but never guess silently.** The delimiter, encoding, decimal mark,
header row, column roles, date order and timezone are all inferred - and every
inference is returned with the evidence behind it. A load that had to guess
about something material fails by default rather than producing a
plausible-looking wrong answer.

**A bad row is data, not an exception.** Rows that cannot become bars are
counted, classified and sampled. The loader thresholds on the *rate*, because
one bad row in ten million is a vendor artefact and one in a hundred is a
misread file.

This module answers "can this row become a bar?". Whether the resulting
*series* is sound - gaps, sessions, outliers, DST - is
:mod:`aqrp.quality`'s question.

Boundary
    Layer: **infrastructure**. Depends on the kernel, utilities, the domain,
    configuration and observability. Implements ``aqrp.ports.market_data``;
    nothing in the application layer may import it.

Submodules:
    cache: Byte-bounded LRU cache of loaded chunks.
    checkpoint: Resume and crash recovery.
    chunks: The columnar block type and its builders.
    columns: Column-role inference across vendor spellings.
    detection: Format, encoding, delimiter and header sniffing.
    loader: The orchestrator.
    profile: One-pass dataset statistics.
    progress: Progress reporting and cooperative cancellation.
    readers: One reader per access pattern.
    spec: The resolved, auditable description of a source.
    timestamps: Timestamp format inference and timezone resolution.
"""

from __future__ import annotations

from aqrp.data.cache import CacheEntry, CacheStatistics, ChunkCache
from aqrp.data.checkpoint import Checkpoint, CheckpointStore
from aqrp.data.columns import ColumnMapping, ColumnRole, infer_mapping
from aqrp.data.detection import (
    Compression,
    SourceDialect,
    SourceFormat,
    detect_dialect,
    detect_format,
)
from aqrp.data.loader import DataLoader, LoadOptions, LoadReport, load_bars
from aqrp.data.profile import ColumnStatistics, DatasetProfile, DatasetProfiler
from aqrp.data.progress import (
    CancellationToken,
    LoadCancelled,
    NullProgress,
    ProgressReporter,
    ProgressSnapshot,
    RecordingProgress,
    ThrottledProgress,
)
from aqrp.data.readers import (
    ColumnarReader,
    DelimitedReader,
    RejectionKind,
    RejectionLog,
    RelationalReader,
    SourceInfo,
    write_chunks,
)
from aqrp.data.spec import LoadSpec, resolve_spec
from aqrp.data.timestamps import TimestampFormat, infer_timestamp_format
from aqrp.domain.chunks import (
    DEFAULT_CHUNK_ROWS,
    BarChunk,
    ChunkBuilder,
    concatenate,
    empty_chunk,
)

__all__ = [
    "DEFAULT_CHUNK_ROWS",
    "BarChunk",
    "CacheEntry",
    "CacheStatistics",
    "CancellationToken",
    "Checkpoint",
    "CheckpointStore",
    "ChunkBuilder",
    "ChunkCache",
    "ColumnMapping",
    "ColumnRole",
    "ColumnStatistics",
    "ColumnarReader",
    "Compression",
    "DataLoader",
    "DatasetProfile",
    "DatasetProfiler",
    "DelimitedReader",
    "LoadCancelled",
    "LoadOptions",
    "LoadReport",
    "LoadSpec",
    "NullProgress",
    "ProgressReporter",
    "ProgressSnapshot",
    "RecordingProgress",
    "RejectionKind",
    "RejectionLog",
    "RelationalReader",
    "SourceDialect",
    "SourceFormat",
    "SourceInfo",
    "ThrottledProgress",
    "TimestampFormat",
    "concatenate",
    "detect_dialect",
    "detect_format",
    "empty_chunk",
    "infer_mapping",
    "infer_timestamp_format",
    "load_bars",
    "resolve_spec",
    "write_chunks",
]
