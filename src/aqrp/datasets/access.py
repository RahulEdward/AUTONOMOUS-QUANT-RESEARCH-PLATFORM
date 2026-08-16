"""Four ways to read a dataset, three of which do not materialise it.

A research experiment should not have to choose between "hold the whole thing"
and "write your own paging". Four access styles, and only the first copies:

* **Full frame** - :meth:`~aqrp.datasets.dataset.Dataset.matrix`. The
  two-dimensional array a model fit wants, and the one operation that costs the
  full size of the data.
* **Bounded range** - :func:`window`. The rows between two instants, as a view.
* **Chunk** - :meth:`~aqrp.datasets.dataset.Dataset.chunks`. Fixed-size
  windows in time order.
* **Iterator** - :class:`DatasetCursor` and :func:`iter_windows`. A forward-only
  reader, with an overlap where a consumer needs one.

**Every one of these except the first is a NumPy view.** Slicing an array
produces a view rather than a copy, so a window over a dataset costs a
dictionary and some slice objects whatever the dataset's size. That is what
makes "iterate a dataset larger than the working set you want to hold" a
one-liner rather than a design exercise.

**The overlap exists because a rolling computation needs history.** A consumer
computing a 60-bar statistic over 65,536-row chunks needs the previous 60 rows
of each chunk or its first 60 answers are wrong - and wrong in the quiet way, as
values rather than as an error. :func:`iter_windows` takes the overlap as an
argument and yields windows that carry it, and the caller emits only the rows
past it. This is the same shape Module 011's streaming mode uses, deliberately.

**Honest about what is not lazy.** The *build* is not streaming: a dataset is
constructed by aligning every instrument and computing the whole feature graph,
so the peak memory of a build is the size of the dataset. What is bounded is
every *read* of a built dataset. A study whose dataset does not fit builds it in
bounded ranges - :meth:`~aqrp.datasets.spec.DatasetSpec.narrowed` produces a
specification over a shorter coverage, and it is a *different* dataset with a
different identity, which is the correct answer rather than a limitation dressed
up as one.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

import numpy as np

from aqrp.core.clock import ensure_utc
from aqrp.datasets.errors import DatasetError

if TYPE_CHECKING:
    from collections.abc import Iterator
    from datetime import datetime

    from aqrp.datasets.dataset import Dataset, DatasetView

__all__ = ["DatasetCursor", "iter_windows", "row_of", "window"]


def row_of(
    dataset: Dataset, moment: datetime, *, side: Literal["left", "right"] = "left"
) -> int:
    """Return the row a timezone-aware instant falls at.

    Args:
        dataset: The dataset.
        moment: The instant, timezone-aware.
        side: ``"left"`` puts a bar exactly on the instant *at* the returned
            row; ``"right"`` puts it before. ``"left"`` is the default because
            consecutive half-open ranges then tile the dataset exactly once,
            which is the property a walk-forward split depends on.

    Returns:
        The row position, between ``0`` and the dataset's length.

    Raises:
        ValidationError: If the instant is naive.
    """
    stamp = np.datetime64(ensure_utc(moment).replace(tzinfo=None), "ns")
    return int(np.searchsorted(dataset.timestamps, stamp, side=side).item())


def window(
    dataset: Dataset,
    start: datetime | None = None,
    end: datetime | None = None,
    *,
    allow_labels: bool = True,
) -> DatasetView:
    """Return the rows of a half-open time range, as a view.

    Args:
        dataset: The dataset.
        start: Inclusive lower bound, timezone-aware; the dataset's own start
            when ``None``.
        end: Exclusive upper bound, timezone-aware; the dataset's own end when
            ``None``.
        allow_labels: Include the forward-looking columns. ``True`` here, unlike
            on :meth:`~aqrp.datasets.dataset.Dataset.view`, because a bounded
            range is a *navigation* operation rather than a model-input one: a
            caller narrowing to a period wants the same columns they had.

    Returns:
        A view over ``start <= t < end``, sharing the dataset's arrays.

    Raises:
        ValidationError: If a bound is naive.
        DatasetError: If the range is inverted.

    Half-open on purpose: consecutive windows tile a period exactly once, so
    reading a dataset month by month reads every bar exactly once - which
    reading it with closed ranges does not.
    """
    first = 0 if start is None else row_of(dataset, start)
    last = len(dataset) if end is None else row_of(dataset, end)
    if last < first:
        message = "a dataset window ends before it starts"
        raise DatasetError(
            message,
            context={
                "start": start.isoformat() if start else None,
                "end": end.isoformat() if end else None,
            },
        )
    names = dataset.names() if allow_labels else dataset.features()
    return dataset.view(names, start=first, stop=last, allow_labels=allow_labels)


def iter_windows(dataset: Dataset, rows: int, *, overlap: int = 0) -> Iterator[DatasetView]:
    """Iterate a dataset in windows that carry the history a caller needs.

    Args:
        dataset: The dataset.
        rows: How many *new* rows each window advances by.
        overlap: How many preceding rows each window also carries. A consumer
            computing an ``n``-bar rolling statistic passes ``n`` and emits only
            the rows past the overlap; without it, the first ``n`` values of
            every window after the first are computed from a partial window and
            are wrong as values rather than as an error.

    Yields:
        Views, in time order. Each carries
        :attr:`~aqrp.datasets.dataset.DatasetView.start_row`, so a consumer can
        say where its overlap ends without tracking a counter.

    Raises:
        DatasetError: If the step is not positive or the overlap is negative.

    Example:
        >>> import numpy as np
        >>> from datetime import UTC, datetime
        >>> from aqrp.datasets.enums import MissingPolicy
        >>> from aqrp.datasets.source import InMemorySource
        >>> from aqrp.datasets.spec import DatasetSpec, MissingDataSpec
        >>> from aqrp.datasets.builder import build_dataset
        >>> from aqrp.domain.chunks import BarChunk
        >>> stamps = np.arange(
        ...     np.datetime64("2026-01-01", "ns"),
        ...     np.datetime64("2026-01-11", "ns"),
        ...     np.timedelta64(1, "D"),
        ... )
        >>> close = np.arange(10.0) + 100.0
        >>> chunk = BarChunk.from_arrays(stamps, close, close, close, close, np.full(10, 1.0))
        >>> source = InMemorySource(bars={("X", "1d"): chunk})
        >>> spec = DatasetSpec(
        ...     name="w",
        ...     universe=("X",),
        ...     timeframe="1d",
        ...     start=datetime(2026, 1, 1, tzinfo=UTC),
        ...     end=datetime(2026, 1, 11, tzinfo=UTC),
        ...     source=source.identity,
        ...     missing=MissingDataSpec(policy=MissingPolicy.PRESERVE),
        ... )
        >>> dataset = build_dataset(spec, source)
        >>> [len(view) for view in iter_windows(dataset, 4, overlap=2)]
        [4, 6, 4]
    """
    if rows < 1:
        message = "a dataset window must advance by at least one row"
        raise DatasetError(message, context={"rows": rows})
    if overlap < 0:
        message = "a dataset window overlap must not be negative"
        raise DatasetError(message, context={"overlap": overlap})
    for start in range(0, len(dataset), rows):
        first = max(start - overlap, 0)
        yield dataset.view(dataset.names(), start=first, stop=start + rows, allow_labels=True)


@dataclass(slots=True)
class DatasetCursor:
    """A forward-only reader over a dataset.

    The iterator style, for a consumer that pulls rather than one that is
    pushed to. It holds a position and nothing else - the dataset's arrays are
    untouched - so a cursor over a fifty-gigabyte dataset costs an integer.

    Attributes:
        dataset: The dataset being read.
        position: The next row to return.

    Example:
        >>> import numpy as np
        >>> from datetime import UTC, datetime
        >>> from aqrp.datasets.builder import build_dataset
        >>> from aqrp.datasets.enums import MissingPolicy
        >>> from aqrp.datasets.source import InMemorySource
        >>> from aqrp.datasets.spec import DatasetSpec, MissingDataSpec
        >>> from aqrp.domain.chunks import BarChunk
        >>> stamps = np.arange(
        ...     np.datetime64("2026-01-01", "ns"),
        ...     np.datetime64("2026-01-06", "ns"),
        ...     np.timedelta64(1, "D"),
        ... )
        >>> close = np.arange(5.0) + 1.0
        >>> chunk = BarChunk.from_arrays(stamps, close, close, close, close, close)
        >>> source = InMemorySource(bars={("X", "1d"): chunk})
        >>> spec = DatasetSpec(
        ...     name="c",
        ...     universe=("X",),
        ...     timeframe="1d",
        ...     start=datetime(2026, 1, 1, tzinfo=UTC),
        ...     end=datetime(2026, 1, 6, tzinfo=UTC),
        ...     source=source.identity,
        ...     missing=MissingDataSpec(policy=MissingPolicy.PRESERVE),
        ... )
        >>> cursor = DatasetCursor(build_dataset(spec, source))
        >>> len(cursor.take(2)), len(cursor.take(2)), len(cursor.take(2))
        (2, 2, 1)
        >>> cursor.is_exhausted
        True
    """

    dataset: Dataset
    position: int = 0

    @property
    def remaining(self) -> int:
        """Return how many rows have not been read."""
        return max(len(self.dataset) - self.position, 0)

    @property
    def is_exhausted(self) -> bool:
        """Return whether every row has been read."""
        return self.remaining == 0

    def take(self, rows: int) -> DatasetView:
        """Return the next rows and advance.

        Args:
            rows: How many rows to take; fewer are returned at the end.

        Returns:
            A view. An empty view once the dataset is exhausted, rather than an
            error: a consumer draining a cursor in a loop should test
            :attr:`is_exhausted` or the view's length, not catch an exception.

        Raises:
            DatasetError: If the count is not positive.
        """
        if rows < 1:
            message = "a cursor must take at least one row"
            raise DatasetError(message, context={"rows": rows})
        start = self.position
        stop = min(start + rows, len(self.dataset))
        self.position = stop
        return self.dataset.view(self.dataset.names(), start=start, stop=stop, allow_labels=True)

    def seek(self, row: int) -> None:
        """Move the cursor to a row.

        Args:
            row: The row position.

        Raises:
            DatasetError: If the row is outside the dataset. Refused rather than
                clamped: a consumer seeking past the end has a bug, and a clamp
                turns it into a silently short read.
        """
        if row < 0 or row > len(self.dataset):
            message = "a cursor cannot seek outside the dataset"
            raise DatasetError(message, context={"row": row, "rows": len(self.dataset)})
        self.position = row

    def seek_to(self, moment: datetime) -> None:
        """Move the cursor to the first row at or after an instant.

        Args:
            moment: The instant, timezone-aware.

        Raises:
            ValidationError: If the instant is naive.
        """
        self.position = row_of(self.dataset, moment)

    def reset(self) -> None:
        """Move the cursor back to the first row."""
        self.position = 0
