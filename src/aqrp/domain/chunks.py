"""Columnar bar chunks.

The unit bulk market data moves in, and the reason a hundred million candles is
a tractable number.

**Why this is domain rather than infrastructure.** A chunk is a value object
holding bars - the columnar counterpart of
:class:`~aqrp.domain.market_data.BarSeries`, with the same invariants and no
knowledge of files, vendors or storage. It lives here because both the data
layer that *produces* chunks and the application layer that *consumes* them
need to name the type, and a type that only infrastructure could name would
force every consumer to import infrastructure - which the layering exists to
prevent. NumPy is a dependency of the platform's numeric substrate rather than
of any adapter, so depending on it here costs the domain nothing it did not
already have.

**Why not a list of** :class:`~aqrp.domain.market_data.Bar`. A `Bar` is a frozen
dataclass with slots - about 120 bytes of object overhead per bar before the six
float objects it holds, each another 24. A hundred million of them is roughly
25 GB and several minutes of allocator time. The same data as six NumPy arrays
is 4.8 GB, allocated in a handful of blocks, and every column operation the
quality engine needs becomes a vectorised call rather than a Python loop.

**Why keep** :class:`Bar` **at all.** It is the platform's vocabulary and it
carries the invariants. The rule is: chunks for *bulk*, bars at the *boundary*.
:meth:`BarChunk.to_bars` materialises when a caller genuinely needs objects -
a few thousand bars for a report - and :meth:`BarChunk.from_bars` goes back.
Nothing above the data layer is obliged to know chunks exist.

A chunk is **immutable in intent**: its arrays are marked read-only, because a
chunk is handed to several consumers - the profiler, the quality rules, the
writer - and one of them mutating it in place would corrupt the others in a way
that is essentially undiagnosable.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final

import numpy as np

from aqrp.core.errors import DataIntegrityError, ValidationError

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from numpy.typing import NDArray

    from aqrp.domain.market_data import Bar

__all__ = ["BarChunk", "ChunkBuilder", "concatenate", "empty_chunk"]

#: The dtype timestamps are held in. Nanosecond resolution because that is what
#: NumPy and Arrow both use natively, so a Parquet round trip is a view rather
#: than a conversion. It reaches to the year 2262, which outlasts any dataset.
TIMESTAMP_DTYPE: Final[str] = "datetime64[ns]"

#: The dtype prices and volumes are held in. `float64` rather than `float32`:
#: an FX price of 1.08456 needs six significant figures and a `float32` has
#: seven, so a cumulative sum over a million bars loses digits that matter.
PRICE_DTYPE: Final[str] = "float64"

#: Rows per chunk by default. Large enough that per-chunk overhead disappears
#: and NumPy operations stay in cache-friendly territory; small enough that one
#: chunk of six float64 columns is about 3 MB, so a dozen in flight across
#: parallel workers is still comfortable.
DEFAULT_CHUNK_ROWS: Final[int] = 65_536

_COLUMN_NAMES: Final[tuple[str, ...]] = ("timestamp", "open", "high", "low", "close", "volume")

#: A chunk of fewer rows than this is trivially ordered, so the comparison
#: is skipped rather than run against an empty slice.
_ORDERING_MINIMUM: Final[int] = 2


@dataclass(frozen=True, slots=True, eq=False)
class BarChunk:
    """A block of bars held as columns.

    Attributes:
        timestamps: Bar opening times, UTC, as ``datetime64[ns]``.
        open: Opening prices.
        high: High prices.
        low: Low prices.
        close: Closing prices.
        volume: Traded volumes.

    Example:
        >>> import numpy as np
        >>> chunk = BarChunk(
        ...     timestamps=np.array(
        ...         ["2026-08-03T00:00", "2026-08-03T01:00"], dtype="datetime64[ns]"
        ...     ),
        ...     open=np.array([1.0, 1.1]),
        ...     high=np.array([1.2, 1.3]),
        ...     low=np.array([0.9, 1.0]),
        ...     close=np.array([1.1, 1.2]),
        ...     volume=np.array([100.0, 200.0]),
        ... )
        >>> len(chunk)
        2
        >>> chunk.is_sorted
        True
        >>> round(chunk.nbytes / 1024, 1) > 0
        True
    """

    timestamps: NDArray[np.datetime64]
    open: NDArray[np.float64]
    high: NDArray[np.float64]
    low: NDArray[np.float64]
    close: NDArray[np.float64]
    volume: NDArray[np.float64]

    def __post_init__(self) -> None:
        """Validate shape and freeze the arrays.

        Raises:
            ValidationError: If the columns are not all the same length, or if
                a column has the wrong dtype. A ragged chunk would misalign
                every bar after the shortest column, which is silent.

        The arrays are marked read-only here rather than copied: a chunk is
        handed to the profiler, the quality rules and the writer, and one of
        them mutating it in place would corrupt the others invisibly. Marking
        is free; copying six arrays per chunk would double the loader's memory
        traffic.
        """
        lengths = {len(column) for column in self.columns()}
        if len(lengths) > 1:
            message = "bar chunk columns have different lengths"
            raise ValidationError(
                message,
                context={
                    name: len(column)
                    for name, column in zip(_COLUMN_NAMES, self.columns(), strict=True)
                },
            )

        if self.timestamps.dtype != np.dtype(TIMESTAMP_DTYPE):
            message = "chunk timestamps must be datetime64[ns]"
            raise ValidationError(message, context={"dtype": str(self.timestamps.dtype)})

        for name, column in zip(_COLUMN_NAMES[1:], self.price_columns(), strict=True):
            if column.dtype != np.dtype(PRICE_DTYPE):
                message = "chunk price columns must be float64"
                raise ValidationError(message, context={"column": name, "dtype": str(column.dtype)})

        for column in self.columns():
            column.flags.writeable = False

    # -- shape -----------------------------------------------------------------

    def __len__(self) -> int:
        """Return the number of bars."""
        return int(self.timestamps.shape[0])

    def __bool__(self) -> bool:
        """Return whether the chunk holds any bars."""
        return len(self) > 0

    def __eq__(self, other: object) -> bool:
        """Return whether two chunks hold identical bars.

        Args:
            other: The chunk to compare against.

        Returns:
            ``True`` when every column matches element for element.

        Written out rather than left to the dataclass. The generated ``__eq__``
        compares fields with ``==``, which on a NumPy array returns an *array*
        and then raises "truth value is ambiguous" - so every comparison of two
        chunks would fail with an error about booleans rather than answering
        the question.
        """
        if not isinstance(other, BarChunk):
            return NotImplemented
        if len(self) != len(other):
            return False
        return all(
            bool(np.array_equal(mine, theirs))
            for mine, theirs in zip(self.columns(), other.columns(), strict=True)
        )

    def __hash__(self) -> int:
        """Return a hash over the chunk's shape and span.

        Returns:
            A value consistent with :meth:`__eq__` in the direction that
            matters: equal chunks hash equally. Deliberately coarse - hashing
            every element of a hundred-million-row chunk to put it in a set is
            not an operation this type should make easy.
        """
        return hash((len(self), self.start, self.end))

    def columns(self) -> tuple[NDArray[Any], ...]:
        """Return every column in canonical order.

        Returns:
            Timestamps followed by the five numeric columns.
        """
        return (self.timestamps, self.open, self.high, self.low, self.close, self.volume)

    def price_columns(self) -> tuple[NDArray[np.float64], ...]:
        """Return the numeric columns only.

        Returns:
            Open, high, low, close and volume.
        """
        return (self.open, self.high, self.low, self.close, self.volume)

    @property
    def nbytes(self) -> int:
        """Return the memory the chunk's arrays occupy, in bytes.

        Returns:
            The total. Reported by the loader so that "how much will this
            load cost?" is answered from measurement rather than arithmetic.
        """
        return sum(int(column.nbytes) for column in self.columns())

    @property
    def start(self) -> datetime | None:
        """Return the first bar's timestamp as an aware UTC datetime, or ``None``."""
        return None if not len(self) else _to_datetime(self.timestamps[0])

    @property
    def end(self) -> datetime | None:
        """Return the last bar's timestamp as an aware UTC datetime, or ``None``."""
        return None if not len(self) else _to_datetime(self.timestamps[-1])

    @property
    def is_sorted(self) -> bool:
        """Return whether timestamps are non-decreasing.

        Returns:
            ``True`` for an empty or single-bar chunk. Non-*decreasing* rather
            than strictly increasing, because duplicates are a finding for the
            quality engine to report, not a reason for this predicate to lie.
        """
        return len(self) < _ORDERING_MINIMUM or bool(
            np.all(self.timestamps[1:] >= self.timestamps[:-1])
        )

    @property
    def is_strictly_sorted(self) -> bool:
        """Return whether timestamps strictly increase - sorted with no duplicates."""
        return len(self) < _ORDERING_MINIMUM or bool(
            np.all(self.timestamps[1:] > self.timestamps[:-1])
        )

    # -- transformation --------------------------------------------------------

    def slice(self, start: int, stop: int | None = None) -> BarChunk:
        """Return a sub-chunk by row position.

        Args:
            start: Inclusive first row.
            stop: Exclusive last row, or ``None`` for the end.

        Returns:
            A new chunk. NumPy slicing produces **views**, so this costs no
            memory - which is what makes splitting a chunk for parallel work
            free.
        """
        return BarChunk(
            timestamps=self.timestamps[start:stop],
            open=self.open[start:stop],
            high=self.high[start:stop],
            low=self.low[start:stop],
            close=self.close[start:stop],
            volume=self.volume[start:stop],
        )

    def take(self, indices: NDArray[np.intp]) -> BarChunk:
        """Return the rows at the given positions.

        Args:
            indices: Row positions, in the order wanted.

        Returns:
            A new chunk. Unlike :meth:`slice` this copies, because fancy
            indexing must - which is why deduplication and sorting are done
            once, at the boundary, rather than per rule.
        """
        return BarChunk(
            timestamps=self.timestamps[indices],
            open=self.open[indices],
            high=self.high[indices],
            low=self.low[indices],
            close=self.close[indices],
            volume=self.volume[indices],
        )

    def mask(self, keep: NDArray[np.bool_]) -> BarChunk:
        """Return the rows a boolean mask selects.

        Args:
            keep: One boolean per row; ``True`` keeps the row.

        Returns:
            A new chunk.

        Raises:
            ValidationError: If the mask length does not match the chunk.
        """
        if len(keep) != len(self):
            message = "mask length does not match the chunk"
            raise ValidationError(message, context={"mask": len(keep), "chunk": len(self)})
        return self.take(np.flatnonzero(keep))

    def sorted_by_time(self) -> BarChunk:
        """Return the chunk ordered by timestamp.

        Returns:
            This chunk when already sorted - the common case, and returning
            ``self`` avoids a copy of every column. Otherwise a stably sorted
            copy: stable so that two bars sharing a timestamp keep their file
            order, which is what makes "keep the first occurrence"
            deduplication reproducible.
        """
        if self.is_sorted:
            return self
        return self.take(np.argsort(self.timestamps, kind="stable"))

    def to_bars(self) -> list[Bar]:
        """Materialise the chunk as domain objects.

        Returns:
            One :class:`~aqrp.domain.market_data.Bar` per row.

        Raises:
            DataIntegrityError: If a row violates the bar invariants.

        Expensive by construction - roughly 25 GB for a hundred million rows.
        Call it at a boundary where objects are genuinely needed, never inside
        a loop over a whole dataset.
        """
        from aqrp.domain.market_data import Bar  # noqa: PLC0415 - domain import at the boundary

        return [
            Bar(
                timestamp=_to_datetime(self.timestamps[index]),
                open=float(self.open[index]),
                high=float(self.high[index]),
                low=float(self.low[index]),
                close=float(self.close[index]),
                volume=float(self.volume[index]),
            )
            for index in range(len(self))
        ]

    def to_arrays(self) -> dict[str, NDArray[Any]]:
        """Return the columns as a mapping.

        Returns:
            Column name to array, for handing to Arrow or pandas without a
            copy.
        """
        return dict(zip(_COLUMN_NAMES, self.columns(), strict=True))

    def describe(self) -> dict[str, Any]:
        """Return a summary of the chunk.

        Returns:
            Row count, time span and memory footprint.
        """
        return {
            "rows": len(self),
            "start": self.start.isoformat() if self.start else None,
            "end": self.end.isoformat() if self.end else None,
            "bytes": self.nbytes,
            "sorted": self.is_sorted,
        }

    # -- construction ----------------------------------------------------------

    @classmethod
    def from_arrays(
        cls,
        timestamps: Sequence[Any] | NDArray[Any],
        open_: Sequence[float] | NDArray[Any],
        high: Sequence[float] | NDArray[Any],
        low: Sequence[float] | NDArray[Any],
        close: Sequence[float] | NDArray[Any],
        volume: Sequence[float] | NDArray[Any] | None = None,
    ) -> BarChunk:
        """Build a chunk from any array-likes, coercing dtypes.

        Args:
            timestamps: Datetimes, ``datetime64`` values or epoch nanoseconds.
            open_: Opening prices.
            high: High prices.
            low: Low prices.
            close: Closing prices.
            volume: Volumes; zeros when omitted, matching
                :class:`~aqrp.domain.market_data.Bar`'s default for a venue
                that reports none.

        Returns:
            The chunk.

        Raises:
            ValidationError: If the columns cannot be coerced or disagree in
                length.
        """
        stamps = _coerce_timestamps(timestamps)
        prices = [_coerce_prices(column) for column in (open_, high, low, close)]
        volumes = (
            np.zeros(len(stamps), dtype=PRICE_DTYPE) if volume is None else _coerce_prices(volume)
        )
        return cls(
            timestamps=stamps,
            open=prices[0],
            high=prices[1],
            low=prices[2],
            close=prices[3],
            volume=volumes,
        )

    @classmethod
    def from_bars(cls, bars: Sequence[Bar]) -> BarChunk:
        """Build a chunk from domain objects.

        Args:
            bars: The bars.

        Returns:
            The chunk, empty when the sequence is.
        """
        if not bars:
            return empty_chunk()
        return cls.from_arrays(
            [bar.timestamp for bar in bars],
            [bar.open for bar in bars],
            [bar.high for bar in bars],
            [bar.low for bar in bars],
            [bar.close for bar in bars],
            [bar.volume for bar in bars],
        )


class ChunkBuilder:
    """Accumulates rows and emits fixed-size chunks.

    The bridge between a row-at-a-time reader and a column-at-a-time consumer.
    Rows are appended to Python lists - cheap and amortised - and converted to
    arrays once per chunk, so the per-row cost is a list append rather than an
    array resize.

    Args:
        rows_per_chunk: How many rows to accumulate before a chunk is ready.

    Example:
        >>> from datetime import UTC, datetime
        >>> builder = ChunkBuilder(rows_per_chunk=2)
        >>> for i in range(3):
        ...     builder.append(datetime(2026, 8, 3, i, tzinfo=UTC), 1.0, 1.2, 0.9, 1.1, 10.0)
        >>> chunk = builder.take()
        >>> len(chunk)
        2
        >>> len(builder.flush())
        1
    """

    __slots__ = ("_close", "_high", "_low", "_open", "_rows_per_chunk", "_stamps", "_volume")

    def __init__(self, rows_per_chunk: int = DEFAULT_CHUNK_ROWS) -> None:
        """Initialise an empty builder.

        Raises:
            ValidationError: If the chunk size is not positive.
        """
        if rows_per_chunk < 1:
            message = "rows per chunk must be positive"
            raise ValidationError(message, context={"rows_per_chunk": rows_per_chunk})
        self._rows_per_chunk = rows_per_chunk
        self._stamps: list[Any] = []
        self._open: list[float] = []
        self._high: list[float] = []
        self._low: list[float] = []
        self._close: list[float] = []
        self._volume: list[float] = []

    def __len__(self) -> int:
        """Return how many rows are buffered."""
        return len(self._stamps)

    @property
    def is_full(self) -> bool:
        """Return whether a full chunk is ready to take."""
        return len(self._stamps) >= self._rows_per_chunk

    def append(
        self,
        timestamp: Any,
        open_: float,
        high: float,
        low: float,
        close: float,
        volume: float = 0.0,
    ) -> None:
        """Buffer one row.

        Args:
            timestamp: Bar opening time.
            open_: Opening price.
            high: High price.
            low: Low price.
            close: Closing price.
            volume: Traded volume.

        No validation here: this is the hot path, called once per row for a
        hundred million rows. Row-level checks happen in the decoder, which
        already has the raw text and can name the column that was wrong.
        """
        self._stamps.append(timestamp)
        self._open.append(open_)
        self._high.append(high)
        self._low.append(low)
        self._close.append(close)
        self._volume.append(volume)

    def take(self) -> BarChunk:
        """Emit a full chunk and retain the remainder.

        Returns:
            A chunk of exactly ``rows_per_chunk`` rows.

        Raises:
            ValidationError: If a full chunk is not yet available. Callers
                check :attr:`is_full` first; raising rather than emitting a
                short chunk keeps chunk sizes predictable for consumers that
                pre-allocate.
        """
        if not self.is_full:
            message = "chunk is not full"
            raise ValidationError(
                message, context={"buffered": len(self._stamps), "required": self._rows_per_chunk}
            )
        size = self._rows_per_chunk
        chunk = BarChunk.from_arrays(
            self._stamps[:size],
            self._open[:size],
            self._high[:size],
            self._low[:size],
            self._close[:size],
            self._volume[:size],
        )
        del self._stamps[:size]
        del self._open[:size]
        del self._high[:size]
        del self._low[:size]
        del self._close[:size]
        del self._volume[:size]
        return chunk

    def flush(self) -> BarChunk:
        """Emit everything buffered, however short.

        Returns:
            A chunk of the remaining rows, empty when there are none. Called
            once at the end of a source, where a short final chunk is correct.
        """
        chunk = BarChunk.from_arrays(
            self._stamps, self._open, self._high, self._low, self._close, self._volume
        )
        self._stamps.clear()
        self._open.clear()
        self._high.clear()
        self._low.clear()
        self._close.clear()
        self._volume.clear()
        return chunk


def empty_chunk() -> BarChunk:
    """Return a chunk with no rows.

    Returns:
        An empty chunk with correct dtypes, so a consumer never has to special-
        case ``None``.
    """
    return BarChunk(
        timestamps=np.array([], dtype=TIMESTAMP_DTYPE),
        open=np.array([], dtype=PRICE_DTYPE),
        high=np.array([], dtype=PRICE_DTYPE),
        low=np.array([], dtype=PRICE_DTYPE),
        close=np.array([], dtype=PRICE_DTYPE),
        volume=np.array([], dtype=PRICE_DTYPE),
    )


def concatenate(chunks: Sequence[BarChunk]) -> BarChunk:
    """Join chunks end to end.

    Args:
        chunks: The chunks, in order.

    Returns:
        One chunk holding every row. Empty inputs are skipped, and a single
        non-empty input is returned unchanged rather than copied.

    Raises:
        DataIntegrityError: If the result would not be time-ordered. Joining
            out-of-order chunks silently would produce a series whose
            disordering is discovered much later, by a statistic that is
            quietly wrong.
    """
    populated = [chunk for chunk in chunks if len(chunk)]
    if not populated:
        return empty_chunk()
    if len(populated) == 1:
        return populated[0]

    for earlier, later in itertools.pairwise(populated):
        if earlier.timestamps[-1] > later.timestamps[0]:
            message = "chunks are not in time order"
            raise DataIntegrityError(
                message,
                context={
                    "previous_end": str(earlier.timestamps[-1]),
                    "next_start": str(later.timestamps[0]),
                },
            )

    return BarChunk(
        timestamps=np.concatenate([chunk.timestamps for chunk in populated]),
        open=np.concatenate([chunk.open for chunk in populated]),
        high=np.concatenate([chunk.high for chunk in populated]),
        low=np.concatenate([chunk.low for chunk in populated]),
        close=np.concatenate([chunk.close for chunk in populated]),
        volume=np.concatenate([chunk.volume for chunk in populated]),
    )


def iter_slices(chunk: BarChunk, size: int) -> Iterator[BarChunk]:
    """Split a chunk into fixed-size views.

    Args:
        chunk: The chunk to split.
        size: Rows per slice.

    Yields:
        Views, the last possibly short. Views rather than copies, so splitting
        a large chunk across parallel workers costs nothing.

    Raises:
        ValidationError: If the size is not positive.
    """
    if size < 1:
        message = "slice size must be positive"
        raise ValidationError(message, context={"size": size})
    for start in range(0, len(chunk), size):
        yield chunk.slice(start, start + size)


# ------------------------------------------------------------------------------
# Coercion
# ------------------------------------------------------------------------------


def _to_datetime(value: np.datetime64) -> datetime:
    """Convert a NumPy timestamp to an aware UTC datetime.

    Args:
        value: A ``datetime64[ns]`` scalar.

    Returns:
        The instant, in UTC.

    Via epoch nanoseconds rather than ``value.item()``: ``item()`` on a
    nanosecond ``datetime64`` returns an *integer*, not a datetime, which is a
    silent type change that only shows up at the call site.
    """
    nanoseconds = int(value.astype("datetime64[ns]").astype("int64"))
    return datetime.fromtimestamp(nanoseconds / 1e9, tz=UTC)


def _coerce_timestamps(values: Sequence[Any] | NDArray[Any]) -> NDArray[np.datetime64]:
    """Coerce any timestamp-like sequence to ``datetime64[ns]``.

    Args:
        values: Datetimes, ``datetime64`` values, ISO strings or epoch
            nanoseconds.

    Returns:
        The array.

    Raises:
        ValidationError: If the values cannot be interpreted as timestamps.

    Aware datetimes are converted to UTC first: ``numpy`` rejects a
    timezone-aware datetime outright, and stripping the offset without
    converting would shift every bar by the offset.
    """
    if isinstance(values, np.ndarray) and np.issubdtype(values.dtype, np.datetime64):
        return values.astype(TIMESTAMP_DTYPE, copy=False)

    prepared: list[Any] = []
    for value in values:
        if isinstance(value, datetime):
            aware = value if value.tzinfo else value.replace(tzinfo=UTC)
            prepared.append(np.datetime64(aware.astimezone(UTC).replace(tzinfo=None), "ns"))
        else:
            prepared.append(value)

    try:
        return np.array(prepared, dtype=TIMESTAMP_DTYPE)
    except (TypeError, ValueError) as error:
        message = "values cannot be interpreted as timestamps"
        raise ValidationError(
            message, context={"sample": [str(v) for v in prepared[:3]]}
        ) from error


def _coerce_prices(values: Sequence[float] | NDArray[Any]) -> NDArray[np.float64]:
    """Coerce a numeric sequence to ``float64``.

    Args:
        values: The numbers.

    Returns:
        The array.

    Raises:
        ValidationError: If the values are not numeric.
    """
    try:
        return np.asarray(values, dtype=PRICE_DTYPE)
    except (TypeError, ValueError) as error:
        message = "values cannot be interpreted as prices"
        raise ValidationError(message) from error
