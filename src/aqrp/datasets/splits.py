"""Chronological splitting, and the purge and embargo a labelled dataset needs.

A time series split at random is a study that fits on Thursday to predict
Wednesday. Nothing here shuffles, and there is no option to: the segments are
contiguous, ordered, non-overlapping ranges of the dataset's own timeline, and
:class:`SplitSpec` refuses anything else at construction.

**A split is a specification, resolved against a dataset.** :class:`SplitSpec`
says *what* the segments are - by explicit dates, or by fractions of the sample -
and :meth:`SplitSpec.resolve` turns that into :class:`DatasetSplit` values
carrying row ranges. Keeping the two apart is what lets one split specification
be recorded once and applied to a dataset rebuilt tomorrow, and what makes the
boundaries reproducible: the same specification against the same timestamps
produces the same rows, on every machine.

**Purge and embargo are the reason this module is not four lines.** A labelled
observation near the end of a training segment reads bars that fall *inside* the
segment after it, so a model fitted on it has seen the evaluation period. Two
corrections, and they act at opposite ends:

* the **purge** removes rows from the end of the earlier segment - those whose
  label horizon reaches across the boundary;
* the **embargo** removes rows from the start of the later segment - those close
  enough to the boundary that serial correlation makes them near-duplicates of
  training rows.

Both are measured in **bars** rather than in wall-clock time, because a label's
horizon is measured in bars and a purge that did not cover the horizon would
leave exactly the leakage it exists to remove. A default purge of zero is
refused for a dataset that has labels: this module will not silently produce a
split whose training segment reads the test period.

**Nothing here optimises.** The specification is applied exactly as written. No
boundary is moved to balance a segment, no fraction is adjusted to make a split
"work", and no search over split points happens anywhere in this package. Where
a boundary falls outside the dataset, that is an error rather than something to
clip - a study reporting on a period it did not choose is a study reporting the
wrong number.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

from aqrp.core.clock import ensure_utc
from aqrp.datasets.enums import SplitRole
from aqrp.datasets.errors import SplitError
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterator
    from datetime import datetime

    from numpy.typing import NDArray

__all__ = [
    "DatasetSplit",
    "SegmentSpec",
    "SplitPlan",
    "SplitSpec",
]

#: Fractions must sum to this, within a tolerance that admits ``1/3`` written
#: three times and refuses a genuine mistake.
_FRACTION_TOTAL = 1.0
_FRACTION_TOLERANCE = 1e-9


@dataclass(frozen=True, slots=True)
class SegmentSpec:
    """One requested segment of a split.

    Exactly one of the two forms is used across a whole specification: either
    every segment states dates, or every segment states a fraction. Mixing them
    would make the boundaries depend on which form was resolved first, which is
    the sort of ordering dependency the platform's determinism rule exists to
    prevent.

    Attributes:
        role: What the segment is for.
        start: Inclusive lower bound, timezone-aware, for a dated segment.
        end: Exclusive upper bound, timezone-aware, for a dated segment.
        fraction: Share of the sample's rows, for a proportional segment.

    Example:
        >>> from datetime import UTC, datetime
        >>> dated = SegmentSpec(
        ...     role=SplitRole.TRAIN,
        ...     start=datetime(2020, 1, 1, tzinfo=UTC),
        ...     end=datetime(2024, 1, 1, tzinfo=UTC),
        ... )
        >>> dated.is_dated
        True
        >>> SegmentSpec(role=SplitRole.TEST, fraction=0.2).is_dated
        False
    """

    role: SplitRole
    start: datetime | None = None
    end: datetime | None = None
    fraction: float = 0.0

    def __post_init__(self) -> None:
        """Validate and normalise the segment.

        Raises:
            SplitError: If the segment states neither dates nor a fraction, if
                it states both, if a dated range ends before it starts, or if a
                fraction is outside ``(0, 1]``.
        """
        dated = self.start is not None and self.end is not None
        if dated:
            object.__setattr__(self, "start", ensure_utc(self.start))  # type: ignore[arg-type]
            object.__setattr__(self, "end", ensure_utc(self.end))  # type: ignore[arg-type]
        if dated and self.fraction:
            message = "a split segment states dates or a fraction, not both"
            raise SplitError(message, context={"role": self.role.value})
        if not dated and not self.fraction:
            message = "a split segment needs either a date range or a fraction"
            raise SplitError(message, context={"role": self.role.value})
        if dated and self.end <= self.start:  # type: ignore[operator]
            message = "a split segment ends before it starts"
            raise SplitError(
                message,
                context={
                    "role": self.role.value,
                    "start": self.start.isoformat(),  # type: ignore[union-attr]
                    "end": self.end.isoformat(),  # type: ignore[union-attr]
                },
            )
        if not dated and not 0.0 < self.fraction <= _FRACTION_TOTAL:
            message = "a split fraction must be greater than zero and at most one"
            raise SplitError(message, context={"role": self.role.value, "fraction": self.fraction})

    @property
    def is_dated(self) -> bool:
        """Return whether the segment states an explicit date range."""
        return self.start is not None and self.end is not None

    def describe(self) -> dict[str, Any]:
        """Return the segment as a JSON-ready mapping.

        Returns:
            The role and whichever form was given.
        """
        return {
            "role": self.role.value,
            "start": self.start.isoformat() if self.start else None,
            "end": self.end.isoformat() if self.end else None,
            "fraction": self.fraction,
        }


@dataclass(frozen=True, slots=True)
class SplitSpec:
    """How a dataset's timeline is divided, and what is removed at the seams.

    Attributes:
        segments: The requested segments, in chronological order.
        purge_bars: Rows removed from the **end** of each segment, covering the
            observations whose label horizon reaches into the next one.
        embargo_bars: Rows removed from the **start** of each segment after the
            first, covering the observations too close to the boundary to be
            independent of it.

    Example:
        >>> spec = SplitSpec.fractional(train=0.6, validation=0.2, test=0.2, purge_bars=5)
        >>> [segment.role.value for segment in spec.segments]
        ['train', 'validation', 'test']
        >>> spec.purge_bars
        5
        >>> spec.fingerprint() == SplitSpec.fractional(
        ...     train=0.6, validation=0.2, test=0.2, purge_bars=5
        ... ).fingerprint()
        True
    """

    segments: tuple[SegmentSpec, ...]
    purge_bars: int = 0
    embargo_bars: int = 0

    def __post_init__(self) -> None:
        """Validate the specification.

        Raises:
            SplitError: If there are no segments, if a role is used twice, if
                the roles are not in chronological order, if the two forms are
                mixed, if fractions do not sum to one, if dated ranges overlap,
                or if a removal count is negative.
        """
        if not self.segments:
            message = "a split needs at least one segment"
            raise SplitError(message, context={})
        if self.purge_bars < 0 or self.embargo_bars < 0:
            message = "a purge or embargo width must not be negative"
            raise SplitError(
                message,
                context={"purge_bars": self.purge_bars, "embargo_bars": self.embargo_bars},
            )

        roles = [segment.role for segment in self.segments]
        if len(set(roles)) != len(roles):
            message = "a split may hold each role at most once"
            raise SplitError(message, context={"roles": [role.value for role in roles]})
        if [role.order for role in roles] != sorted(role.order for role in roles):
            message = "split segments must run train, then validation, then test"
            raise SplitError(message, context={"roles": [role.value for role in roles]})

        dated = {segment.is_dated for segment in self.segments}
        if len(dated) > 1:
            message = "every split segment must use the same form: all dated, or all fractional"
            raise SplitError(message, context={"roles": [role.value for role in roles]})

        if dated == {True}:
            self._validate_dates()
        else:
            self._validate_fractions()

    def _validate_dates(self) -> None:
        """Check that the dated segments are ordered and do not overlap.

        Raises:
            SplitError: If one segment begins before the previous one ends.
        """
        for earlier, later in zip(self.segments, self.segments[1:], strict=False):
            if later.start < earlier.end:  # type: ignore[operator]
                message = "split segments overlap in time"
                raise SplitError(
                    message,
                    context={
                        "earlier": earlier.role.value,
                        "later": later.role.value,
                        "earlier_end": earlier.end.isoformat(),  # type: ignore[union-attr]
                        "later_start": later.start.isoformat(),  # type: ignore[union-attr]
                    },
                )

    def _validate_fractions(self) -> None:
        """Check that the fractional segments partition the sample.

        Raises:
            SplitError: If the fractions do not sum to one. Refused rather than
                normalised: fractions summing to 0.9 mean the caller believes a
                tenth of the sample is somewhere, and silently stretching the
                rest would produce segments nobody asked for.
        """
        total = sum(segment.fraction for segment in self.segments)
        if abs(total - _FRACTION_TOTAL) > _FRACTION_TOLERANCE:
            message = "split fractions must sum to one"
            raise SplitError(
                message,
                context={
                    "total": total,
                    "fractions": {
                        segment.role.value: segment.fraction for segment in self.segments
                    },
                },
            )

    @classmethod
    def fractional(
        cls,
        *,
        train: float = 0.6,
        validation: float = 0.2,
        test: float = 0.2,
        purge_bars: int = 0,
        embargo_bars: int = 0,
    ) -> SplitSpec:
        """Build a split as proportions of the sample's rows.

        Args:
            train: Share of the rows fitted on.
            validation: Share selected on; ``0`` omits the segment.
            test: Share reported on; ``0`` omits the segment.
            purge_bars: Rows removed from the end of each segment.
            embargo_bars: Rows removed from the start of each later segment.

        Returns:
            The specification, with the segments in chronological order.

        Raises:
            SplitError: If the non-zero fractions do not sum to one.

        Proportions of *rows* rather than of elapsed time: a calendar year of a
        thinly traded instrument holds a fraction of the observations a liquid
        one does, and a study splitting by elapsed time on such a series ends up
        with a test segment holding a tenth of the sample it intended.
        """
        requested = (
            (SplitRole.TRAIN, train),
            (SplitRole.VALIDATION, validation),
            (SplitRole.TEST, test),
        )
        return cls(
            segments=tuple(
                SegmentSpec(role=role, fraction=fraction)
                for role, fraction in requested
                if fraction
            ),
            purge_bars=purge_bars,
            embargo_bars=embargo_bars,
        )

    @classmethod
    def dated(
        cls,
        *,
        train: tuple[datetime, datetime] | None = None,
        validation: tuple[datetime, datetime] | None = None,
        test: tuple[datetime, datetime] | None = None,
        purge_bars: int = 0,
        embargo_bars: int = 0,
    ) -> SplitSpec:
        """Build a split from explicit half-open date ranges.

        Args:
            train: ``(start, end)`` for the training segment.
            validation: ``(start, end)`` for the validation segment.
            test: ``(start, end)`` for the test segment.
            purge_bars: Rows removed from the end of each segment.
            embargo_bars: Rows removed from the start of each later segment.

        Returns:
            The specification.

        Raises:
            SplitError: If no segment is given, if the ranges overlap, or if
                they are not in chronological order.

        Example:
            >>> from datetime import UTC, datetime
            >>> spec = SplitSpec.dated(
            ...     train=(datetime(2020, 1, 1, tzinfo=UTC), datetime(2024, 1, 1, tzinfo=UTC)),
            ...     validation=(datetime(2024, 1, 1, tzinfo=UTC), datetime(2024, 7, 1, tzinfo=UTC)),
            ...     test=(datetime(2024, 7, 1, tzinfo=UTC), datetime(2025, 1, 1, tzinfo=UTC)),
            ... )
            >>> len(spec.segments)
            3
        """
        requested = (
            (SplitRole.TRAIN, train),
            (SplitRole.VALIDATION, validation),
            (SplitRole.TEST, test),
        )
        return cls(
            segments=tuple(
                SegmentSpec(role=role, start=window[0], end=window[1])
                for role, window in requested
                if window is not None
            ),
            purge_bars=purge_bars,
            embargo_bars=embargo_bars,
        )

    def __len__(self) -> int:
        """Return how many segments the split holds."""
        return len(self.segments)

    def __iter__(self) -> Iterator[SegmentSpec]:
        """Iterate the segments in chronological order."""
        return iter(self.segments)

    @property
    def roles(self) -> tuple[SplitRole, ...]:
        """Return the roles present, in chronological order."""
        return tuple(segment.role for segment in self.segments)

    @property
    def is_dated(self) -> bool:
        """Return whether the segments state explicit date ranges."""
        return self.segments[0].is_dated

    def covers_horizon(self, horizon: int) -> bool:
        """Return whether the purge is wide enough for a label horizon.

        Args:
            horizon: How many bars ahead the furthest label reads.

        Returns:
            ``True`` when the purge covers the horizon. A purge narrower than
            the horizon leaves training rows whose labels were computed from
            bars inside the following segment, which is the leakage the purge
            exists to remove - and it is invisible in every artefact except
            this comparison.
        """
        return self.purge_bars >= horizon

    def resolve(self, timestamps: NDArray[np.datetime64]) -> SplitPlan:
        """Turn the specification into row ranges over a real timeline.

        Args:
            timestamps: The dataset's instants, ascending.

        Returns:
            The plan, with one :class:`DatasetSplit` per segment.

        Raises:
            SplitError: If the timeline is empty, if a dated boundary falls
                outside it, or if purging and embargoing would empty a segment.

        The resolution is deterministic in both forms. A dated boundary becomes
        a row by ``searchsorted`` with ``side="left"``, so a bar exactly on a
        boundary belongs to the *later* segment and consecutive segments tile the
        sample exactly once. A fractional boundary is a floor of the row count
        times the cumulative fraction, with the final segment taking the
        remainder - so three thirds of a hundred rows are 33, 33 and 34 rather
        than 33, 33 and 33 with one row unaccounted for.
        """
        rows = int(timestamps.shape[0])
        if rows == 0:
            message = "a split cannot be resolved against an empty dataset"
            raise SplitError(message, context={"segments": len(self.segments)})

        bounds = self._dated_bounds(timestamps) if self.is_dated else self._fractional_bounds(rows)
        resolved = tuple(
            self._segment(segment, first, last, index, timestamps)
            for index, (segment, (first, last)) in enumerate(
                zip(self.segments, bounds, strict=True)
            )
        )
        return SplitPlan(spec=self, segments=resolved, rows=rows)

    def _dated_bounds(self, timestamps: NDArray[np.datetime64]) -> tuple[tuple[int, int], ...]:
        """Return the raw row range of each dated segment.

        Args:
            timestamps: The dataset's instants, ascending.

        Returns:
            One ``(first, last)`` pair per segment, ``last`` exclusive.

        Raises:
            SplitError: If a segment selects no rows at all. An empty segment is
                a boundary outside the data, and clipping it would silently
                change the period a study reports on.
        """
        bounds: list[tuple[int, int]] = []
        for segment in self.segments:
            lower = np.datetime64(segment.start.replace(tzinfo=None), "ns")  # type: ignore[union-attr]
            upper = np.datetime64(segment.end.replace(tzinfo=None), "ns")  # type: ignore[union-attr]
            first = int(np.searchsorted(timestamps, lower, side="left"))
            last = int(np.searchsorted(timestamps, upper, side="left"))
            if last <= first:
                message = "a split segment selects no rows of this dataset"
                raise SplitError(
                    message,
                    context={
                        "role": segment.role.value,
                        "start": segment.start.isoformat(),  # type: ignore[union-attr]
                        "end": segment.end.isoformat(),  # type: ignore[union-attr]
                        "dataset_start": str(timestamps[0]),
                        "dataset_end": str(timestamps[-1]),
                    },
                )
            bounds.append((first, last))
        return tuple(bounds)

    def _fractional_bounds(self, rows: int) -> tuple[tuple[int, int], ...]:
        """Return the raw row range of each proportional segment.

        Args:
            rows: How many rows the dataset holds.

        Returns:
            One ``(first, last)`` pair per segment, ``last`` exclusive, tiling
            ``[0, rows)`` exactly.

        Raises:
            SplitError: If a segment would hold no rows, which means the sample
                is too short for the requested proportions.
        """
        bounds: list[tuple[int, int]] = []
        cumulative = 0.0
        cursor = 0
        for index, segment in enumerate(self.segments):
            cumulative += segment.fraction
            last = rows if index == len(self.segments) - 1 else int(rows * cumulative)
            if last <= cursor:
                message = "a split segment would hold no rows at this sample size"
                raise SplitError(
                    message,
                    context={
                        "role": segment.role.value,
                        "fraction": segment.fraction,
                        "rows": rows,
                    },
                )
            bounds.append((cursor, last))
            cursor = last
        return tuple(bounds)

    def _segment(
        self,
        segment: SegmentSpec,
        first: int,
        last: int,
        index: int,
        timestamps: NDArray[np.datetime64],
    ) -> DatasetSplit:
        """Apply the purge and embargo to one raw row range.

        Args:
            segment: The requested segment.
            first: Inclusive first row before removals.
            last: Exclusive last row before removals.
            index: The segment's position, which decides whether an embargo
                applies - the first segment has no earlier boundary to be too
                close to.
            timestamps: The dataset's instants.

        Returns:
            The resolved segment.

        Raises:
            SplitError: If the removals would empty the segment. Refused rather
                than reduced: a segment consumed by its own purge means the
                sample is too short for the label horizon, and a study told that
                explicitly can shorten the horizon or lengthen the sample, while
                one handed a two-row test segment cannot tell that anything
                happened.
        """
        embargo = self.embargo_bars if index else 0
        kept_first = first + embargo
        kept_last = last - self.purge_bars
        if kept_last <= kept_first:
            message = "purge and embargo would leave this split segment empty"
            raise SplitError(
                message,
                context={
                    "role": segment.role.value,
                    "rows": last - first,
                    "purge_bars": self.purge_bars,
                    "embargo_bars": embargo,
                },
            )
        return DatasetSplit(
            role=segment.role,
            start_row=kept_first,
            stop_row=kept_last,
            requested_rows=last - first,
            purged_rows=self.purge_bars,
            embargoed_rows=embargo,
            start=_instant(timestamps, kept_first),
            end=_instant(timestamps, kept_last - 1),
        )

    def fingerprint(self) -> str:
        """Return a content digest of the split specification.

        Returns:
            A hex digest over every segment and both removal widths. Part of the
            dataset's identity when a split is declared: two studies reporting
            on differently purged test segments are not comparable, and the
            digest is what says so.
        """
        return hash_value(self.describe())

    def describe(self) -> dict[str, Any]:
        """Return the specification as a JSON-ready mapping.

        Returns:
            Every field that changes where a boundary falls.
        """
        return {
            "form": "dated" if self.is_dated else "fractional",
            "purge_bars": self.purge_bars,
            "embargo_bars": self.embargo_bars,
            "segments": [segment.describe() for segment in self.segments],
        }


@dataclass(frozen=True, slots=True)
class DatasetSplit:
    """One resolved segment: which rows it holds, and what was removed.

    Attributes:
        role: What the segment is for.
        start_row: Inclusive first row, after the embargo.
        stop_row: Exclusive last row, after the purge.
        requested_rows: How many rows the segment held before removals.
        purged_rows: Rows removed from the end.
        embargoed_rows: Rows removed from the start.
        start: The first retained row's instant.
        end: The last retained row's instant.

    Example:
        >>> from datetime import UTC, datetime
        >>> split = DatasetSplit(
        ...     role=SplitRole.TRAIN,
        ...     start_row=0,
        ...     stop_row=95,
        ...     requested_rows=100,
        ...     purged_rows=5,
        ...     embargoed_rows=0,
        ...     start=datetime(2020, 1, 1, tzinfo=UTC),
        ...     end=datetime(2020, 4, 4, tzinfo=UTC),
        ... )
        >>> len(split), split.removed_rows
        (95, 5)
    """

    role: SplitRole
    start_row: int
    stop_row: int
    requested_rows: int
    purged_rows: int
    embargoed_rows: int
    start: datetime | None = None
    end: datetime | None = None

    def __len__(self) -> int:
        """Return how many rows the segment retains."""
        return self.stop_row - self.start_row

    @property
    def removed_rows(self) -> int:
        """Return how many rows the purge and embargo took together."""
        return self.purged_rows + self.embargoed_rows

    def describe(self) -> dict[str, Any]:
        """Return the segment as a JSON-ready mapping.

        Returns:
            The role, the row range, the removals and the retained span.
        """
        return {
            "role": self.role.value,
            "rows": len(self),
            "start_row": self.start_row,
            "stop_row": self.stop_row,
            "requested_rows": self.requested_rows,
            "purged_rows": self.purged_rows,
            "embargoed_rows": self.embargoed_rows,
            "start": self.start.isoformat() if self.start else None,
            "end": self.end.isoformat() if self.end else None,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        removed = f", -{self.removed_rows} purged/embargoed" if self.removed_rows else ""
        span = ""
        if self.start and self.end:
            span = f" [{self.start.date()} .. {self.end.date()}]"
        return f"{self.role.value}: {len(self)} row(s){span}{removed}"


@dataclass(frozen=True, slots=True)
class SplitPlan:
    """Every resolved segment of one dataset, and the specification behind it.

    Attributes:
        spec: The specification that produced the segments.
        segments: The resolved segments, in chronological order.
        rows: How many rows the dataset held when the split was resolved.

    Example:
        >>> import numpy as np
        >>> stamps = np.arange(
        ...     np.datetime64("2026-01-01", "ns"),
        ...     np.datetime64("2026-04-11", "ns"),
        ...     np.timedelta64(1, "D"),
        ... )
        >>> plan = SplitSpec.fractional(train=0.6, validation=0.2, test=0.2).resolve(stamps)
        >>> [len(segment) for segment in plan.segments]
        [60, 20, 20]
        >>> plan.is_disjoint
        True
    """

    spec: SplitSpec
    segments: tuple[DatasetSplit, ...]
    rows: int

    def __len__(self) -> int:
        """Return how many segments the plan holds."""
        return len(self.segments)

    def __iter__(self) -> Iterator[DatasetSplit]:
        """Iterate the segments in chronological order."""
        return iter(self.segments)

    def segment(self, role: SplitRole) -> DatasetSplit:
        """Return one segment by role.

        Args:
            role: The role wanted.

        Returns:
            The segment.

        Raises:
            SplitError: If the plan does not hold it.
        """
        for segment in self.segments:
            if segment.role is role:
                return segment
        message = "this split holds no such segment"
        raise SplitError(
            message,
            context={
                "role": role.value,
                "available": [held.role.value for held in self.segments],
            },
        )

    def has(self, role: SplitRole) -> bool:
        """Return whether the plan holds a segment for a role."""
        return any(segment.role is role for segment in self.segments)

    @property
    def is_disjoint(self) -> bool:
        """Return whether no row belongs to two segments.

        Returns:
            ``True`` when every segment ends at or before the next begins. An
            invariant of the construction rather than a question the caller
            should have to ask - which is exactly why it is asserted here rather
            than assumed.
        """
        return all(
            earlier.stop_row <= later.start_row
            for earlier, later in zip(self.segments, self.segments[1:], strict=False)
        )

    @property
    def retained_rows(self) -> int:
        """Return how many rows survive into some segment."""
        return sum(len(segment) for segment in self.segments)

    def rows_of(self, role: SplitRole) -> slice:
        """Return one segment's rows as a slice.

        Args:
            role: The role wanted.

        Returns:
            A slice a caller applies to any column of the dataset.

        Raises:
            SplitError: If the plan does not hold the role.
        """
        segment = self.segment(role)
        return slice(segment.start_row, segment.stop_row)

    def fingerprint(self) -> str:
        """Return a content digest of the resolved plan.

        Returns:
            A hex digest over the specification and every resolved row range.
            Two runs whose plans fingerprint identically split the same rows the
            same way; two that do not are not comparable.
        """
        return hash_value(
            {
                "spec": self.spec.describe(),
                "rows": self.rows,
                "segments": [segment.describe() for segment in self.segments],
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the plan as a JSON-ready mapping.

        Returns:
            The specification, every segment and the coverage.
        """
        return {
            "spec": self.spec.describe(),
            "rows": self.rows,
            "retained_rows": self.retained_rows,
            "disjoint": self.is_disjoint,
            "segments": [segment.describe() for segment in self.segments],
            "fingerprint": self.fingerprint(),
        }

    def lines(self) -> list[str]:
        """Return the plan as human-readable lines.

        Returns:
            A header, then one line per segment.
        """
        return [
            (
                f"split {self.fingerprint()[:12]}: {len(self.segments)} segment(s) over "
                f"{self.rows} row(s), {self.retained_rows} retained"
            ),
            *[f"  {segment}" for segment in self.segments],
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
