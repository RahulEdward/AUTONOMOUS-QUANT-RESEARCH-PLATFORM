"""The feature frame: named columns, and the metadata that makes them readable.

A feature matrix without metadata is a wall of floats. Six months later nobody
can say which column was a 20-period z-score of log returns and which was a
60-period one, whether either reads a future bar, or how many leading rows are
warm-up rather than signal. So every column here arrives with a
:class:`FeatureMetadata` record attached, and the frame refuses to hold one that
does not.

**Columns are `float64` NumPy arrays, one per feature, all the same length.**
The same shape :class:`~aqrp.domain.chunks.BarChunk` uses, for the same reason:
a hundred features over ten million bars is 800 MB as columns and about 25 GB as
Python objects. :meth:`FeatureFrame.to_matrix` materialises the two-dimensional
form when a model needs one, and only then.

**Warm-up is a property of the frame, not of each caller.** Every column knows
how many leading rows it cannot fill, the frame reports the largest, and
:meth:`FeatureFrame.trimmed` removes exactly that many. A study that trimmed by
eye would either discard usable data or feed a model rows computed from fewer
observations than the rest - and the second is invisible.

**Look-ahead is a flag, not a convention.** A column produced by a label factory
carries ``leaks=True``, :attr:`FeatureFrame.leaking` lists them, and
:meth:`FeatureFrame.inputs` returns everything else. A pipeline that mixed the
two would produce a model that predicts its own target.

**The frame is immutable.** :meth:`FeatureFrame.with_column` returns a new
frame sharing the existing arrays, which costs a dictionary copy rather than a
data copy. A mutable frame handed to two feature functions lets the second see
whatever the first happened to leave behind.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

import numpy as np

from aqrp.core.errors import NotFoundError, ValidationError
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping

    from numpy.typing import NDArray

    from aqrp.features.spec import FeatureKind, FeatureSpec

__all__ = [
    "FEATURE_DTYPE",
    "FeatureFrame",
    "FeatureMetadata",
]

#: The dtype every feature column is held in. ``float64`` rather than
#: ``float32``: a rolling variance of a price around 4000 needs the mantissa,
#: and a feature matrix that has already been narrowed cannot be widened back.
#: :class:`~aqrp.features.pipeline.PipelineOptions` can narrow the *output* for
#: a model that wants it, after every computation has been done at full width.
FEATURE_DTYPE: Final[str] = "float64"


@dataclass(frozen=True, slots=True)
class FeatureMetadata:
    """What a feature column is, and what may be done with it.

    Attributes:
        name: The column name.
        factory: The registered factory that produced it.
        kind: Which family it belongs to.
        params: The parameters it was computed with.
        inputs: Names of the other columns it consumed.
        warmup: How many leading rows cannot be filled.
        leaks: Whether it reads bars after the one it describes. True only for
            the label family.
        summary: One sentence describing the feature, from its definition.
        spec_fingerprint: Digest of the specification that produced it.

    Example:
        >>> from aqrp.features.spec import FeatureKind, FeatureSpec
        >>> spec = FeatureSpec.of("volatility.atr", window=14)
        >>> meta = FeatureMetadata.of(spec, kind=FeatureKind.VOLATILITY, warmup=14)
        >>> meta.name, meta.warmup, meta.leaks
        ('volatility_atr_14', 14, False)
    """

    name: str
    factory: str
    kind: FeatureKind
    params: tuple[tuple[str, Any], ...] = ()
    inputs: tuple[str, ...] = ()
    warmup: int = 0
    leaks: bool = False
    summary: str = ""
    spec_fingerprint: str = ""

    def __post_init__(self) -> None:
        """Validate the metadata.

        Raises:
            ValidationError: If the name is empty or the warm-up is negative.
        """
        if not self.name.strip():
            message = "a feature column needs a name"
            raise ValidationError(message, context={"factory": self.factory})
        if self.warmup < 0:
            message = "a feature warm-up must not be negative"
            raise ValidationError(message, context={"name": self.name, "warmup": self.warmup})

    @classmethod
    def of(
        cls,
        spec: FeatureSpec,
        *,
        kind: FeatureKind,
        warmup: int = 0,
        summary: str = "",
        name: str = "",
    ) -> FeatureMetadata:
        """Build metadata from a specification.

        Args:
            spec: The specification.
            kind: The feature family.
            warmup: How many leading rows cannot be filled.
            summary: One sentence describing the feature.
            name: Override the column name, for a factory with several outputs.

        Returns:
            The metadata, with ``leaks`` derived from the kind rather than
            passed - so a label cannot be registered as non-leaking by an author
            who forgot the flag.
        """
        return cls(
            name=name or spec.name,
            factory=spec.factory,
            kind=kind,
            params=spec.params,
            inputs=spec.inputs,
            warmup=warmup,
            leaks=kind.is_forward_looking,
            summary=summary,
            spec_fingerprint=spec.fingerprint(),
        )

    def describe(self) -> dict[str, Any]:
        """Return the metadata as a JSON-ready mapping.

        Returns:
            Every field.
        """
        return {
            "name": self.name,
            "factory": self.factory,
            "kind": self.kind.value,
            "params": dict(self.params),
            "inputs": list(self.inputs),
            "warmup": self.warmup,
            "leaks": self.leaks,
            "summary": self.summary,
            "spec_fingerprint": self.spec_fingerprint,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        flag = " [LABEL - reads the future]" if self.leaks else ""
        return f"{self.name} ({self.kind.value}, warm-up {self.warmup}){flag}"


@dataclass(frozen=True, slots=True)
class FeatureFrame:
    """Named feature columns over one series, with metadata on each.

    Attributes:
        timestamps: One instant per row, matching the bars the features were
            computed from.
        columns: Column name to values, in insertion order.
        metadata: Column name to its record.

    Example:
        >>> import numpy as np
        >>> from aqrp.features.spec import FeatureKind, FeatureSpec
        >>> stamps = np.array(["2026-01-01", "2026-01-02"], dtype="datetime64[ns]")
        >>> spec = FeatureSpec.of("returns.simple", window=1)
        >>> frame = FeatureFrame.empty(stamps).with_column(
        ...     np.array([np.nan, 0.01]),
        ...     FeatureMetadata.of(spec, kind=FeatureKind.RETURN, warmup=1),
        ... )
        >>> frame.names()
        ('returns_simple_1',)
        >>> frame.warmup
        1
        >>> len(frame.trimmed())
        1
    """

    timestamps: NDArray[np.datetime64]
    columns: dict[str, NDArray[np.float64]] = field(default_factory=dict)
    metadata: dict[str, FeatureMetadata] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Validate the frame.

        Raises:
            ValidationError: If a column is the wrong length, if a column has no
                metadata, or if metadata names a column that is not present. A
                frame whose columns disagree in length misaligns every row after
                the shortest, which is silent; a column with no metadata is a
                wall of floats nobody can interpret six months later.
        """
        rows = int(self.timestamps.shape[0])
        for name, values in self.columns.items():
            if values.shape[0] != rows:
                message = "a feature column does not match the frame's length"
                raise ValidationError(
                    message,
                    context={"column": name, "rows": rows, "length": int(values.shape[0])},
                )
        missing = set(self.columns) - set(self.metadata)
        if missing:
            message = "a feature column has no metadata"
            raise ValidationError(message, context={"columns": sorted(missing)})
        orphans = set(self.metadata) - set(self.columns)
        if orphans:
            message = "feature metadata names a column the frame does not hold"
            raise ValidationError(message, context={"columns": sorted(orphans)})

    @classmethod
    def empty(cls, timestamps: NDArray[np.datetime64]) -> FeatureFrame:
        """Return a frame with no columns.

        Args:
            timestamps: One instant per row.

        Returns:
            The empty frame.
        """
        return cls(timestamps=timestamps, columns={}, metadata={})

    def __len__(self) -> int:
        """Return how many rows the frame holds."""
        return int(self.timestamps.shape[0])

    def __bool__(self) -> bool:
        """Return whether the frame holds any column."""
        return bool(self.columns)

    def __contains__(self, name: str) -> bool:
        """Return whether a column is present."""
        return name in self.columns

    def __iter__(self) -> Iterator[str]:
        """Iterate the column names in insertion order."""
        return iter(self.columns)

    def __getitem__(self, name: str) -> NDArray[np.float64]:
        """Return one column.

        Args:
            name: The column name.

        Returns:
            The values.

        Raises:
            NotFoundError: If the frame does not hold it. Naming the available
                columns in the error is what turns a typo into a one-second fix
                on a frame with two hundred of them.
        """
        try:
            return self.columns[name]
        except KeyError as error:
            message = "the frame holds no such feature"
            raise NotFoundError(
                message, context={"feature": name, "available": sorted(self.columns)[:20]}
            ) from error

    def names(self) -> tuple[str, ...]:
        """Return every column name, in insertion order."""
        return tuple(self.columns)

    def describe_column(self, name: str) -> FeatureMetadata:
        """Return one column's metadata.

        Args:
            name: The column name.

        Returns:
            The metadata.

        Raises:
            NotFoundError: If the frame does not hold it.
        """
        try:
            return self.metadata[name]
        except KeyError as error:
            message = "the frame holds no such feature"
            raise NotFoundError(message, context={"feature": name}) from error

    @property
    def warmup(self) -> int:
        """Return the longest warm-up of any column.

        Returns:
            How many leading rows are not yet meaningful for *every* column. The
            maximum rather than the mean or the median, because a row is usable
            only when all of its features are.
        """
        return max((meta.warmup for meta in self.metadata.values()), default=0)

    @property
    def nbytes(self) -> int:
        """Return the memory the columns occupy, in bytes."""
        return sum(int(values.nbytes) for values in self.columns.values())

    def leaking(self) -> tuple[str, ...]:
        """Return the names of the columns that read future bars.

        Returns:
            The label columns, sorted. Empty for a frame built from inputs only.
        """
        return tuple(sorted(name for name, meta in self.metadata.items() if meta.leaks))

    def inputs(self) -> tuple[str, ...]:
        """Return the names of the columns that are safe to model on.

        Returns:
            Every column that is not a label, in insertion order.
        """
        return tuple(name for name in self.columns if not self.metadata[name].leaks)

    def of_kind(self, *kinds: FeatureKind) -> tuple[str, ...]:
        """Return the names of the columns in the given families.

        Args:
            *kinds: The families to select.

        Returns:
            The matching column names, in insertion order.
        """
        wanted = set(kinds)
        return tuple(name for name in self.columns if self.metadata[name].kind in wanted)

    def with_column(self, values: NDArray[np.float64], metadata: FeatureMetadata) -> FeatureFrame:
        """Return a new frame with one more column.

        Args:
            values: The column, one value per row.
            metadata: Its record.

        Returns:
            A new frame sharing the existing arrays - a dictionary copy, not a
            data copy.

        Raises:
            ValidationError: If the column is the wrong length, or if the name
                is already taken. Refused rather than overwritten: two features
                claiming one name is an aliasing bug, and the second silently
                winning is how a study reports the wrong parameterisation.
        """
        if metadata.name in self.columns:
            message = "a feature of this name is already in the frame"
            raise ValidationError(
                message, context={"feature": metadata.name, "factory": metadata.factory}
            )
        return FeatureFrame(
            timestamps=self.timestamps,
            columns={**self.columns, metadata.name: _as_column(values, metadata.name)},
            metadata={**self.metadata, metadata.name: metadata},
        )

    def with_columns(
        self, columns: Mapping[str, tuple[NDArray[np.float64], FeatureMetadata]]
    ) -> FeatureFrame:
        """Return a new frame with several more columns.

        Args:
            columns: Name to values and metadata.

        Returns:
            A new frame.

        Raises:
            ValidationError: If a column is the wrong length or a name is taken.
        """
        frame = self
        for values, metadata in columns.values():
            frame = frame.with_column(values, metadata)
        return frame

    def select(self, names: Iterable[str]) -> FeatureFrame:
        """Return a frame holding only the named columns.

        Args:
            names: The columns to keep, in the order wanted.

        Returns:
            A new frame.

        Raises:
            NotFoundError: If a name is not present.
        """
        wanted = list(names)
        for name in wanted:
            if name not in self.columns:
                message = "the frame holds no such feature"
                raise NotFoundError(
                    message, context={"feature": name, "available": sorted(self.columns)[:20]}
                )
        return FeatureFrame(
            timestamps=self.timestamps,
            columns={name: self.columns[name] for name in wanted},
            metadata={name: self.metadata[name] for name in wanted},
        )

    def drop(self, names: Iterable[str]) -> FeatureFrame:
        """Return a frame without the named columns.

        Args:
            names: The columns to remove. Names the frame does not hold are
                ignored, because dropping something that is already absent is
                the outcome the caller asked for.

        Returns:
            A new frame.
        """
        unwanted = set(names)
        return self.select(name for name in self.columns if name not in unwanted)

    def without_labels(self) -> FeatureFrame:
        """Return a frame holding only the columns safe to model on.

        Returns:
            A new frame with every label column removed.
        """
        return self.select(self.inputs())

    def slice(self, start: int, stop: int | None = None) -> FeatureFrame:
        """Return a row range.

        Args:
            start: Inclusive first row.
            stop: Exclusive last row, or ``None`` for the end.

        Returns:
            A new frame of NumPy views, which costs no memory.
        """
        return FeatureFrame(
            timestamps=self.timestamps[start:stop],
            columns={name: values[start:stop] for name, values in self.columns.items()},
            metadata=dict(self.metadata),
        )

    def trimmed(self, warmup: int | None = None) -> FeatureFrame:
        """Return the frame with its warm-up rows removed.

        Args:
            warmup: How many rows to drop; :attr:`warmup` when ``None``.

        Returns:
            A new frame. The rows removed are exactly those in which at least
            one column could not be computed from a full window.
        """
        return self.slice(min(self.warmup if warmup is None else warmup, len(self)))

    def finite_rows(self) -> NDArray[np.bool_]:
        """Return which rows have a finite value in every column.

        Returns:
            One boolean per row. The mask a model fit needs, computed once here
            rather than by each caller with a slightly different definition of
            "complete".
        """
        mask = np.ones(len(self), dtype=bool)
        for values in self.columns.values():
            mask &= np.isfinite(values)
        return mask

    def to_matrix(self, names: Iterable[str] | None = None) -> NDArray[np.float64]:
        """Materialise the columns as a two-dimensional array.

        Args:
            names: Which columns, in which order; every input column when
                ``None`` - labels are excluded by default, because the common
                caller is a model fit and a matrix that quietly contained its
                own target is the single most expensive mistake in the package.

        Returns:
            A ``(rows, columns)`` array. This *copies*: it is the one operation
            here that costs the full size of the data, which is why it is a
            method a caller reaches for rather than the frame's own storage.
        """
        wanted = list(self.inputs()) if names is None else list(names)
        if not wanted:
            return np.empty((len(self), 0), dtype=FEATURE_DTYPE)
        return np.column_stack([self[name] for name in wanted]).astype(FEATURE_DTYPE, copy=False)

    def to_arrays(self) -> dict[str, NDArray[np.float64]]:
        """Return the columns as a mapping.

        Returns:
            A new dictionary sharing the arrays, for handing to Arrow or pandas
            without a copy.
        """
        return dict(self.columns)

    def astype(self, dtype: str) -> FeatureFrame:
        """Return a frame whose columns are narrowed to another dtype.

        Args:
            dtype: The NumPy dtype, typically ``float32``.

        Returns:
            A new frame. Narrowing is the last step of a pipeline rather than
            the first: every computation is done at ``float64`` and the result
            is narrowed for a model that wants it, because a variance computed
            in ``float32`` on a price series loses digits that matter and the
            loss cannot be undone.
        """
        return FeatureFrame(
            timestamps=self.timestamps,
            columns={
                name: values.astype(dtype, copy=False) for name, values in self.columns.items()
            },
            metadata=dict(self.metadata),
        )

    def fingerprint(self) -> str:
        """Return a content digest of the frame's *definition*.

        Returns:
            A hex digest over every column's metadata, in order. The definition
            rather than the data: two frames with the same digest were built by
            the same recipe, which is what a cache and a run manifest need, and
            digesting eight hundred megabytes of floats to answer that question
            would make every lookup cost a full pass over the data.
        """
        return hash_value([self.metadata[name].describe() for name in self.columns])

    def describe(self) -> dict[str, Any]:
        """Return the frame as a JSON-ready mapping.

        Returns:
            The shape, the warm-up, the memory footprint and every column's
            metadata.
        """
        return {
            "rows": len(self),
            "columns": len(self.columns),
            "warmup": self.warmup,
            "bytes": self.nbytes,
            "labels": list(self.leaking()),
            "features": [self.metadata[name].describe() for name in self.columns],
        }

    def lines(self) -> list[str]:
        """Return the frame as human-readable lines.

        Returns:
            A header, then one line per column.
        """
        return [
            (
                f"{len(self.columns)} feature(s) over {len(self)} rows, "
                f"warm-up {self.warmup}, {self.nbytes / 1024:.1f} KiB"
            ),
            *[f"  {self.metadata[name]}" for name in self.columns],
        ]


def _as_column(values: NDArray[np.float64], name: str) -> NDArray[np.float64]:
    """Coerce a feature's output into a read-only ``float64`` column.

    Args:
        values: The computed values.
        name: The column name, for the error message.

    Returns:
        The column, marked read-only so that a frame handed to two consumers
        cannot be changed under either - the same guarantee
        :class:`~aqrp.domain.chunks.BarChunk` makes about its arrays.

    Raises:
        ValidationError: If the values are not one-dimensional or cannot be
            coerced to floats.
    """
    try:
        column = np.asarray(values, dtype=FEATURE_DTYPE)
    except (TypeError, ValueError) as error:
        message = "a feature column must be numeric"
        raise ValidationError(message, context={"feature": name}) from error
    if column.ndim != 1:
        message = "a feature column must be one-dimensional"
        raise ValidationError(message, context={"feature": name, "shape": list(column.shape)})
    if column.flags.writeable:
        column = column.view()
        column.flags.writeable = False
    return column
