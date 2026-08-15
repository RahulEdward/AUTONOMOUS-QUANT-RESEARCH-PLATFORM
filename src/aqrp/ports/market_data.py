"""Market-data boundaries.

The application layer asks for bars; it must never know whether they came from
a CSV file, a vendor API, a Parquet partition or a MetaTrader terminal. This
protocol is that boundary.

Two properties are part of the contract, not of any implementation, because
every downstream statistic depends on them:

* **Half-open ranges.** A request for ``[start, end)`` returns bars whose
  timestamp satisfies ``start <= t < end``. Consecutive requests therefore tile
  a period exactly once, which is what stops a walk-forward split from leaking
  one bar between train and test.
* **No look-ahead.** An implementation must never return a bar whose interval
  has not closed by ``end``. A partially formed bar is the single most common
  source of accidental future information in a backtest.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from aqrp.domain.instrument import Instrument
    from aqrp.domain.market_data import BarSeries
    from aqrp.domain.timeframe import Timeframe

__all__ = ["BarRepository", "InstrumentRepository"]


@runtime_checkable
class InstrumentRepository(Protocol):
    """Source of instrument definitions and contract specifications."""

    def get(self, symbol: str) -> Instrument:
        """Return the instrument for a symbol.

        Args:
            symbol: Symbol in any vendor spelling; implementations normalise it.

        Returns:
            The instrument with its contract specification.

        Raises:
            NotFoundError: If the symbol is unknown.
        """
        ...

    def list_symbols(self) -> Sequence[str]:
        """Return every available symbol.

        Returns:
            Canonical symbols in sorted order.
        """
        ...


@runtime_checkable
class BarRepository(Protocol):
    """Read access to historical bars."""

    def load(
        self,
        instrument: Instrument,
        timeframe: Timeframe,
        start: datetime,
        end: datetime,
    ) -> BarSeries:
        """Load bars for a half-open time range.

        Args:
            instrument: The instrument to load.
            timeframe: The bar interval.
            start: Inclusive lower bound, timezone-aware.
            end: Exclusive upper bound, timezone-aware.

        Returns:
            The series, ordered ascending in time. An empty series is a valid
            answer for a period with no data and is not an error - a market
            holiday is not a failure.

        Raises:
            ValidationError: If the bounds are naive or inverted.
            NotFoundError: If the instrument/timeframe combination is not
                stored at all, which is different from being stored but empty
                for the requested window.
            DataIntegrityError: If stored data violates the series invariants.
        """
        ...

    def available_range(
        self,
        instrument: Instrument,
        timeframe: Timeframe,
    ) -> tuple[datetime, datetime] | None:
        """Return the stored coverage for an instrument and timeframe.

        Args:
            instrument: The instrument to query.
            timeframe: The bar interval.

        Returns:
            The ``(first, last)`` bar timestamps, or ``None`` when nothing is
            stored. Studies call this before requesting data so that a period
            outside coverage is reported as a configuration mistake rather than
            silently producing a short sample.
        """
        ...
