"""Statistical rules: is this bar plausible given the rest of the series?

Every rule here is a **judgement**, not a fact. A twelve-sigma return is
extraordinary and it is also what an equity index does when a war starts. So
nothing in this module is fatal, every finding carries a confidence below 1.0,
and every threshold is configuration.

**Judged against the series, never against the chunk.** The statistics come
from the analyser, computed once from a sample of the whole series. A rule that
computed its own deviation per chunk would judge each chunk against itself - so
a chunk that is *entirely* anomalous would look perfectly normal, which is
exactly the case worth catching.

**Log returns, not simple ones.** A threshold in standard deviations is
symmetric in log space and is not in simple space: -50% and +100% are the same
move and only log returns make them equally anomalous.

**The bad-tick rule is the one that earns its place.** A spike alone cannot
distinguish a real move from a bad print. A spike that *reverses immediately* -
eighty per cent given back on the very next bar - is a bad tick, because no
genuine move does that. Separating the two is the difference between a report
that flags every volatile day and one that flags actual errors.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

import numpy as np

from aqrp.quality.findings import FindingKind, Severity
from aqrp.quality.rules.base import BaseRule

if TYPE_CHECKING:
    from collections.abc import Sequence

    from numpy.typing import NDArray

    from aqrp.quality.findings import Finding
    from aqrp.quality.rules.base import RuleContext

__all__ = ["PriceAnomalyRule", "VolumeAnomalyRule", "anomaly_rules"]


class PriceAnomalyRule(BaseRule):
    """Returns, ranges and single-bar reversals outside the series' norm.

    Three findings from one pass:

    ``PRICE_SPIKE``
        A log return beyond ``spike_sigma`` standard deviations.

    ``BAD_TICK``
        A spike that immediately reverses. The subset of spikes that are almost
        certainly errors rather than events, reported separately and at a
        higher confidence.

    ``RANGE_OUTLIER``
        A bar whose high-low range dwarfs the series', which catches a bad
        print inside a bar that closed normally - invisible to a return-based
        check.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.domain.chunks import BarChunk
        >>> from aqrp.quality.rules.base import RuleContext, RuleSettings, SeriesStatistics
        >>> closes = [100.0, 100.1, 100.2, 140.0, 100.3, 100.4]
        >>> highs = [c + 0.1 for c in closes]
        >>> lows = [c - 0.1 for c in closes]
        >>> highs[3], lows[3] = 145.0, 99.0  # the bad print widens the bar too
        >>> stamps = [datetime(2026, 8, 3, h, tzinfo=UTC) for h in range(6)]
        >>> chunk = BarChunk.from_arrays(stamps, closes, highs, lows, closes)
        >>> statistics = SeriesStatistics(
        ...     bars=1000, return_std=0.001, range_mean=0.2, range_std=0.05
        ... )
        >>> context = RuleContext(chunk=chunk, statistics=statistics, settings=RuleSettings())
        >>> sorted({f.kind.value for f in PriceAnomalyRule().check(context)})
        ['bad_tick', 'price_spike', 'range_outlier']
    """

    def __init__(self) -> None:
        """Initialise the rule."""
        super().__init__("price_anomaly")

    def applies_to(self, context: RuleContext) -> tuple[bool, str]:
        """Return whether the series has a distribution to judge against.

        Args:
            context: The window.

        Returns:
            ``(False, reason)`` when the series is too short or has no
            variation. A standard deviation from thirty bars is not a
            distribution, and thresholding against it produces confident
            nonsense.
        """
        if not context.size:
            return False, "window is empty"
        statistics = context.statistics
        if statistics.bars < context.settings.min_bars_for_statistics:
            return False, (
                f"series has {statistics.bars} bars; "
                f"{context.settings.min_bars_for_statistics} are needed for a distribution"
            )
        if not statistics.has_distribution:
            return False, "series has no price variation to measure against"
        return True, ""

    def check(self, context: RuleContext) -> Sequence[Finding]:
        """Look for implausible moves and ranges.

        Args:
            context: The window.

        Returns:
            Up to three findings.
        """
        statistics = context.statistics
        settings = context.settings
        returns = context.log_returns()
        if returns.size == 0:
            return []

        sigma = np.abs(returns - statistics.return_mean) / statistics.return_std
        spikes = np.flatnonzero(sigma > settings.spike_sigma)
        if spikes.size == 0:
            return self._range_findings(context)

        reverting = self._reverting(returns, spikes, settings.bad_tick_reversion)
        genuine = np.setdiff1d(spikes, reverting, assume_unique=False)

        findings: list[Finding] = []

        if genuine.size:
            findings.append(
                self._populate(
                    self._finding(
                        FindingKind.PRICE_SPIKE,
                        Severity.WARNING,
                        f"returns beyond {settings.spike_sigma:g} standard deviations "
                        "that did not immediately reverse",
                        confidence=0.6,
                        remedy="check against a second source; a real event needs no repair",
                    ),
                    context,
                    genuine,
                    detail=lambda index: {
                        "return": float(returns[index]),
                        "sigma": round(float(sigma[index]), 2),
                    },
                )
            )

        if reverting.size:
            findings.append(
                self._populate(
                    self._finding(
                        FindingKind.BAD_TICK,
                        Severity.WARNING,
                        f"spikes that gave back at least "
                        f"{settings.bad_tick_reversion:.0%} on the next bar - "
                        "the signature of a bad print rather than a move",
                        confidence=0.85,
                        remedy="interpolate these bars from their neighbours, "
                        "or drop them and treat the interval as missing",
                    ),
                    context,
                    reverting,
                    detail=lambda index: {
                        "return": float(returns[index]),
                        "sigma": round(float(sigma[index]), 2),
                        "reversed": float(returns[index + 1]) if index + 1 < returns.size else 0.0,
                    },
                )
            )

        findings.extend(self._range_findings(context))
        return findings

    @staticmethod
    def _reverting(
        returns: NDArray[np.float64], spikes: NDArray[np.intp], threshold: float
    ) -> NDArray[np.intp]:
        """Return the spikes that immediately reversed.

        Args:
            returns: Log returns aligned with the window's bars.
            spikes: Positions flagged as spikes.
            threshold: Fraction that must reverse.

        Returns:
            The subset of ``spikes`` whose next return undid at least
            ``threshold`` of the move, in the opposite direction.

        The final bar of a window can never be classified - there is no next
        bar to look at - so it stays a plain spike. Over a streamed series that
        is one bar per chunk, and the alternative (holding a bar back) would
        complicate every chunk boundary to reclassify a handful of findings.
        """
        if spikes.size == 0:
            return spikes

        followable = spikes[spikes + 1 < returns.size]
        if followable.size == 0:
            return followable

        current = returns[followable]
        following = returns[followable + 1]
        reversed_enough = (np.sign(following) != np.sign(current)) & (
            np.abs(following) >= threshold * np.abs(current)
        )
        return cast("NDArray[np.intp]", followable[reversed_enough].astype(np.intp))

    def _range_findings(self, context: RuleContext) -> list[Finding]:
        """Look for bars whose range dwarfs the series'.

        Args:
            context: The window.

        Returns:
            At most one finding.
        """
        statistics = context.statistics
        if statistics.range_std <= 0:
            return []

        ranges = context.chunk.high - context.chunk.low
        threshold = statistics.range_mean + context.settings.range_sigma * statistics.range_std
        positions = np.flatnonzero(ranges > threshold)
        if positions.size == 0:
            return []

        return [
            self._populate(
                self._finding(
                    FindingKind.RANGE_OUTLIER,
                    Severity.WARNING,
                    f"bar ranges beyond {context.settings.range_sigma:g} standard "
                    "deviations above this series' mean",
                    confidence=0.6,
                    remedy="a bad print inside a bar that closed normally looks like this",
                ),
                context,
                positions,
                detail=lambda index: {
                    "range": float(ranges[index]),
                    "mean_range": statistics.range_mean,
                },
            )
        ]


class VolumeAnomalyRule(BaseRule):
    """Volume outside the series' norm, and volume that stops.

    Three findings:

    ``VOLUME_SPIKE``
        Far above the series' mean. Usually real - an index rebalance, an
        expiry - which is why it is informational rather than a warning.

    ``ZERO_VOLUME``
        A bar with no volume on a series that normally has some. One is a quiet
        interval; a scattering across a session is a feed gap that left the
        prices in place.

    ``STALE_FEED``
        A *run* of zero-volume bars. The shape a feed leaves when it stops
        updating and keeps emitting the last price - which is the failure that
        matters, because the prices look entirely plausible.

    The rule does not run on a series that reports no volume at all: many FX
    feeds do not, and reporting every bar as zero-volume would be noise.
    """

    def __init__(self) -> None:
        """Initialise the rule."""
        super().__init__("volume_anomaly")

    def applies_to(self, context: RuleContext) -> tuple[bool, str]:
        """Return whether the series reports usable volume.

        Args:
            context: The window.

        Returns:
            ``(False, reason)`` when the series has no volume, or too few bars
            to have a distribution.
        """
        if not context.size:
            return False, "window is empty"
        statistics = context.statistics
        if statistics.bars < context.settings.min_bars_for_statistics:
            return False, (
                f"series has {statistics.bars} bars; "
                f"{context.settings.min_bars_for_statistics} are needed for a distribution"
            )

        mostly_absent = 0.95
        if statistics.zero_volume_share >= mostly_absent:
            return False, "series reports no volume, as many FX feeds do not"
        return True, ""

    def check(self, context: RuleContext) -> Sequence[Finding]:
        """Look for volume outliers and stalled feeds.

        Args:
            context: The window.

        Returns:
            Up to three findings.
        """
        statistics = context.statistics
        settings = context.settings
        volume = context.chunk.volume
        findings: list[Finding] = []

        if statistics.volume_std > 0:
            threshold = statistics.volume_mean + settings.volume_sigma * statistics.volume_std
            spikes = np.flatnonzero(volume > threshold)
            if spikes.size:
                findings.append(
                    self._populate(
                        self._finding(
                            FindingKind.VOLUME_SPIKE,
                            Severity.INFO,
                            f"volumes beyond {settings.volume_sigma:g} standard "
                            "deviations above this series' mean",
                            confidence=0.5,
                            remedy="usually real - an expiry, a rebalance, a news release",
                        ),
                        context,
                        spikes,
                        detail=lambda index: {
                            "volume": float(volume[index]),
                            "mean_volume": statistics.volume_mean,
                        },
                    )
                )

        zeros = np.flatnonzero(volume == 0.0)
        if zeros.size:
            findings.append(
                self._populate(
                    self._finding(
                        FindingKind.ZERO_VOLUME,
                        Severity.INFO,
                        "bars with no volume on a series that normally reports some",
                        confidence=0.7,
                        remedy="scattered zeros are quiet intervals; clusters are feed gaps",
                    ),
                    context,
                    zeros,
                )
            )

        runs = _zero_runs(volume, settings.zero_volume_run)
        if runs.size:
            findings.append(
                self._populate(
                    self._finding(
                        FindingKind.STALE_FEED,
                        Severity.WARNING,
                        f"runs of at least {settings.zero_volume_run} consecutive "
                        "zero-volume bars - the shape of a feed that stopped updating",
                        confidence=0.8,
                        remedy="the prices across these runs are almost certainly repeated; "
                        "treat the periods as missing rather than flat",
                    ),
                    context,
                    runs,
                )
            )

        return findings


def _zero_runs(volume: NDArray[np.float64], minimum: int) -> NDArray[np.intp]:
    """Return the first position of every run of zero volume.

    Args:
        volume: The volume column.
        minimum: Run length at or above which a run is reported.

    Returns:
        Positions where a qualifying run begins.
    """
    if volume.size < minimum or minimum < 1:
        return np.array([], dtype=np.intp)

    zero = volume == 0.0
    if not zero.any():
        return np.array([], dtype=np.intp)

    # Pad with False so a run touching either end is bounded like any other.
    padded = np.concatenate([[False], zero, [False]])
    edges = np.flatnonzero(padded[1:] != padded[:-1])
    starts, ends = edges[0::2], edges[1::2]
    return starts[(ends - starts) >= minimum].astype(np.intp)


def anomaly_rules() -> list[BaseRule]:
    """Return the statistical rules.

    Returns:
        The price rules before the volume ones: a price anomaly is usually the
        cause and a volume anomaly the symptom, so reading them in that order
        matches how they are diagnosed.
    """
    return [PriceAnomalyRule(), VolumeAnomalyRule()]
