"""Cursor-bounded market state: the mechanism that makes look-ahead impossible.

A backtest is a claim about what a rule would have done knowing only what was
knowable. Every convention for enforcing that - review the strategy, name the
variables carefully, remember to shift the series - is a convention, and
conventions fail silently and in the direction that makes results better.

This module makes it structural. The engine holds one :class:`ReplayCursor`. The
strategy never receives the underlying arrays; it receives views that read
*through* the cursor and refuse anything beyond it. A rule that tries to see
tomorrow does not get a plausible number, it gets a
:class:`~aqrp.engine.errors.LookaheadError` naming the bar it asked for and the
bar the loop had reached.

**Offsets are relative and non-positive.** ``view[0]`` is now, ``view[-1]`` is
the previous bar, ``view[-20]`` is twenty bars ago. There is no spelling for
"the next bar": a positive offset is not an out-of-range index, it is a
different kind of mistake, and it is reported as one.

**Nothing is copied.** A window is a NumPy view over the underlying column,
which is already read-only because :class:`~aqrp.domain.chunks.BarChunk` marks
it so. Bounding access costs an integer comparison per read, which is why the
safe path is also the fast one and no study ever has a reason to reach around
it.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import numpy as np

from aqrp.domain.enums import PriceField
from aqrp.engine.errors import LookaheadError, MarketDataError

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from numpy.typing import NDArray

    from aqrp.domain.chunks import BarChunk
    from aqrp.domain.market_data import Bar

__all__ = ["ColumnViews", "MarketView", "ReplayCursor", "SeriesView"]


class ReplayCursor:
    """The single moving reference point of a replay.

    One cursor exists per run. The engine advances it; everything else reads it.
    Concentrating "how far has the simulation got" in one mutable integer - and
    giving nothing else the ability to change it - is what allows every view to
    be a cheap, non-copying window that is nonetheless impossible to read past.

    Attributes:
        length: How many instants the replay will visit in total.

    Example:
        >>> cursor = ReplayCursor(length=3)
        >>> cursor.index
        -1
        >>> cursor.advance()
        0
        >>> cursor.advance()
        1
        >>> cursor.is_started
        True
    """

    __slots__ = ("_index", "_length")

    def __init__(self, length: int) -> None:
        """Create a cursor positioned before the first instant.

        Args:
            length: Number of instants in the replay.

        Raises:
            MarketDataError: If the length is negative.
        """
        if length < 0:
            message = "a replay cannot have a negative length"
            raise MarketDataError(message, context={"length": length})
        self._length = length
        self._index = -1

    @property
    def index(self) -> int:
        """Return the current position; ``-1`` before the first advance."""
        return self._index

    @property
    def length(self) -> int:
        """Return the total number of instants."""
        return self._length

    @property
    def is_started(self) -> bool:
        """Return whether the replay has reached its first instant."""
        return self._index >= 0

    @property
    def is_finished(self) -> bool:
        """Return whether the replay has passed its last instant."""
        return self._index >= self._length - 1

    @property
    def visited(self) -> int:
        """Return how many instants have been reached."""
        return self._index + 1

    def advance(self) -> int:
        """Move to the next instant.

        Returns:
            The new index.

        Raises:
            MarketDataError: If the replay has already finished. Advancing past
                the end would let every view read a row that does not exist,
                which NumPy would report as an ordinary ``IndexError`` from
                somewhere deep in a strategy.
        """
        if self._index + 1 >= self._length:
            message = "replay cursor advanced past the end of the series"
            raise MarketDataError(message, context={"index": self._index, "length": self._length})
        self._index += 1
        return self._index

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"ReplayCursor(index={self._index}, length={self._length})"


class SeriesView:
    """One aligned column, readable only up to the cursor.

    Wraps a price column, an indicator output or a feature column. The values
    are the whole series; the *readable* values are those at or before the
    cursor, and there is no method that returns more.

    Attributes:
        name: What this column is, used in error messages.

    Example:
        >>> cursor = ReplayCursor(length=4)
        >>> view = SeriesView("close", np.array([1.0, 2.0, 3.0, 4.0]), cursor)
        >>> _ = cursor.advance()
        >>> _ = cursor.advance()
        >>> view.value
        2.0
        >>> view[-1]
        1.0
        >>> view.window(2).tolist()
        [1.0, 2.0]
        >>> view[1]
        Traceback (most recent call last):
            ...
        aqrp.engine.errors.LookaheadError: strategy asked for a future value ...
    """

    __slots__ = ("_cursor", "_values", "name")

    def __init__(self, name: str, values: NDArray[Any], cursor: ReplayCursor) -> None:
        """Bind a column to a cursor.

        Args:
            name: The column's name.
            values: The whole series, aligned to the replay's instants.
            cursor: The cursor bounding what may be read.

        Raises:
            MarketDataError: If the column is not aligned with the replay. A
                misaligned column shifts every value a strategy reads by however
                many rows it is out, and the result is plausible.
        """
        if values.shape[0] != cursor.length:
            message = "a series view must have one value per replay instant"
            raise MarketDataError(
                message,
                context={"column": name, "values": int(values.shape[0]), "instants": cursor.length},
            )
        self.name = name
        self._values = values
        self._cursor = cursor

    def __len__(self) -> int:
        """Return how many values are readable now."""
        return self._cursor.visited

    def __getitem__(self, offset: int) -> float:
        """Return the value ``offset`` bars ago.

        Args:
            offset: Non-positive. ``0`` is the current bar, ``-1`` the previous.

        Returns:
            The value at that bar.

        Raises:
            LookaheadError: If ``offset`` is positive. This is the error the
                whole module exists to raise.
            IndexError: If the offset reaches before the start of the series.
                Raised rather than returning ``nan``, because a rule silently
                reading a fabricated value during its warm-up is exactly the
                kind of defect that produces a confident, wrong result. Ask
                :meth:`is_ready` first.
        """
        self._check(offset)
        index = self._cursor.index + offset
        if index < 0:
            message = (
                f"{self.name}[{offset}] reaches before the start of the series; "
                f"only {self._cursor.visited} value(s) exist so far"
            )
            raise IndexError(message)
        return float(self._values[index])

    @property
    def value(self) -> float:
        """Return the value at the current bar.

        Raises:
            LookaheadError: If the replay has not started.
        """
        self._check(0)
        return float(self._values[self._cursor.index])

    @property
    def is_finite(self) -> bool:
        """Return whether the current value is a usable number.

        ``False`` during an indicator's warm-up, where the value is ``nan``. A
        strategy that acts on a ``nan`` produces orders whose size is ``nan``,
        which every downstream check then has to defend against.
        """
        try:
            return bool(np.isfinite(self.value))
        except LookaheadError:
            return False

    def is_ready(self, bars: int = 1) -> bool:
        """Return whether at least ``bars`` values are readable.

        Args:
            bars: How much history the caller needs.

        Returns:
            Whether :meth:`window` would succeed for that length.
        """
        return self._cursor.visited >= bars

    def window(self, bars: int) -> NDArray[Any]:
        """Return the last ``bars`` values, ending at the current one.

        Args:
            bars: Window length, at least one.

        Returns:
            A read-only NumPy view - not a copy, so a rolling computation over a
            long window costs nothing to obtain.

        Raises:
            LookaheadError: If the replay has not started.
            IndexError: If fewer than ``bars`` values exist yet.
            ValueError: If ``bars`` is not positive.
        """
        if bars < 1:
            message = f"window length must be positive, got {bars}"
            raise ValueError(message)
        self._check(0)
        if not self.is_ready(bars):
            message = (
                f"{self.name}.window({bars}) needs {bars} bars; "
                f"{self._cursor.visited} have been replayed"
            )
            raise IndexError(message)
        stop = self._cursor.index + 1
        return self._values[stop - bars : stop]

    def history(self) -> NDArray[Any]:
        """Return every value up to and including the current one.

        Returns:
            A read-only NumPy view over the visited prefix. Empty before the
            replay starts, which is the honest answer rather than an error -
            "nothing has happened yet" is a legitimate state to observe.
        """
        return self._values[: self._cursor.visited]

    def _check(self, offset: int) -> None:
        """Refuse a read the cursor has not reached.

        Args:
            offset: The requested offset.

        Raises:
            LookaheadError: If the offset is positive, or the replay has not
                started.
        """
        if offset > 0:
            message = (
                f"strategy asked for a future value of {self.name}: offset {offset:+d} "
                "is beyond the current bar. Offsets are relative and non-positive; "
                "there is no spelling for the next bar because it has not happened."
            )
            raise LookaheadError(
                message,
                context={"column": self.name, "offset": offset, "index": self._cursor.index},
            )
        if not self._cursor.is_started:
            message = f"{self.name} was read before the replay reached its first bar"
            raise LookaheadError(message, context={"column": self.name})

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"SeriesView(name={self.name!r}, readable={len(self)}/{self._cursor.length})"


class MarketView:
    """One instrument's bars, readable only up to the cursor.

    This is what a strategy sees of the market. It exposes the five price
    columns as :class:`SeriesView` objects and the current bar as a domain
    :class:`~aqrp.domain.market_data.Bar`, and it deliberately exposes *no way*
    to reach the underlying chunk. A strategy that has a `MarketView` cannot
    obtain the future by any sequence of calls on it.

    Attributes:
        symbol: The instrument.
        open: Opening prices.
        high: High prices.
        low: Low prices.
        close: Closing prices.
        volume: Traded volumes.

    Example:
        >>> from aqrp.domain.chunks import BarChunk
        >>> chunk = BarChunk.from_arrays(
        ...     ["2026-01-01", "2026-01-02", "2026-01-03"],
        ...     [1.0, 2.0, 3.0],
        ...     [1.5, 2.5, 3.5],
        ...     [0.5, 1.5, 2.5],
        ...     [1.2, 2.2, 3.2],
        ...     [10.0, 20.0, 30.0],
        ... )
        >>> cursor = ReplayCursor(length=3)
        >>> view = MarketView("EURUSD", chunk, cursor)
        >>> _ = cursor.advance()
        >>> view.close.value
        1.2
        >>> view.has_bar
        True
        >>> _ = cursor.advance()
        >>> view.close.value
        2.2
        >>> view.bar().high
        2.5
    """

    __slots__ = (
        "_alive",
        "_close",
        "_cursor",
        "_high",
        "_low",
        "_open",
        "_timestamps",
        "_volume",
        "close",
        "high",
        "low",
        "open",
        "symbol",
        "volume",
    )

    def __init__(
        self,
        symbol: str,
        chunk: BarChunk,
        cursor: ReplayCursor,
        *,
        alive: NDArray[np.bool_] | None = None,
    ) -> None:
        """Bind one instrument's bars to the replay cursor.

        Args:
            symbol: The instrument's symbol.
            chunk: Its bars, already aligned to the replay's instants - one row
                per instant, with the rows for instants this symbol did not
                trade carrying the last known values.
            cursor: The cursor bounding what may be read.
            alive: Per-instant flag saying whether this symbol actually printed
                a bar at that instant. ``None`` means every instant is real,
                which is the single-symbol case.

        Raises:
            MarketDataError: If the chunk is not aligned with the replay.
        """
        if len(chunk) != cursor.length:
            message = "a market view must have one bar per replay instant"
            raise MarketDataError(
                message,
                context={"symbol": symbol, "bars": len(chunk), "instants": cursor.length},
            )
        self.symbol = symbol
        self._cursor = cursor
        self._timestamps = chunk.timestamps
        self._open = chunk.open
        self._high = chunk.high
        self._low = chunk.low
        self._close = chunk.close
        self._volume = chunk.volume
        self._alive = np.ones(cursor.length, dtype=np.bool_) if alive is None else alive
        self.open = SeriesView(f"{symbol}.open", chunk.open, cursor)
        self.high = SeriesView(f"{symbol}.high", chunk.high, cursor)
        self.low = SeriesView(f"{symbol}.low", chunk.low, cursor)
        self.close = SeriesView(f"{symbol}.close", chunk.close, cursor)
        self.volume = SeriesView(f"{symbol}.volume", chunk.volume, cursor)

    def __len__(self) -> int:
        """Return how many bars are readable now."""
        return self._cursor.visited

    @property
    def index(self) -> int:
        """Return the current replay index."""
        return self._cursor.index

    @property
    def has_bar(self) -> bool:
        """Return whether this instrument printed a bar at the current instant.

        ``False`` for a symbol that was not trading while another one was - a
        holiday on one venue, a different session. The engine will not fill an
        order against a bar that did not happen, and a strategy should not read
        one as if it had.
        """
        if not self._cursor.is_started:
            return False
        return bool(self._alive[self._cursor.index])

    @property
    def timestamp(self) -> datetime:
        """Return the current bar's opening instant, UTC.

        Raises:
            LookaheadError: If the replay has not started.
        """
        if not self._cursor.is_started:
            message = f"{self.symbol} timestamp read before the replay reached its first bar"
            raise LookaheadError(message, context={"symbol": self.symbol})
        return _to_datetime(self._timestamps[self._cursor.index])

    def price(self, field: PriceField) -> float:
        """Return one of the current bar's prices.

        Args:
            field: Which price to read.

        Returns:
            The price, with the derived fields computed from the current bar
            only.

        Raises:
            LookaheadError: If the replay has not started.
        """
        index = self._require_started()
        return _price_at(
            field,
            float(self._open[index]),
            float(self._high[index]),
            float(self._low[index]),
            float(self._close[index]),
        )

    def bar(self) -> Bar:
        """Return the current bar as a validated domain object.

        Returns:
            The bar. Constructing one allocates and validates, so this is for
            the boundary where a domain object is genuinely wanted - a signal's
            reference price, a report - and not for a rolling computation, which
            should read the column views instead.

        Raises:
            LookaheadError: If the replay has not started.
        """
        from aqrp.domain.market_data import Bar  # noqa: PLC0415 - domain import at the boundary

        index = self._require_started()
        return Bar(
            timestamp=_to_datetime(self._timestamps[index]),
            open=float(self._open[index]),
            high=float(self._high[index]),
            low=float(self._low[index]),
            close=float(self._close[index]),
            volume=float(self._volume[index]),
        )

    def _require_started(self) -> int:
        """Return the current index, refusing to answer before the first bar.

        Returns:
            The cursor's index.

        Raises:
            LookaheadError: If the replay has not started.
        """
        if not self._cursor.is_started:
            message = f"{self.symbol} was read before the replay reached its first bar"
            raise LookaheadError(message, context={"symbol": self.symbol})
        return self._cursor.index

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"MarketView(symbol={self.symbol!r}, readable={len(self)}/{self._cursor.length})"


class ColumnViews:
    """A named collection of :class:`SeriesView` columns.

    What a strategy reads its indicators and features through. Deliberately a
    mapping rather than attribute access: an indicator is named
    ``rsi`` or ``macd.histogram``, and a missing one must be a clear error
    rather than an ``AttributeError`` on a typo.

    Example:
        >>> cursor = ReplayCursor(length=2)
        >>> views = ColumnViews({"rsi": SeriesView("rsi", np.array([30.0, 70.0]), cursor)})
        >>> _ = cursor.advance()
        >>> views["rsi"].value
        30.0
        >>> "macd" in views
        False
    """

    __slots__ = ("_columns",)

    def __init__(self, columns: Mapping[str, SeriesView]) -> None:
        """Hold the columns.

        Args:
            columns: Views keyed by name.
        """
        self._columns = dict(columns)

    def __getitem__(self, name: str) -> SeriesView:
        """Return one column's view.

        Args:
            name: The column's name.

        Returns:
            The view.

        Raises:
            KeyError: If no such column was computed, listing what was - a
                strategy asking for a column nobody built is a specification
                error and must not silently read zeros.
        """
        try:
            return self._columns[name]
        except KeyError:
            available = ", ".join(sorted(self._columns)) or "none"
            message = f"no column named {name!r}; available: {available}"
            raise KeyError(message) from None

    def __contains__(self, name: object) -> bool:
        """Return whether a column was computed."""
        return name in self._columns

    def __iter__(self) -> Iterator[str]:
        """Iterate the column names in sorted order."""
        return iter(sorted(self._columns))

    def __len__(self) -> int:
        """Return how many columns there are."""
        return len(self._columns)

    def names(self) -> tuple[str, ...]:
        """Return every column name, sorted."""
        return tuple(sorted(self._columns))

    def value(self, name: str) -> float:
        """Return one column's current value.

        Args:
            name: The column's name.

        Returns:
            The value at the current bar.
        """
        return float(self[name].value)

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"ColumnViews({len(self._columns)} columns)"


def _to_datetime(value: np.datetime64) -> datetime:
    """Convert a NumPy timestamp to an aware UTC datetime.

    Args:
        value: A ``datetime64[ns]`` scalar.

    Returns:
        The same instant as an aware ``datetime``.

    Via epoch nanoseconds rather than ``item()``, for the reason given in
    :mod:`aqrp.domain.chunks`: ``item()`` on a nanosecond ``datetime64`` returns
    an integer.
    """
    nanoseconds = int(value.astype("datetime64[ns]").astype("int64"))
    return datetime.fromtimestamp(nanoseconds / 1e9, tz=UTC)


def _price_at(  # noqa: PLR0911 - one arm per closed enum member
    field: PriceField,
    open_: float,
    high: float,
    low: float,
    close: float,
) -> float:
    """Return one of a bar's prices.

    Mirrors :meth:`aqrp.domain.market_data.Bar.price` without constructing a
    ``Bar``, because the engine reads a price on every bar of every run and
    allocating a validated domain object to do so costs more than the whole
    rest of the loop.

    Args:
        field: Which price.
        open_: Opening price.
        high: High price.
        low: Low price.
        close: Closing price.

    Returns:
        The requested price.
    """
    if field is PriceField.OPEN:
        return open_
    if field is PriceField.HIGH:
        return high
    if field is PriceField.LOW:
        return low
    if field is PriceField.TYPICAL:
        return (high + low + close) / 3.0
    if field is PriceField.MEDIAN:
        return (high + low) / 2.0
    if field is PriceField.WEIGHTED:
        return (high + low + 2.0 * close) / 4.0
    # CLOSE, and the exhaustive fallback: a member added to the enum without a
    # branch here reads the close rather than raising mid-replay.
    return close
