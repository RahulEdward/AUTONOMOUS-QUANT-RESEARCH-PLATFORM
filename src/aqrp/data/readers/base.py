"""The reader contract and the rejection taxonomy.

A reader turns a source into a stream of :class:`~aqrp.domain.chunks.BarChunk`.
That is the whole contract: one method, yielding chunks, and one method
describing what the source looks like without reading it.

**Every reader streams.** None of them has a "load it all" mode, and that is
deliberate. A method that returns a list is a method someone will call on a
40 GB file, and the resulting out-of-memory kill will be blamed on the machine.
A caller that genuinely wants everything concatenates the stream and has said
so explicitly.

**Rejection, not exception.** A single malformed row in a hundred million must
not abort the load. Bad rows are counted, classified and sampled; the loader
decides whether the *rate* of rejection is acceptable. An exception per bad row
would make a file with a 0.001% error rate unloadable, and dropping them
silently would make a file with a 40% error rate look fine.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from aqrp.data.progress import CancellationToken
    from aqrp.domain.chunks import BarChunk

__all__ = [
    "BarReader",
    "RejectionKind",
    "RejectionLog",
    "SourceInfo",
    "chunk_capacity",
]

#: Rejected rows retained as examples per kind. Enough to see the pattern -
#: one sample answers "what does a bad row look like?" and five answer "is it
#: always the same thing?" - without a corrupt file producing a report larger
#: than the data.
MAX_SAMPLES_PER_KIND = 5


def chunk_capacity(rows_per_chunk: int, budget: int, done: int) -> int:
    """Return how many rows the next chunk may hold.

    Args:
        rows_per_chunk: The caller's preferred chunk size.
        budget: The reader's row budget, or ``0`` for unlimited.
        done: Rows already emitted.

    Returns:
        The smaller of the chunk size and what is left of the budget.

    A budget shrinks the chunk rather than merely stopping between chunks:
    sampling 500 rows out of a hundred million must read 500 rows, not the
    whole first chunk, and must return exactly 500 rather than the next
    multiple of the chunk size. Shared by every row-wise reader, so a budget
    means the same thing whatever the source is.

    Example:
        >>> chunk_capacity(65_536, 500, 0)
        500
        >>> chunk_capacity(64, 500, 480)
        20
        >>> chunk_capacity(64, 0, 480)
        64
    """
    if not budget:
        return rows_per_chunk
    return min(rows_per_chunk, budget - done)


class RejectionKind(enum.StrEnum):
    """Why a row could not become a bar.

    A closed vocabulary, because the *distribution* of rejections is the
    diagnosis. Ten thousand ``UNPARSEABLE_NUMBER`` rejections mean the decimal
    separator was misdetected; ten thousand ``SHORT_ROW`` mean the delimiter
    was. A single "bad row" count would leave both looking identical.
    """

    #: Fewer fields than the mapping expects - usually a delimiter mistake, or
    #: a truncated final line.
    SHORT_ROW = "short_row"
    #: A price or volume cell that is not a number in the source's convention.
    UNPARSEABLE_NUMBER = "unparseable_number"
    #: A timestamp cell that does not match the inferred format.
    UNPARSEABLE_TIMESTAMP = "unparseable_timestamp"
    #: A required cell was empty.
    MISSING_VALUE = "missing_value"
    #: ``high < low``, or open/close outside the range. Impossible rather than
    #: merely suspicious, so the row is dropped rather than flagged.
    INVALID_OHLC = "invalid_ohlc"
    #: A negative price. Rejected here rather than flagged because no
    #: instrument this platform handles can quote below zero, and a negative
    #: price poisons every downstream return calculation.
    NEGATIVE_PRICE = "negative_price"
    #: Negative volume.
    NEGATIVE_VOLUME = "negative_volume"
    #: A non-finite value - NaN or infinity, which some exports write for a
    #: missing print.
    NON_FINITE = "non_finite"
    #: A timestamp after the load's clock. A bar from the future is always a
    #: format or timezone error, never data.
    FUTURE_TIMESTAMP = "future_timestamp"
    #: A timestamp before any plausible market date.
    IMPLAUSIBLE_TIMESTAMP = "implausible_timestamp"
    #: A row that is entirely blank, or a repeated header. Counted separately
    #: because it is usually benign - a trailing newline, a file concatenated
    #: from several exports - and lumping it in would inflate the error rate.
    STRUCTURAL = "structural"


@dataclass(slots=True)
class RejectionLog:
    """What a reader could not use, and why.

    Attributes:
        counts: Rejections per kind.
        samples: Up to :data:`MAX_SAMPLES_PER_KIND` example rows per kind,
            each with its source line number.
        accepted: Rows that became bars.
        first_line: Source line of the first rejection, for a quick look.

    Example:
        >>> log = RejectionLog()
        >>> log.accept(100)
        >>> log.reject(RejectionKind.SHORT_ROW, line=42, text="1,2")
        >>> log.total, round(log.rate, 4)
        (1, 0.0099)
        >>> log.dominant_kind
        <RejectionKind.SHORT_ROW: 'short_row'>
    """

    counts: dict[RejectionKind, int] = field(default_factory=dict)
    samples: dict[RejectionKind, list[dict[str, Any]]] = field(default_factory=dict)
    accepted: int = 0
    first_line: int | None = None

    @property
    def total(self) -> int:
        """Return how many rows were rejected."""
        return sum(self.counts.values())

    @property
    def rate(self) -> float:
        """Return the share of examined rows that were rejected.

        Returns:
            A fraction in ``[0, 1]``, or ``0.0`` when nothing was examined.
            The number the loader thresholds on: an absolute count means
            nothing without knowing the denominator.
        """
        examined = self.accepted + self.total
        return self.total / examined if examined else 0.0

    @property
    def dominant_kind(self) -> RejectionKind | None:
        """Return the most frequent rejection, or ``None``.

        Returns:
            The kind to look at first. A load that fails its threshold names
            this in the error, because it is almost always the actual cause -
            one misdetected separator produces one dominant kind.
        """
        if not self.counts:
            return None
        return max(self.counts, key=lambda kind: self.counts[kind])

    def accept(self, count: int = 1) -> None:
        """Record accepted rows.

        Args:
            count: How many.
        """
        self.accepted += count

    def reject(self, kind: RejectionKind, *, line: int, text: str = "", detail: str = "") -> None:
        """Record a rejected row.

        Args:
            kind: Why it was rejected.
            line: One-based source line number.
            text: The raw row, truncated when stored.
            detail: Extra explanation, such as which column failed.
        """
        self.counts[kind] = self.counts.get(kind, 0) + 1
        if self.first_line is None:
            self.first_line = line

        stored = self.samples.setdefault(kind, [])
        if len(stored) < MAX_SAMPLES_PER_KIND:
            sample_length = 200
            stored.append(
                {
                    "line": line,
                    "text": text[:sample_length],
                    "detail": detail,
                }
            )

    def merge(self, other: RejectionLog) -> None:
        """Fold another log into this one.

        Args:
            other: The log to absorb - typically one worker's share of a
                parallel load.

        Samples are merged up to the per-kind cap, so a parallel load's report
        looks the same as a serial one's rather than holding N times as many
        examples.
        """
        self.accepted += other.accepted
        for kind, count in other.counts.items():
            self.counts[kind] = self.counts.get(kind, 0) + count
        for kind, samples in other.samples.items():
            stored = self.samples.setdefault(kind, [])
            room = MAX_SAMPLES_PER_KIND - len(stored)
            if room > 0:
                stored.extend(samples[:room])
        if other.first_line is not None:
            self.first_line = (
                other.first_line
                if self.first_line is None
                else min(self.first_line, other.first_line)
            )

    def describe(self) -> dict[str, Any]:
        """Return the log as a JSON-ready mapping.

        Returns:
            Counts, rate and samples, for the load report.
        """
        return {
            "accepted": self.accepted,
            "rejected": self.total,
            "rate": round(self.rate, 6),
            "dominant": self.dominant_kind.value if self.dominant_kind else None,
            "first_line": self.first_line,
            "counts": {kind.value: count for kind, count in sorted(self.counts.items())},
            "samples": {kind.value: samples for kind, samples in sorted(self.samples.items())},
        }

    def summary(self) -> str:
        """Return a one-line human summary.

        Returns:
            For example ``rejected 12 of 1,000,012 rows (0.001%), mostly
            short_row``.
        """
        if not self.total:
            return f"accepted all {self.accepted:,} rows"
        dominant = self.dominant_kind
        tail = f", mostly {dominant.value}" if dominant else ""
        return (
            f"rejected {self.total:,} of {self.accepted + self.total:,} rows "
            f"({self.rate:.3%}){tail}"
        )


@dataclass(frozen=True, slots=True)
class SourceInfo:
    """What a reader can say about a source without reading it.

    Attributes:
        path: Where the source lives.
        size_bytes: Its size on disk, ``0`` when not applicable.
        estimated_rows: Approximate row count, or ``None`` when it cannot be
            estimated. Used only to drive a progress bar, never as a fact:
            a compressed source's row count is genuinely unknown until read,
            and a fabricated one produces a bar that jumps backwards.
        columns: Column names the source declares, empty when it declares none.
        exact: Whether ``estimated_rows`` is exact. Parquet knows precisely;
            a CSV is extrapolated from a sample.
        detail: Format-specific facts, for the report.
    """

    path: Path
    size_bytes: int = 0
    estimated_rows: int | None = None
    columns: tuple[str, ...] = ()
    exact: bool = False
    detail: dict[str, Any] = field(default_factory=dict, compare=False)

    def describe(self) -> dict[str, Any]:
        """Return the info as a JSON-ready mapping."""
        return {
            "path": str(self.path),
            "size_bytes": self.size_bytes,
            "size_mib": round(self.size_bytes / (1024 * 1024), 3),
            "estimated_rows": self.estimated_rows,
            "rows_are_exact": self.exact,
            "columns": list(self.columns),
            **self.detail,
        }


@runtime_checkable
class BarReader(Protocol):
    """Turns one source into a stream of bar chunks."""

    @property
    def rejections(self) -> RejectionLog:
        """Return what this reader could not use.

        Returns:
            The log, populated as reading proceeds. Read after the stream is
            exhausted; reading it earlier gives a partial picture, which is
            correct but rarely what a caller means.
        """
        ...

    def inspect(self) -> SourceInfo:
        """Describe the source without reading its rows.

        Returns:
            Size, estimated row count and declared columns.

        Raises:
            ValidationError: If the source cannot be opened or understood.
        """
        ...

    def read(
        self,
        *,
        rows_per_chunk: int = 65_536,
        token: CancellationToken | None = None,
    ) -> Iterator[BarChunk]:
        """Stream the source as chunks.

        Args:
            rows_per_chunk: Target rows per chunk. The final chunk may be
                shorter; no other chunk is.
            token: Cooperative cancellation, checked at each chunk boundary.

        Yields:
            Chunks in source order.

        Raises:
            ValidationError: If the source cannot be read at all.
            LoadCancelled: If the token is cancelled.
        """
        ...
