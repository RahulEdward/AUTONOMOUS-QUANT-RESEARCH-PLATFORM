"""Where a research dataset's raw bars come from, stated as a contract.

The dataset engine must be able to build the same dataset from a CSV file, a
Parquet partition, a relational store, a vendor API or a fixture written by a
test, and it must not contain a single line that knows which of those it is
talking to. :class:`DatasetSource` is that boundary.

**It is deliberately narrower than any implementation.** Four members: what the
source is, which symbols it holds, what range it holds them over, and a read of
a half-open window. Module 006's loader has thirty; a port that mirrored them
would oblige every in-memory double to implement sniffing.

**The guarantees live here, not in an adapter.** A read of ``[start, end)``
returns bars whose timestamp satisfies ``start <= t < end``, in ascending time
order, with no bar whose interval has not closed by ``end``. Those are the same
two properties :mod:`aqrp.ports.market_data` states for
:class:`~aqrp.ports.market_data.BarRepository`, for the same reason: consecutive
requests must tile a period exactly once, or a walk-forward split leaks one bar
across its boundary.

**Auxiliary columns are a second, optional protocol.** Most sources supply
timestamps and OHLCV and nothing else; a few supply spread, tick volume, open
interest or a settlement price. Making that part of the main protocol would
force every source to implement a method returning an empty mapping, so
:class:`AuxiliarySource` is separate and the builder asks whether a source
satisfies it.

**A source has an identity, and the identity is part of the dataset's.** Two
datasets built from the same symbols over the same range from two different
vendors are two datasets, and a study that recorded only the symbols cannot tell
them apart. :class:`SourceIdentity` carries the name, an optional version and an
optional revision - the last for a source that is *rewritten* rather than
appended to, which is the change no coverage query can detect.

Nothing in this module reaches for data. :class:`InMemorySource` is the
in-memory double the rest of the package is developed against; the vendor
adapters live in :mod:`aqrp.data` and in layer 7, where the knowledge that a
file has a delimiter belongs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

import numpy as np

from aqrp.core.errors import NotFoundError, ValidationError
from aqrp.datasets.errors import AlignmentError
from aqrp.domain.chunks import empty_chunk
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import datetime

    from numpy.typing import NDArray

    from aqrp.domain.chunks import BarChunk

__all__ = [
    "AuxiliarySource",
    "DatasetSource",
    "InMemorySource",
    "SourceIdentity",
]


@dataclass(frozen=True, slots=True)
class SourceIdentity:
    """What a source is, in a form a manifest can record.

    Attributes:
        name: The source's stable name - a vendor, a store, a fixture. Lower
            case and stripped, because it becomes part of a cache key and two
            spellings of one source would be two cache entries for one dataset.
        version: The source's own version, where it publishes one.
        revision: A digest or generation marker for the *contents*. The field
            that matters most and the one most often absent: a vendor who
            restates six months of history leaves the symbols, the timeframe and
            the coverage unchanged, so nothing else in the record can detect it.
        notes: Anything a reader would want that the fields do not carry.

    Example:
        >>> identity = SourceIdentity(name="Fixture", version="1.0")
        >>> identity.name
        'fixture'
        >>> identity.fingerprint() == SourceIdentity(name="fixture", version="1.0").fingerprint()
        True
        >>> identity.fingerprint() == SourceIdentity(name="fixture", version="1.1").fingerprint()
        False
    """

    name: str
    version: str = ""
    revision: str = ""
    notes: str = ""

    def __post_init__(self) -> None:
        """Normalise the name and check that there is one.

        Raises:
            ValidationError: If the name is empty. A source with no name cannot
                be matched back to the data it produced, which is the one thing
                the record exists to do.
        """
        object.__setattr__(self, "name", self.name.strip().lower())
        if not self.name:
            message = "a dataset source must name itself"
            raise ValidationError(message, context={"notes": self.notes})

    @property
    def is_pinned(self) -> bool:
        """Return whether the source can prove its contents did not change.

        Returns:
            ``True`` when a :attr:`revision` is recorded. A source without one
            can still back a dataset; what it cannot do is support a claim that
            a rebuild reproduced the original, because a silent restatement is
            invisible to every other field.
        """
        return bool(self.revision)

    def fingerprint(self) -> str:
        """Return a content digest of the identity.

        Returns:
            A hex digest over the name, version and revision. ``notes`` is
            excluded: a source described differently is the same source, which is
            the opposite of the rule
            :class:`~aqrp.instruments.pipeline.PreparationSpec` follows, because
            there the note describes a *decision* and here it describes a fact.
        """
        return hash_value({"name": self.name, "version": self.version, "revision": self.revision})

    def describe(self) -> dict[str, Any]:
        """Return the identity as a JSON-ready mapping.

        Returns:
            Every field, plus the fingerprint and whether it is pinned.
        """
        return {
            "name": self.name,
            "version": self.version,
            "revision": self.revision,
            "notes": self.notes,
            "pinned": self.is_pinned,
            "fingerprint": self.fingerprint(),
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        parts = [self.name]
        if self.version:
            parts.append(f"v{self.version}")
        if self.revision:
            parts.append(f"@{self.revision[:12]}")
        return " ".join(parts)


@runtime_checkable
class DatasetSource(Protocol):
    """Read access to the raw bars a research dataset is built from.

    Four members, and no more. An implementation may be a file reader, a
    database, a vendor client or an in-memory fixture; the dataset engine cannot
    tell, and that is the point.

    Implementations must guarantee, for every read:

    * **Half-open ranges.** ``start <= timestamp < end``, so consecutive reads
      tile a period exactly once.
    * **Ascending order.** Bars are returned in non-decreasing time order.
    * **No look-ahead.** No bar whose interval has not closed by ``end``.
    * **Determinism.** Two reads of one window return identical bars, or the
      source's :attr:`~SourceIdentity.revision` changes.
    """

    @property
    def identity(self) -> SourceIdentity:
        """Return what this source is, for the dataset's manifest."""
        ...

    def symbols(self) -> Sequence[str]:
        """Return every symbol the source can supply.

        Returns:
            Canonical symbols in sorted order, so a universe resolved from a
            source is the same universe on every machine.
        """
        ...

    def coverage(self, symbol: str, timeframe: str) -> tuple[datetime, datetime] | None:
        """Return what the source holds for a symbol and timeframe.

        Args:
            symbol: The instrument.
            timeframe: The canonical timeframe name, such as ``1h``.

        Returns:
            The ``(first, last)`` bar instants, or ``None`` when nothing is
            held. Consulted before a read so that a requested period outside
            coverage is reported as a configuration mistake rather than silently
            producing a short sample.
        """
        ...

    def read(self, symbol: str, timeframe: str, start: datetime, end: datetime) -> BarChunk:
        """Return the bars for a half-open window.

        Args:
            symbol: The instrument.
            timeframe: The canonical timeframe name.
            start: Inclusive lower bound, timezone-aware.
            end: Exclusive upper bound, timezone-aware.

        Returns:
            The bars, ascending. An empty chunk is a valid answer for a period
            with no data and is not an error - a market holiday is not a
            failure.

        Raises:
            NotFoundError: If the symbol and timeframe are not held at all,
                which is a different thing from being held but empty over the
                requested window.
        """
        ...


@runtime_checkable
class AuxiliarySource(Protocol):
    """A source that supplies vendor columns alongside the bars.

    Separate from :class:`DatasetSource` because most sources have nothing to
    put here, and a protocol member that every implementation satisfies by
    returning an empty mapping is a member that teaches a reader nothing.
    """

    def auxiliary(
        self, symbol: str, timeframe: str, start: datetime, end: datetime
    ) -> Mapping[str, NDArray[np.float64]]:
        """Return the auxiliary columns for a half-open window.

        Args:
            symbol: The instrument.
            timeframe: The canonical timeframe name.
            start: Inclusive lower bound, timezone-aware.
            end: Exclusive upper bound, timezone-aware.

        Returns:
            Column name to values, each aligned one-for-one with the bars the
            corresponding :meth:`DatasetSource.read` returns. A source that has
            none for this window returns an empty mapping.
        """
        ...


@dataclass(frozen=True, slots=True)
class InMemorySource:
    """A source over bars that have already been loaded.

    The in-memory double the rest of this package is developed against, and the
    adapter a caller uses when it assembled its own series - from Module 010's
    continuous futures preparation, from Module 009's resampler, or from a
    fixture. It is not a vendor adapter and holds no knowledge of files.

    Attributes:
        bars: ``(symbol, timeframe)`` to that series' bars, ascending.
        columns: ``(symbol, timeframe)`` to auxiliary columns aligned to those
            bars.
        identity: What to record about this source. Its default revision is
            derived from the bars themselves, so an in-memory source is pinned
            without the caller doing anything - which is what makes a fixture-
            backed dataset reproducible.

    Example:
        >>> import numpy as np
        >>> from datetime import UTC, datetime
        >>> from aqrp.domain.chunks import BarChunk
        >>> stamps = np.array(["2026-01-01", "2026-01-02"], dtype="datetime64[ns]")
        >>> chunk = BarChunk.from_arrays(
        ...     stamps, [1.0, 2.0], [1.5, 2.5], [0.5, 1.5], [1.2, 2.2], [10.0, 20.0]
        ... )
        >>> source = InMemorySource(bars={("EURUSD", "1d"): chunk})
        >>> list(source.symbols())
        ['EURUSD']
        >>> len(
        ...     source.read(
        ...         "EURUSD",
        ...         "1d",
        ...         datetime(2026, 1, 1, tzinfo=UTC),
        ...         datetime(2026, 1, 2, tzinfo=UTC),
        ...     )
        ... )
        1
        >>> source.identity.is_pinned
        True
    """

    bars: Mapping[tuple[str, str], BarChunk]
    columns: Mapping[tuple[str, str], Mapping[str, NDArray[np.float64]]] = field(
        default_factory=dict
    )
    identity: SourceIdentity = field(default_factory=lambda: SourceIdentity(name="memory"))

    def __post_init__(self) -> None:
        """Validate the series and derive a content revision.

        Raises:
            AlignmentError: If a series is not time-ordered. Refused at
                construction rather than at read time: an unordered source
                produces an aligned dataset whose rows are in the wrong order,
                and every statistic computed from it is plausible.
            ValidationError: If an auxiliary column does not match its series.
        """
        for key, chunk in self.bars.items():
            if not chunk.is_sorted:
                message = "a dataset source must supply time-ordered bars"
                raise AlignmentError(
                    message, context={"symbol": key[0], "timeframe": key[1], "bars": len(chunk)}
                )
        for key, mapping in self.columns.items():
            chunk = self.bars.get(key, empty_chunk())
            for name, values in mapping.items():
                if values.shape[0] != len(chunk):
                    message = "an auxiliary column must have one value per bar"
                    raise ValidationError(
                        message,
                        context={
                            "symbol": key[0],
                            "timeframe": key[1],
                            "column": name,
                            "bars": len(chunk),
                            "length": int(values.shape[0]),
                        },
                    )
        if not self.identity.revision:
            object.__setattr__(
                self,
                "identity",
                SourceIdentity(
                    name=self.identity.name,
                    version=self.identity.version,
                    revision=self._content_revision(),
                    notes=self.identity.notes,
                ),
            )

    def symbols(self) -> Sequence[str]:
        """Return every symbol held, sorted."""
        return sorted({symbol for symbol, _ in self.bars})

    def timeframes(self, symbol: str) -> Sequence[str]:
        """Return every timeframe held for a symbol, sorted.

        Args:
            symbol: The instrument.

        Returns:
            The canonical timeframe names.
        """
        return sorted(frame for held, frame in self.bars if held == symbol)

    def coverage(self, symbol: str, timeframe: str) -> tuple[datetime, datetime] | None:
        """Return the stored span for a symbol and timeframe.

        Args:
            symbol: The instrument.
            timeframe: The canonical timeframe name.

        Returns:
            The ``(first, last)`` bar instants, or ``None`` when nothing is
            held or the series is empty.
        """
        chunk = self.bars.get((symbol, timeframe))
        if chunk is None or not len(chunk) or chunk.start is None or chunk.end is None:
            return None
        return (chunk.start, chunk.end)

    def read(self, symbol: str, timeframe: str, start: datetime, end: datetime) -> BarChunk:
        """Return the bars for a half-open window.

        Args:
            symbol: The instrument.
            timeframe: The canonical timeframe name.
            start: Inclusive lower bound, timezone-aware.
            end: Exclusive upper bound, timezone-aware.

        Returns:
            The bars whose timestamp satisfies ``start <= t < end``.

        Raises:
            NotFoundError: If the symbol and timeframe are not held.
        """
        chunk = self._series(symbol, timeframe)
        first, last = _window_rows(chunk, start, end)
        return chunk.slice(first, last)

    def auxiliary(
        self, symbol: str, timeframe: str, start: datetime, end: datetime
    ) -> Mapping[str, NDArray[np.float64]]:
        """Return the auxiliary columns for a half-open window.

        Args:
            symbol: The instrument.
            timeframe: The canonical timeframe name.
            start: Inclusive lower bound, timezone-aware.
            end: Exclusive upper bound, timezone-aware.

        Returns:
            Column name to values, sliced to the same rows :meth:`read` returns.

        Raises:
            NotFoundError: If the symbol and timeframe are not held.
        """
        chunk = self._series(symbol, timeframe)
        held = self.columns.get((symbol, timeframe), {})
        if not held:
            return {}
        first, last = _window_rows(chunk, start, end)
        return {name: values[first:last] for name, values in held.items()}

    def _series(self, symbol: str, timeframe: str) -> BarChunk:
        """Return one held series.

        Args:
            symbol: The instrument.
            timeframe: The canonical timeframe name.

        Returns:
            The bars.

        Raises:
            NotFoundError: If the combination is not held.
        """
        chunk = self.bars.get((symbol, timeframe))
        if chunk is None:
            message = "this source holds no such symbol and timeframe"
            raise NotFoundError(
                message,
                context={
                    "symbol": symbol,
                    "timeframe": timeframe,
                    "available": sorted(f"{held}@{frame}" for held, frame in self.bars)[:20],
                },
            )
        return chunk

    def _content_revision(self) -> str:
        """Return a digest over every series held.

        Returns:
            A hex digest covering each key and the raw bytes of each column, so
            an in-memory source whose bars were rebuilt from a different file
            produces a different revision.
        """
        return hash_value(
            {
                f"{symbol}@{timeframe}": [
                    np.ascontiguousarray(column).tobytes().hex() if len(chunk) else ""
                    for column in chunk.columns()
                ]
                for (symbol, timeframe), chunk in sorted(self.bars.items())
            }
        )


def _window_rows(chunk: BarChunk, start: datetime, end: datetime) -> tuple[int, int]:
    """Return the row range a half-open time window selects.

    Args:
        chunk: The series.
        start: Inclusive lower bound, timezone-aware.
        end: Exclusive upper bound, timezone-aware.

    Returns:
        The ``(first, last)`` row positions, with ``last`` exclusive.

    Raises:
        ValidationError: If either bound is naive. A naive bound compared
            against UTC timestamps is a silent offset of however many hours the
            caller's zone happens to be from UTC.
    """
    from aqrp.core.clock import ensure_utc  # noqa: PLC0415 - keeps the import graph shallow

    lower = np.datetime64(ensure_utc(start).replace(tzinfo=None), "ns")
    upper = np.datetime64(ensure_utc(end).replace(tzinfo=None), "ns")
    first = int(np.searchsorted(chunk.timestamps, lower, side="left"))
    last = int(np.searchsorted(chunk.timestamps, upper, side="left"))
    return (first, max(first, last))
