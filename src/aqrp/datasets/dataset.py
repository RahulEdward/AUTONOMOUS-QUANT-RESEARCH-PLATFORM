"""The dataset itself: columns, schema, identity, and the record of the build.

A :class:`Dataset` is what the rest of the platform's research layers will take
their inputs from. It holds columns and nothing else that a caller can reach: no
loader, no source handle, no mutable buffer, no builder. Everything it knows
about *how* it came to exist is in its manifest and its snapshot.

**Columns, not rows.** One ``float64`` array per column over one shared
timestamp axis, the same shape :class:`~aqrp.domain.chunks.BarChunk` and
:class:`~aqrp.features.frame.FeatureFrame` use, for the same reason: a hundred
columns over ten million rows is 8 GB as arrays and roughly thirty times that as
Python objects. :meth:`Dataset.matrix` materialises the two-dimensional form
when a model needs one, and only then.

**A multi-instrument dataset namespaces its columns.** ``EURUSD_close`` and
``GBPUSD_close`` are two columns on one timeline, and each carries its
instrument on its :class:`~aqrp.datasets.columns.ColumnSpec`. A single-instrument
dataset keeps the plain names, because prefixing one instrument's columns with
its own symbol makes every downstream expression longer and clarifies nothing.

**The feature/label separation is enforced on the way out, not only on the way
in.** :meth:`Dataset.features` returns everything knowable at the row's own
instant; :meth:`Dataset.labels` returns everything that is not;
:meth:`Dataset.matrix` excludes labels unless a caller names them explicitly,
and :meth:`Dataset.view` refuses to build a decision-time view that contains
one. A model matrix that quietly held its own target is the single most
expensive mistake this package exists to prevent, and one check at declaration
time is not enough to prevent it.

**Slicing is free and copying is explicit.** Every view and every chunk is a
NumPy view over the same arrays, so splitting a dataset for a walk-forward or
iterating it in windows costs nothing. The two operations that copy -
:meth:`Dataset.matrix` and :meth:`DatasetView.matrix` - are methods a caller
reaches for rather than the dataset's own storage.

**Nothing here is mutable.** The arrays are marked read-only, and every
transformation returns a new value. A dataset handed to two consumers that one
of them could change in place would corrupt the other in a way that is
essentially undiagnosable.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import numpy as np

from aqrp.core.errors import NotFoundError
from aqrp.datasets.errors import DatasetError, LabelLeakError
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator
    from datetime import datetime

    from numpy.typing import NDArray

    from aqrp.datasets.alignment import AlignedPanel
    from aqrp.datasets.columns import DatasetSchema
    from aqrp.datasets.enums import SplitRole
    from aqrp.datasets.identity import DatasetIdentity
    from aqrp.datasets.manifest import DatasetManifest, ResearchSnapshot
    from aqrp.datasets.spec import DatasetSpec
    from aqrp.datasets.splits import SplitPlan
    from aqrp.datasets.warmup import WarmupAccount
    from aqrp.domain.chunks import BarChunk

__all__ = ["Dataset", "DatasetView"]

#: Rows per chunk when a caller iterating a dataset states none. The same figure
#: :data:`aqrp.domain.chunks.DEFAULT_CHUNK_ROWS` uses, for the same reason.
DEFAULT_CHUNK_ROWS = 65_536


@dataclass(frozen=True, slots=True)
class DatasetView:
    """A read-only projection of a dataset: some columns, some rows.

    Returned by every access method that narrows a dataset, and the unit a
    caller iterating in bounded memory receives. It shares the dataset's arrays
    - a view costs a dictionary and some slice objects, whatever the dataset's
    size - and it carries the schema of exactly the columns it holds, so a view
    is as self-describing as the dataset it came from.

    Attributes:
        timestamps: The instants of the rows the view holds.
        columns: Column name to values, all the same length as
            :attr:`timestamps`.
        schema: The specifications of the columns held.
        start_row: Where the view begins in the parent dataset, so a windowed
            consumer can report absolute positions.

    Example:
        >>> import numpy as np
        >>> from aqrp.datasets.columns import ColumnRole, ColumnSpec, DatasetSchema
        >>> stamps = np.array(["2026-01-01", "2026-01-02"], dtype="datetime64[ns]")
        >>> view = DatasetView(
        ...     timestamps=stamps,
        ...     columns={"close": np.array([1.0, 2.0])},
        ...     schema=DatasetSchema.of(ColumnSpec(name="close", role=ColumnRole.BAR)),
        ... )
        >>> len(view), view.names()
        (2, ('close',))
        >>> view.matrix().shape
        (2, 1)
    """

    timestamps: NDArray[np.datetime64]
    columns: dict[str, NDArray[np.float64]]
    schema: DatasetSchema
    start_row: int = 0

    def __len__(self) -> int:
        """Return how many rows the view holds."""
        return int(self.timestamps.shape[0])

    def __bool__(self) -> bool:
        """Return whether the view holds any row."""
        return bool(self.timestamps.shape[0])

    def __contains__(self, name: str) -> bool:
        """Return whether a column is present."""
        return name in self.columns

    def __iter__(self) -> Iterator[str]:
        """Iterate the column names in schema order."""
        return iter(self.columns)

    def __getitem__(self, name: str) -> NDArray[np.float64]:
        """Return one column.

        Args:
            name: The column name.

        Returns:
            The values.

        Raises:
            NotFoundError: If the view does not hold it.
        """
        try:
            return self.columns[name]
        except KeyError as error:
            message = "the view holds no such column"
            raise NotFoundError(
                message, context={"column": name, "available": sorted(self.columns)[:20]}
            ) from error

    @property
    def stop_row(self) -> int:
        """Return the exclusive last row of the view in its parent dataset."""
        return self.start_row + len(self)

    @property
    def start(self) -> datetime | None:
        """Return the first row's instant, or ``None`` for an empty view."""
        return _instant(self.timestamps, 0)

    @property
    def end(self) -> datetime | None:
        """Return the last row's instant, or ``None`` for an empty view."""
        return _instant(self.timestamps, len(self) - 1)

    def names(self) -> tuple[str, ...]:
        """Return every column name, in schema order."""
        return tuple(self.columns)

    def has_labels(self) -> bool:
        """Return whether the view holds a forward-looking column."""
        return bool(self.schema.labels())

    def matrix(self, names: Iterable[str] | None = None) -> NDArray[np.float64]:
        """Materialise the columns as a two-dimensional array.

        Args:
            names: Which columns, in which order; every decision-time column
                when ``None`` - labels are excluded by default, because the
                common caller is a model fit.

        Returns:
            A ``(rows, columns)`` array. This copies, which is why it is a
            method rather than the view's storage.

        Raises:
            NotFoundError: If a named column is not held.
        """
        wanted = list(self.schema.decision_time()) if names is None else list(names)
        if not wanted:
            return np.empty((len(self), 0), dtype=np.float64)
        return np.column_stack([self[name] for name in wanted]).astype(np.float64, copy=False)

    def finite_rows(self) -> NDArray[np.bool_]:
        """Return which rows have a finite value in every held column.

        Returns:
            One boolean per row. The mask a model fit needs, computed once here
            rather than by each caller with a slightly different definition of
            "complete".
        """
        mask = np.ones(len(self), dtype=bool)
        for values in self.columns.values():
            mask &= np.isfinite(values)
        return mask

    def slice(self, start: int, stop: int | None = None) -> DatasetView:
        """Return a row range of the view.

        Args:
            start: Inclusive first row, relative to this view.
            stop: Exclusive last row, or ``None`` for the end.

        Returns:
            A new view of NumPy views, which costs no memory.
        """
        return DatasetView(
            timestamps=self.timestamps[start:stop],
            columns={name: values[start:stop] for name, values in self.columns.items()},
            schema=self.schema,
            start_row=self.start_row + start,
        )

    def select(self, names: Iterable[str]) -> DatasetView:
        """Return a view holding only the named columns.

        Args:
            names: The columns to keep, in the order wanted.

        Returns:
            A new view.

        Raises:
            NotFoundError: If a name is not held.
        """
        wanted = list(names)
        return DatasetView(
            timestamps=self.timestamps,
            columns={name: self[name] for name in wanted},
            schema=self.schema.select(wanted),
            start_row=self.start_row,
        )

    def to_arrays(self) -> dict[str, NDArray[np.float64]]:
        """Return the columns as a mapping.

        Returns:
            A new dictionary sharing the arrays, for handing to Arrow or pandas
            without a copy.
        """
        return dict(self.columns)

    def describe(self) -> dict[str, Any]:
        """Return the view as a JSON-ready mapping.

        Returns:
            The shape, the span and the schema.
        """
        return {
            "rows": len(self),
            "start_row": self.start_row,
            "stop_row": self.stop_row,
            "start": self.start.isoformat() if self.start else None,
            "end": self.end.isoformat() if self.end else None,
            "schema": self.schema.describe(),
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class Dataset:
    """A built, described, fingerprinted research dataset.

    Attributes:
        spec: The specification that produced it.
        schema: Every column, in declaration order.
        identity: The identifiers and digests that pin it down.
        manifest: The record of the build.
        snapshot: The manifest plus what every computed column meant.
        warmup: Where the data begins, becomes usable, and ends.
        timestamps: One instant per row, ascending.
        columns: Column name to values.
        panel: The aligned raw bars and their provenance, kept so that a caller
            needing a :class:`~aqrp.domain.chunks.BarChunk` - a backtest, a
            chart, a quality check - gets one without rebuilding the dataset.
        split: The resolved chronological split, when one was declared.

    Example:
        >>> import numpy as np
        >>> from datetime import UTC, datetime
        >>> from aqrp.datasets import (
        ...     AlignmentPolicy,
        ...     DatasetBuilder,
        ...     DatasetSpec,
        ...     InMemorySource,
        ...     MissingDataSpec,
        ...     MissingPolicy,
        ...     SourceIdentity,
        ... )
        >>> from aqrp.domain.chunks import BarChunk
        >>> stamps = np.arange(
        ...     np.datetime64("2026-01-01", "ns"),
        ...     np.datetime64("2026-03-01", "ns"),
        ...     np.timedelta64(1, "D"),
        ... )
        >>> close = 100.0 + np.arange(len(stamps)) * 0.1
        >>> chunk = BarChunk.from_arrays(
        ...     stamps, close, close + 0.5, close - 0.5, close, np.full(len(stamps), 10.0)
        ... )
        >>> source = InMemorySource(bars={("EURUSD", "1d"): chunk})
        >>> spec = DatasetSpec(
        ...     name="demo",
        ...     universe=("EURUSD",),
        ...     timeframe="1d",
        ...     start=datetime(2026, 1, 1, tzinfo=UTC),
        ...     end=datetime(2026, 3, 1, tzinfo=UTC),
        ...     source=source.identity,
        ...     missing=MissingDataSpec(policy=MissingPolicy.PRESERVE),
        ... )
        >>> dataset = DatasetBuilder(spec).build(source)
        >>> len(dataset) == len(stamps)
        True
        >>> dataset.labels()
        ()
        >>> dataset.identity.dataset_id.startswith("ds-")
        True
    """

    spec: DatasetSpec
    schema: DatasetSchema
    identity: DatasetIdentity
    manifest: DatasetManifest
    snapshot: ResearchSnapshot
    warmup: WarmupAccount
    timestamps: NDArray[np.datetime64]
    columns: dict[str, NDArray[np.float64]] = field(default_factory=dict)
    panel: AlignedPanel | None = None
    split: SplitPlan | None = None

    def __post_init__(self) -> None:
        """Validate the dataset and freeze its arrays.

        Raises:
            DatasetError: If a column is the wrong length, if the schema and the
                columns disagree, or if the timestamps are not ascending. Each
                would silently misalign every row after the fault, which is the
                one failure mode a wall of floats cannot show.
        """
        rows = int(self.timestamps.shape[0])
        for name, values in self.columns.items():
            if values.shape[0] != rows:
                message = "a dataset column does not match the dataset's length"
                raise DatasetError(
                    message,
                    context={"column": name, "rows": rows, "length": int(values.shape[0])},
                )
        declared = set(self.schema.names())
        held = set(self.columns)
        if declared != held:
            message = "the dataset's schema and its columns disagree"
            raise DatasetError(
                message,
                context={
                    "missing_columns": sorted(declared - held),
                    "undeclared_columns": sorted(held - declared),
                },
            )
        if rows > 1 and not bool(np.all(self.timestamps[1:] >= self.timestamps[:-1])):
            message = "a dataset must be time-ordered"
            raise DatasetError(message, context={"rows": rows})

        for values in self.columns.values():
            if values.flags.writeable:
                values.flags.writeable = False

    def __len__(self) -> int:
        """Return how many rows the dataset holds."""
        return int(self.timestamps.shape[0])

    def __bool__(self) -> bool:
        """Return whether the dataset holds any row."""
        return bool(self.timestamps.shape[0])

    def __contains__(self, name: str) -> bool:
        """Return whether a column is present."""
        return name in self.columns

    def __getitem__(self, name: str) -> NDArray[np.float64]:
        """Return one column.

        Args:
            name: The column name.

        Returns:
            The values, read-only.

        Raises:
            NotFoundError: If the dataset does not hold it.
        """
        try:
            return self.columns[name]
        except KeyError as error:
            message = "the dataset holds no such column"
            raise NotFoundError(
                message, context={"column": name, "available": sorted(self.columns)[:20]}
            ) from error

    @property
    def dataset_id(self) -> str:
        """Return the configuration-derived identifier."""
        return self.identity.dataset_id

    @property
    def dataset_version(self) -> str:
        """Return the build's version."""
        return self.identity.dataset_version

    @property
    def instruments(self) -> tuple[str, ...]:
        """Return the universe, in the order the specification named it."""
        return self.spec.universe

    @property
    def start(self) -> datetime | None:
        """Return the first row's instant, or ``None`` when empty."""
        return _instant(self.timestamps, 0)

    @property
    def end(self) -> datetime | None:
        """Return the last row's instant, or ``None`` when empty."""
        return _instant(self.timestamps, len(self) - 1)

    @property
    def nbytes(self) -> int:
        """Return the memory the columns occupy, in bytes."""
        return sum(int(values.nbytes) for values in self.columns.values())

    @property
    def is_usable(self) -> bool:
        """Return whether any row survives the warm-up and the label horizon.

        Returns:
            ``False`` when the sample is shorter than the composed warm-up plus
            the horizon. The commonest feature-engineering failure produces a
            frame of ``nan`` rather than an error, and this is the question that
            catches it.
        """
        return self.warmup.is_usable

    def names(self) -> tuple[str, ...]:
        """Return every column name, in declaration order."""
        return tuple(self.columns)

    def features(self) -> tuple[str, ...]:
        """Return every column knowable at the instant its row describes.

        Returns:
            Everything that is not a label, in declaration order. The answer to
            "what may a rule read?", derived from the roles rather than from a
            caller's list - which is what stops the question having two answers.
        """
        return self.schema.decision_time()

    def labels(self) -> tuple[str, ...]:
        """Return every forward-looking column.

        Returns:
            The label names, in declaration order. Empty for a dataset built
            without labels, which is the shape a backtest wants.
        """
        return self.schema.labels()

    def bars(self, symbol: str = "") -> BarChunk:
        """Return one instrument's aligned bars as a columnar chunk.

        Args:
            symbol: The instrument; the only one when the universe holds one.

        Returns:
            A :class:`~aqrp.domain.chunks.BarChunk` on the dataset's timeline,
            holding ``nan`` where the instrument printed no bar.

        Raises:
            DatasetError: If the dataset was built without retaining its panel,
                or if the universe holds several instruments and none was named.
            AlignmentError: If the instrument is not in the universe.
        """
        if self.panel is None:
            message = "this dataset does not retain its aligned bars"
            raise DatasetError(message, context={"dataset_id": self.dataset_id})
        wanted = symbol.strip().upper()
        if not wanted:
            if len(self.instruments) != 1:
                message = "name the instrument: this dataset holds more than one"
                raise DatasetError(message, context={"universe": list(self.instruments)})
            wanted = self.instruments[0]
        return self.panel.chunk(wanted)

    def view(
        self,
        names: Iterable[str] | None = None,
        *,
        start: int = 0,
        stop: int | None = None,
        allow_labels: bool = False,
    ) -> DatasetView:
        """Return a projection of some columns over some rows.

        Args:
            names: The columns wanted, in the order wanted; every decision-time
                column when ``None``.
            start: Inclusive first row.
            stop: Exclusive last row, or ``None`` for the end.
            allow_labels: Permit forward-looking columns in the result.

        Returns:
            A view sharing the dataset's arrays.

        Raises:
            NotFoundError: If a named column is not held.
            LabelLeakError: If a label was named without ``allow_labels``. The
                default is the safe one and the override has to be typed out,
                because a caller who genuinely wants a training frame with its
                target attached is a caller who knows they want it.
        """
        wanted = list(self.features()) if names is None else list(names)
        if not allow_labels:
            offending = [name for name in wanted if self.schema.column(name).is_forward_looking]
            if offending:
                message = "a forward-looking column was requested in a decision-time view"
                raise LabelLeakError(
                    message,
                    context={
                        "columns": offending,
                        "hint": "pass allow_labels=True to build a training frame",
                    },
                )
        return DatasetView(
            timestamps=self.timestamps[start:stop],
            columns={name: self[name][start:stop] for name in wanted},
            schema=self.schema.select(wanted),
            start_row=start,
        )

    def training_view(self, *, start: int = 0, stop: int | None = None) -> DatasetView:
        """Return a view of the features *and* the labels.

        Args:
            start: Inclusive first row.
            stop: Exclusive last row, or ``None`` for the end.

        Returns:
            A view holding every column. The one supported way to obtain a frame
            containing a target: it is named for what it is, so a training frame
            and a decision-time frame cannot be confused at a call site.
        """
        return self.view(self.names(), start=start, stop=stop, allow_labels=True)

    def usable(self) -> DatasetView:
        """Return a view of the rows on which every column is valid.

        Returns:
            The rows between the effective research start and the effective
            research end - after the composed warm-up and before the label
            horizon. The view a model is fitted on, computed from the account
            rather than by a caller trimming by eye.
        """
        return self.view(
            self.names(),
            start=self.warmup.effective_start_row,
            stop=self.warmup.effective_stop_row,
            allow_labels=True,
        )

    def segment(self, role: SplitRole) -> DatasetView:
        """Return one chronological segment of the dataset.

        Args:
            role: Which segment.

        Returns:
            A view over that segment's rows, holding every column - the purge
            and the embargo have already been applied to the row range, so a
            caller reading a segment reads exactly what the split specification
            said it should.

        Raises:
            DatasetError: If the dataset was built without a split.
            SplitError: If the split holds no such segment.
        """
        if self.split is None:
            message = "this dataset was built without a split specification"
            raise DatasetError(message, context={"dataset_id": self.dataset_id})
        rows = self.split.rows_of(role)
        return self.view(self.names(), start=rows.start, stop=rows.stop, allow_labels=True)

    def chunks(self, rows: int = DEFAULT_CHUNK_ROWS) -> Iterator[DatasetView]:
        """Iterate the dataset in bounded windows.

        Args:
            rows: How many rows each window holds; the last may be shorter.

        Yields:
            Views, in time order, each sharing the dataset's arrays. Iterating a
            dataset therefore costs nothing beyond the dictionaries - which is
            what lets a consumer process a dataset far larger than the working
            set it wants to hold.

        Raises:
            DatasetError: If the window size is not positive.
        """
        if rows < 1:
            message = "a dataset window must hold at least one row"
            raise DatasetError(message, context={"rows": rows})
        for start in range(0, len(self), rows):
            yield self.view(self.names(), start=start, stop=start + rows, allow_labels=True)

    def matrix(self, names: Iterable[str] | None = None) -> NDArray[np.float64]:
        """Materialise columns as a two-dimensional array.

        Args:
            names: Which columns, in which order; every decision-time column
                when ``None``.

        Returns:
            A ``(rows, columns)`` array. Labels are excluded by default.

        Raises:
            NotFoundError: If a named column is not held.
        """
        wanted = list(self.features()) if names is None else list(names)
        if not wanted:
            return np.empty((len(self), 0), dtype=np.float64)
        return np.column_stack([self[name] for name in wanted]).astype(np.float64, copy=False)

    def to_arrays(self) -> dict[str, NDArray[np.float64]]:
        """Return every column as a mapping.

        Returns:
            A new dictionary sharing the arrays, for handing to Arrow or pandas
            without a copy.
        """
        return dict(self.columns)

    def with_split(self, split: SplitPlan) -> Dataset:
        """Return a copy carrying a resolved split.

        Args:
            split: The resolved plan.

        Returns:
            A new dataset sharing every array.
        """
        return Dataset(
            spec=self.spec,
            schema=self.schema,
            identity=self.identity,
            manifest=self.manifest,
            snapshot=self.snapshot,
            warmup=self.warmup,
            timestamps=self.timestamps,
            columns=self.columns,
            panel=self.panel,
            split=split,
        )

    def content_fingerprint(self) -> str:
        """Return a digest over the dataset's actual values.

        Returns:
            A hex digest over the timestamps and every column's bytes. Recomputed
            rather than read from the identity, so that a caller can verify a
            dataset it was handed is the dataset its identity claims - which is
            the check a reproducibility claim rests on.
        """
        return hash_value(
            {
                "timestamps": np.ascontiguousarray(self.timestamps).tobytes().hex(),
                "columns": {
                    name: np.ascontiguousarray(self.columns[name]).tobytes().hex()
                    for name in sorted(self.columns)
                },
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the whole dataset as a JSON-ready mapping.

        Returns:
            The identity, the shape, the schema, the warm-up, the alignment and
            the split. What an experiment record embeds.
        """
        return {
            "identity": self.identity.describe(),
            "rows": len(self),
            "bytes": self.nbytes,
            "start": self.start.isoformat() if self.start else None,
            "end": self.end.isoformat() if self.end else None,
            "usable": self.is_usable,
            "instruments": list(self.instruments),
            "features": list(self.features()),
            "labels": list(self.labels()),
            "schema": self.schema.describe(),
            "warmup": self.warmup.describe(),
            "alignment": None if self.panel is None else self.panel.report.describe(),
            "split": None if self.split is None else self.split.describe(),
        }

    def lines(self) -> list[str]:
        """Return the dataset as human-readable lines.

        Returns:
            The manifest's lines, the warm-up account, the alignment report and
            the split - what ``aqrp dataset describe`` prints.
        """
        alignment = [] if self.panel is None else self.panel.report.lines()
        split = [] if self.split is None else self.split.lines()
        return [
            *self.manifest.lines(),
            *alignment,
            *self.warmup.lines(),
            *split,
        ]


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
