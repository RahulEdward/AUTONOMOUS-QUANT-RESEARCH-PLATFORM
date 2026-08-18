"""The whole drawdown path, not the deepest point on it.

Maximum drawdown is one number from a series of episodes, and it is the least
informative of them. A strategy that fell 20% once and recovered in a week and a
strategy that fell 20% once and spent three years underwater have the same
maximum drawdown and are not the same strategy. So this module reconstructs every
episode - where it started, where it bottomed, whether and when it recovered - and
the aggregate metrics read that path rather than re-scanning the curve.

**An episode is peak-to-peak, not peak-to-trough.** A drawdown begins at the
observation after a running peak is set and ends when the curve reaches that peak
again. The trough is inside it. Splitting at the trough would report the recovery
as a separate positive episode and halve every duration.

**The last episode may be open.** A run that ends below its high-water mark has an
episode with no recovery, and it is reported as unrecovered rather than as
recovered at the last observation. The difference is the whole question a reader
is asking when they look at recovery time.

**Depth is a fraction of the peak, and the peak must be positive.** Where the
running peak is not positive there is no fraction below it, and the path records
zero rather than an infinity - an account that reached zero has no percentage
drawdown, and one computed by dividing by an epsilon is in the billions.

Complexity. :func:`analyse` is one pass over the equity curve to build the path
and one pass over the path to segment it: ``O(n)`` time and ``O(n + k)`` space for
the path and the ``k`` episodes. Every aggregate below reads the already-built
result and is ``O(k)`` or ``O(1)``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

from aqrp.statistics.numerics import drawdown_path, running_maximum

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from numpy.typing import NDArray

__all__ = ["DrawdownAnalysis", "DrawdownEpisode", "analyse"]


@dataclass(frozen=True, slots=True, kw_only=True)
class DrawdownEpisode:
    """One excursion below a high-water mark, from the peak back to it.

    Attributes:
        start_index: The observation the peak was set at. The episode's first
            *losing* observation is the one after it.
        trough_index: The observation the deepest point was reached at.
        end_index: The observation the peak was regained at, or ``-1`` when the
            series ended still below it.
        peak_equity: The equity the episode began from.
        trough_equity: The equity at the deepest point.
        depth: The deepest fractional decline, as a positive number.
        start: The peak's instant, when the caller supplied timestamps.
        trough: The trough's instant.
        end: The recovery's instant, or ``None`` for an unrecovered episode.

    Example:
        >>> episode = DrawdownEpisode(
        ...     start_index=0,
        ...     trough_index=2,
        ...     end_index=4,
        ...     peak_equity=100.0,
        ...     trough_equity=80.0,
        ...     depth=0.2,
        ... )
        >>> episode.is_recovered
        True
        >>> episode.decline_observations
        2
        >>> episode.recovery_observations
        2
    """

    start_index: int
    trough_index: int
    end_index: int
    peak_equity: float
    trough_equity: float
    depth: float
    start: datetime | None = None
    trough: datetime | None = None
    end: datetime | None = None

    @property
    def is_recovered(self) -> bool:
        """Return whether the curve regained the peak before the series ended."""
        return self.end_index >= 0

    @property
    def decline_observations(self) -> int:
        """Return how many observations the fall took, peak to trough."""
        return max(self.trough_index - self.start_index, 0)

    @property
    def recovery_observations(self) -> int:
        """Return how many observations the recovery took, trough to peak.

        Returns:
            The count, or ``0`` for an episode that never recovered. A caller who
            needs to tell "recovered instantly" from "never recovered" reads
            :attr:`is_recovered`, which is why that property exists.
        """
        if not self.is_recovered:
            return 0
        return max(self.end_index - self.trough_index, 0)

    @property
    def total_observations(self) -> int:
        """Return the episode's whole length in observations.

        Returns:
            Peak to recovery for a recovered episode, and peak to trough for an
            open one - because the open episode's length is still growing and
            reporting it as though it had ended would understate it.
        """
        if self.is_recovered:
            return max(self.end_index - self.start_index, 0)
        return self.decline_observations

    def duration_seconds(self) -> float | None:
        """Return the episode's wall-clock length.

        Returns:
            Seconds from peak to recovery, or ``None`` when the instants were not
            supplied or the episode has not recovered.
        """
        if self.start is None or self.end is None:
            return None
        return (self.end - self.start).total_seconds()

    def describe(self) -> dict[str, Any]:
        """Return the episode as a JSON-ready mapping.

        Returns:
            Every field, with the instants as ISO strings.
        """
        return {
            "start_index": self.start_index,
            "trough_index": self.trough_index,
            "end_index": self.end_index,
            "peak_equity": self.peak_equity,
            "trough_equity": self.trough_equity,
            "depth": self.depth,
            "recovered": self.is_recovered,
            "decline_observations": self.decline_observations,
            "recovery_observations": self.recovery_observations,
            "total_observations": self.total_observations,
            "start": self.start.isoformat() if self.start else None,
            "trough": self.trough.isoformat() if self.trough else None,
            "end": self.end.isoformat() if self.end else None,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class DrawdownAnalysis:
    """The complete drawdown path and every aggregate read from it.

    Attributes:
        path: The fractional drawdown at every observation, in chronological
            order. Retained rather than discarded: a chart of the path is what
            makes an equity curve readable, and recomputing it downstream would
            risk a second implementation disagreeing with this one.
        episodes: Every excursion below a high-water mark, in chronological order.
        observations: How many points the curve held.

    Example:
        >>> analysis = analyse(np.array([100.0, 90.0, 95.0, 110.0, 100.0]))
        >>> round(analysis.maximum, 4)
        0.1
        >>> len(analysis.episodes)
        2
        >>> analysis.episodes[0].is_recovered
        True
        >>> analysis.episodes[1].is_recovered
        False
    """

    path: NDArray[np.float64]
    episodes: tuple[DrawdownEpisode, ...] = ()
    observations: int = 0

    @property
    def maximum(self) -> float | None:
        """Return the deepest fractional decline reached.

        Returns:
            The maximum of the path, or ``None`` for an empty curve. Positive by
            construction; ``0.0`` means the curve never fell below a prior peak,
            which is a real answer and not a missing one.
        """
        if self.observations == 0:
            return None
        return float(self.path.max())

    @property
    def current(self) -> float | None:
        """Return the drawdown at the last observation.

        Returns:
            The final value of the path, or ``None`` for an empty curve. The one
            drawdown figure that describes the account as it stands.
        """
        if self.observations == 0:
            return None
        return float(self.path[-1])

    @property
    def average(self) -> float | None:
        """Return the mean depth across the episodes.

        Returns:
            The mean of each episode's own maximum depth, or ``None`` when there
            were no episodes. Across *episodes* rather than across observations:
            the observation-weighted mean is the pain index, which is a different
            statistic reported under its own name, and averaging the two under one
            label is how two reports of the same run disagree.
        """
        if not self.episodes:
            return None
        return float(np.mean([episode.depth for episode in self.episodes]))

    @property
    def average_duration(self) -> float | None:
        """Return the mean episode length in observations.

        Returns:
            The mean of :attr:`DrawdownEpisode.total_observations`, or ``None``
            when there were no episodes.
        """
        if not self.episodes:
            return None
        return float(np.mean([episode.total_observations for episode in self.episodes]))

    @property
    def longest(self) -> DrawdownEpisode | None:
        """Return the episode that lasted longest.

        Returns:
            The episode with the most observations from peak to recovery, or
            ``None`` when there were none. Ties resolve to the earliest, so the
            answer does not depend on sort stability.
        """
        if not self.episodes:
            return None
        return max(
            self.episodes,
            key=lambda episode: (episode.total_observations, -episode.start_index),
        )

    @property
    def deepest(self) -> DrawdownEpisode | None:
        """Return the episode that fell furthest.

        Returns:
            The episode with the greatest depth, or ``None`` when there were none.
        """
        if not self.episodes:
            return None
        return max(self.episodes, key=lambda episode: (episode.depth, -episode.start_index))

    @property
    def longest_recovery(self) -> DrawdownEpisode | None:
        """Return the episode whose recovery took longest.

        Returns:
            The recovered episode with the most observations from trough to peak,
            or ``None`` when nothing recovered. Open episodes are excluded on
            purpose: an unrecovered drawdown has no recovery time, and treating
            "still down" as "recovered at the last bar" is the most flattering
            error in the family.
        """
        recovered = [episode for episode in self.episodes if episode.is_recovered]
        if not recovered:
            return None
        return max(
            recovered,
            key=lambda episode: (episode.recovery_observations, -episode.start_index),
        )

    @property
    def time_underwater(self) -> float | None:
        """Return the share of observations spent below a prior peak.

        Returns:
            The fraction of the path strictly above zero, or ``None`` for an empty
            curve.
        """
        if self.observations == 0:
            return None
        return float(np.count_nonzero(self.path > 0.0)) / self.observations

    @property
    def ulcer_index(self) -> float | None:
        """Return the root-mean-square drawdown across every observation.

        Returns:
            ``sqrt(mean(path^2))``, or ``None`` for an empty curve. Penalises depth
            and duration together, which is exactly what maximum drawdown does not:
            a single deep spike and a long shallow decline can share a maximum and
            never share an Ulcer index.
        """
        if self.observations == 0:
            return None
        return float(np.sqrt(float(np.dot(self.path, self.path)) / self.observations))

    @property
    def pain_index(self) -> float | None:
        """Return the mean drawdown across every observation.

        Returns:
            The arithmetic mean of the path, or ``None`` for an empty curve. The
            observation-weighted average depth - distinct from :attr:`average`,
            which is the episode-weighted one.
        """
        if self.observations == 0:
            return None
        return float(np.mean(self.path))

    @property
    def count(self) -> int:
        """Return how many episodes the path holds."""
        return len(self.episodes)

    def describe(self, *, limit: int = 10) -> dict[str, Any]:
        """Return the analysis as a JSON-ready mapping.

        Args:
            limit: How many episodes to include, deepest first. The path itself is
                never included: a run over ten million bars has a drawdown path
                that does not belong in a JSON document.

        Returns:
            The aggregates and the deepest episodes.
        """
        deepest = sorted(self.episodes, key=lambda item: (-item.depth, item.start_index))[:limit]
        return {
            "observations": self.observations,
            "episodes": self.count,
            "maximum": self.maximum,
            "current": self.current,
            "average_depth": self.average,
            "average_duration": self.average_duration,
            "time_underwater": self.time_underwater,
            "ulcer_index": self.ulcer_index,
            "pain_index": self.pain_index,
            "deepest": [episode.describe() for episode in deepest],
        }


def analyse(
    equity: NDArray[np.float64],
    *,
    instants: Sequence[datetime | None] | None = None,
) -> DrawdownAnalysis:
    """Return the complete drawdown path of an equity curve.

    Args:
        equity: The curve, in chronological order.
        instants: One instant per observation, when the caller has them. Used only
            to stamp the episodes; every duration in observations is available
            without them.

    Returns:
        The analysis. Two passes: one to compute the path and the running peak, one
        to walk the peak and cut it into episodes.

    Example:
        >>> analysis = analyse(np.array([100.0, 80.0, 120.0]))
        >>> analysis.count
        1
        >>> round(analysis.episodes[0].depth, 4)
        0.2
        >>> analysis.episodes[0].end_index
        2
    """
    count = int(equity.shape[0])
    path = drawdown_path(equity)
    if count == 0:
        return DrawdownAnalysis(path=path, observations=0)
    peaks = running_maximum(equity)
    episodes = _segment(equity, peaks, path, instants)
    return DrawdownAnalysis(path=path, episodes=episodes, observations=count)


def _segment(
    equity: NDArray[np.float64],
    peaks: NDArray[np.float64],
    path: NDArray[np.float64],
    instants: Sequence[datetime | None] | None,
) -> tuple[DrawdownEpisode, ...]:
    """Cut a drawdown path into peak-to-peak episodes.

    Args:
        equity: The curve.
        peaks: Its running maximum.
        path: Its fractional drawdown at every observation.
        instants: One instant per observation, or ``None``.

    Returns:
        The episodes, in chronological order. An episode opens at the observation
        whose running peak was last set and closes when equity reaches that peak
        again; the final episode is left open when the curve ends below its
        high-water mark.
    """
    episodes: list[DrawdownEpisode] = []
    count = int(equity.shape[0])
    peak_index = 0
    trough_index = -1
    open_episode = False
    for index in range(1, count):
        if path[index] > 0.0:
            if not open_episode:
                open_episode = True
                peak_index = index - 1
                trough_index = index
            elif equity[index] < equity[trough_index]:
                trough_index = index
            continue
        if open_episode:
            episodes.append(
                _episode(equity, peaks, path, peak_index, trough_index, index, instants)
            )
            open_episode = False
        peak_index = index
    if open_episode:
        episodes.append(_episode(equity, peaks, path, peak_index, trough_index, -1, instants))
    return tuple(episodes)


def _episode(
    equity: NDArray[np.float64],
    peaks: NDArray[np.float64],
    path: NDArray[np.float64],
    peak_index: int,
    trough_index: int,
    end_index: int,
    instants: Sequence[datetime | None] | None,
) -> DrawdownEpisode:
    """Build one episode record.

    Args:
        equity: The curve.
        peaks: Its running maximum.
        path: Its fractional drawdown.
        peak_index: Where the episode's peak was set.
        trough_index: Where its deepest point was reached.
        end_index: Where the peak was regained, or ``-1``.
        instants: One instant per observation, or ``None``.

    Returns:
        The episode.
    """
    return DrawdownEpisode(
        start_index=peak_index,
        trough_index=trough_index,
        end_index=end_index,
        peak_equity=float(peaks[peak_index]),
        trough_equity=float(equity[trough_index]),
        depth=float(path[trough_index]),
        start=_at(instants, peak_index),
        trough=_at(instants, trough_index),
        end=_at(instants, end_index),
    )


def _at(instants: Sequence[datetime | None] | None, index: int) -> datetime | None:
    """Return one observation's instant, when the caller supplied any.

    Args:
        instants: The instants, or ``None``.
        index: The observation index; ``-1`` means "no such observation".

    Returns:
        The instant, or ``None``.
    """
    if instants is None or index < 0 or index >= len(instants):
        return None
    return instants[index]
