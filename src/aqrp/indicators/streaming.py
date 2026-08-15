"""The incremental path: one bar at a time, from the vectorised computation.

A batch pipeline computes a whole series at once. A live engine has one new bar
and needs one new value, and the two must agree - an indicator that says one
thing in a backtest and another in production is worse than one that says
neither, because the disagreement is discovered by trading it.

There are two ways to get that agreement, and this module takes the second.

**A per-indicator recurrence** - thirty-eight update rules, each maintaining its
own state - is what most libraries do. It is fast, and it is thirty-eight second
implementations of arithmetic that already exists, each of which can drift from
its vectorised twin. The standing rule against duplicated kernels forbids it,
and the reason the rule exists is exactly this: the two copies agree until one
of them is fixed.

**A bounded replay** keeps the last ``history`` bars and recomputes the
indicator over them, emitting the final value. There is one implementation, so
there is nothing to drift from, and for a bounded-window indicator the result is
*exactly* the whole-series value rather than approximately it - because the
value at bar ``t`` provably depends on no bar before ``t - warmup``. That is
recorded in
`ADR-0016 <../../../docs/adr/0016-the-incremental-path-is-a-bounded-replay.md>`_.

    stream = IndicatorStream(INDICATORS.bind("rsi", period=14))
    for bar in feed:
        update = stream.update(bar)
        update.value  # the primary output at this bar

**The cost is stated rather than hidden.** Each update recomputes over
``history`` bars and rebuilds the buffer, so a bar costs ``O(history)`` and not
``O(1)``: measured at about 140 microseconds for a twenty-bar buffer, or some
seven thousand bars a second. That is three orders of magnitude below the
vectorised path per bar and three orders of magnitude *above* the rate a live
feed delivers, which is the trade being made. An indicator whose warm-up ran to
thousands of bars would be a different trade, and the constructor lets a caller
read the number off :attr:`IndicatorStream.history` rather than discover it.

**What is not exact says so.** An exponentially smoothed indicator's buffer is
seeded ``history`` bars ago rather than at the start of the series, so its value
converges geometrically to the whole-series one instead of matching it; a running
total is anchored to wherever the buffer began and reproduces changes rather than
levels. :attr:`IndicatorStream.is_exact` answers the question directly, and the
class refuses nothing - a converging value is what a live engine actually has,
and pretending otherwise would be the dishonesty rather than the accuracy.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

from aqrp.core.errors import ValidationError
from aqrp.domain.chunks import BarChunk, concatenate
from aqrp.features.context import FeatureContext
from aqrp.indicators.contract import StreamingSemantics

if TYPE_CHECKING:
    from collections.abc import Iterator
    from datetime import datetime

    from aqrp.indicators.contract import BoundIndicator

__all__ = [
    "IndicatorStream",
    "StreamUpdate",
]


@dataclass(frozen=True, slots=True)
class StreamUpdate:
    """One bar's indicator values.

    Attributes:
        index: How many bars the stream has seen, less one - the position this
            update would occupy in a whole-series build.
        timestamp: The bar's opening instant.
        values: Output name to value. Every declared output is present; one that
            is still inside its warm-up is ``nan`` rather than absent, because a
            consumer that had to check for a missing key would eventually not.

    Example:
        >>> import math
        >>> update = StreamUpdate(index=3, timestamp=None, values={"rsi": float("nan")})
        >>> update.is_warm
        False
        >>> math.isnan(update.value)
        True
    """

    index: int
    timestamp: datetime | None
    values: dict[str, float]

    @property
    def value(self) -> float:
        """Return the primary output's value.

        Returns:
            The first declared output's value, which is the one an indicator
            with a single output has and the one a multi-output indicator names
            itself after.
        """
        return next(iter(self.values.values()))

    @property
    def is_warm(self) -> bool:
        """Return whether every output is defined at this bar.

        Returns:
            Whether all values are finite. False through the warm-up, and false
            afterwards wherever a denominator vanished - a flat window has no
            relative strength, and the stream reports that rather than a number.
        """
        return all(np.isfinite(value) for value in self.values.values())

    def describe(self) -> dict[str, Any]:
        """Return the update as a JSON-ready mapping.

        Returns:
            The position, the instant and every output.
        """
        return {
            "index": self.index,
            "timestamp": None if self.timestamp is None else self.timestamp.isoformat(),
            "warm": self.is_warm,
            "values": dict(self.values),
        }


class IndicatorStream:
    """A bound indicator, updated one bar at a time over a bounded buffer.

    Args:
        bound: The bound indicator.
        history: How many bars the buffer holds. ``None`` uses the smallest
            buffer that makes a bounded-window indicator exact, which is its
            warm-up plus one. A larger buffer costs proportionally more per bar
            and buys nothing for an exact indicator; for a convergent one it
            shrinks the residual geometrically.
        timezone: The zone the session-anchored indicators reckon a session in,
            matching :attr:`~aqrp.features.context.FeatureContext.timezone`.

    Raises:
        ValidationError: If the buffer is shorter than the indicator's warm-up
            plus one, which is a stream that can never produce a value.

    Example:
        >>> import numpy as np
        >>> from aqrp.indicators import INDICATORS, IndicatorStream
        >>> stream = IndicatorStream(INDICATORS.bind("sma", period=3))
        >>> stream.history
        3
        >>> for price in (10.0, 11.0, 12.0):
        ...     update = stream.update(
        ...         timestamp=np.datetime64("2026-01-01T00:00", "ns"),
        ...         open=price,
        ...         high=price,
        ...         low=price,
        ...         close=price,
        ...         volume=1.0,
        ...     )
        >>> update.value
        11.0
        >>> update.is_warm
        True
    """

    __slots__ = ("_bound", "_buffer", "_history", "_seen", "_timezone")

    def __init__(
        self,
        bound: BoundIndicator,
        *,
        history: int | None = None,
        timezone: str = "UTC",
    ) -> None:
        """Initialise an empty stream."""
        required = bound.warmup + 1
        length = required if history is None else int(history)
        if length < required:
            message = "an indicator stream's buffer must be at least its warm-up plus one bar"
            raise ValidationError(
                message,
                context={"indicator": bound.name, "history": length, "required": required},
            )
        self._bound = bound
        self._history = length
        self._timezone = timezone
        self._buffer: BarChunk | None = None
        self._seen = 0

    @property
    def indicator(self) -> BoundIndicator:
        """Return the bound indicator being streamed."""
        return self._bound

    @property
    def history(self) -> int:
        """Return how many bars the buffer holds."""
        return self._history

    @property
    def seen(self) -> int:
        """Return how many bars the stream has been given."""
        return self._seen

    @property
    def semantics(self) -> StreamingSemantics:
        """Return what this stream reproduces of a whole-series build."""
        return self._bound.definition.streaming

    @property
    def is_exact(self) -> bool:
        """Return whether the stream reproduces the whole-series values exactly.

        Returns:
            True when the indicator's value at a bar depends on a bounded number
            of preceding bars *and* the buffer is at least that long - which the
            constructor guarantees. False for the exponentially smoothed
            indicators, whose values converge to the whole-series ones, and for
            the anchored running totals, whose level depends on where the series
            began.
        """
        return self.semantics is StreamingSemantics.EXACT

    def reset(self) -> None:
        """Discard the buffer and the bar count.

        What a live engine calls when it reconnects to a feed and cannot vouch
        for continuity across the gap. Continuing instead would compute a window
        spanning the outage, which is a value measured over a different sample
        from every other value in the series.
        """
        self._buffer = None
        self._seen = 0

    # The five prices are the bar, and naming them is what makes a call site
    # readable at the point a live feed is wired in. Collapsing them into a
    # single object would push every caller into constructing one.
    def update(
        self,
        *,
        timestamp: np.datetime64,
        open: float,  # noqa: A002 - the bar's opening price; the domain's name for it
        high: float,
        low: float,
        close: float,
        volume: float,
    ) -> StreamUpdate:
        """Add one bar and return the indicator's values at it.

        Args:
            timestamp: The bar's opening instant.
            open: The opening price.
            high: The highest traded price.
            low: The lowest traded price.
            close: The closing price.
            volume: The traded quantity.

        Returns:
            The update.

        Raises:
            ValidationError: If the bar's prices violate the domain's invariants,
                or if it does not follow the buffer's last bar in time. Checked
                by :class:`~aqrp.domain.chunks.BarChunk`, so a live feed's
                out-of-order bar is refused here rather than silently producing a
                window measured over a scrambled sample.
        """
        return self.extend(
            BarChunk.from_arrays(
                np.array([timestamp], dtype="datetime64[ns]"),
                [open],
                [high],
                [low],
                [close],
                [volume],
            )
        )[-1]

    def extend(self, chunk: BarChunk) -> tuple[StreamUpdate, ...]:
        """Add several bars and return one update per bar.

        Args:
            chunk: The bars, in time order.

        Returns:
            One update per bar, in order. Empty for an empty chunk.

        Raises:
            ValidationError: If the bars are not in time order, or do not follow
                the buffer's last bar.

        Bar by bar rather than in one pass, deliberately: the point of the class
        is to produce the value a live engine would have had *at each bar*, and
        computing the whole chunk at once would produce the values a batch build
        has - which is the thing being compared against, not a substitute for it.
        """
        return tuple(self._append(chunk.slice(row, row + 1)) for row in range(len(chunk)))

    def __iter__(self) -> Iterator[StreamUpdate]:
        """Iterate the values currently in the buffer.

        Yields:
            One update per buffered bar, oldest first. Only the **last** carries
            the whole-series value; the earlier ones are the buffer's own warm-up
            and are ``nan``, exactly as the leading rows of a short series would
            be. That is what makes them safe to expose: a caller cannot mistake a
            partially-warmed value for a real one, because there is no partially-
            warmed value to mistake.

            What this is for is inspection - seeing what the stream is holding,
            after a replay or during a diagnosis - rather than a second way to
            read values out.
        """
        if self._buffer is None:
            return
        offset = self._seen - len(self._buffer)
        values = self._bound.compute(self._context(self._buffer))
        for row in range(len(self._buffer)):
            yield self._update(offset + row, self._buffer, values, row)

    def _append(self, bar: BarChunk) -> StreamUpdate:
        """Add one bar to the buffer and compute over it.

        Args:
            bar: A single-bar chunk.

        Returns:
            The update for that bar.
        """
        combined = bar if self._buffer is None else concatenate([self._buffer, bar])
        if len(combined) > self._history:
            combined = combined.slice(len(combined) - self._history)
        self._buffer = combined
        self._seen += 1
        values = self._bound.compute(self._context(combined))
        return self._update(self._seen - 1, combined, values, len(combined) - 1)

    def _context(self, chunk: BarChunk) -> FeatureContext:
        """Return the context the indicator is computed against.

        Args:
            chunk: The buffered bars.

        Returns:
            A bare context over the buffer. Auxiliary columns and reference
            series are deliberately absent: an indicator that reads one is
            reading something a live feed would have to supply per bar, and
            accepting a whole-series column here would be the look-ahead the
            class exists to avoid.
        """
        return FeatureContext(chunk=chunk, timezone=self._timezone)

    def _update(
        self,
        index: int,
        chunk: BarChunk,
        values: dict[str, np.ndarray[Any, np.dtype[np.float64]]],
        row: int,
    ) -> StreamUpdate:
        """Assemble one update from a computed buffer.

        Args:
            index: The bar's position in the whole stream.
            chunk: The buffered bars.
            values: What the indicator computed over the buffer.
            row: Which row of the buffer the update describes.

        Returns:
            The update.
        """
        return StreamUpdate(
            index=index,
            timestamp=chunk.slice(row, row + 1).start,
            values={
                output.name: float(values[output.suffix][row])
                for output in self._bound.definition.outputs
            },
        )

    def describe(self) -> dict[str, Any]:
        """Return the stream's configuration as a JSON-ready mapping.

        Returns:
            The indicator, the buffer length, what has been seen and what the
            stream guarantees.
        """
        return {
            "indicator": self._bound.name,
            "version": self._bound.version,
            "columns": list(self._bound.column_names()),
            "history": self._history,
            "warmup": self._bound.warmup,
            "seen": self._seen,
            "buffered": 0 if self._buffer is None else len(self._buffer),
            "streaming": self.semantics.value,
            "exact": self.is_exact,
        }

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return (
            f"IndicatorStream({self._bound.name}@{self._bound.version}, "
            f"history={self._history}, seen={self._seen}, exact={self.is_exact})"
        )
