"""Session profiles: what each session is *expected* to do, and what it did.

Two kinds of statement live here, and keeping them apart is the point of the
module.

**The expected profile** is a judgement, shipped with the definition:
:class:`~aqrp.sessions.definitions.LiquidityTier` and
:class:`~aqrp.sessions.definitions.VolatilityTier` say the London session is
deeper and more active than Sydney. It is coarse and ordinal on purpose, because
anything finer would be a number invented rather than measured, and a study that
conditions on an invented number has conditioned on nothing.

**The measured profile** is arithmetic over an actual series:
:class:`SessionStatistics` reports, per session, how many bars fell in it, what
share of the day's range and volume it carried, and how far it moved. This is
what a research question is actually answered from.

The expected profile exists so that a rule can be *written* before the data is
loaded - "trade only the two deepest sessions" is expressible without measuring
anything. The measured profile exists so that the assumption can be *checked*,
which is the only reason to have shipped it. :meth:`SessionProfile.agrees_with`
compares the two and is the fastest way to discover that an instrument does not
behave the way the convention says it should - which for anything outside the
majors is common and is a finding rather than an error.

Measurement is one vectorised pass per session over the labelled series. Nothing
here loops over bars in Python.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

import numpy as np

from aqrp.core.errors import ValidationError
from aqrp.sessions.definitions import VolatilityTier

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from numpy.typing import NDArray

    from aqrp.domain.chunks import BarChunk
    from aqrp.sessions.definitions import LiquidityTier, SessionDefinition
    from aqrp.sessions.engine import SessionEngine

__all__ = [
    "SessionProfile",
    "SessionStatistics",
    "SessionStatisticsTable",
    "expected_profiles",
    "measure_sessions",
]

#: Bars below which a session's measured statistics are reported but marked
#: unreliable. A standard deviation from nine observations is a number, not an
#: estimate, and labelling it as such is cheaper than explaining it later.
MINIMUM_RELIABLE_BARS: Final[int] = 30

#: Ordinal boundaries used to turn a measured share of the day's activity back
#: into a tier, so that measured and expected profiles are comparable at all.
#: A session carrying more than this share of the day's range is ``PEAK``.
_PEAK_SHARE: Final[float] = 0.35
_DEEP_SHARE: Final[float] = 0.22
_MODERATE_SHARE: Final[float] = 0.12

#: Bars below which no return can be computed, because a return needs a pair.
_MINIMUM_RETURN_BARS: Final[int] = 2


@dataclass(frozen=True, slots=True)
class SessionProfile:
    """What a session is expected to do, before any data is seen.

    Attributes:
        name: The session name.
        liquidity: Expected depth.
        volatility: Expected activity.
        description: The convention this encodes.

    Example:
        >>> from aqrp.sessions.catalogue import forex_catalogue
        >>> profiles = expected_profiles(forex_catalogue())
        >>> profiles["london"].liquidity.value
        'peak'
        >>> profiles["sydney"].volatility.value
        'quiet'
    """

    name: str
    liquidity: LiquidityTier
    volatility: VolatilityTier
    description: str = ""

    def agrees_with(self, measured: SessionStatistics) -> bool:
        """Return whether a measured session behaved as the convention says.

        Args:
            measured: The measured statistics for the same session.

        Returns:
            ``True`` when the tier implied by the measured share of the day's
            range matches the expected volatility tier, or is one tier away.
            One tier of tolerance because these are four buckets over a
            continuum, and demanding an exact match would report a disagreement
            every time a session sat near a boundary.
        """
        implied = _tier_from_share(measured.range_share)
        return abs(implied.rank - self.volatility.rank) <= 1


@dataclass(frozen=True, slots=True)
class SessionStatistics:
    """What one session actually did, over one series.

    Attributes:
        name: The session name.
        bars: How many bars fell inside it.
        minutes: How many minutes of window it covered.
        mean_return: Mean bar-to-bar log return inside the session.
        return_std: Standard deviation of those returns - the session's
            realised volatility, in the series' own bar units.
        mean_range: Mean ``high - low`` per bar.
        total_range: Sum of ``high - low`` across the session's bars.
        total_volume: Sum of volume.
        range_share: This session's share of the total range across every
            labelled session. The comparable figure: unlike a standard
            deviation, it does not change when the bar size does.
        volume_share: This session's share of total volume.
        high: Highest price seen inside the session.
        low: Lowest price seen inside the session.

    Example:
        >>> import numpy as np
        >>> from aqrp.domain.chunks import BarChunk
        >>> from aqrp.sessions.engine import SessionEngine
        >>> stamps = np.arange(
        ...     np.datetime64("2026-08-03T00:00", "ns"),
        ...     np.datetime64("2026-08-04T00:00", "ns"),
        ...     np.timedelta64(1, "h"),
        ... )
        >>> ones = np.ones(len(stamps))
        >>> chunk = BarChunk.from_arrays(stamps, ones, ones * 1.01, ones * 0.99, ones, ones)
        >>> table = measure_sessions(chunk, SessionEngine.for_forex())
        >>> table["london"].bars
        9
        >>> round(table["london"].range_share, 3) > 0
        True
    """

    name: str
    bars: int
    minutes: float
    mean_return: float
    return_std: float
    mean_range: float
    total_range: float
    total_volume: float
    range_share: float
    volume_share: float
    high: float
    low: float

    @property
    def is_reliable(self) -> bool:
        """Return whether enough bars fell in the session to trust the spread."""
        return self.bars >= MINIMUM_RELIABLE_BARS

    @property
    def bars_per_minute(self) -> float:
        """Return the observed bar density, or ``0.0`` for an empty session."""
        return self.bars / self.minutes if self.minutes else 0.0

    def describe(self) -> dict[str, Any]:
        """Return the statistics as a JSON-ready mapping."""
        return {
            "session": self.name,
            "bars": self.bars,
            "minutes": round(self.minutes, 1),
            "mean_return": self.mean_return,
            "return_std": self.return_std,
            "mean_range": self.mean_range,
            "range_share": round(self.range_share, 4),
            "volume_share": round(self.volume_share, 4),
            "total_volume": self.total_volume,
            "high": self.high,
            "low": self.low,
            "reliable": self.is_reliable,
        }

    def summary(self) -> str:
        """Return a one-line human summary."""
        flag = "" if self.is_reliable else " (few bars)"
        return (
            f"{self.name}: {self.bars:,} bars, "
            f"{self.range_share:.1%} of range, {self.volume_share:.1%} of volume{flag}"
        )


@dataclass(frozen=True, slots=True)
class SessionStatisticsTable:
    """Measured statistics for every session over one series.

    Attributes:
        rows: Session name to statistics, in catalogue order.
        bars: How many bars the series held.
        unlabelled: How many bars fell in no session at all. A large number here
            is the single most useful diagnostic this module produces: it means
            the catalogue and the data disagree about when the market is open,
            and every session-conditional result computed from that pairing is
            measuring the disagreement.

    Example:
        >>> table = SessionStatisticsTable(rows={}, bars=100, unlabelled=100)
        >>> table.coverage
        0.0
    """

    rows: Mapping[str, SessionStatistics]
    bars: int
    unlabelled: int = 0

    def __getitem__(self, name: str) -> SessionStatistics:
        """Return one session's statistics.

        Args:
            name: The session name.

        Returns:
            The statistics.

        Raises:
            KeyError: If the session was not measured.
        """
        return self.rows[name]

    def __contains__(self, name: str) -> bool:
        """Return whether a session was measured."""
        return name in self.rows

    def __len__(self) -> int:
        """Return how many sessions were measured."""
        return len(self.rows)

    @property
    def coverage(self) -> float:
        """Return the fraction of bars that fell inside at least one session."""
        return 0.0 if not self.bars else (self.bars - self.unlabelled) / self.bars

    def busiest(self) -> SessionStatistics | None:
        """Return the session carrying the largest share of the day's range.

        Returns:
            The statistics, or ``None`` when nothing was measured.
        """
        if not self.rows:
            return None
        return max(self.rows.values(), key=lambda row: row.range_share)

    def ranked(self) -> tuple[SessionStatistics, ...]:
        """Return every session ordered by share of range, largest first."""
        return tuple(sorted(self.rows.values(), key=lambda row: -row.range_share))

    def disagreements(self, profiles: Mapping[str, SessionProfile]) -> tuple[str, ...]:
        """Return the sessions whose measured behaviour contradicts convention.

        Args:
            profiles: Expected profiles, keyed by session name.

        Returns:
            The names, in catalogue order. A non-empty result is a finding
            about the instrument, not a fault: a currency pair whose Tokyo
            session is its most active one exists, and a study that assumed
            otherwise has been told.
        """
        return tuple(
            name
            for name, row in self.rows.items()
            if name in profiles and not profiles[name].agrees_with(row)
        )

    def describe(self) -> dict[str, Any]:
        """Return the table as a JSON-ready mapping."""
        return {
            "bars": self.bars,
            "unlabelled": self.unlabelled,
            "coverage": round(self.coverage, 4),
            "sessions": [row.describe() for row in self.rows.values()],
        }

    def lines(self) -> list[str]:
        """Return one line per session, ordered by share of range."""
        return [row.summary() for row in self.ranked()]


def expected_profiles(
    definitions: Iterable[SessionDefinition],
) -> dict[str, SessionProfile]:
    """Return the shipped profile for each definition.

    Args:
        definitions: The definitions, typically a whole catalogue.

    Returns:
        Session name to profile, in the order given.

    Example:
        >>> from aqrp.sessions.catalogue import forex_catalogue
        >>> profiles = expected_profiles(forex_catalogue())
        >>> profiles["london_new_york_overlap"].volatility.value
        'explosive'
    """
    return {
        definition.name: SessionProfile(
            name=definition.name,
            liquidity=definition.liquidity,
            volatility=definition.volatility,
            description=definition.description,
        )
        for definition in definitions
    }


def measure_sessions(
    chunk: BarChunk,
    engine: SessionEngine,
    names: Iterable[str] | None = None,
) -> SessionStatisticsTable:
    """Measure what each session did over a series.

    One vectorised pass per session: the membership mask comes from
    :func:`~aqrp.sessions.metadata.session_masks`, and every statistic is a
    NumPy reduction over it. A ten-million-bar series with eleven sessions costs
    eleven reductions, not a hundred and ten million comparisons.

    Args:
        chunk: The bars to measure.
        engine: The engine supplying the windows.
        names: Which sessions to measure; every session the engine knows when
            omitted.

    Returns:
        The table.

    Raises:
        ValidationError: If the chunk's timestamps are not sorted. Every
            statistic here is order-independent except the returns, and a
            return computed across an out-of-order pair is not a return.
        NotFoundError: If a named session is unknown to the engine.

    Example:
        >>> import numpy as np
        >>> from aqrp.domain.chunks import BarChunk
        >>> from aqrp.sessions.engine import SessionEngine
        >>> stamps = np.arange(
        ...     np.datetime64("2026-08-03T00:00", "ns"),
        ...     np.datetime64("2026-08-06T00:00", "ns"),
        ...     np.timedelta64(30, "m"),
        ... )
        >>> price = np.linspace(1.0, 1.1, len(stamps))
        >>> chunk = BarChunk.from_arrays(
        ...     stamps, price, price * 1.001, price * 0.999, price, np.ones(len(stamps))
        ... )
        >>> table = measure_sessions(chunk, SessionEngine.for_forex())
        >>> table.coverage > 0.9
        True
        >>> table.busiest().name in table.rows
        True
    """
    from aqrp.sessions.metadata import session_masks  # noqa: PLC0415 - cycle at import time

    if not chunk.is_sorted:
        message = "session statistics require a time-ordered series"
        raise ValidationError(message, context={"bars": len(chunk)})

    masks = session_masks(chunk.timestamps, engine, names)
    ranges = chunk.high - chunk.low
    returns = _log_returns(chunk.close)

    total_range = float(np.sum([np.sum(ranges[mask]) for mask in masks.values()])) or 1.0
    total_volume = float(np.sum([np.sum(chunk.volume[mask]) for mask in masks.values()])) or 1.0

    rows: dict[str, SessionStatistics] = {}
    for name, mask in masks.items():
        rows[name] = _statistics_for(
            name=name,
            mask=mask,
            chunk=chunk,
            ranges=ranges,
            returns=returns,
            minutes=_covered_minutes(name, engine, chunk),
            total_range=total_range,
            total_volume=total_volume,
        )

    covered = np.zeros(len(chunk), dtype=bool)
    for mask in masks.values():
        covered |= mask
    return SessionStatisticsTable(
        rows=rows, bars=len(chunk), unlabelled=int(np.count_nonzero(~covered))
    )


def _statistics_for(
    *,
    name: str,
    mask: NDArray[np.bool_],
    chunk: BarChunk,
    ranges: NDArray[np.float64],
    returns: NDArray[np.float64],
    minutes: float,
    total_range: float,
    total_volume: float,
) -> SessionStatistics:
    """Reduce one session's masked bars to a statistics row.

    Args:
        name: The session name.
        mask: One boolean per bar.
        chunk: The series.
        ranges: Precomputed ``high - low``.
        returns: Precomputed log returns, aligned to the bar they end on.
        minutes: Window minutes the session covered over the series' span.
        total_range: Range summed across every measured session, for shares.
        total_volume: Volume summed across every measured session, for shares.

    Returns:
        The row. Every field is zero for a session that matched no bar, which
        is a fact about the series rather than a reason to omit the row - an
        absent session and a session with no activity are different, and only
        a present-but-empty row says which happened.
    """
    count = int(np.count_nonzero(mask))
    if not count:
        return SessionStatistics(
            name=name,
            bars=0,
            minutes=minutes,
            mean_return=0.0,
            return_std=0.0,
            mean_range=0.0,
            total_range=0.0,
            total_volume=0.0,
            range_share=0.0,
            volume_share=0.0,
            high=0.0,
            low=0.0,
        )
    selected_ranges = ranges[mask]
    selected_returns = returns[mask]
    session_range = float(np.sum(selected_ranges))
    session_volume = float(np.sum(chunk.volume[mask]))
    return SessionStatistics(
        name=name,
        bars=count,
        minutes=minutes,
        mean_return=float(np.mean(selected_returns)),
        return_std=float(np.std(selected_returns)),
        mean_range=float(np.mean(selected_ranges)),
        total_range=session_range,
        total_volume=session_volume,
        range_share=session_range / total_range,
        volume_share=session_volume / total_volume,
        high=float(np.max(chunk.high[mask])),
        low=float(np.min(chunk.low[mask])),
    )


def _covered_minutes(name: str, engine: SessionEngine, chunk: BarChunk) -> float:
    """Return how many minutes of a session's windows the series spans.

    Args:
        name: The session name.
        engine: The engine supplying the windows.
        chunk: The series.

    Returns:
        The total, clipped to the series' own span so that a session whose
        window extends past the last bar is not credited with time no data
        covers.
    """
    start, end = chunk.start, chunk.end
    if start is None or end is None:
        return 0.0
    total = 0.0
    for window in engine.windows_between(start, end, [name]):
        overlap_start = max(window.opens_at, start)
        overlap_end = min(window.closes_at, end)
        if overlap_end > overlap_start:
            total += (overlap_end - overlap_start).total_seconds() / 60.0
    return total


def _log_returns(close: NDArray[np.float64]) -> NDArray[np.float64]:
    """Return bar-to-bar log returns, aligned to the bar each one ends on.

    Args:
        close: Closing prices.

    Returns:
        An array the same length as ``close``, whose first element is zero
        because the first bar has no predecessor. Log rather than simple
        returns so that a sum over a session equals the session's return, which
        is what makes the per-session figures composable.
    """
    if len(close) < _MINIMUM_RETURN_BARS:
        return np.zeros(len(close), dtype=np.float64)
    result = np.zeros(len(close), dtype=np.float64)
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = close[1:] / close[:-1]
        result[1:] = np.where(ratio > 0.0, np.log(np.where(ratio > 0.0, ratio, 1.0)), 0.0)
    return result


def _tier_from_share(share: float) -> VolatilityTier:
    """Map a measured share of the day's range onto a volatility tier.

    Args:
        share: The session's share, in ``[0, 1]``.

    Returns:
        The tier the share implies, using the same four buckets the shipped
        profiles use so the two are comparable at all.
    """
    if share >= _PEAK_SHARE:
        return VolatilityTier.EXPLOSIVE
    if share >= _DEEP_SHARE:
        return VolatilityTier.ACTIVE
    if share >= _MODERATE_SHARE:
        return VolatilityTier.NORMAL
    return VolatilityTier.QUIET
