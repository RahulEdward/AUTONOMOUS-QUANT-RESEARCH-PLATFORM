"""Time breakdowns: the same statistics, grouped by a calendar bucket.

"What did this do in March?" is a question about the same equity curve, cut
differently. So a period breakdown re-buckets the observations and recomputes from
the underlying series; it never averages the whole-run numbers, and it never
changes the underlying result.

**A bucket's return is compounded from its own observations.** The first return in
a bucket is the move from its first observation to its second, so a bucket's
return is the growth *within* it. The move across a bucket boundary belongs to the
bucket the later observation falls in, which is what makes the buckets' compounded
returns multiply back to the whole-run return exactly.

**A bucket's drawdown is its own.** Computed from the bucket's equity slice with a
peak reset at the bucket's start, so it answers "how far did it fall during
March?" rather than "how far below the all-time high was it during March?". Both
questions are legitimate; only one of them is what a monthly table is read for,
and the other is already in the whole-run drawdown analysis.

**Buckets come from the UTC instant, except sessions.** Hour, day, ISO week,
month, quarter and year are pure functions of the timestamp and reproduce exactly.
A session is a property of a venue's calendar, which this package does not own -
so :attr:`~aqrp.statistics.enums.PeriodGrain.SESSION` uses labels the caller
supplied with the observations, and reports nothing when they did not.

**Nothing is optimised around the buckets.** There is no search for the grain that
looks best, no exclusion of a bad month, and no selection of a sub-period. The
caller names the grains; this module cuts.

Complexity. :func:`breakdown` is ``O(n)`` for the bucket keys, ``O(n)`` for the
contiguous grouping and ``O(n)`` in total across the per-bucket statistics, since
every observation lands in exactly one bucket.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

from aqrp.statistics.drawdown import analyse as analyse_drawdown
from aqrp.statistics.enums import PeriodGrain
from aqrp.statistics.numerics import compound

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from aqrp.statistics.observations import Observations

__all__ = ["PeriodBreakdown", "PeriodStatistics", "breakdown", "bucket_keys"]

#: The grains whose label is a straight truncation of the instant, as the
#: ``datetime64`` unit to truncate to and the pattern to render with. The ISO week
#: and the calendar quarter are not here because neither is a ``datetime64`` unit.
_TRUNCATIONS: dict[PeriodGrain, tuple[str, str]] = {
    PeriodGrain.HOUR: ("h", "%Y-%m-%dT%H"),
    PeriodGrain.DAY: ("D", "%Y-%m-%d"),
    PeriodGrain.MONTH: ("M", "%Y-%m"),
    PeriodGrain.YEAR: ("Y", "%Y"),
}


@dataclass(frozen=True, slots=True, kw_only=True)
class PeriodStatistics:
    """What one calendar bucket did.

    Attributes:
        key: The bucket's label - ``2026-03`` for a month, ``2026-W12`` for an ISO
            week. Sortable as a string by construction, so a table ordered by key
            is in chronological order without a date parse.
        start_index: The bucket's first observation.
        stop_index: One past its last.
        observations: How many observations it covers.
        start_equity: Equity at its first observation.
        end_equity: Equity at its last.
        period_return: The compounded return within the bucket.
        max_drawdown: The deepest decline within the bucket, peak reset at its
            start.
        trades: How many trades closed inside it.
        best_return: The largest single-observation return inside it.
        worst_return: The smallest.

    Example:
        >>> stats = PeriodStatistics(key="2026-03", start_index=0, stop_index=2)
        >>> stats.observations
        0
        >>> stats.is_positive
        False
    """

    key: str
    start_index: int
    stop_index: int
    observations: int = 0
    start_equity: float | None = None
    end_equity: float | None = None
    period_return: float | None = None
    max_drawdown: float | None = None
    trades: int = 0
    best_return: float | None = None
    worst_return: float | None = None

    @property
    def is_positive(self) -> bool:
        """Return whether the bucket's return was above zero.

        Returns:
            ``False`` for a bucket with no return, which is a statement about the
            data rather than about the strategy - and the reason nothing in this
            package counts positive buckets to rank anything.
        """
        return self.period_return is not None and self.period_return > 0.0

    def describe(self) -> dict[str, Any]:
        """Return the bucket as a JSON-ready mapping.

        Returns:
            Every field.
        """
        return {
            "key": self.key,
            "start_index": self.start_index,
            "stop_index": self.stop_index,
            "observations": self.observations,
            "start_equity": self.start_equity,
            "end_equity": self.end_equity,
            "period_return": self.period_return,
            "max_drawdown": self.max_drawdown,
            "trades": self.trades,
            "best_return": self.best_return,
            "worst_return": self.worst_return,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class PeriodBreakdown:
    """Every bucket at one grain, in chronological order.

    Attributes:
        grain: The calendar bucket used.
        periods: The buckets, in chronological order and in no other.
        reason: Why the breakdown is empty, when it is - no observations, or a
            session grain with no supplied labels.

    Example:
        >>> empty = PeriodBreakdown(grain=PeriodGrain.MONTH, reason="no observations")
        >>> empty.count
        0
        >>> empty.positive_share is None
        True
    """

    grain: PeriodGrain
    periods: tuple[PeriodStatistics, ...] = ()
    reason: str = ""

    @property
    def count(self) -> int:
        """Return how many buckets the breakdown holds."""
        return len(self.periods)

    @property
    def positive_share(self) -> float | None:
        """Return the share of buckets whose return was above zero.

        Returns:
            The share, or ``None`` for an empty breakdown. Reported because a
            reader wants it, and used by nothing: counting good months is a step
            away from choosing a strategy by them.
        """
        if not self.periods:
            return None
        return sum(1 for period in self.periods if period.is_positive) / len(self.periods)

    def describe(self, *, limit: int = 0) -> dict[str, Any]:
        """Return the breakdown as a JSON-ready mapping.

        Args:
            limit: How many buckets to include; every one when zero. A run over ten
                years of hourly bars has eighty thousand buckets, which a report
                header cannot carry.

        Returns:
            The grain, the counts and the buckets.
        """
        rows = self.periods if limit <= 0 else self.periods[:limit]
        return {
            "grain": self.grain.value,
            "count": self.count,
            "positive_share": self.positive_share,
            "reason": self.reason,
            "periods": [period.describe() for period in rows],
        }


def breakdown(observations: Observations, grain: PeriodGrain) -> PeriodBreakdown:
    """Return the observations cut into calendar buckets.

    Args:
        observations: The normalised result.
        grain: The bucket to cut by.

    Returns:
        The breakdown, empty with a reason when the grain cannot be applied -
        a session grain over observations with no supplied session labels, or any
        grain over an empty series.

    Example:
        >>> import numpy as np
        >>> from aqrp.statistics.observations import Observations
        >>> series = Observations.of(
        ...     timestamps=np.array(
        ...         ["2026-01-31", "2026-02-01", "2026-02-02"], dtype="datetime64[ns]"
        ...     ),
        ...     equity=[100.0, 110.0, 121.0],
        ... )
        >>> result = breakdown(series, PeriodGrain.MONTH)
        >>> [period.key for period in result.periods]
        ['2026-01', '2026-02']
    """
    if len(observations) == 0:
        return PeriodBreakdown(grain=grain, reason="the source holds no observation")
    if grain is PeriodGrain.SESSION and not observations.has_sessions:
        return PeriodBreakdown(
            grain=grain,
            reason=(
                "the source carries no session labels; a session boundary belongs to "
                "a venue calendar and is not derived here"
            ),
        )
    keys = bucket_keys(observations, grain)
    spans = _contiguous(keys)
    closes = _trade_closes(observations, keys)
    return PeriodBreakdown(
        grain=grain,
        periods=tuple(
            _statistics(observations, key, start, stop, closes.get(key, 0))
            for key, start, stop in spans
        ),
    )


def bucket_keys(observations: Observations, grain: PeriodGrain) -> tuple[str, ...]:
    """Return one sortable bucket label per observation.

    Args:
        observations: The normalised result.
        grain: The bucket to cut by.

    Returns:
        The labels, in observation order. Zero-padded so that lexical order is
        chronological order and a table sorted by key needs no date parse.

    Example:
        >>> import numpy as np
        >>> from aqrp.statistics.observations import Observations
        >>> series = Observations.of(
        ...     timestamps=np.array(["2026-03-05"], dtype="datetime64[ns]"),
        ...     equity=[1.0],
        ... )
        >>> bucket_keys(series, PeriodGrain.QUARTER)
        ('2026-Q1',)
    """
    if grain is PeriodGrain.SESSION:
        return tuple(observations.session_ids)
    stamps = observations.timestamps.astype("datetime64[ns]")
    if grain is PeriodGrain.WEEK:
        return _iso_weeks(stamps)
    if grain is PeriodGrain.QUARTER:
        return _quarters(stamps)
    unit, pattern = _TRUNCATIONS[grain]
    return _formatted(stamps, unit, pattern)


def _formatted(
    stamps: NDArray[np.datetime64],
    unit: str,
    pattern: str,
) -> tuple[str, ...]:
    """Return one label per instant, truncated to a NumPy datetime unit.

    Args:
        stamps: The instants.
        unit: The ``datetime64`` unit to truncate to.
        pattern: The ``strftime`` pattern to render with.

    Returns:
        The labels, in observation order.
    """
    truncated = stamps.astype(f"datetime64[{unit}]").astype(object)
    return tuple(moment.strftime(pattern) for moment in truncated)


def _iso_weeks(stamps: NDArray[np.datetime64]) -> tuple[str, ...]:
    """Return one ISO week label per instant.

    Args:
        stamps: The instants.

    Returns:
        Labels of the form ``2026-W12``. The ISO year rather than the calendar
        year, because the first days of January can belong to the last week of the
        previous ISO year and a label that said otherwise would sort wrongly.
    """
    days = stamps.astype("datetime64[D]").astype(object)
    labels: list[str] = []
    for moment in days:
        year, week, _ = moment.isocalendar()
        labels.append(f"{year:04d}-W{week:02d}")
    return tuple(labels)


def _quarters(stamps: NDArray[np.datetime64]) -> tuple[str, ...]:
    """Return one calendar-quarter label per instant.

    Args:
        stamps: The instants.

    Returns:
        Labels of the form ``2026-Q1``.
    """
    months = stamps.astype("datetime64[M]").astype(object)
    return tuple(f"{moment.year:04d}-Q{(moment.month - 1) // 3 + 1}" for moment in months)


def _contiguous(keys: tuple[str, ...]) -> tuple[tuple[str, int, int], ...]:
    """Cut a label sequence into contiguous runs.

    Args:
        keys: One label per observation, in observation order.

    Returns:
        Triples of label, first index and one-past-last index, in observation
        order. Contiguous runs rather than a grouping by value: the observations
        are chronological, so a label that reappeared after another would mean the
        timestamps were not, which the observation model already refuses.
    """
    if not keys:
        return ()
    spans: list[tuple[str, int, int]] = []
    start = 0
    for index in range(1, len(keys)):
        if keys[index] != keys[start]:
            spans.append((keys[start], start, index))
            start = index
    spans.append((keys[start], start, len(keys)))
    return tuple(spans)


def _trade_closes(observations: Observations, keys: tuple[str, ...]) -> dict[str, int]:
    """Return how many trades closed inside each bucket.

    Args:
        observations: The normalised result.
        keys: One bucket label per observation.

    Returns:
        Label to count. A trade is attributed to the bucket holding the first
        observation at or after its exit; a trade whose exit falls after the last
        observation is attributed to none, because there is no bucket for it.
    """
    if not observations.has_trades or not keys:
        return {}
    ordinals = observations.timestamps.astype("datetime64[ns]").astype("int64")
    counts: dict[str, int] = {}
    for trade in observations.trades:
        moment = np.datetime64(trade.exit_time.replace(tzinfo=None), "ns").astype("int64")
        index = int(np.searchsorted(ordinals, moment, side="left"))
        if index >= len(keys):
            continue
        counts[keys[index]] = counts.get(keys[index], 0) + 1
    return counts


def _statistics(
    observations: Observations,
    key: str,
    start: int,
    stop: int,
    closes: int,
) -> PeriodStatistics:
    """Return one bucket's statistics.

    Args:
        observations: The normalised result.
        key: The bucket's label.
        start: Its first observation.
        stop: One past its last.
        closes: How many trades closed inside it.

    Returns:
        The statistics. The bucket's return is compounded from the returns *within*
        it, so the move across the boundary into this bucket belongs to it and the
        buckets multiply back to the whole-run return.
    """
    equity = observations.equity[start:stop]
    if equity.size == 0:
        return PeriodStatistics(key=key, start_index=start, stop_index=stop)
    previous = observations.equity[start - 1] if start > 0 else equity[0]
    window = np.concatenate(([previous], equity)) if start > 0 else equity
    usable = window[:-1] > 0.0
    returns = np.zeros(window.shape[0] - 1, dtype=np.float64)
    np.divide(window[1:] - window[:-1], window[:-1], out=returns, where=usable)
    return PeriodStatistics(
        key=key,
        start_index=start,
        stop_index=stop,
        observations=int(equity.shape[0]),
        start_equity=float(equity[0]),
        end_equity=float(equity[-1]),
        period_return=compound(returns) if returns.size else None,
        max_drawdown=analyse_drawdown(equity).maximum,
        trades=closes,
        best_return=float(returns.max()) if returns.size else None,
        worst_return=float(returns.min()) if returns.size else None,
    )
