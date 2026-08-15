"""The delimited-text reader.

CSV, TSV, MetaTrader exports, TradingView exports and any hand-rolled OHLCV
file. One reader for all of them, because underneath they are the same thing:
lines of separated fields whose *columns* differ, which
:mod:`aqrp.data.columns` already resolves.

**Why not** ``pandas.read_csv`` **or** ``pyarrow.csv``. Both are faster at
parsing well-formed files, and both are used elsewhere in this package for
exactly that. Neither can do what this reader must: keep going past a malformed
row while recording *which* row and *why*. Their error modes are "raise" or
"coerce to NaN", and a hundred million rows with an unknown number silently
turned into NaN is worse than a slower read.

So the read is row-wise, and the cost of that is paid down where it can be
without giving up the per-row diagnosis:

* column indices are resolved once at construction rather than per row;
* a dot-decimal source goes straight to :class:`float`, falling back to the
  full normalisation only for a cell that is quoted, grouped or padded;
* a fixed-width timestamp is parsed by slicing rather than by
  :func:`datetime.strptime`, which re-derives the format for every call.

Together those take roughly two thirds off the per-row cost. What remains is
the price of knowing which row was wrong, which is the reason this reader
exists.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Final

from aqrp.core.errors import ValidationError
from aqrp.data.columns import ColumnRole
from aqrp.data.detection import open_text
from aqrp.data.readers.base import RejectionKind, RejectionLog, SourceInfo, chunk_capacity
from aqrp.data.timestamps import parse_timestamp
from aqrp.domain.chunks import ChunkBuilder

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path

    from aqrp.data.columns import ColumnMapping
    from aqrp.data.detection import SourceDialect
    from aqrp.data.progress import CancellationToken
    from aqrp.data.timestamps import TimestampFormat
    from aqrp.domain.chunks import BarChunk

__all__ = ["DelimitedReader"]

#: Bars before this instant are rejected as implausible. Electronic market data
#: does not predate it, so anything earlier is a parsing artefact - an epoch of
#: zero, a two-digit year read as 1901, a corrupted field.
_EARLIEST_PLAUSIBLE: Final[datetime] = datetime(1970, 1, 2, tzinfo=UTC)

#: Tolerance for a bar timestamped slightly ahead of the clock. A vendor's
#: clock skew of a few seconds is not a data error; a bar dated next year is.
_FUTURE_TOLERANCE: Final[timedelta] = timedelta(minutes=5)

#: Rows sampled to size the file. Enough for a stable mean row length.
_SIZING_ROWS: Final[int] = 200

#: Cell values that mean "no value" across the vendors seen. Compared
#: lower-cased.
_NULL_TOKENS: Final[frozenset[str]] = frozenset({"", "na", "n/a", "nan", "null", "none", "-", "--"})

#: Characters some exports use to group digits. Built from code points rather
#: than written literally: a no-break space in source is invisible in a diff
#: and indistinguishable from an ordinary one in review.
_GROUP_SPACES: Final[tuple[str, ...]] = (
    " ",
    chr(0x00A0),  # NO-BREAK SPACE
    chr(0x202F),  # NARROW NO-BREAK SPACE
    chr(0x2009),  # THIN SPACE
    chr(0x0027),  # APOSTROPHE, the Swiss group mark
)


class DelimitedReader:
    r"""Streams bars from a delimited text source.

    Args:
        path: The file to read.
        dialect: How to decode it.
        mapping: Which column fills each role.
        timestamp_format: How to parse its timestamps.
        now: The instant a future-dated bar is measured against. Injected so a
            test is not bound to the wall clock, and so a historical
            re-ingestion can declare the date it is re-creating.
        max_rows: Stop after this many accepted rows, or ``0`` for all of them.
        skip_rows: Accepted rows to discard before emitting - how a resumed
            load skips what it already has.

    Example:
        >>> import tempfile
        >>> from pathlib import Path
        >>> from aqrp.data.columns import infer_mapping
        >>> from aqrp.data.detection import detect_dialect
        >>> from aqrp.data.timestamps import infer_timestamp_format
        >>> with tempfile.TemporaryDirectory() as tmp:
        ...     path = Path(tmp) / "bars.csv"
        ...     _ = path.write_text(
        ...         "Date,Open,High,Low,Close,Volume\n"
        ...         "2026-08-03 00:00,1.085,1.087,1.084,1.086,120\n"
        ...         "2026-08-03 01:00,1.086,1.089,1.085,1.088,140\n",
        ...         encoding="utf-8",
        ...     )
        ...     dialect = detect_dialect(path)
        ...     mapping = infer_mapping(["Date", "Open", "High", "Low", "Close", "Volume"])
        ...     fmt = infer_timestamp_format(["2026-08-03 00:00"])
        ...     reader = DelimitedReader(path, dialect, mapping, fmt)
        ...     chunks = list(reader.read())
        ...     len(chunks[0]), reader.rejections.total
        (2, 0)
    """

    __slots__ = (
        "_dialect",
        "_mapping",
        "_max_rows",
        "_now",
        "_path",
        "_plain_numbers",
        "_price_indices",
        "_rejections",
        "_skip_rows",
        "_timestamp_format",
        "_volume_index",
    )

    def __init__(
        self,
        path: Path,
        dialect: SourceDialect,
        mapping: ColumnMapping,
        timestamp_format: TimestampFormat,
        *,
        now: datetime | None = None,
        max_rows: int = 0,
        skip_rows: int = 0,
    ) -> None:
        """Initialise the reader."""
        self._path = path
        self._dialect = dialect
        self._mapping = mapping
        self._timestamp_format = timestamp_format
        self._now = now or datetime.now(tz=UTC)
        self._max_rows = max(0, max_rows)
        self._skip_rows = max(0, skip_rows)
        self._rejections = RejectionLog()

        # Resolved once rather than per row. `index` raises on a missing role,
        # so it cannot be looked up lazily inside the decode loop without
        # paying a dictionary lookup and a branch a hundred million times.
        self._price_indices = tuple(
            (role, mapping.index(role))
            for role in (ColumnRole.OPEN, ColumnRole.HIGH, ColumnRole.LOW, ColumnRole.CLOSE)
        )
        volume_role = mapping.volume_role
        self._volume_index = mapping.index(volume_role) if volume_role is not None else -1

        # Whether numbers can go straight to `float`. Established once from the
        # dialect: with a dot decimal mark, anything `float` accepts is already
        # a plain number, and anything it rejects falls through to the full
        # normalisation below. With a comma decimal mark the fast path would be
        # actively wrong - `float("1.234")` succeeds and means one thousand two
        # hundred and thirty-four - so it is not taken.
        self._plain_numbers = dialect.decimal == "."

    @property
    def rejections(self) -> RejectionLog:
        """Return what this reader could not use."""
        return self._rejections

    @property
    def path(self) -> Path:
        """Return the source path."""
        return self._path

    def inspect(self) -> SourceInfo:
        """Describe the source without reading all of it.

        Returns:
            Size, an estimated row count and the declared columns.

        Raises:
            ValidationError: If the file cannot be opened.

        The row count is extrapolated from the mean length of a sample. It is
        marked inexact, and it is used only to drive a progress bar - a
        compressed file's true count is unknowable without decompressing it,
        and stopping to count would double the load time.
        """
        try:
            size = self._path.stat().st_size
        except OSError as error:
            message = "source file cannot be inspected"
            raise ValidationError(message, context={"path": str(self._path)}) from error

        sampled_bytes = 0
        sampled_rows = 0
        with open_text(self._path, self._dialect) as stream:
            for index, line in enumerate(stream):
                if index >= _SIZING_ROWS:
                    break
                sampled_bytes += len(line.encode(self._dialect.encoding, errors="replace"))
                sampled_rows += 1

        estimated: int | None = None
        if sampled_rows and sampled_bytes:
            mean = sampled_bytes / sampled_rows
            header_rows = (self._dialect.header_row or 0) + (
                1 if self._dialect.header_row is not None else 0
            )
            estimated = max(0, int(size / mean) - header_rows)

        return SourceInfo(
            path=self._path,
            size_bytes=size,
            estimated_rows=estimated,
            columns=self._mapping.headers,
            exact=False,
            detail={
                "format": self._dialect.source_format,
                "compression": self._dialect.compression,
                "sampled_rows": sampled_rows,
            },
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
            token: Cooperative cancellation, checked at each chunk boundary.

        Yields:
            Chunks in file order.

        Raises:
            ValidationError: If the file cannot be opened, or if the reader
                would have to guess at a dialect it is not confident about.
            LoadCancelled: If the token is cancelled.
        """
        if self._dialect.is_text and not self._dialect.is_confident:
            message = "refusing to read a source whose dialect could not be determined"
            raise ValidationError(
                message,
                context={
                    "path": str(self._path),
                    "confidence": self._dialect.confidence,
                    "evidence": dict(self._dialect.evidence),
                    "remedy": "supply the dialect explicitly",
                },
            )

        # A row budget shrinks the chunk rather than merely stopping between
        # chunks. Sampling 500 rows out of a hundred million must read 500
        # rows, not the whole first chunk - which at the default chunk size
        # would be a hundred and thirty times more work than was asked for,
        # and it must be exactly 500 rather than the next multiple of the
        # chunk size.
        builder = ChunkBuilder(chunk_capacity(rows_per_chunk, self._max_rows, 0))
        emitted = 0
        skipped = 0
        body_start = (
            self._dialect.header_row + 1
            if self._dialect.header_row is not None
            else self._dialect.skip_rows
        )

        with open_text(self._path, self._dialect) as stream:
            for line_number, raw in enumerate(stream, start=1):
                if line_number <= body_start:
                    continue

                row = self._decode(raw, line_number)
                if row is None:
                    continue

                if skipped < self._skip_rows:
                    skipped += 1
                    continue

                builder.append(*row)
                self._rejections.accept()

                if builder.is_full:
                    if token is not None:
                        token.raise_if_cancelled(completed=emitted, stage="reading")
                    chunk = builder.take()
                    emitted += len(chunk)
                    yield chunk
                    if self._max_rows and emitted >= self._max_rows:
                        return
                    builder = ChunkBuilder(chunk_capacity(rows_per_chunk, self._max_rows, emitted))

        final = builder.flush()
        if final:
            yield final

    # -- decoding --------------------------------------------------------------

    def _decode(  # noqa: PLR0911 - one early return per rejection kind, each named
        self, raw: str, line_number: int
    ) -> tuple[datetime, float, float, float, float, float] | None:
        """Turn one source line into a bar tuple.

        Args:
            raw: The raw line, including its terminator.
            line_number: One-based source line number, for the rejection log.

        Returns:
            The bar's fields, or ``None`` when the row was rejected.

        Every rejection path records *why* and keeps the row as a sample. That
        is the difference between "12 bad rows" and "12 rows where the volume
        column held a dash", and only the second is actionable.
        """
        line = raw.rstrip("\r\n")
        if not line.strip():
            self._rejections.reject(RejectionKind.STRUCTURAL, line=line_number, detail="blank line")
            return None

        cells = _split(line, self._dialect.delimiter, self._dialect.quote_char)
        if len(cells) < self._mapping.width():
            self._rejections.reject(
                RejectionKind.SHORT_ROW,
                line=line_number,
                text=line,
                detail=f"{len(cells)} fields, expected at least {self._mapping.width()}",
            )
            return None

        timestamp = self._decode_timestamp(cells, line_number, line)
        if timestamp is None:
            return None

        prices = self._decode_prices(cells, line_number, line)
        if prices is None:
            return None
        open_, high, low, close = prices

        volume = self._decode_volume(cells, line_number, line)
        if volume is None:
            return None

        if high < low or not (low <= open_ <= high) or not (low <= close <= high):
            self._rejections.reject(
                RejectionKind.INVALID_OHLC,
                line=line_number,
                text=line,
                detail=f"o={open_} h={high} l={low} c={close}",
            )
            return None

        return timestamp, open_, high, low, close, volume

    def _decode_timestamp(
        self, cells: Sequence[str], line_number: int, line: str
    ) -> datetime | None:
        """Parse a row's timestamp, rejecting what cannot be one.

        Args:
            cells: The row's fields.
            line_number: Source line number.
            line: The raw line.

        Returns:
            The instant, or ``None`` when rejected.
        """
        stamp_index = self._mapping.optional_index(ColumnRole.TIMESTAMP)
        if stamp_index is None:
            stamp_index = self._mapping.index(ColumnRole.DATE)
        time_index = self._mapping.optional_index(ColumnRole.TIME)

        try:
            timestamp = parse_timestamp(
                cells[stamp_index],
                self._timestamp_format,
                time_value=cells[time_index] if time_index is not None else "",
            )
        except ValidationError as error:
            # A repeated header, from a file concatenated out of several
            # exports, is structural rather than a data fault. Distinguishing
            # them stops a benign artefact inflating the error rate.
            kind = (
                RejectionKind.STRUCTURAL
                if _looks_like_header(cells)
                else RejectionKind.UNPARSEABLE_TIMESTAMP
            )
            self._rejections.reject(kind, line=line_number, text=line, detail=str(error))
            return None

        if timestamp > self._now + _FUTURE_TOLERANCE:
            self._rejections.reject(
                RejectionKind.FUTURE_TIMESTAMP,
                line=line_number,
                text=line,
                detail=f"{timestamp.isoformat()} is after {self._now.isoformat()}",
            )
            return None

        if timestamp < _EARLIEST_PLAUSIBLE:
            self._rejections.reject(
                RejectionKind.IMPLAUSIBLE_TIMESTAMP,
                line=line_number,
                text=line,
                detail=f"{timestamp.isoformat()} predates electronic market data",
            )
            return None

        return timestamp

    def _decode_prices(
        self, cells: Sequence[str], line_number: int, line: str
    ) -> tuple[float, float, float, float] | None:
        """Parse a row's four prices.

        Args:
            cells: The row's fields.
            line_number: Source line number.
            line: The raw line.

        Returns:
            ``(open, high, low, close)``, or ``None`` when rejected.
        """
        values: list[float] = []
        for role, position in self._price_indices:
            cell = cells[position]
            value = self._number(cell)
            if value is None:
                kind = (
                    RejectionKind.MISSING_VALUE
                    if cell.strip().lower() in _NULL_TOKENS
                    else RejectionKind.UNPARSEABLE_NUMBER
                )
                self._rejections.reject(
                    kind, line=line_number, text=line, detail=f"{role.value}={cell!r}"
                )
                return None
            if not math.isfinite(value):
                self._rejections.reject(
                    RejectionKind.NON_FINITE,
                    line=line_number,
                    text=line,
                    detail=f"{role.value}={cell!r}",
                )
                return None
            if value < 0:
                self._rejections.reject(
                    RejectionKind.NEGATIVE_PRICE,
                    line=line_number,
                    text=line,
                    detail=f"{role.value}={value}",
                )
                return None
            values.append(value)
        return values[0], values[1], values[2], values[3]

    def _decode_volume(self, cells: Sequence[str], line_number: int, line: str) -> float | None:
        """Parse a row's volume.

        Args:
            cells: The row's fields.
            line_number: Source line number.
            line: The raw line.

        Returns:
            The volume, ``0.0`` when the source has no volume column or the
            cell is empty, or ``None`` when rejected.

        An empty volume becomes zero rather than a rejection: a venue that
        reports no volume is normal, and
        :class:`~aqrp.domain.market_data.Bar` already defines zero as that
        case. A *negative* volume is rejected, because it is impossible.
        """
        if self._volume_index < 0:
            return 0.0

        cell = cells[self._volume_index]
        if cell.strip().lower() in _NULL_TOKENS:
            return 0.0

        value = self._number(cell)
        if value is None:
            self._rejections.reject(
                RejectionKind.UNPARSEABLE_NUMBER,
                line=line_number,
                text=line,
                detail=f"volume={cell!r}",
            )
            return None
        if not math.isfinite(value):
            self._rejections.reject(
                RejectionKind.NON_FINITE, line=line_number, text=line, detail=f"volume={cell!r}"
            )
            return None
        if value < 0:
            self._rejections.reject(
                RejectionKind.NEGATIVE_VOLUME,
                line=line_number,
                text=line,
                detail=f"volume={value}",
            )
            return None
        return value

    def _number(self, cell: str) -> float | None:
        """Parse a numeric cell in the source's convention.

        Args:
            cell: The raw cell.

        Returns:
            The value, or ``None`` when it is not a number.

        The thousands separator is stripped and a comma decimal mark is
        translated before :class:`float` sees the text. Doing it here rather
        than with :func:`str.replace` at the call site keeps the convention in
        one place: a file where both are commas is a file that would otherwise
        be silently misread.
        """
        if self._plain_numbers:
            try:
                return float(cell)
            except ValueError:
                pass  # a quoted, grouped or padded cell; normalise it below

        text = cell.strip().strip(self._dialect.quote_char)
        if not text:
            return None
        if self._dialect.thousands:
            text = text.replace(self._dialect.thousands, "")
        if self._dialect.decimal != ".":
            text = text.replace(self._dialect.decimal, ".")
        # Group marks are stripped before `float` sees the text.
        for space in _GROUP_SPACES:
            text = text.replace(space, "")
        try:
            return float(text)
        except ValueError:
            return None


def _split(line: str, delimiter: str, quote: str) -> list[str]:
    """Split a line into fields, honouring quoting.

    Args:
        line: The raw line.
        delimiter: The field separator.
        quote: The quoting character.

    Returns:
        The fields.

    A hand-rolled splitter rather than :mod:`csv`: the module's reader raises
    on a malformed row, which would abort the load, and its ``Sniffer`` cannot
    be told the dialect this package has already worked out. The fast path -
    a line with no quote character at all, which is nearly every row of nearly
    every market-data file - is a single :meth:`str.split`.
    """
    if quote not in line:
        return line.split(delimiter)

    fields: list[str] = []
    current: list[str] = []
    quoted = False
    index = 0
    length = len(line)
    while index < length:
        character = line[index]
        if character == quote:
            # A doubled quote inside a quoted field is one literal quote.
            if quoted and index + 1 < length and line[index + 1] == quote:
                current.append(quote)
                index += 2
                continue
            quoted = not quoted
        elif character == delimiter and not quoted:
            fields.append("".join(current))
            current = []
        else:
            current.append(character)
        index += 1
    fields.append("".join(current))
    return fields


def _looks_like_header(cells: Sequence[str]) -> bool:
    """Return whether a row is probably a repeated header.

    Args:
        cells: The row's fields.

    Returns:
        ``True`` when no cell contains a digit. A file concatenated from
        several monthly exports has a header every few hundred thousand rows;
        counting those as timestamp failures would make a perfectly good file
        look broken.
    """
    populated = [cell.strip() for cell in cells if cell.strip()]
    if not populated:
        return False
    return not any(any(character.isdigit() for character in cell) for cell in populated)


def sample_rows(
    path: Path, dialect: SourceDialect, *, count: int = 20
) -> tuple[list[str], list[list[str]]]:
    """Read a source's header and first data rows.

    Args:
        path: The file.
        dialect: How to decode it.
        count: How many data rows to return.

    Returns:
        A ``(headers, rows)`` pair. ``headers`` is empty for a headerless file.

    Raises:
        ValidationError: If the file cannot be opened.

    Used to infer the column mapping and the timestamp format, both of which
    need real cells rather than the file's shape.
    """
    headers: list[str] = []
    rows: list[list[str]] = []
    body_start = dialect.header_row + 1 if dialect.header_row is not None else dialect.skip_rows

    with open_text(path, dialect) as stream:
        for index, raw in enumerate(stream):
            line = raw.rstrip("\r\n")
            if dialect.header_row is not None and index == dialect.header_row:
                headers = [
                    cell.strip().strip(dialect.quote_char)
                    for cell in _split(line, dialect.delimiter, dialect.quote_char)
                ]
                continue
            if index < body_start or not line.strip():
                continue
            rows.append(_split(line, dialect.delimiter, dialect.quote_char))
            if len(rows) >= count:
                break

    return headers, rows


def column_values(rows: Sequence[Sequence[str]], index: int) -> list[str]:
    """Extract one column from sampled rows.

    Args:
        rows: Sampled rows.
        index: Which column.

    Returns:
        The cells, stripped, skipping rows too short to have that column.
    """
    return [row[index].strip().strip('"') for row in rows if index < len(row)]


def describe_reader(reader: DelimitedReader) -> dict[str, Any]:
    """Summarise a reader for the load report.

    Args:
        reader: The reader.

    Returns:
        Its path and what it rejected.
    """
    return {"path": str(reader.path), "rejections": reader.rejections.describe()}
