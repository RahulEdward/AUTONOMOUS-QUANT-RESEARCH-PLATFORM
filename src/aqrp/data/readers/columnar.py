"""Parquet and Feather readers.

Columnar sources are the format the platform *writes*, and the fastest thing it
reads. Two properties make them different from text, and both are exploited
here rather than papered over:

**The schema is declared.** No sniffing, no guessing at a decimal separator, no
ambiguity about day-versus-month. Column names come from the file, and the same
:mod:`aqrp.data.columns` inference maps them onto roles - so a Parquet file
written by a third party is handled the same way as one this platform wrote.

**Reads are already batched.** Arrow hands back record batches; converting one
to a :class:`~aqrp.domain.chunks.BarChunk` is a zero-copy view for every column
whose type already matches. A Parquet load therefore costs roughly a memory
copy, against a text load's per-character parse.

Rejection still applies. A Parquet file can hold a null close, a negative
volume or a timestamp from 1901 just as easily as a CSV can; the checks are
vectorised here rather than per row, which is the only difference.
"""

from __future__ import annotations

import contextlib
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Final, cast

import numpy as np

from aqrp.core.errors import ValidationError
from aqrp.data.columns import ColumnRole
from aqrp.data.detection import SourceFormat
from aqrp.data.readers.base import RejectionKind, RejectionLog, SourceInfo
from aqrp.domain.chunks import PRICE_DTYPE, TIMESTAMP_DTYPE, BarChunk

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from numpy.typing import NDArray

    from aqrp.data.columns import ColumnMapping
    from aqrp.data.progress import CancellationToken

__all__ = ["ColumnarReader", "read_schema", "write_chunks"]

#: Bars before this instant are rejected as implausible.
_EARLIEST_PLAUSIBLE_NS: Final[int] = int(
    datetime(1970, 1, 2, tzinfo=UTC).timestamp() * 1_000_000_000
)

#: Tolerance for a bar timestamped slightly ahead of the clock.
_FUTURE_TOLERANCE: Final[timedelta] = timedelta(minutes=5)

#: Rows per Arrow record batch. Independent of the loader's chunk size: Arrow
#: reads in its own row groups, and this only bounds how much is materialised
#: at once before being re-cut to the caller's chunk size.
_BATCH_ROWS: Final[int] = 131_072


class ColumnarReader:
    """Streams bars from a Parquet or Feather source.

    Args:
        path: The file to read.
        source_format: ``parquet`` or ``feather``.
        mapping: Which column fills each role.
        now: The instant a future-dated bar is measured against.
        max_rows: Stop after this many rows, or ``0`` for all.
        skip_rows: Rows to discard before emitting, for a resumed load.

    Raises:
        ValidationError: If the format is not columnar.

    Example:
        >>> import tempfile
        >>> from datetime import UTC, datetime
        >>> from pathlib import Path
        >>> from aqrp.domain.chunks import BarChunk
        >>> from aqrp.data.columns import infer_mapping
        >>> with tempfile.TemporaryDirectory() as tmp:
        ...     path = Path(tmp) / "bars.parquet"
        ...     chunk = BarChunk.from_arrays(
        ...         [datetime(2026, 8, 3, hour, tzinfo=UTC) for hour in range(3)],
        ...         [1.0, 1.1, 1.2],
        ...         [1.3, 1.4, 1.5],
        ...         [0.9, 1.0, 1.1],
        ...         [1.1, 1.2, 1.3],
        ...         [10.0, 20.0, 30.0],
        ...     )
        ...     _ = write_chunks(path, [chunk])
        ...     mapping = infer_mapping(read_schema(path, "parquet"))
        ...     reader = ColumnarReader(path, "parquet", mapping)
        ...     sum(len(part) for part in reader.read())
        3
    """

    __slots__ = ("_format", "_mapping", "_max_rows", "_now", "_path", "_rejections", "_skip_rows")

    def __init__(
        self,
        path: Path,
        source_format: str,
        mapping: ColumnMapping,
        *,
        now: datetime | None = None,
        max_rows: int = 0,
        skip_rows: int = 0,
    ) -> None:
        """Initialise the reader."""
        if source_format not in SourceFormat.COLUMNAR:
            message = "columnar reader needs a parquet or feather source"
            raise ValidationError(message, context={"format": source_format})
        self._path = path
        self._format = source_format
        self._mapping = mapping
        self._now = now or datetime.now(tz=UTC)
        self._max_rows = max(0, max_rows)
        self._skip_rows = max(0, skip_rows)
        self._rejections = RejectionLog()

    @property
    def rejections(self) -> RejectionLog:
        """Return what this reader could not use."""
        return self._rejections

    @property
    def path(self) -> Path:
        """Return the source path."""
        return self._path

    def inspect(self) -> SourceInfo:
        """Describe the source without reading its rows.

        Returns:
            Size, an **exact** row count and the declared columns. Exact
            because Parquet records it in the footer and Feather in its schema,
            so a progress bar over a columnar source is truthful in a way it
            cannot be over compressed text.

        Raises:
            ValidationError: If the file cannot be opened or is not valid.
        """
        try:
            size = self._path.stat().st_size
        except OSError as error:
            message = "source file cannot be inspected"
            raise ValidationError(message, context={"path": str(self._path)}) from error

        if self._format == SourceFormat.PARQUET:
            import pyarrow.parquet as pq  # noqa: PLC0415 - optional-format import

            try:
                metadata = pq.ParquetFile(self._path)
            except Exception as error:
                message = "parquet source cannot be read"
                raise ValidationError(message, context={"path": str(self._path)}) from error
            return SourceInfo(
                path=self._path,
                size_bytes=size,
                estimated_rows=metadata.metadata.num_rows,
                columns=tuple(metadata.schema_arrow.names),
                exact=True,
                detail={
                    "format": self._format,
                    "row_groups": metadata.metadata.num_row_groups,
                    "created_by": str(metadata.metadata.created_by or ""),
                },
            )

        with _open_feather(self._path) as reader:
            return SourceInfo(
                path=self._path,
                size_bytes=size,
                estimated_rows=sum(
                    reader.get_batch(index).num_rows for index in range(reader.num_record_batches)
                ),
                columns=tuple(reader.schema.names),
                exact=True,
                detail={"format": self._format, "batches": reader.num_record_batches},
            )

    def read(
        self,
        *,
        rows_per_chunk: int = 65_536,
        token: CancellationToken | None = None,
    ) -> Iterator[BarChunk]:
        """Stream the source as chunks.

        Args:
            rows_per_chunk: Target rows per chunk.
            token: Cooperative cancellation, checked at each batch boundary.

        Yields:
            Chunks in file order.

        Raises:
            ValidationError: If the file cannot be read.
            LoadCancelled: If the token is cancelled.
        """
        emitted = 0
        skipped = 0

        for batch in self._batches():
            if token is not None:
                token.raise_if_cancelled(completed=emitted, stage="reading")

            chunk = self._to_chunk(batch)
            if not chunk:
                continue

            if skipped < self._skip_rows:
                drop = min(self._skip_rows - skipped, len(chunk))
                skipped += drop
                chunk = chunk.slice(drop)
                if not chunk:
                    continue

            for start in range(0, len(chunk), rows_per_chunk):
                part = chunk.slice(start, start + rows_per_chunk)
                emitted += len(part)
                if self._max_rows and emitted > self._max_rows:
                    part = part.slice(0, len(part) - (emitted - self._max_rows))
                    if part:
                        yield part
                    return
                yield part

    # -- internals -------------------------------------------------------------

    def _batches(self) -> Iterator[Any]:
        """Yield Arrow record batches from the source.

        Yields:
            Record batches carrying the mapped columns only.

        Raises:
            ValidationError: If the file cannot be read.

        Only the mapped columns are requested. On a file with thirty columns
        where six are needed, that is the difference between reading the whole
        file and reading a fifth of it - the property columnar storage exists
        for, and one a naive read of everything would throw away.
        """
        wanted = self._wanted_columns()

        if self._format == SourceFormat.PARQUET:
            import pyarrow.parquet as pq  # noqa: PLC0415 - optional-format import

            try:
                handle = pq.ParquetFile(self._path)
                yield from handle.iter_batches(batch_size=_BATCH_ROWS, columns=wanted)
            except ValidationError:
                raise
            except Exception as error:
                message = "parquet source cannot be read"
                raise ValidationError(
                    message, context={"path": str(self._path), "columns": wanted}
                ) from error
            return

        with _open_feather(self._path) as reader:
            # Feather has no column projection at read time, so the batch is
            # narrowed here. The file is memory-mapped, so the columns that are
            # not selected are never touched - the same saving Parquet gets from
            # projection, arrived at differently.
            for index in range(reader.num_record_batches):
                batch = reader.get_batch(index)
                present = [name for name in wanted if name in batch.schema.names]
                yield batch.select(present) if present else batch

    def _wanted_columns(self) -> list[str]:
        """Return the source column names the mapping needs.

        Returns:
            Names in role order, deduplicated.
        """
        roles = [
            ColumnRole.TIMESTAMP,
            ColumnRole.DATE,
            ColumnRole.TIME,
            ColumnRole.OPEN,
            ColumnRole.HIGH,
            ColumnRole.LOW,
            ColumnRole.CLOSE,
        ]
        if (volume := self._mapping.volume_role) is not None:
            roles.append(volume)

        names: list[str] = []
        for role in roles:
            index = self._mapping.optional_index(role)
            if index is None or index >= len(self._mapping.headers):
                continue
            name = self._mapping.headers[index]
            if name not in names:
                names.append(name)
        return names

    def _to_chunk(self, batch: Any) -> BarChunk:
        """Convert an Arrow record batch into a chunk, rejecting bad rows.

        Args:
            batch: The record batch.

        Returns:
            The chunk, with rejected rows removed.

        Raises:
            ValidationError: If a required column is absent from the batch.

        Every check here is vectorised. On a batch of 131,072 rows the
        difference against a per-row loop is roughly two orders of magnitude,
        and the rejection log ends up with the same counts either way - only
        the per-row *samples* are lost, which is why a sample line number is
        recorded as the batch's position rather than a file line.
        """
        columns = {name: batch.column(index) for index, name in enumerate(batch.schema.names)}

        timestamps = self._timestamp_array(columns, batch.num_rows)
        prices = {
            role: self._float_array(columns, role, batch.num_rows)
            for role in (ColumnRole.OPEN, ColumnRole.HIGH, ColumnRole.LOW, ColumnRole.CLOSE)
        }
        volume_role = self._mapping.volume_role
        volume = (
            self._float_array(columns, volume_role, batch.num_rows)
            if volume_role is not None
            else np.zeros(batch.num_rows, dtype=PRICE_DTYPE)
        )

        open_ = prices[ColumnRole.OPEN]
        high = prices[ColumnRole.HIGH]
        low = prices[ColumnRole.LOW]
        close = prices[ColumnRole.CLOSE]

        keep = np.ones(batch.num_rows, dtype=bool)
        keep = self._reject(
            keep, ~np.isfinite(open_ + high + low + close), RejectionKind.NON_FINITE
        )
        keep = self._reject(
            keep,
            (open_ < 0) | (high < 0) | (low < 0) | (close < 0),
            RejectionKind.NEGATIVE_PRICE,
        )
        keep = self._reject(keep, volume < 0, RejectionKind.NEGATIVE_VOLUME)
        keep = self._reject(
            keep,
            (high < low) | (open_ < low) | (open_ > high) | (close < low) | (close > high),
            RejectionKind.INVALID_OHLC,
        )

        stamps_ns = timestamps.astype("int64")
        horizon = np.datetime64((self._now + _FUTURE_TOLERANCE).replace(tzinfo=None), "ns").astype(
            "int64"
        )
        keep = self._reject(keep, stamps_ns > horizon, RejectionKind.FUTURE_TIMESTAMP)
        keep = self._reject(
            keep, stamps_ns < _EARLIEST_PLAUSIBLE_NS, RejectionKind.IMPLAUSIBLE_TIMESTAMP
        )

        accepted = int(keep.sum())
        self._rejections.accept(accepted)

        chunk = BarChunk(
            timestamps=timestamps,
            open=open_,
            high=high,
            low=low,
            close=close,
            volume=np.nan_to_num(volume, nan=0.0),
        )
        return chunk if accepted == batch.num_rows else chunk.mask(keep)

    def _reject(
        self, keep: NDArray[np.bool_], failing: NDArray[np.bool_], kind: RejectionKind
    ) -> NDArray[np.bool_]:
        """Record a vectorised rejection and narrow the keep mask.

        Args:
            keep: Rows still accepted.
            failing: Rows failing this check.
            kind: Why they fail.

        Returns:
            The narrowed mask.

        Only rows still accepted are counted, so a row failing three checks is
        attributed to the first one - which is the one to fix.
        """
        newly = keep & failing
        count = int(newly.sum())
        if count:
            positions = np.flatnonzero(newly)
            self._rejections.reject(
                kind,
                line=int(positions[0]),
                detail=f"{count} row(s) in a columnar batch failed this check",
            )
            # `reject` counts one; the remainder are added directly so the
            # totals match a row-by-row read of the same file.
            if count > 1:
                self._rejections.counts[kind] = self._rejections.counts.get(kind, 0) + count - 1
        return keep & ~failing

    def _timestamp_array(self, columns: dict[str, Any], rows: int) -> NDArray[np.datetime64]:
        """Extract the timestamp column as ``datetime64[ns]``.

        Args:
            columns: The batch's columns by name.
            rows: Row count, for the error context.

        Returns:
            The timestamps, in UTC.

        Raises:
            ValidationError: If the column is absent, or holds a type that
                cannot be a timestamp.
        """
        role = ColumnRole.TIMESTAMP if self._mapping.has(ColumnRole.TIMESTAMP) else ColumnRole.DATE
        array = self._column(columns, role, rows)
        values = array.to_numpy(zero_copy_only=False)

        if np.issubdtype(values.dtype, np.datetime64):
            return cast("NDArray[np.datetime64]", values.astype(TIMESTAMP_DTYPE, copy=False))

        if np.issubdtype(values.dtype, np.integer) or np.issubdtype(values.dtype, np.floating):
            # An integer timestamp column is an epoch. The unit is inferred
            # from magnitude, exactly as for text - a Parquet file written by
            # a vendor is as likely to hold milliseconds as seconds.
            from aqrp.data.timestamps import EpochUnit  # noqa: PLC0415 - cycle break

            finite = values[np.isfinite(values)] if values.size else values
            unit = EpochUnit.infer(float(finite[0])) if finite.size else EpochUnit.SECONDS
            seconds = values.astype("float64") / EpochUnit.DIVISOR[unit]
            return cast(
                "NDArray[np.datetime64]",
                (seconds * 1e9).astype("int64").astype(TIMESTAMP_DTYPE),
            )

        try:
            return cast("NDArray[np.datetime64]", values.astype(TIMESTAMP_DTYPE))
        except (TypeError, ValueError) as error:
            message = "timestamp column cannot be interpreted"
            raise ValidationError(
                message, context={"dtype": str(values.dtype), "role": role.value}
            ) from error

    def _float_array(
        self, columns: dict[str, Any], role: ColumnRole, rows: int
    ) -> NDArray[np.float64]:
        """Extract a numeric column as ``float64``.

        Args:
            columns: The batch's columns by name.
            role: Which role to extract.
            rows: Row count, for the error context.

        Returns:
            The values, with nulls as NaN so the finite check catches them.

        Raises:
            ValidationError: If the column is absent or non-numeric.
        """
        array = self._column(columns, role, rows)
        try:
            return cast(
                "NDArray[np.float64]", array.to_numpy(zero_copy_only=False).astype(PRICE_DTYPE)
            )
        except (TypeError, ValueError) as error:
            message = "column cannot be interpreted as a number"
            raise ValidationError(message, context={"role": role.value}) from error

    def _column(self, columns: dict[str, Any], role: ColumnRole, rows: int) -> Any:
        """Return the batch column filling a role.

        Args:
            columns: The batch's columns by name.
            role: The role to look up.
            rows: Row count, for the error context.

        Returns:
            The Arrow array.

        Raises:
            ValidationError: If the role's column is not in the batch.
        """
        index = self._mapping.optional_index(role)
        name = (
            self._mapping.headers[index]
            if index is not None and index < len(self._mapping.headers)
            else ""
        )
        array = columns.get(name)
        if array is None:
            message = "mapped column is not present in the source"
            raise ValidationError(
                message,
                context={
                    "role": role.value,
                    "column": name,
                    "available": sorted(columns),
                    "rows": rows,
                },
            )
        return array


def read_schema(path: Path, source_format: str) -> list[str]:
    """Return a columnar source's column names.

    Args:
        path: The file.
        source_format: ``parquet`` or ``feather``.

    Returns:
        The column names, in file order.

    Raises:
        ValidationError: If the file cannot be read or the format is wrong.
    """
    if source_format == SourceFormat.PARQUET:
        import pyarrow.parquet as pq  # noqa: PLC0415 - optional-format import

        try:
            return list(pq.ParquetFile(path).schema_arrow.names)
        except Exception as error:
            message = "parquet schema cannot be read"
            raise ValidationError(message, context={"path": str(path)}) from error

    if source_format == SourceFormat.FEATHER:
        with _open_feather(path) as reader:
            return list(reader.schema.names)

    message = "not a columnar format"
    raise ValidationError(message, context={"format": source_format})


def write_chunks(
    path: Path,
    chunks: Any,
    *,
    source_format: str = SourceFormat.PARQUET,
    compression: str = "zstd",
) -> int:
    """Write chunks to a columnar file.

    Args:
        path: Destination.
        chunks: An iterable of :class:`~aqrp.domain.chunks.BarChunk`.
        source_format: ``parquet`` or ``feather``.
        compression: Codec for Parquet. ``zstd`` roughly halves a Parquet file
            against ``snappy`` at similar decode speed, which matters when a
            dataset is measured in tens of gigabytes.

    Returns:
        Rows written.

    Raises:
        ValidationError: If the format is not columnar or the write fails.

    Streaming: chunks are written one row group at a time rather than
    concatenated first, so converting a hundred-million-row CSV to Parquet
    never holds more than one chunk in memory.
    """
    import pyarrow as pa  # noqa: PLC0415 - optional-format import

    if source_format not in SourceFormat.COLUMNAR:
        message = "not a columnar format"
        raise ValidationError(message, context={"format": source_format})

    schema = pa.schema(
        [
            ("timestamp", pa.timestamp("ns", tz="UTC")),
            ("open", pa.float64()),
            ("high", pa.float64()),
            ("low", pa.float64()),
            ("close", pa.float64()),
            ("volume", pa.float64()),
        ]
    )

    written = 0
    path.parent.mkdir(parents=True, exist_ok=True)

    if source_format == SourceFormat.PARQUET:
        import pyarrow.parquet as pq  # noqa: PLC0415 - optional-format import

        writer = pq.ParquetWriter(path, schema, compression=compression)
    else:
        from pyarrow import ipc  # noqa: PLC0415 - optional-format import

        # The Arrow IPC file writer *is* incremental, so Feather streams too -
        # `pyarrow.feather.write_feather` would have required collecting every
        # batch first, and is deprecated as of pyarrow 24 besides.
        with ipc.new_file(str(path), schema) as writer:
            for chunk in chunks:
                if not chunk:
                    continue
                writer.write_batch(_to_batch(chunk, schema))
                written += len(chunk)
        return written

    try:
        for chunk in chunks:
            if not chunk:
                continue
            writer.write_table(pa.Table.from_batches([_to_batch(chunk, schema)], schema=schema))
            written += len(chunk)
    finally:
        writer.close()
    return written


@contextlib.contextmanager
def _open_feather(path: Path) -> Iterator[Any]:
    """Open a Feather file through the Arrow IPC reader.

    Args:
        path: The file.

    Yields:
        A ``RecordBatchFileReader``.

    Raises:
        ValidationError: If the file is not a readable Arrow IPC file.

    ``pyarrow.feather`` is deprecated as of pyarrow 24: Feather V2 *is* the
    Arrow IPC file format, and the IPC reader exposes batches individually
    rather than materialising a table - which is what lets this reader stream a
    Feather file instead of loading it whole.
    """
    import pyarrow as pa  # noqa: PLC0415 - optional-format import
    from pyarrow import ipc  # noqa: PLC0415 - optional-format import

    try:
        source = pa.memory_map(str(path), "rb")
    except Exception as error:
        message = "feather source cannot be opened"
        raise ValidationError(message, context={"path": str(path)}) from error

    try:
        reader = ipc.open_file(source)
    except Exception as error:
        source.close()
        message = "feather source is not a readable arrow file"
        raise ValidationError(message, context={"path": str(path)}) from error

    try:
        yield reader
    finally:
        source.close()


def _to_batch(chunk: BarChunk, schema: Any) -> Any:
    """Convert a chunk to an Arrow record batch.

    Args:
        chunk: The chunk.
        schema: The target Arrow schema.

    Returns:
        The batch, sharing the chunk's buffers where Arrow allows.
    """
    import pyarrow as pa  # noqa: PLC0415 - optional-format import

    return pa.RecordBatch.from_arrays(
        [
            pa.array(chunk.timestamps, type=pa.timestamp("ns", tz="UTC")),
            pa.array(chunk.open),
            pa.array(chunk.high),
            pa.array(chunk.low),
            pa.array(chunk.close),
            pa.array(chunk.volume),
        ],
        schema=schema,
    )
