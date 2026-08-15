"""What a feature computes from.

Everything a feature function is allowed to read, in one frozen value. The list
is deliberately short, because every entry is something a feature can depend on
and therefore something a cache key has to cover:

* the **bars** - the six OHLCV columns;
* **auxiliary columns** a vendor supplied alongside them - spread, tick volume,
  open interest, a settlement price;
* **reference series** - other instruments, for cross-correlation and relative
  strength;
* the **session engine** and **timezone**, for the session and time families;
* **multi-timeframe views** - the same instrument at coarser resolutions,
  aligned back onto the base series without look-ahead.

**The alignment of a coarser timeframe is the subtle part.** A daily bar is not
known until the day closes, so a one-minute bar at 10:00 may only see the
*previous* completed daily bar. :meth:`FeatureContext.higher` enforces that with
a right-open ``searchsorted`` against the coarse series' own close times, which
is why multi-timeframe features here do not leak and the obvious implementation
- forward-filling on the coarse bar's opening stamp - does.

**Nothing here reaches for data.** A context is assembled by the caller from
whatever it already loaded; there is no loader, no store and no I/O. A feature
that could fetch would be a feature whose result depended on what a cache
happened to hold, which is the opposite of reproducible.

**A context is fingerprinted by shape and span, not by content.** Digesting a
hundred million floats to answer "is this the same input?" would make every
cache lookup cost a full pass over the data. The digest covers the row count,
the first and last instants, the auxiliary column names and the reference
symbols; a caller who needs certainty rather than speed passes an explicit
``identity``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import numpy as np

from aqrp.core.errors import NotFoundError, ValidationError
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping

    from numpy.typing import NDArray

    from aqrp.domain.chunks import BarChunk
    from aqrp.sessions.engine import SessionEngine

__all__ = ["FeatureContext", "TimeframeView"]


@dataclass(frozen=True, slots=True)
class TimeframeView:
    """A coarser view of the same instrument, and when each of its bars closed.

    Attributes:
        timeframe: The canonical timeframe name, such as ``1h``.
        chunk: The coarse bars.
        closes: The instant each coarse bar became *knowable* - its opening
            stamp plus its duration. Supplied rather than derived because only
            the resampler knows how long a bar actually was: a session-anchored
            daily bar is nine hours on a half day and a New York day is
            twenty-five hours on the autumn fall-back.

    Example:
        >>> import numpy as np
        >>> from aqrp.domain.chunks import BarChunk
        >>> stamps = np.array(["2026-01-01T00:00", "2026-01-01T01:00"], dtype="datetime64[ns]")
        >>> closes = stamps + np.timedelta64(1, "h")
        >>> view = TimeframeView(
        ...     timeframe="1h",
        ...     chunk=BarChunk.from_arrays(
        ...         stamps, [1.0, 2.0], [1.0, 2.0], [1.0, 2.0], [1.0, 2.0], [1.0, 1.0]
        ...     ),
        ...     closes=closes,
        ... )
        >>> len(view)
        2
    """

    timeframe: str
    chunk: BarChunk
    closes: NDArray[np.datetime64]

    def __post_init__(self) -> None:
        """Validate the view.

        Raises:
            ValidationError: If the close instants do not match the bars, or if
                a close does not follow its own bar's open. A close before its
                open would make the alignment read a bar before it existed,
                which is look-ahead introduced by the very mechanism that exists
                to prevent it.
        """
        if self.closes.shape[0] != len(self.chunk):
            message = "a timeframe view needs one close instant per bar"
            raise ValidationError(
                message,
                context={
                    "timeframe": self.timeframe,
                    "bars": len(self.chunk),
                    "closes": int(self.closes.shape[0]),
                },
            )
        if len(self.chunk) and bool(np.any(self.closes <= self.chunk.timestamps)):
            message = "a coarse bar's close must follow its open"
            raise ValidationError(message, context={"timeframe": self.timeframe})

    def __len__(self) -> int:
        """Return how many coarse bars the view holds."""
        return len(self.chunk)

    def align_to(self, timestamps: NDArray[np.datetime64]) -> NDArray[np.intp]:
        """Return, for each base bar, the row of the last *completed* coarse bar.

        Args:
            timestamps: The base series' opening instants.

        Returns:
            One row index per base bar, ``-1`` where no coarse bar had closed
            yet.

        The whole point of the class. ``searchsorted`` on the coarse *closes*
        with ``side="right"`` gives the number of coarse bars that had finished
        at or before each base instant; one less than that is the last one whose
        values were knowable. Aligning on the coarse bar's *opening* stamp
        instead - the obvious implementation - hands a 10:00 bar the daily bar
        that will not close until 22:00, which is a full day of look-ahead in
        every multi-timeframe feature built on it.
        """
        return np.searchsorted(self.closes, timestamps, side="right").astype(np.intp) - 1

    def project(
        self, values: NDArray[np.float64], timestamps: NDArray[np.datetime64]
    ) -> NDArray[np.float64]:
        """Spread a coarse column onto the base series without look-ahead.

        Args:
            values: One value per coarse bar.
            timestamps: The base series' opening instants.

        Returns:
            One value per base bar, ``nan`` until the first coarse bar closes.

        Raises:
            ValidationError: If the column does not match the view's bars.
        """
        if values.shape[0] != len(self.chunk):
            message = "a coarse column must have one value per coarse bar"
            raise ValidationError(
                message,
                context={"timeframe": self.timeframe, "bars": len(self.chunk)},
            )
        rows = self.align_to(timestamps)
        result = np.full(timestamps.shape[0], np.nan, dtype=np.float64)
        known = rows >= 0
        if np.any(known):
            result[known] = values[rows[known]]
        return result


@dataclass(frozen=True, slots=True)
class FeatureContext:
    """Everything a feature function may read.

    Attributes:
        chunk: The bars the features describe.
        columns: Auxiliary vendor columns, aligned to the bars.
        references: Other instruments' bars, keyed by symbol, aligned to the
            same instants.
        higher_timeframes: Coarser views of the same instrument, keyed by
            timeframe name.
        timezone: The zone the time and session families reckon local dates in.
        engine: The session engine, for the session family. ``None`` disables
            those features rather than making them wrong.
        identity: An explicit content digest of the input, overriding the
            derived one. A caller that knows two contexts are the same passes
            it; a caller that does not gets the shape-and-span digest.

    Example:
        >>> import numpy as np
        >>> from aqrp.domain.chunks import BarChunk
        >>> stamps = np.array(["2026-01-01", "2026-01-02"], dtype="datetime64[ns]")
        >>> chunk = BarChunk.from_arrays(
        ...     stamps, [1.0, 2.0], [1.5, 2.5], [0.5, 1.5], [1.2, 2.2], [10.0, 20.0]
        ... )
        >>> context = FeatureContext(chunk=chunk)
        >>> len(context)
        2
        >>> context.typical_price().round(4).tolist()
        [1.0667, 2.0667]
    """

    chunk: BarChunk
    columns: Mapping[str, NDArray[np.float64]] = field(default_factory=dict)
    references: Mapping[str, BarChunk] = field(default_factory=dict)
    higher_timeframes: Mapping[str, TimeframeView] = field(default_factory=dict)
    timezone: str = "UTC"
    engine: SessionEngine | None = None
    identity: str = ""

    def __post_init__(self) -> None:
        """Validate the context.

        Raises:
            ValidationError: If an auxiliary column or a reference series does
                not have one value per bar, or if the bars are not time-ordered.
                A misaligned auxiliary column shifts every feature built on it
                by however many rows it is out, and the result is plausible.
        """
        rows = len(self.chunk)
        for name, values in self.columns.items():
            if values.shape[0] != rows:
                message = "an auxiliary column must have one value per bar"
                raise ValidationError(
                    message,
                    context={"column": name, "bars": rows, "length": int(values.shape[0])},
                )
        for symbol, reference in self.references.items():
            if len(reference) != rows:
                message = "a reference series must be aligned to the base series"
                raise ValidationError(
                    message,
                    context={"symbol": symbol, "bars": rows, "length": len(reference)},
                )
        if not self.chunk.is_sorted:
            message = "feature computation needs a time-ordered series"
            raise ValidationError(message, context={"bars": rows})

    def __len__(self) -> int:
        """Return how many bars the context holds."""
        return len(self.chunk)

    @property
    def timestamps(self) -> NDArray[np.datetime64]:
        """Return the bars' opening instants."""
        return self.chunk.timestamps

    def column(self, name: str) -> NDArray[np.float64]:
        """Return one auxiliary column.

        Args:
            name: The column name.

        Returns:
            The values.

        Raises:
            NotFoundError: If the context does not carry it. A feature declaring
                the column in its ``requires`` is checked at pipeline
                construction, so reaching this error means a feature read a
                column it did not declare.
        """
        found = self.columns.get(name)
        if found is None:
            message = "the context carries no such auxiliary column"
            raise NotFoundError(
                message, context={"column": name, "available": sorted(self.columns)}
            )
        return found

    def reference(self, symbol: str) -> BarChunk:
        """Return one reference series.

        Args:
            symbol: The instrument.

        Returns:
            Its bars, aligned to the base series.

        Raises:
            NotFoundError: If the context does not carry it.
        """
        found = self.references.get(symbol)
        if found is None:
            message = "the context carries no such reference series"
            raise NotFoundError(
                message, context={"symbol": symbol, "available": sorted(self.references)}
            )
        return found

    def higher(self, timeframe: str) -> TimeframeView:
        """Return one coarser view of the same instrument.

        Args:
            timeframe: The canonical timeframe name.

        Returns:
            The view.

        Raises:
            NotFoundError: If the context does not carry it.
        """
        found = self.higher_timeframes.get(timeframe)
        if found is None:
            message = "the context carries no view at this timeframe"
            raise NotFoundError(
                message,
                context={"timeframe": timeframe, "available": sorted(self.higher_timeframes)},
            )
        return found

    def typical_price(self) -> NDArray[np.float64]:
        """Return the average of high, low and close.

        Returns:
            One value per bar. Here rather than in the price family because
            three other families need it and computing it four times over ten
            million bars is three passes nobody asked for.
        """
        return (self.chunk.high + self.chunk.low + self.chunk.close) / 3.0

    def true_range(self) -> NDArray[np.float64]:
        """Return the true range: the bar's range extended by any gap.

        Returns:
            One value per bar, with the first bar's value being its own range -
            there is no previous close to extend it with, and ``nan`` would
            propagate a warm-up bar into every average built on it while the
            plain range is both defined and correct.

        Here rather than in the volatility family for the same reason as
        :meth:`typical_price`: the average true range, the normalised range, the
        stop-distance features and two regime classifiers all need it.
        """
        previous = np.empty(len(self.chunk), dtype=np.float64)
        if len(self.chunk):
            previous[0] = self.chunk.close[0]
            previous[1:] = self.chunk.close[:-1]
        return np.maximum(
            self.chunk.high - self.chunk.low,
            np.maximum(np.abs(self.chunk.high - previous), np.abs(self.chunk.low - previous)),
        )

    def with_columns(self, columns: Mapping[str, NDArray[np.float64]]) -> FeatureContext:
        """Return a copy carrying more auxiliary columns.

        Args:
            columns: Name to values.

        Returns:
            A new context sharing the existing arrays.
        """
        return FeatureContext(
            chunk=self.chunk,
            columns={**self.columns, **columns},
            references=self.references,
            higher_timeframes=self.higher_timeframes,
            timezone=self.timezone,
            engine=self.engine,
            identity=self.identity,
        )

    def slice(self, start: int, stop: int | None = None) -> FeatureContext:
        """Return a row range of the base series.

        Args:
            start: Inclusive first row.
            stop: Exclusive last row, or ``None`` for the end.

        Returns:
            A new context of NumPy views. The higher timeframes are carried
            unchanged: they are aligned by instant rather than by row, so a
            slice of the base series needs no corresponding slice of them - and
            slicing them would break the alignment for the rows that remain.
        """
        return FeatureContext(
            chunk=self.chunk.slice(start, stop),
            columns={name: values[start:stop] for name, values in self.columns.items()},
            references={
                symbol: reference.slice(start, stop)
                for symbol, reference in self.references.items()
            },
            higher_timeframes=self.higher_timeframes,
            timezone=self.timezone,
            engine=self.engine,
            identity="",
        )

    def fingerprint(self) -> str:
        """Return a content digest of the input.

        Returns:
            The explicit :attr:`identity` when one was given, otherwise a digest
            over the row count, the span, the auxiliary column names, the
            reference symbols and the timeframe names. Shape and span rather
            than content, because digesting a hundred million floats would make
            every cache lookup cost a full pass over the data - and a caller who
            needs certainty says so by passing ``identity``.
        """
        if self.identity:
            return self.identity
        chunk = self.chunk
        return hash_value(
            {
                "rows": len(chunk),
                "start": chunk.start.isoformat() if chunk.start else None,
                "end": chunk.end.isoformat() if chunk.end else None,
                "columns": sorted(self.columns),
                "references": sorted(self.references),
                "timeframes": sorted(self.higher_timeframes),
                "timezone": self.timezone,
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the context as a JSON-ready mapping.

        Returns:
            The shape, the span and what is available to a feature.
        """
        chunk = self.chunk
        return {
            "bars": len(chunk),
            "start": chunk.start.isoformat() if chunk.start else None,
            "end": chunk.end.isoformat() if chunk.end else None,
            "columns": sorted(self.columns),
            "references": sorted(self.references),
            "timeframes": sorted(self.higher_timeframes),
            "timezone": self.timezone,
            "sessions": self.engine is not None,
            "fingerprint": self.fingerprint(),
        }
